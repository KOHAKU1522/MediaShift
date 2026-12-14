import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from .config import EXTENSIONS, MAX_BYTES
from .errors import Problem

DIRECT_HOSTS = {host.strip().lower() for host in os.getenv("DIRECT_MEDIA_HOSTS", "").split(",") if host.strip()}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
DIRECT = os.getenv("ENABLE_DIRECT_MEDIA", "false").lower() == "true"
YOUTUBE = os.getenv("ENABLE_YOUTUBE_METADATA", "true").lower() == "true"
TLS = ssl.create_default_context()


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str, timeout: float):
        super().__init__(host, port=443, timeout=timeout, context=TLS)
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = TLS.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def validate(url: str, allowed: set[str]):
    if not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
        raise Problem("URLの形式をご確認ください。")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in allowed or parsed.port not in {None, 443}
                or parsed.username is not None or parsed.password is not None):
            raise Problem("このURLは取得許可リストに含まれていません。")
        return parsed
    except ValueError as exc:
        raise Problem("URLの形式をご確認ください。") from exc


def fetch(url: str, hosts: set[str], limit: int, destination: Path | None = None) -> bytes:
    deadline = time.monotonic() + 25
    try:
        for _ in range(5):
            parsed = validate(url, hosts)
            host = parsed.hostname
            addresses = {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
            if not addresses or any(not public_address(address) for address in addresses):
                raise Problem("接続先のネットワークは許可されていません。")
            conn = PinnedHTTPS(host, sorted(addresses)[0], remaining(deadline))
            try:
                target = parsed.path or "/"
                if parsed.query:
                    target += "?" + parsed.query
                conn.request("GET", target, headers={"Accept-Encoding": "identity", "Connection": "close"})
                response = conn.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.getheader("Location")
                    if not location:
                        break
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise Problem("配信元からメディアを取得できませんでした。", 422, "source_unavailable")
                length = response.getheader("Content-Length")
                if length and int(length) > limit:
                    raise Problem("ファイルサイズの上限を超えています。", 413, "too_large")
                result = bytearray()
                total = 0
                # Update the socket timeout before each bounded read.
                transport = response.fp.raw._sock
                output = destination.open("wb") if destination else None
                try:
                    while True:
                        transport.settimeout(remaining(deadline))
                        block = response.read1(65536)
                        if not block:
                            break
                        total += len(block)
                        if total > limit:
                            raise Problem("ファイルサイズの上限を超えています。", 413, "too_large")
                        if output:
                            output.write(block)
                        else:
                            result.extend(block)
                    if length and total != int(length):
                        raise Problem("ファイルの取得が途中で終了しました。", 422, "source_unavailable")
                    return bytes(result)
                finally:
                    if output:
                        output.close()
                    response.close()
            finally:
                conn.close()
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise Problem("配信元からメディアを取得できませんでした。", 422, "source_unavailable") from exc
    raise Problem("リダイレクト先を確認できませんでした。", 422, "source_unavailable")


def public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip not in ipaddress.ip_network("2000::/3") or ip.sixtofour or ip.teredo:
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved and not ip.is_link_local


def remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return min(7, seconds)


def youtube_video_id(url: str) -> str:
    parsed = validate(url, YOUTUBE_HOSTS)
    if parsed.hostname == "youtu.be":
        video_id = parsed.path.strip("/")
    elif parsed.path == "/watch":
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    else:
        video_id = parsed.path.removeprefix("/shorts/") if parsed.path.startswith("/shorts/") else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise Problem("YouTubeの動画URLを入力してください。")
    return video_id


def youtube_info(url: str) -> dict:
    video_id = youtube_video_id(url)
    canonical = f"https://www.youtube.com/watch?v={video_id}"
    payload = fetch("https://www.youtube.com/oembed?" + urlencode({"url": canonical, "format": "json"}),
                    {"www.youtube.com"}, 100_000)
    try:
        data = json.loads(payload)
        title = str(data["title"])[:250]
    except (ValueError, KeyError, TypeError) as exc:
        raise Problem("YouTubeの動画情報を取得できませんでした。", 422) from exc
    return {
        "name": title, "size": 0, "video": True, "audio": True,
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "guidance": "YouTube Studioなど、許可された方法で取得したファイルをアップロードしてください。",
    }


def direct_name(url: str) -> str:
    parsed = validate(url, DIRECT_HOSTS)
    name = Path(parsed.path).name
    if Path(name).suffix.lower() not in EXTENSIONS:
        raise Problem("対応する拡張子のメディアURLを入力してください。")
    return name


def direct_download(url: str, destination: Path) -> None:
    fetch(url, DIRECT_HOSTS, MAX_BYTES, destination)
