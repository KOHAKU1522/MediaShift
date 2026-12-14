import os
from pathlib import Path


def setting(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


MAX_BYTES = setting("MAX_UPLOAD_MB", 100) * 1024 * 1024
MAX_DURATION = setting("MAX_DURATION_SECONDS", 1800)
CONCURRENCY = setting("MAX_CONVERSIONS", 2)
TIMEOUT = setting("CONVERSION_TIMEOUT_SECONDS", 600)
TTL = setting("FILE_TTL_SECONDS", 1800)
RATE = setting("RATE_LIMIT_PER_MINUTE", 20)
MAX_PENDING_JOBS = setting("MAX_PENDING_JOBS", 8)
MAX_ASSETS = setting("MAX_STORED_MEDIA", 24)
MAX_JOBS = setting("MAX_STORED_JOBS", 48)
ROOT = Path(os.getenv("MEDIA_TEMP_DIR", ".mediashift-temp")).resolve()
ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if origin.strip()]
EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".mp3", ".wav", ".m4a", ".aac", ".flac"}
