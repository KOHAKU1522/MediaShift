import asyncio
import json
import math
import shutil
from pathlib import Path
from typing import Any

from .config import MAX_DURATION
from .errors import Problem

DEMUXERS = {
    ".mp4": "mov", ".mov": "mov", ".m4a": "mov", ".avi": "avi",
    ".mkv": "matroska", ".webm": "matroska", ".mp3": "mp3", ".wav": "wav",
    ".aac": "aac", ".flac": "flac",
}


def input_options(path: Path) -> list[str]:
    demuxer = DEMUXERS[path.suffix]
    options = ["-protocol_whitelist", "file", "-max_alloc", "134217728", "-f", demuxer]
    if demuxer == "mov":
        options += ["-enable_drefs", "0"]
    return options


async def stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


async def probe(path: Path, name: str) -> dict[str, Any]:
    process = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", *input_options(path), "-show_entries",
        "format=duration:stream=index,codec_type,width,height:stream_disposition=attached_pic:stream_side_data=rotation",
        "-of", "json", "-i", str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 15)
        if process.returncode:
            raise ValueError
        data = json.loads(stdout)
        duration = float(data["format"]["duration"])
        streams = data.get("streams", [])
        video = next((s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
        audio = next((s for s in streams if s["codec_type"] == "audio"), None)
        if path.suffix == ".m4a":
            video = None
        if not math.isfinite(duration) or duration <= 0 or not (video or audio):
            raise ValueError
        height = None
        if video:
            rotation = next((item["rotation"] for item in video.get("side_data_list", []) if "rotation" in item), 0)
            height = video["width"] if int(rotation) % 180 else video["height"]
        if duration > MAX_DURATION:
            raise Problem("メディアの再生時間が上限を超えています。", 413, "too_long")
        return {"name": name, "duration": duration, "size": path.stat().st_size,
                "video": video is not None, "audio": audio is not None, "height": height,
                "video_index": video["index"] if video else None, "audio_index": audio["index"] if audio else None}
    except (ValueError, TypeError, KeyError, asyncio.TimeoutError) as exc:
        raise Problem("メディアの形式を確認できませんでした。", 422, "invalid_media") from exc
    finally:
        await stop(process)


def tools_ready() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
