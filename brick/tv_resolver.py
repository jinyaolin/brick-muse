"""Find YouTube videos and their streams for the office's TV, staying loaded.

Starting yt-dlp takes this Brick about four seconds each time (Python has to
load it, and it fetches YouTube's player again). Kept running, a search takes
about one second and a video's streams about two. brickd starts this once and
talks to it over its stdin and stdout, one JSON object per line; it leaves by
itself after half an hour without work.

  {"op": "search", "query": "...", "count": 8}
      -> {"ok": true, "results": [{"id", "title", "duration", "channel"}]}
  {"op": "resolve", "id": "<video id>", "height": 480}       ("audio": true for the sound alone)
      -> {"ok": true, "video": url, "audio": url or "", "headers": {...},
          "title", "duration", "height", "kind": "hls" or "dash" or "single"}
  anything that fails -> {"ok": false, "error": "..."}

Which streams: YouTube offers a video in pieces (HLS) and as one long file per
track (DASH). In pieces, a jump resumes in under a second, but the list of
pieces grows with the video: a 50-hour one takes half a minute to open. So
pieces up to LONG_S, the long files beyond it.
"""
import json
import re
import select
import sys
import time

IDLE_EXIT_S = 1800
LONG_S = 4 * 3600


def answer(**what) -> None:
    sys.stdout.write(json.dumps(what, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    import yt_dlp

    quiet = {"quiet": True, "no_warnings": True, "noplaylist": True, "logtostderr": True}
    ydl = yt_dlp.YoutubeDL(quiet)
    answer(ok=True, ready=True, version=yt_dlp.version.__version__)

    def search(query: str, count: int) -> list:
        found = ydl.extract_info(f"ytsearch{count}:{query}", download=False, process=False)
        results = []
        for video in found.get("entries") or []:
            video_id = str(video.get("id") or "")
            if re.fullmatch(r"[\w-]{6,20}", video_id):
                results.append({"id": video_id, "title": str(video.get("title") or "")[:90],
                                "duration": int(video.get("duration") or 0),
                                "channel": str(video.get("channel") or video.get("uploader") or "")[:40]})
        return results

    def resolve(video_id: str, height: int, audio_only: bool = False) -> dict:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False, process=False)
        duration = float(info.get("duration") or 0)
        pieces = (f"bv*[vcodec^=avc1][height<={height}][protocol^=m3u8]+ba[protocol^=m3u8]")
        files = (f"bv*[vcodec^=avc1][height<={height}][protocol=https]+ba[ext=m4a]")
        single = f"b[vcodec^=avc1][height<={height}]/b[height<={height}]/b"
        long_video = duration > LONG_S and not info.get("is_live")
        wanted = "/".join([files, pieces, single] if long_video else [pieces, files, single])
        if audio_only:                  # for the jukebox: the sound track alone, a tenth of the data
            wanted = "ba[ext=m4a][protocol=https]/ba[protocol^=m3u8]/ba/" + single
        ydl.params["format"] = wanted
        ydl.format_selector = ydl.build_format_selector(wanted)     # yt-dlp compiles it once, at start
        done = ydl.process_ie_result(info, download=False)
        formats = done.get("requested_formats") or [done]
        protocol = str(formats[0].get("protocol") or "")
        return {"video": formats[0]["url"], "audio": formats[1]["url"] if len(formats) > 1 else "",
                "headers": formats[0].get("http_headers") or {},
                "title": str(done.get("title") or "")[:90], "duration": duration,
                "height": formats[0].get("height"),
                "kind": "audio" if audio_only else "single" if len(formats) < 2 else "hls" if protocol.startswith("m3u8") else "dash"}

    last = time.monotonic()
    while True:
        if not select.select([sys.stdin], [], [], 30)[0]:
            if time.monotonic() - last > IDLE_EXIT_S:
                return 0
            continue
        line = sys.stdin.readline()
        if not line:
            return 0
        last = time.monotonic()
        try:
            request = json.loads(line)
            started = time.monotonic()
            if request.get("op") == "search":
                result = {"results": search(str(request["query"]), int(request.get("count") or 8))}
            elif request.get("op") == "resolve":
                result = resolve(str(request["id"]), int(request.get("height") or 480), bool(request.get("audio")))
            else:
                raise ValueError("op must be search or resolve")
            answer(ok=True, took=round(time.monotonic() - started, 1), **result)
        except Exception as err:               # one bad video must not end the service
            answer(ok=False, error=f"{type(err).__name__}: {str(err)[:200]}")


if __name__ == "__main__":
    sys.exit(main())
