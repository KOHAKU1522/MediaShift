import asyncio
import importlib.util
import json
import logging
import os
import re
import shutil
import socket
import sys
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from .config import MAX_BYTES, MAX_DURATION, TIMEOUT
from .errors import Problem
from .media import stop
from .providers import public_address

ENABLED = os.getenv("ENABLE_YOUTUBE_AUDIO", "true").lower() == "true"
HOST = re.compile(r"(?:(?:[a-z0-9-]+\.)*(?:youtube\.com|googlevideo\.com)|www\.google\.com):443", re.ASCII)
CHUNK = 65536
logger = logging.getLogger("uvicorn.error")
rate_limited_until = 0.0
RATE_LIMIT_PAUSE_SECONDS = 120
DOWNLOAD_STARTED = b"mediashift-audio-download"


def rejection_label(method: str, authority: str, version: str) -> str:
    if method != "CONNECT":
        try:
            target = urlsplit(authority)
            if target.hostname in {"www.google.com", "google.com"} and target.path.startswith("/sorry/"):
                return "google_verification"
            if target.scheme == "http" and target.hostname and HOST.fullmatch(f"{target.hostname}:443"):
                return "unencrypted_media_request"
        except ValueError:
            pass
        return "http_proxy_request"
    if version not in {"HTTP/1.0", "HTTP/1.1"}:
        return "invalid_connect_version"
    host, _, port = authority.lower().rpartition(":")
    if re.fullmatch(r"(?:[a-z0-9-]+\.)*(?:youtube\.com|googlevideo\.com|youtube-nocookie\.com|googleapis\.com|gstatic\.com|google\.com)", host):
        return f"host_policy:{host}:{port}" if port.isdigit() else "invalid_port"
    return "other_host"


async def extract_audio(video_id: str, path: Path) -> tuple[Path, str]:
    global rate_limited_until
    if time.monotonic() < rate_limited_until:
        raise Problem("YouTube側の一時的な取得制限に達しました。時間を空けて再試行してください。", 429, "youtube_rate_limited")
    if not shutil.which("node") or not importlib.util.find_spec("yt_dlp"):
        raise Problem("YouTube音声の取得にはバックエンドにNode.jsとyt-dlpが必要です。", 503, "youtube_tools_unavailable")
    received = 0
    denied_tunnels = 0
    media_tunnels = 0
    denials: set[str] = set()
    connections: set[asyncio.Task] = set()

    async def relay(source: asyncio.StreamReader, target: asyncio.StreamWriter, incoming: bool):
        nonlocal received
        while data := await source.read(CHUNK):
            if incoming:
                received += len(data)
                if received > MAX_BYTES + 4 * 1024 * 1024:
                    break
            target.write(data)
            await target.drain()

    async def tunnel(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        nonlocal denied_tunnels, media_tunnels
        task = asyncio.current_task()
        if task:
            connections.add(task)
        upstream = None
        workers = []
        try:
            async with asyncio.timeout(10):
                header = await reader.readuntil(b"\r\n\r\n")
                method, authority, version = header.split(b"\r\n", 1)[0].decode("ascii").split()
                if method != "CONNECT" or version not in {"HTTP/1.0", "HTTP/1.1"} or not HOST.fullmatch(authority):
                    denied_tunnels += 1
                    denials.add(rejection_label(method, authority, version))
                    writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                    return
                domain = authority.removesuffix(":443")
                records = await asyncio.get_running_loop().getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
                addresses = list(dict.fromkeys(record[4][0] for record in records))
                if not addresses or not all(public_address(address) for address in addresses):
                    denied_tunnels += 1
                    denials.add("dns_policy:" + ("media" if domain.endswith(".googlevideo.com") else "youtube"))
                    return
                # Connect to a validated literal address, keeping end-to-end TLS in yt-dlp.
                last_error = None
                for address in sorted(addresses, key=lambda item: ":" in item):
                    try:
                        async with asyncio.timeout(3):
                            remote, upstream = await asyncio.open_connection(address, 443)
                        break
                    except (OSError, TimeoutError) as exc:
                        last_error = exc
                if upstream is None:
                    raise OSError("Upstream unavailable") from last_error
                if domain == "googlevideo.com" or domain.endswith(".googlevideo.com"):
                    media_tunnels += 1
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
            workers = [
                asyncio.create_task(relay(reader, upstream, False)),
                asyncio.create_task(relay(remote, writer, True)),
            ]
            await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            if upstream:
                upstream.close()
            writer.close()
            if task:
                connections.discard(task)

    server = await asyncio.start_server(tunnel, "127.0.0.1", 0, limit=16384)
    port = server.sockets[0].getsockname()[1]
    process = None
    try:
        async with server, asyncio.timeout(min(TIMEOUT, 90)):
            # The URL is rebuilt from the validated ID. Ignore local configuration, plugins and cookies.
            env = {key: value for key, value in os.environ.items() if key.lower() != "no_proxy"}
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs",
                "--no-cookies", "--no-cookies-from-browser", "--no-cache-dir", "--no-playlist",
                "--no-remote-components", "--js-runtimes", "node", "--proxy", f"http://127.0.0.1:{port}",
                "--socket-timeout", "10", "--retries", "0", "--extractor-retries", "0", "--sleep-requests", "1",
                "--max-filesize", str(MAX_BYTES), "--match-filters", f"duration <= {MAX_DURATION} & !is_live",
                "--format", "bestaudio[ext=m4a][protocol=https]/bestaudio[ext=webm][protocol=https]",
                "--output", str(path) + ".%(ext)s", "--restrict-filenames",
                "--print", f"before_dl:{DOWNLOAD_STARTED.decode()}",
                "--print", "after_move:%(title)j", "--no-simulate", "--no-progress",
                "--", f"https://www.youtube.com/watch?v={video_id}",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            )
            stdout, stderr = await process.communicate()
            output_lines = stdout.splitlines()
            stage = "download" if DOWNLOAD_STARTED in output_lines else "before_download"
            for extension in (".m4a", ".webm"):
                output = path.with_suffix(extension)
                if process.returncode == 0 and output.is_file():
                    if 0 < output.stat().st_size <= MAX_BYTES:
                        try:
                            title = str(json.loads(output_lines[-1].decode("utf-8")))[:120]
                        except (IndexError, ValueError, UnicodeError):
                            title = video_id
                        return output, title or video_id
            if received > MAX_BYTES:
                raise Problem("音声ファイルがサイズの上限を超えています。", 413, "too_large")
            diagnostic = stderr.lower()
            if b"not a bot" in diagnostic or b"sign in" in diagnostic:
                raise Problem("YouTubeがログインを要求しています。この動画の音声を取得できません。", 422, "youtube_sign_in_required")
            failures = {
                "google_verification": (b"/sorry/", b"unusual traffic", b"recaptcha"),
                "proxy_error": (b"proxyerror", b"proxy error", b"tunnel connection failed"),
                "rate_limited": (b"http error 429", b"too many requests"),
                "access_denied": (b"http error 403", b"forbidden"),
                "network_timeout": (b"timed out", b"timeout"),
                "tls_error": (b"certificate verify failed", b"ssl:"),
                "media_unavailable": (b"video unavailable", b"video is unavailable"),
                "no_audio_format": (b"requested format is not available", b"only images are available"),
                "runtime_error": (b"challenge solving failed", b"no supported javascript runtime"),
            }
            reason = next((name for name, patterns in failures.items() if any(p in diagnostic for p in patterns)), "unknown")
            if "google_verification" in denials:
                reason = "google_verification"
            logger.warning(
                "YouTube audio extraction failed: stage=%s reason=%s exit=%s received=%d denied_tunnels=%d media_tunnels=%d denials=%s",
                stage, reason, process.returncode, received, denied_tunnels, media_tunnels, ",".join(sorted(denials)),
            )
            if reason == "google_verification":
                raise Problem("Googleがこのサーバーに追加の確認を求めているため、YouTubeの音声を取得できません。", 422, "youtube_verification_required")
            if reason == "rate_limited":
                rate_limited_until = time.monotonic() + RATE_LIMIT_PAUSE_SECONDS
                raise Problem("YouTube側の一時的な取得制限に達しました。時間を空けて再試行してください。", 429, "youtube_rate_limited")
            if reason == "access_denied":
                raise Problem("YouTubeがこのサーバーからの音声取得を拒否しました。お持ちのファイルは「ファイルから変換」で変換できます。", 422, "youtube_access_denied")
            raise Problem("YouTubeから音声を取得できませんでした。公開動画か、接続状況をご確認ください。", 422, "youtube_unavailable")
    except TimeoutError as exc:
        raise Problem("YouTubeの音声取得が制限時間を超えました。", 504, "youtube_timeout") from exc
    finally:
        if process:
            with suppress(ProcessLookupError):
                await stop(process)
        for task in list(connections):
            task.cancel()
        await asyncio.gather(*connections, return_exceptions=True)
