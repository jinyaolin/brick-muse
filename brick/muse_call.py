"""A realtime Muse voice call on the Brick's own microphone and speaker.

This is `musegadget voice-call --live` with the audio layer replaced, since
musegadget's needs PortAudio and the Brick has none:

1. BrickAudio stands in for musegadget's LiveAudio. The microphone is read
   from `arecord` (the codec records 24 kHz mono natively, the call's own
   format) and the speaker is fed through `aplay` on the system's shared
   "default" device, so game and menu sounds keep working.

2. Smooth playback. musegadget hands the speaker one 40 ms frame, sleeps
   40 ms and repeats; a sleep always runs a little long, so the speaker runs
   dry in the middle of words (the Reachy project measured this). Here frames
   are handed over without the sleep until the speaker has a cushion queued,
   and after running dry the speaker waits for that cushion before starting
   again.

3. The microphone stays closed a little longer after Muse speaks. The call is
   half duplex (the Brick's speaker sits next to its microphone and has no echo
   cancelling), and sound leaves the speaker about a third of a second after
   musegadget hands it over, so the gate has to cover that too or Muse hears
   the end of its own sentence.

4. The owner does not wait for Python. Opening a call used to cost about 3.3 s
   before a packet moved: the interpreter, musegadget's imports, and the Muse
   API asked twice for the same VM list (once here for the id, once by the CLI
   for that VM's own token). `--prewarm` holds a process that has paid all of
   it, waiting on standard input for brickd to say "go"; the VM list is cached
   so the second lookup is free either way.

Usage: muse_call.py [--prewarm] [extra `musegadget voice-call` options]
The call's state is written to /tmp/musegadget/call.json for the Muse screen.
SIGINT or SIGTERM hangs up.
"""
import asyncio
import fcntl
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from numbers import Integral

from musegadget import config, muse_api, voice_audio, voice_call

FRAME_BYTES = voice_call.FRAME_BYTES
BYTES_PER_SECOND = voice_call.SAMPLE_RATE * 2
CUSHION_BYTES = 3 * FRAME_BYTES         # 120 ms queued before the speaker (re)starts
CUSHION_WAIT_S = 0.2                    # ... or this long after the first frame arrives
MAX_QUEUE_BYTES = 3 * BYTES_PER_SECOND
# From handing a frame to aplay until it is heard: the pipe, aplay's buffer and
# the system mixer's (dmix) buffer.
OUTPUT_LATENCY_S = 0.4
STATE_FILE = "/tmp/musegadget/call.json"
LEVEL_FILE = "/tmp/musegadget/call_level"     # two bytes: speaker and microphone loudness, 0-255
F_SETPIPE_SZ = 1031
VM_CACHE_S = 150.0                      # how long a fetched VM list answers for
VM_REFRESH_S = 90.0                     # how often a waiting call fetches it again

MIC = ["arecord", "-q", "-D", "hw:0,0", "-f", "S16_LE", "-r", "24000", "-c", "1", "-t", "raw"]
SPEAKER = ["aplay", "-q", "-D", "default", "-f", "S16_LE", "-r", "24000", "-c", "1", "-t", "raw",
           "--buffer-time=100000"]


def set_state(state: str, **extra) -> None:
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"state": state, "pid": os.getpid(), "time": time.time(), **extra}, f)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


class BrickAudio:
    """musegadget's audio interface (frames, write, flush, close) on arecord and aplay."""

    def __init__(self) -> None:
        self._capture = queue.Queue(maxsize=8)      # newest 320 ms, as LiveAudio keeps
        self._playback = deque()
        self._playback_bytes = 0
        self._lock = threading.Lock()
        self._closed = False
        self._speaking_until = 0.0
        # For the face on the Muse screen: how loud each side is, 25 times a second.
        self._levels = bytearray(2)
        try:
            self._level_fd = os.open(LEVEL_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        except OSError:
            self._level_fd = None
        self._mic = subprocess.Popen(MIC, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            self._speaker = subprocess.Popen(SPEAKER, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except BaseException:
            self._mic.kill()
            raise
        # A full-size pipe would hold over a second of sound in front of aplay.
        try:
            fcntl.fcntl(self._speaker.stdin.fileno(), F_SETPIPE_SZ, 4096)
        except OSError:
            pass
        threading.Thread(target=self._capture_loop, daemon=True).start()
        threading.Thread(target=self._playback_loop, daemon=True).start()

    def _level(self, side: int, pcm: bytes) -> None:
        if self._level_fd is None:
            return
        try:
            samples = memoryview(pcm).cast("h")[::7]
            peak = max(max(samples), -min(samples)) if len(samples) else 0
            self._levels[side] = min(255, peak >> 7)
            os.pwrite(self._level_fd, bytes(self._levels), 0)
        except (OSError, ValueError, TypeError):
            pass

    # Threads.

    def _capture_loop(self) -> None:
        stream = self._mic.stdout
        while not self._closed:
            data = stream.read(FRAME_BYTES)
            if len(data) < FRAME_BYTES:
                return
            self._level(1, data)
            try:
                self._capture.put_nowait(data)
            except queue.Full:
                try:
                    self._capture.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._capture.put_nowait(data)
                except queue.Full:
                    pass

    def _next_frame(self) -> bytes:
        """One 40 ms frame for the speaker: queued sound, padded with silence."""
        out = bytearray()
        with self._lock:
            while self._playback and len(out) < FRAME_BYTES:
                pcm = self._playback[0]
                take = min(len(pcm), FRAME_BYTES - len(out))
                out += pcm[:take]
                self._playback_bytes -= take
                if take == len(pcm):
                    self._playback.popleft()
                else:
                    self._playback[0] = pcm[take:]
        return bytes(out.ljust(FRAME_BYTES, b"\0"))

    def _playback_loop(self) -> None:
        # aplay takes sound only as fast as it plays it, so these writes pace
        # themselves. Silence goes out between replies to keep the device open.
        silence = b"\0" * FRAME_BYTES
        dry, first_seen = True, 0.0
        stream = self._speaker.stdin
        try:
            while not self._closed:
                with self._lock:
                    have = self._playback_bytes
                now = time.monotonic()
                if dry:
                    if have and not first_seen:
                        first_seen = now
                    if not have or (have < CUSHION_BYTES and now - first_seen < CUSHION_WAIT_S):
                        stream.write(silence)
                        stream.flush()
                        continue
                    dry, first_seen = False, 0.0
                elif have < FRAME_BYTES:
                    dry = True
                frame = self._next_frame() if have else silence
                self._level(0, frame)
                stream.write(frame)
                stream.flush()
        except (OSError, ValueError):
            pass

    # The interface VoiceCall uses.

    def _alive(self) -> bool:
        return self._mic.poll() is None and self._speaker.poll() is None

    async def frames(self):
        # Admission can take seconds: do not replay pre-call capture.
        while True:
            try:
                self._capture.get_nowait()
            except queue.Empty:
                break
        while True:
            if not self._alive():
                raise OSError("audio device stopped")
            try:
                yield self._capture.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.01)

    def write(self, pcm: bytes) -> int:
        """Queue PCM and return the number of bytes waiting for the speaker."""
        if not pcm or len(pcm) % 2:
            raise ValueError("playback needs whole PCM16 samples")
        if not self._alive():
            raise OSError("audio device stopped")
        with self._lock:
            if self._playback_bytes + len(pcm) <= MAX_QUEUE_BYTES:
                self._playback.append(bytes(pcm))
                self._playback_bytes += len(pcm)
            return self._playback_bytes

    def flush(self) -> int:
        """Discard queued PCM and return the number of bytes removed."""
        with self._lock:
            discarded = self._playback_bytes
            self._playback.clear()
            self._playback_bytes = 0
            return discarded

    def close(self) -> None:
        self._closed = True
        for process in (self._mic, self._speaker):
            try:
                process.kill()
            except OSError:
                pass
        for process in (self._mic, self._speaker):
            try:
                process.wait(timeout=2)
            except Exception:
                pass


voice_audio.LiveAudio = BrickAudio


# Smooth playback and a longer microphone gate: VoiceCall._play with the pacing
# changed. Everything else in it is musegadget's, line for line.
async def _play_ahead(self):
    live = isinstance(self._output, BrickAudio)
    speaking = False
    while True:
        if not self._playback:
            if speaking and time.monotonic() > self._playing_until:
                speaking = False
                set_state("listening")
            await asyncio.sleep(0.01)
            continue
        pcm, audible, response_id = self._playback[0]
        pending = self._output.write(pcm)
        self._playback.popleft()
        self._playback_bytes -= len(pcm)
        self._audible_frames -= int(audible)
        counted = isinstance(pending, Integral) and not isinstance(pending, bool)
        if self._on_event is not None and counted:
            self._pending_output.append((len(pcm), response_id))
            self._trim_output(pending)
        duration = len(pcm) / BYTES_PER_SECOND
        if audible:
            queued = pending / BYTES_PER_SECOND if counted else duration
            latency = OUTPUT_LATENCY_S if live else 0.0
            self._playing_until = time.monotonic() + queued + latency + voice_call.SETTLE_SECONDS
            self._activity = time.monotonic()
            if not speaking:
                speaking = True
                set_state("speaking")
        # Keep one frame more than the cushion at the speaker.
        if live and counted and pending <= CUSHION_BYTES + FRAME_BYTES:
            await asyncio.sleep(0)
        else:
            await asyncio.sleep(duration)


voice_call.VoiceCall._play = _play_ahead

_plain_run = voice_call.VoiceCall.run


async def _run_with_state(self, *args, **kwargs):
    async def announce_ready():
        await self.ready.wait()
        set_state("listening")

    announce = asyncio.ensure_future(announce_ready())
    try:
        return await _plain_run(self, *args, **kwargs)
    finally:
        announce.cancel()


voice_call.VoiceCall.run = _run_with_state


_vm_cache: tuple = ()                   # (fetched at, key, vms, status)
_vm_lock = threading.Lock()
_fetch_vms = muse_api.fetch_vms_with_status


def _cached_fetch_vms(token, root, *args, **kwargs):
    """musegadget's VM lookup, answered from a list fetched VM_CACHE_S ago at most.

    Opening a call asks for the same list twice — leased_vm_id() below for the
    id, then the CLI for that VM's own token — and a waiting call has asked
    already, so without this the owner waits out two HTTPS round trips after
    pressing Y. Only a complete answer is kept, and only for the credentials it
    was fetched with: a token refresh or a different Muse fetches again.
    """
    global _vm_cache
    key = (token, root, args, tuple(sorted(kwargs.items())))
    with _vm_lock:
        cached = _vm_cache
    if cached and cached[1] == key and time.monotonic() - cached[0] < VM_CACHE_S:
        return cached[2], cached[3]
    vms, status = _fetch_vms(token, root, *args, **kwargs)
    if status == 200:
        with _vm_lock:
            _vm_cache = (time.monotonic(), key, vms, status)
    return vms, status


muse_api.fetch_vms_with_status = _cached_fetch_vms


def wait_for_go() -> bool:
    """Hold this process — imported, VM list in hand — until brickd says to call.

    It opens no audio device: arecord and aplay start with the call itself, so a
    waiting call neither holds the microphone nor is heard. False if the pipe
    closed instead of saying "go", which means no call is wanted any more.
    """
    done = threading.Event()

    def keep_the_list_fresh() -> None:
        while not done.wait(VM_REFRESH_S):
            try:
                leased_vm_id()
            except Exception:
                pass            # the call itself will say what is wrong

    # What `musegadget voice-call` imports and builds only once it is running.
    from musegadget import link_client, server_hosts, wakeword_input    # noqa: F401
    try:
        leased_vm_id()          # and, inside it, the shared TLS context
    except Exception:
        pass
    threading.Thread(target=keep_the_list_fresh, daemon=True).start()
    try:
        return sys.stdin.readline().strip() == "go"
    finally:
        done.set()


def leased_vm_id() -> str:
    """The Muse VM this device talks to, from the Muse API (as the service does)."""
    pairing = config.load_json(config.PAIRING_FILE)
    if not pairing:
        return ""
    root = muse_api.api_root(pairing.get("api_url_v2", ""))
    vms, status = muse_api.fetch_vms_with_status(pairing["access_token"], root)
    if status == 401:
        tokens, _ = muse_api.refresh_device_token(
            pairing["refresh_token"], pairing.get("node_id", ""), root)
        if not tokens:
            return ""
        pairing = {**pairing, "access_token": tokens["access_token"],
                   "refresh_token": tokens["refresh_token"],
                   "access_token_saved_at": int(time.time())}
        config.save_json(config.PAIRING_FILE, pairing)
        vms, status = muse_api.fetch_vms_with_status(pairing["access_token"], root)
    vm = next((v for v in vms or [] if v.get("is_default")), (vms or [None])[0])
    return (vm or {}).get("vm_id", "")


def main() -> int:
    from musegadget.cli import main as musegadget_main

    waiting = "--prewarm" in sys.argv[1:]
    options = [word for word in sys.argv[1:] if word != "--prewarm"]
    if waiting and not wait_for_go():
        return 0
    set_state("connecting")
    try:
        vm_id = os.environ.get("MUSE_VM_ID") or leased_vm_id()
        if not vm_id:
            print("No Muse VM found; is the Brick paired and online?", file=sys.stderr)
            set_state("ended", reason="no_vm")
            return 1
        sys.argv = ["musegadget", *(["-v"] if os.environ.get("MUSE_CALL_VERBOSE") else []),
                    "voice-call", "--vm-id", vm_id, "--live", *options]
        code = musegadget_main()
        set_state("ended", code=code if isinstance(code, int) else 0)
        return code or 0
    except BaseException as exc:
        set_state("ended", reason=type(exc).__name__)
        raise


if __name__ == "__main__":
    sys.exit(main())
