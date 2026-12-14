import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .config import CONCURRENCY, MAX_BYTES, MAX_JOBS, MAX_PENDING_JOBS, ROOT, TIMEOUT, TTL
from .errors import Problem
from .media import input_options, stop

ACTIVE = {"queued", "converting"}


class Conversion(BaseModel):
    media_id: str = Field(min_length=20, max_length=100)
    format: Literal["mp3", "mp4"]
    quality: Literal["128", "192", "256", "320", "360", "480", "720", "1080", "original"]
    name: str = Field(default="", max_length=120)
    start: float = Field(default=0, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, gt=0, allow_inf_nan=False)


@dataclass
class Asset:
    path: Path
    info: dict[str, Any]
    expires: float = field(default_factory=lambda: time.time() + TTL)


@dataclass
class Job:
    id: str
    token: str
    asset: Asset
    options: Conversion
    name: str
    duration: float
    path: Path
    status: str = "queued"
    progress: int | None = None
    size: int = 0
    expires: float | None = None
    error: str | None = None
    task: asyncio.Task | None = None
    cancel_requested: bool = False

    def view(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in ("id", "name", "duration", "status", "progress", "size", "expires", "error")}


class JobStore:
    def __init__(self) -> None:
        self.assets: dict[str, Asset] = {}
        self.jobs: dict[str, Job] = {}
        self.workers = asyncio.Semaphore(CONCURRENCY)

    def create(self, options: Conversion) -> Job:
        for existing in self.jobs.values():
            if existing.status in ACTIVE and options.media_id == existing.options.media_id:
                if options == existing.options:
                    return existing
                raise Problem("このメディアは処理中です。", 409, "already_running")
        asset = self.assets.get(options.media_id)
        if asset is None or asset.expires <= time.time():
            raise Problem("入力ファイルの保存期限が切れました。再度読み込んでください。", 410, "expired")
        if len(self.jobs) >= MAX_JOBS or sum(j.status in ACTIVE for j in self.jobs.values()) >= MAX_PENDING_JOBS:
            raise Problem("変換が混み合っています。時間をおいて再試行してください。", 429, "queue_full")
        info = asset.info
        end = options.end if options.end is not None else info["duration"]
        if not options.start < end <= info["duration"]:
            raise Problem("切り抜き範囲をご確認ください。")
        if options.format == "mp3":
            valid = info["audio"] and options.quality in {"128", "192", "256", "320"}
        else:
            valid = info["video"] and (options.quality == "original" or (
                options.quality in {"360", "480", "720", "1080"} and int(options.quality) <= info["height"]
            ))
        if not valid:
            raise Problem("このメディアには指定された形式または品質を使用できません。")
        identifier = secrets.token_urlsafe(24)
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", options.name or Path(info["name"]).stem)
        stem = stem.strip(" .")[:100] or "MediaShift"
        job = Job(identifier, secrets.token_urlsafe(32), asset, options, stem + "." + options.format,
                  end - options.start, ROOT / (identifier + "." + options.format))
        self.jobs[identifier] = job
        job.task = asyncio.create_task(self.run(job))
        return job

    def get(self, identifier: str, token: str) -> Job:
        job = self.jobs.get(identifier)
        if not job or not token.isascii() or not secrets.compare_digest(job.token, token):
            raise Problem("ジョブが見つかりません。", 404, "not_found")
        self.expire(job)
        return job

    def expire(self, job: Job) -> None:
        if job.status == "completed" and job.expires is not None and time.time() >= job.expires:
            job.status = "expired"
            unlink(job.path)

    async def run(self, job: Job) -> None:
        try:
            async with self.workers:
                if job.cancel_requested:
                    job.status = "canceled"
                    return
                job.status = "converting"
                await asyncio.wait_for(transcode(job), TIMEOUT)
                job.size = job.path.stat().st_size
                if not job.size or job.size >= MAX_BYTES * 3:
                    raise OSError("Invalid output size")
                job.status = "completed"
                job.progress = 100
        except asyncio.CancelledError:
            job.status = "canceled"
        except asyncio.TimeoutError:
            job.status = "error"
            job.error = "変換の制限時間を超えました。"
        except (OSError, ValueError):
            job.status = "error"
            job.error = "変換できませんでした。メディア形式や切り抜き範囲をご確認ください。"
        finally:
            if job.status != "completed":
                unlink(job.path)
            job.expires = time.time() + TTL

    def cancel(self, job: Job) -> None:
        if job.status in ACTIVE and not job.cancel_requested:
            job.cancel_requested = True
            if job.status == "queued":
                job.status = "canceled"
                job.expires = time.time() + TTL
            if job.task:
                job.task.cancel()

    def cleanup(self) -> None:
        now = time.time()
        for identifier, job in list(self.jobs.items()):
            self.expire(job)
            if job.expires and now >= job.expires + TTL:
                unlink(job.path)
                del self.jobs[identifier]
        in_use = {job.options.media_id for job in self.jobs.values() if job.status in ACTIVE}
        for identifier, asset in list(self.assets.items()):
            if asset.expires <= now and identifier not in in_use:
                unlink(asset.path)
                del self.assets[identifier]


def unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        # On Windows, an active download can hold the file open.
        pass


async def transcode(job: Job) -> None:
    options, info = job.options, job.asset.info
    args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1",
            "-nostats", *input_options(job.asset.path), "-threads", "2"]
    args += ["-i", str(job.asset.path), "-ss", str(options.start), "-t", str(job.duration),
             "-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]
    if options.format == "mp3":
        args += ["-map", f'0:{info["audio_index"]}', "-vn", "-c:a", "libmp3lame", "-b:a", options.quality + "k"]
    else:
        args += ["-map", f'0:{info["video_index"]}']
        if info["audio"]:
            args += ["-map", f'0:{info["audio_index"]}', "-c:a", "aac", "-b:a", "160k"]
        height = "trunc(ih/2)*2" if options.quality == "original" else f"trunc(min(ih\\,{options.quality})/2)*2"
        args += ["-vf", f"scale=-2:{height}", "-filter_threads", "2", "-c:v", "libx264",
                 "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    args += ["-fs", str(MAX_BYTES * 3), "-n", str(job.path)]
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        if process.stdout is None:
            raise OSError("Progress pipe unavailable")
        async for line in process.stdout:
            if line.startswith(b"out_time_us="):
                timestamp = line.partition(b"=")[2].strip()
                if timestamp.lstrip(b"-").isdigit():
                    job.progress = min(99, max(0, int(int(timestamp) / (job.duration * 10000))))
        if await process.wait():
            raise OSError("FFmpeg failed")
    finally:
        await stop(process)
