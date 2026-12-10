"""Run the musegadget service with the Brick's own device guide.

`device.guide` is what Muse reads to learn how to use the device. musegadget
ships a generic Linux guide; this swaps in guide.md from this directory before
the service module is imported. Everything else is `musegadget run`, unchanged.
If the guide is missing or too long, the stock guide stays.
"""
import sys
from pathlib import Path

from musegadget import device_guide

try:
    _guide = device_guide.check(Path(__file__).with_name("guide.md").read_text(encoding="utf-8"))
    device_guide.default_guide = lambda: _guide
except (OSError, ValueError) as exc:
    print(f"Brick guide not used ({exc}); keeping musegadget's own", file=sys.stderr)

from musegadget.cli import main  # noqa: E402  (after the guide is in place)

# Voice notes from the Brick's own programs. The service's local socket takes a
# text message and optionally a picture; the office's hold-Y-to-talk needs to
# hand it a recording. A request with "voice": {"data_base64": WAV} is sent
# with LinkSession.send_voice and answered like any other waiting message.
import base64  # noqa: E402
import json  # noqa: E402

from musegadget import service as _service  # noqa: E402

_plain_local_request = _service.Service._local_request


async def _local_request_with_voice(self, line: bytes) -> dict:
    try:
        request = json.loads(line)
    except ValueError:
        return await _plain_local_request(self, line)
    voice = request.get("voice") if isinstance(request, dict) else None
    if voice is None:
        return await _plain_local_request(self, line)
    try:
        wav = base64.b64decode(voice["data_base64"], validate=True)
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "error": "voice must be {data_base64} holding a WAV file"}
    wait = request.get("wait")
    if wait is not None and (not isinstance(wait, (int, float)) or isinstance(wait, bool)
                             or not 1 <= wait <= _service.MAX_WAIT_S):
        return {"ok": False, "error": f"wait must be 1 to {_service.MAX_WAIT_S} seconds"}
    session_id = request.get("session_id")
    if session_id is not None and not (isinstance(session_id, str) and _service._SESSION_ID_RE.fullmatch(session_id)):
        return {"ok": False, "error": "session_id must be letters, digits and dashes"}
    session = self._current
    if session is None or session.registered_at is None:
        return {"ok": False, "error": "not connected to the Muse"}
    message = request.get("message") if isinstance(request.get("message"), str) else ""

    def send():
        _service.log.info("forwarding a %d-byte voice note to the Muse", len(wav))
        return session.send_voice(wav, session_id, message=message)

    try:
        if wait is None:                # said into a chat that is already at work: sent, not waited for
            return await send()
        return await self._send_and_wait(session, send, session_id, float(wait))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


_service.Service._local_request = _local_request_with_voice

if __name__ == "__main__":
    sys.exit(main())
