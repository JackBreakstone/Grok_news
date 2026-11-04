"""Fetch the transcript YouTube already made. No video download, no Whisper.

    python3 news_agent/tools/yt_transcript.py <url or id> [language] [folder]
    python3 news_agent/tools/yt_transcript.py "<search query>"
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import httpx

from news_agent.skills.youtube_stenogramma import TranscriptError, fetch_transcript


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("видео не найдено")
        return 1
    target = args[0]
    lang = ""
    folder = Path.cwd()
    if len(args) >= 2 and not args[1].startswith("/") and len(args[1]) <= 12:
        lang = args[1]
    if len(args) >= 3:
        folder = Path(args[-1])
    elif len(args) == 2 and (args[1].startswith("/") or args[1].startswith(".")):
        lang = ""
        folder = Path(args[1])
    if not _looks_like_video(target):
        target = _search(target)
        if not target:
            print("видео не найдено")
            return 1
    try:
        with httpx.Client(timeout=20, follow_redirects=True) as client:
            data = fetch_transcript(target, client=client, lang=lang)
    except TranscriptError as exc:
        print(exc.message)
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    video_id = data["id"]
    (folder / f"{video_id}.transcript.txt").write_text(data["text"].strip() + "\n", encoding="utf-8")
    (folder / f"{video_id}.transcript.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(video_id)
    return 0


def _looks_like_video(value: str) -> bool:
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value or ""):
        return True
    return "youtube.com/" in (value or "") or "youtu.be/" in (value or "")


def _search(query: str) -> str:
    """One yt-dlp request, newest first. No browser fallback."""
    url = "https://www.youtube.com/results?search_query=" + query.replace(" ", "+") + "&sp=CAI%253D"
    try:
        done = subprocess.run(
            ["yt-dlp", "--flat-playlist", "--print", "%(id)s|%(duration)s|%(channel)s|%(title)s", url],
            check=False,
            capture_output=True,
            text=True,
            timeout=25,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if done.returncode != 0:
        return ""
    for line in (done.stdout or "").splitlines():
        video_id = line.split("|", 1)[0].strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            return video_id
    return ""


if __name__ == "__main__":
    raise SystemExit(main())
