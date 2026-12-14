import asyncio
import logging
import secrets
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from .config import EXTENSIONS, MAX_ASSETS, MAX_BYTES, ORIGINS, RATE, ROOT
from .errors import Problem
from .jobs import Asset, Conversion, JobStore, unlink
from .media import probe, tools_ready
from .providers import DIRECT, YOUTUBE, YOUTUBE_HOSTS, direct_download, direct_name, youtube_info, youtube_video_id
from .youtube_audio import ENABLED as YOUTUBE_AUDIO, extract_audio

store = JobStore()
ingestion = asyncio.Semaphore(2)
requests: dict[str, deque[float]] = {}
logger = logging.getLogger("mediashift")


async def clean() -> None:
    while True:
        await asyncio.sleep(10)
        store.cleanup()
        now = time.monotonic()
        for ip, events in list(requests.items()):
            if not events or now - events[-1] >= 60:
                del requests[ip]


@asynccontextmanager
async def lifespan(_: FastAPI):
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    for path in ROOT.iterdir():
        if path.is_file() and len(path.stem) == 32 and path.suffix in EXTENSIONS:
            unlink(path)
    cleanup = asyncio.create_task(clean())
    try:
        yield
    finally:
        cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup
        jobs = list(store.jobs.values())
        for job in jobs:
            store.cancel(job)
        await asyncio.gather(*(job.task for job in jobs if job.task), return_exceptions=True)
        for path in [*(job.path for job in jobs), *(asset.path for asset in store.assets.values())]:
            unlink(path)
        store.jobs.clear()
        store.assets.clear()


app = FastAPI(title="MediaShift", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST", "DELETE"],
                   allow_headers=["Authorization", "Content-Type"])


def failure(message: str, status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


@app.exception_handler(Problem)
async def problem_handler(_: Request, exc: Problem):
    return failure(str(exc), exc.status, exc.code)


@app.exception_handler(RequestValidationError)
async def validation_handler(_: Request, __: RequestValidationError):
    return failure("入力内容をご確認ください。", 422, "invalid_request")


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        upload = scope["path"] == "/api/media/upload"
        cap = MAX_BYTES + 65536 if upload else 16384
        try:
            length = int(dict(scope["headers"]).get(b"content-length", b"0"))
        except ValueError:
            return await failure("リクエスト形式をご確認ください。", 400, "invalid_request")(scope, receive, send)
        if length > cap:
            return await failure("送信サイズの上限を超えています。", 413, "too_large")(scope, receive, send)
        total = 0

        async def bounded_receive():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > cap:
                raise HTTPException(status_code=413)
            return message

        await self.app(scope, bounded_receive, send)


app.add_middleware(BodyLimitMiddleware)


@app.middleware("http")
async def resource_limits(request: Request, call_next):
    if request.method == "POST":
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        events = requests.setdefault(ip, deque())
        while events and now - events[0] >= 60:
            events.popleft()
        if len(events) >= RATE:
            return failure("操作が多すぎます。少し待ってから再試行してください。", 429, "rate_limited")
        events.append(now)
    try:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response
    except Problem as exc:
        return failure(str(exc), exc.status, exc.code)
    except Exception:
        logger.error("Request processing failed")
        return failure("処理中にエラーが発生しました。", 500, "internal_error")


@app.exception_handler(HTTPException)
async def http_handler(_: Request, exc: HTTPException):
    if exc.status_code == 413:
        return failure("送信サイズの上限を超えています。", 413, "too_large")
    return failure("リクエストを処理できませんでした。入力やURLをご確認ください。", exc.status_code, "http_error")


class UrlInput(BaseModel):
    url: str = Field(min_length=1, max_length=3000)


def ready() -> None:
    if not tools_ready():
        raise Problem("FFmpegとFFprobeをサーバーにインストールしてください。", 503, "tools_unavailable")


def new_path(name: str) -> tuple[str, Path]:
    extension = Path(name).suffix.lower()
    if extension not in EXTENSIONS:
        raise Problem("対応するメディア形式を選択してください。", 415, "unsupported_format")
    identifier = secrets.token_urlsafe(24)
    return identifier, ROOT / (identifier + extension)


async def register(identifier: str, path: Path, name: str):
    info = await probe(path, name)
    store.assets[identifier] = Asset(path, info)
    return {"id": identifier, **{key: value for key, value in info.items() if not key.endswith("_index")}}


def capacity() -> None:
    store.cleanup()
    if len(store.assets) >= MAX_ASSETS or ingestion.locked():
        raise Problem("読み込みが混み合っています。少し待ってから再試行してください。", 429, "capacity")


@app.get("/api/health")
async def health():
    return {"status": "ok", "ffmpeg": tools_ready()}


@app.post("/api/media/info")
async def media_info(data: UrlInput):
    capacity()
    try:
        host = urlsplit(data.url).hostname
    except ValueError as exc:
        raise Problem("URLの形式をご確認ください。") from exc
    async with ingestion:
        if YOUTUBE_AUDIO and host in YOUTUBE_HOSTS:
            ready()
            video_id = youtube_video_id(data.url)
            identifier = secrets.token_urlsafe(24)
            path = ROOT / identifier
            try:
                output, title = await extract_audio(video_id, path)
                return await register(identifier, output, title + output.suffix)
            finally:
                for candidate in ROOT.glob(identifier + ".*"):
                    if identifier not in store.assets or candidate != store.assets[identifier].path:
                        unlink(candidate)
        if YOUTUBE and host in YOUTUBE_HOSTS:
            return await asyncio.to_thread(youtube_info, data.url)
        if not DIRECT:
            raise Problem("このURLからの取得は無効です。ファイルをアップロードしてください。")
        name = direct_name(data.url)
        ready()
        identifier, path = new_path(name)
        try:
            fetch = asyncio.create_task(asyncio.to_thread(direct_download, data.url, path))
            try:
                await asyncio.shield(fetch)
            except asyncio.CancelledError:
                await asyncio.gather(fetch, return_exceptions=True)
                raise
            return await register(identifier, path, name)
        finally:
            if identifier not in store.assets:
                unlink(path)


@app.post("/api/media/upload")
async def upload(request: Request):
    ready()
    capacity()
    async with ingestion:
        try:
            async with asyncio.timeout(45):
                async with request.form(max_files=1, max_fields=0) as form:
                    file = form.get("file")
                    if not isinstance(file, UploadFile) or not file.filename:
                        raise Problem("アップロードするファイルを選択してください。")
                    name = file.filename.replace("\\", "/").rsplit("/", 1)[-1][:250]
                    identifier, path = new_path(name)
                    try:
                        size = 0
                        with path.open("xb") as output:
                            while chunk := await file.read(65536):
                                size += len(chunk)
                                if size > MAX_BYTES:
                                    raise Problem("ファイルサイズの上限を超えています。", 413, "too_large")
                                output.write(chunk)
                        return await register(identifier, path, name)
                    finally:
                        if identifier not in store.assets:
                            unlink(path)
        except TimeoutError as exc:
            raise Problem("アップロードが制限時間を超えました。", 408, "timeout") from exc


@app.get("/api/media/{identifier}/preview")
async def preview(identifier: str):
    asset = store.assets.get(identifier)
    if asset is None or asset.expires <= time.time():
        raise Problem("メディアの保存期限が切れました。", 410, "expired")
    mime = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".m4a": "audio/mp4",
            ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac", ".aac": "audio/aac"}.get(asset.path.suffix)
    return FileResponse(asset.path, media_type=mime or "application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})


@app.post("/api/convert", status_code=202)
async def convert(options: Conversion):
    ready()
    job = store.create(options)
    return {**job.view(), "token": job.token}


def job_for(request: Request, job_id: str):
    authorization = request.headers.get("Authorization", "")
    return store.get(job_id, authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else "")


@app.get("/api/jobs/{job_id}")
async def status(request: Request, job_id: str):
    return job_for(request, job_id).view()


@app.post("/api/jobs/{job_id}/cancel")
async def cancel(request: Request, job_id: str):
    job = job_for(request, job_id)
    store.cancel(job)
    return job.view()


@app.get("/api/download/{job_id}")
async def download(request: Request, job_id: str):
    job = job_for(request, job_id)
    if job.status == "expired" or (job.status == "completed" and not job.path.is_file()):
        raise Problem("保存期限が切れました。再度変換してください。", 410, "expired")
    if job.status != "completed":
        raise Problem("ダウンロードできる状態ではありません。", 409, "not_ready")
    return FileResponse(job.path, filename=job.name, media_type="audio/mpeg" if job.options.format == "mp3" else "video/mp4")


@app.delete("/api/jobs/{job_id}")
async def delete(request: Request, job_id: str):
    job = job_for(request, job_id)
    store.cancel(job)
    if job.task:
        await asyncio.gather(job.task, return_exceptions=True)
    unlink(job.path)
    store.jobs.pop(job_id, None)
    return {"deleted": True}
