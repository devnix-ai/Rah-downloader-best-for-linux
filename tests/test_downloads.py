import hashlib
import json
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from rah import Manager, make_handler

DATA = bytes(range(251)) * 42000
DIGEST = hashlib.sha256(DATA).hexdigest()


class Fixture(BaseHTTPRequestHandler):
    ranges = []
    etag = '"fixture-v1"'
    record_lock = threading.Lock()

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path.startswith("/login.mp4"):
            body = b"<html>Sign in</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        interval = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
        stable_ranges = not self.path.startswith("/single")
        if interval and stable_ranges:
            low, high = map(int, interval.groups())
            with self.record_lock:
                self.ranges.append((low, high))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {low}-{high}/{len(DATA)}")
        else:
            low, high = 0, len(DATA) - 1
            self.send_response(200)
        self.send_header("ETag", self.etag)
        self.send_header("Content-Length", str(high + 1 - low))
        self.send_header("Content-Disposition", 'attachment; filename="example.mp4"')
        self.end_headers()
        try:
            self.wfile.write(DATA[low:high + 1])
        except (BrokenPipeError, ConnectionResetError):
            pass


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.profile = self.root / "profile"
        self.downloads = self.root / "downloads"
        self.fixture = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        self.fixture_thread = threading.Thread(target=self.fixture.serve_forever, daemon=True)
        self.fixture_thread.start()
        self.base = f"http://127.0.0.1:{self.fixture.server_port}"
        self.manager = Manager(self.profile, self.downloads)
        with Fixture.record_lock:
            Fixture.ranges.clear()

    def tearDown(self):
        self.manager.close()
        self.fixture.shutdown()
        self.fixture.server_close()
        self.fixture_thread.join()
        self.temp.cleanup()

    def wait_for(self, predicate, timeout=16):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            snapshot = self.manager.snapshot()["jobs"]
            if predicate(snapshot):
                return snapshot
            time.sleep(0.06)
        self.fail(f"Condition not reached: {self.manager.snapshot()}")

    def test_batch_different_names_and_scheduled_resume(self):
        self.manager.add({"urls": f"{self.base}/movie.mp4\n{self.base}/single", "paused": True})
        jobs = self.manager.snapshot()["jobs"]
        self.assertEqual(len(jobs), 2)
        self.assertTrue(all(job["status"] == "paused" for job in jobs))
        for job in jobs:
            self.manager.command({"action": "start", "ids": [job["id"]]})
        jobs = self.wait_for(lambda jobs: all(job["status"] == "complete" for job in jobs))
        self.assertEqual({Path(job["path"]).name for job in jobs}, {"example.mp4", "example (1).mp4"})
        self.assertTrue(all(hashlib.sha256(Path(job["path"]).read_bytes()).hexdigest() == DIGEST for job in jobs))
        self.manager.add({"urls": self.base + "/later", "scheduled": time.time() + 1.2})
        time.sleep(0.4)
        self.assertEqual(self.manager.snapshot()["jobs"][-1]["status"], "queued")
        self.wait_for(lambda jobs: jobs[-1]["status"] == "complete")

    def test_parallel_resume_after_reopen_and_link_replacement(self):
        self.manager.configure({"parallel": 1, "connections": 4, "rate": 512})
        self.manager.add({"urls": self.base + "/movie.mp4?token=first", "checksum": DIGEST})
        jobs = self.wait_for(lambda jobs: jobs and jobs[0]["done"] >= 256 * 1024)
        job_id = jobs[0]["id"]
        self.manager.command({"action": "pause", "ids": [job_id]})
        self.wait_for(lambda jobs: jobs[0]["status"] == "paused")
        self.manager.close()
        self.manager = Manager(self.profile, self.downloads)
        self.manager.configure({"parallel": 1, "connections": 4, "rate": 0})
        with Fixture.record_lock:
            initial_ranges = set(Fixture.ranges)
            Fixture.ranges.clear()
        self.assertEqual(len(initial_ranges - {(0, 0)}), 4)
        self.manager.command({"action": "refresh", "ids": [job_id], "url": self.base + "/movie.mp4?token=second"})
        self.manager.command({"action": "start", "ids": [job_id]})
        job = self.wait_for(lambda jobs: jobs[0]["status"] == "complete")[0]
        self.assertEqual(hashlib.sha256(Path(job["path"]).read_bytes()).hexdigest(), DIGEST)
        original_offsets = {low for low, high in initial_ranges if high > 0}
        with Fixture.record_lock:
            self.assertTrue(any(low not in original_offsets for low, high in Fixture.ranges if high > 0))
        self.assertNotIn("url", job)

    def test_checksum_and_login_page(self):
        self.manager.add({"urls": self.base + "/movie.mp4", "checksum": "0" * 64})
        self.manager.add({"urls": self.base + "/login.mp4"})
        jobs = self.wait_for(lambda jobs: all(job["status"] == "failed" for job in jobs))
        self.assertIn("SHA-256 mismatch", jobs[0]["error"])
        self.assertIn("returned a web page", jobs[1]["error"])
        self.assertEqual(list(self.downloads.glob("*.mp4")), [])

    def test_local_api_rejects_cross_origin_and_imports_batch(self):
        token = "test-token"
        with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.manager, token)) as server:
            service = threading.Thread(target=server.serve_forever, daemon=True)
            service.start()
            base = f"http://127.0.0.1:{server.server_port}"
            url = base + "/api/add"
            data = json.dumps({"urls": self.base + "/movie.mp4", "paused": True}).encode()
            try:
                request = urllib.request.Request(url, data=data, headers={"Origin": "https://example.test", "X-Rah-Token": token})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 403)
                with urllib.request.urlopen(base) as page:
                    self.assertIn(b'name="rah-token" content="test-token"', page.read())
                request = urllib.request.Request(url, data=data, headers={"Origin": base, "X-Rah-Token": token})
                with urllib.request.urlopen(request) as response:
                    self.assertEqual(json.load(response)["added"], 1)
            finally:
                server.shutdown()
                service.join()


if __name__ == "__main__":
    unittest.main()
