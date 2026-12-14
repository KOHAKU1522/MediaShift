import asyncio
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import youtube_audio
from app.errors import Problem
from app.main import app, store
from app.media import tools_ready
from app.providers import public_address, validate
from app.youtube_audio import HOST, rejection_label


class ProvidersTest(unittest.TestCase):
    def test_youtube_proxy_labels_without_recording_paths(self):
        self.assertEqual(rejection_label("GET", "http://www.google.com/sorry/index?token=value", "HTTP/1.1"), "google_verification")
        self.assertEqual(rejection_label("GET", "http://rr1.googlevideo.com/path?token=value", "HTTP/1.1"), "unencrypted_media_request")
        self.assertEqual(rejection_label("CONNECT", "www.google.com:443", "HTTP/1.1"), "host_policy:www.google.com:443")
        self.assertEqual(rejection_label("CONNECT", "private.example.test:443", "HTTP/1.1"), "other_host")

    def test_youtube_proxy_allows_only_the_exact_google_redirect_host(self):
        self.assertTrue(HOST.fullmatch("www.google.com:443"))
        self.assertFalse(HOST.fullmatch("www.google.com:80"))
        self.assertFalse(HOST.fullmatch("accounts.google.com:443"))
        self.assertFalse(HOST.fullmatch("www.google.com.example.test:443"))

    def test_youtube_rate_limit_cooldown_rejects_new_attempts(self):
        with patch.object(youtube_audio, "rate_limited_until", time.monotonic() + 120):
            with self.assertRaises(Problem) as failure:
                asyncio.run(youtube_audio.extract_audio("jNQXAC9IVRw", Path("unused")))
        self.assertEqual(failure.exception.status, 429)

    def test_connection_policy(self):
        for address in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "100.64.0.1", "::1", "::ffff:127.0.0.1", "ff02::1"):
            with self.subTest(address=address):
                self.assertFalse(public_address(address))
        self.assertTrue(public_address("8.8.8.8"))
        for url in ("http://media.example.test/a.mp4", "https://media.example.test:8080/a.mp4",
                    "https://media.example.test.evil.test/a.mp4", "https://user@media.example.test/a.mp4"):
            with self.subTest(url=url), self.assertRaises(Problem):
                validate(url, {"media.example.test"})


@unittest.skipUnless(tools_ready(), "Requires FFmpeg and FFprobe")
class ConversionTest(unittest.TestCase):
    def test_real_media_round_trip(self):
        with tempfile.TemporaryDirectory() as temp, TestClient(app) as client:
            self.assertTrue(client.get("/api/health").json()["ffmpeg"])
            limit = client.post("/api/media/info", content=iter([b"x" * 9000, b"x" * 9000]),
                                headers={"Content-Type": "application/json"})
            self.assertEqual(limit.status_code, 413, limit.text)
            source = Path(temp) / "test.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x480:rate=24",
                            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3",
                            "-c:v", "libx264", "-c:a", "aac", str(source)], check=True)
            invalid = client.post("/api/media/upload", files={"file": ("invalid.wav", b"invalid")})
            self.assertEqual(invalid.status_code, 422)
            uploaded = client.post("/api/media/upload", files={"file": (source.name, source.read_bytes())})
            self.assertEqual(uploaded.status_code, 200, uploaded.text)
            asset = uploaded.json()
            self.assertEqual(asset["height"], 480)
            preview = client.get(f"/api/media/{asset['id']}/preview", headers={"Range": "bytes=0-1023"})
            self.assertEqual(preview.status_code, 206)
            for fmt, quality, codec in (("mp3", "192", "mp3"), ("mp4", "360", "h264")):
                options = {"media_id": asset["id"], "format": fmt, "quality": quality, "start": 0.5, "end": 2}
                response = client.post("/api/convert", json=options)
                self.assertEqual(response.status_code, 202, response.text)
                result = response.json()
                job_id = result["id"]
                headers = {"Authorization": "Bearer " + result["token"]}
                self.assertEqual(client.get(f"/api/jobs/{job_id}").status_code, 404)
                job = self.wait_for_job(client, job_id, headers)
                self.assertEqual(job["status"], "completed", job)
                self.assertEqual(job["progress"], 100)
                downloaded = client.get(f"/api/download/{job_id}", headers=headers)
                self.assertEqual(downloaded.status_code, 200)
                out = Path(temp) / ("out." + fmt)
                out.write_bytes(downloaded.content)
                metadata = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                    "format=duration:stream=codec_name,height", "-of", "json", str(out)])
                data = json.loads(metadata)
                self.assertAlmostEqual(float(data["format"]["duration"]), 1.5, delta=0.15)
                self.assertIn(codec, [stream["codec_name"] for stream in data["streams"]])
                if fmt == "mp4":
                    self.assertEqual(data["streams"][0]["height"], 360)
                    self.assertIn("aac", [stream["codec_name"] for stream in data["streams"]])
                store.jobs[job_id].expires = time.time() - 1
                self.assertEqual(client.get(f"/api/download/{job_id}", headers=headers).status_code, 410)
                self.assertFalse(store.jobs[job_id].path.exists())
                self.assertEqual(client.delete(f"/api/jobs/{job_id}", headers=headers).status_code, 200)

            full = {"media_id": asset["id"], "format": "mp4", "quality": "original"}
            bad = client.post("/api/convert", json={**full, "quality": "720"})
            self.assertEqual(bad.status_code, 400)
            job = client.post("/api/convert", json=full).json()
            headers = {"Authorization": "Bearer " + job["token"]}
            canceled = client.post(f"/api/jobs/{job['id']}/cancel", headers=headers)
            self.assertEqual(canceled.status_code, 200)
            self.assertEqual(self.wait_for_job(client, job["id"], headers)["status"], "canceled")

    def wait_for_job(self, client, job_id, headers):
        for _ in range(100):
            result = client.get(f"/api/jobs/{job_id}", headers=headers).json()
            if result["status"] not in {"queued", "converting"}:
                return result
            time.sleep(0.1)
        self.fail("Job did not reach a terminal state")


if __name__ == "__main__":
    unittest.main()
