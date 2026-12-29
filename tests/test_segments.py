"""Downloads in pieces against servers that behave well, badly and not at all like they promised."""
import hashlib
import json
import random
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import rah
from rah import Manager, Segments, source_id

DATA = random.Random(7).randbytes(12 * 1024 * 1024 + 12345)
DIGEST = hashlib.sha256(DATA).hexdigest()
FAST = {"parallel": 2, "connections": 8, "rate": 0}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


class Site(BaseHTTPRequestHandler):
    """Behaviour comes from Site.options, set by each test."""
    options = {}
    lock = threading.Lock()
    requests, open_now, most_open, drops = [], 0, 0, 0

    def log_message(self, *_):
        pass

    def answer(self, code, headers=(), body=b""):
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        options = self.options
        if options.get("dead"):
            self.close_connection = True
            return
        interval = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
        low, high = map(int, interval.groups()) if interval else (0, len(DATA) - 1)
        probe = (low, high) == (0, 0)
        with self.lock:
            Site.requests.append((self.path, low, high, self.headers.get("Cookie")))
            number = len(Site.requests)
        if self.path.startswith("/start/"):
            return self.answer(302, [("Location", f"/file.bin?ticket={number}")])
        if options.get("expire") and "ticket=" in self.path:
            with self.lock:
                uses = options.setdefault("uses", {})
                uses[self.path] = uses.get(self.path, 0) + 1
                if uses[self.path] > options["expire"]:
                    return self.answer(403)
        with self.lock:
            Site.open_now += 1
            busy = Site.open_now > options.get("limit", 999)
            Site.most_open = max(Site.most_open, Site.open_now)
        try:
            if busy:
                return self.answer(503)
            self.send_file(options, interval and not (options.get("liar") and not probe), low, high, probe)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with self.lock:
                Site.open_now -= 1

    def send_file(self, options, ranged, low, high, probe):
        data = options.get("data", DATA)
        if ranged:
            high = min(high, low + options.get("slice", len(data)) - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {low}-{high}/{len(data)}")
        else:
            low, high = 0, len(data) - 1
            self.send_response(200)
        for name, value in options.get("headers", [("ETag", '"v1"')]):
            self.send_header(name, value)
        self.send_header("Content-Length", str(high + 1 - low))
        self.end_headers()
        with self.lock:
            drop = not probe and Site.drops > 0 and random.random() < .7
            Site.drops -= drop
        end = low + (high + 1 - low) // 3 if drop else high + 1
        pause = options.get("pause", 0)
        if low in options.get("slow", ()):
            pause = .25
        while low < end and not Site.options.get("dead"):
            step = min(65536, end - low)
            self.wfile.write(data[low:low + step])
            low += step
            if pause and not probe:
                time.sleep(pause)
        if drop or Site.options.get("dead"):
            self.close_connection = True


class SegmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.server = Server(("127.0.0.1", 0), Site)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        Site.options, Site.requests, Site.open_now, Site.most_open, Site.drops = {}, [], 0, 0, 0
        self.manager = Manager(self.root / "profile", self.root / "downloads")
        self.manager.configure(FAST)

    def tearDown(self):
        self.manager.close()
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def job(self):
        return self.manager.snapshot()["jobs"][0]

    def wait(self, test, timeout=40):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.job()
            if test(job):
                return job
            time.sleep(.02)
        self.fail(f"Not reached: {self.job()}")

    def finish(self, expected=DIGEST):
        job = self.wait(lambda job: job["status"] in {"complete", "failed"})
        self.assertEqual(job["status"], "complete", job["error"])
        self.assertEqual(hashlib.sha256(Path(job["path"]).read_bytes()).hexdigest(), expected)
        self.assertNotIn("segments", job)
        self.assertFalse((self.root / "downloads/.rah-parts" / job["id"]).exists())
        return job

    def download(self, path="/file.bin"):
        self.manager.add({"urls": self.base + path})
        return self.finish()

    def pause_at(self, size):
        self.wait(lambda job: job["done"] >= size)
        self.manager.command({"action": "pause", "ids": [self.job()["id"]]})
        return self.wait(lambda job: job["status"] == "paused" and not self.manager.active)

    def resume(self):
        self.manager.command({"action": "start", "ids": [self.job()["id"]]})

    def folder(self):
        return self.root / "downloads/.rah-parts" / self.job()["id"]

    def test_servers_without_a_strong_etag_also_use_pieces(self):
        for headers in ([], [("ETag", 'W/"weak"')], [("Last-Modified", "Tue, 01 Dec 2026 10:00:00 GMT")]):
            with self.subTest(headers=headers):
                Site.options, Site.most_open = {"headers": headers, "pause": .02}, 0
                self.download()
                self.assertGreaterEqual(Site.most_open, 6)
                self.manager.command({"action": "remove", "ids": [self.job()["id"]]})

    def test_many_connections_are_faster_than_one(self):
        Site.options = {"pause": .02}  # About 3 MB/s for each connection.
        times = []
        for connections in (1, 8):
            self.manager.configure({**FAST, "connections": connections})
            started = time.monotonic()
            self.download()
            times.append(time.monotonic() - started)
            self.manager.command({"action": "remove", "ids": [self.job()["id"]]})
        self.assertLess(times[1], times[0] / 3)

    def test_free_connections_take_over_half_of_a_slow_piece(self):
        half = len(DATA) // 2
        Site.options = {"slow": (half,)}
        self.manager.configure({**FAST, "connections": 2})
        started = time.monotonic()
        self.download()
        self.assertLess(time.monotonic() - started, 12)  # The slow half alone would need 24 seconds.
        self.assertTrue(any(low > half for _, low, _, _ in Site.requests))

    def test_dropped_connections_are_retried(self):
        Site.drops = 12
        self.download()
        self.assertLess(Site.drops, 12)

    def test_server_that_allows_two_connections(self):
        Site.options = {"limit": 2, "pause": .005}
        self.download()

    def test_server_that_answers_with_shorter_pieces(self):
        Site.options = {"slice": 700_000}
        self.download()

    def test_server_that_promises_pieces_but_sends_everything(self):
        Site.options = {"liar": True}
        self.download()

    def test_redirects_are_followed_once_and_again_when_they_expire(self):
        self.manager.add({"items": [{"url": self.base + "/start/file.bin", "cookie": "a=1"}]})
        self.finish()
        self.assertEqual(sum(path.startswith("/start/") for path, *_ in Site.requests), 1)
        self.assertTrue(all(cookie == "a=1" for *_, cookie in Site.requests))
        self.manager.command({"action": "remove", "ids": [self.job()["id"]]})
        Site.options = {"expire": 3}
        self.download("/start/file.bin")

    def test_pause_quit_and_resume_keep_every_byte(self):
        for headers in ([("ETag", '"v1"')], []):
            with self.subTest(headers=headers):
                Site.options = {"headers": headers, "pause": .03}
                self.manager.add({"urls": self.base + "/file.bin"})
                self.wait(lambda job: job.get("connections") == 8)
                paused = self.pause_at(3_000_000)
                saved = sum(piece[2] for piece in paused["segments"])
                self.assertEqual(paused["connections"], 0)
                self.manager.close()
                self.manager = Manager(self.root / "profile", self.root / "downloads")
                self.assertEqual(sum(piece[2] for piece in self.job()["segments"]), saved)
                Site.options["pause"] = 0
                Site.requests.clear()
                self.resume()
                self.finish()
                self.assertGreater(saved, 2_900_000)
                self.assertNotIn(0, [low for _, low, high, _ in Site.requests if high])
                self.manager.command({"action": "remove", "ids": [self.job()["id"]]})

    def test_changed_file_is_never_mixed(self):
        Site.options = {"headers": [], "pause": .03}
        self.manager.add({"urls": self.base + "/file.bin"})
        self.pause_at(2_000_000)
        changed = DATA[::-1]  # Same size, no ETag, no date: only the bytes tell.
        Site.options = {"headers": [], "data": changed}
        self.resume()
        job = self.wait(lambda job: job["status"] in {"failed", "complete"})
        self.assertEqual(job["status"], "failed")
        self.assertIn("changed", job["error"])
        self.manager.command({"action": "redownload", "ids": [job["id"]]})
        self.finish(hashlib.sha256(changed).hexdigest())

    def test_new_etag_starts_again(self):
        Site.options = {"pause": .03}
        self.manager.add({"urls": self.base + "/file.bin"})
        self.pause_at(2_000_000)
        changed = DATA[::-1]
        Site.options = {"headers": [("ETag", '"v2"')], "data": changed}
        self.resume()
        self.finish(hashlib.sha256(changed).hexdigest())

    def test_unfinished_download_from_rah_04(self):
        self.manager.add({"urls": self.base + "/file.bin", "paused": True})
        folder = self.folder()
        folder.mkdir(parents=True)
        size = len(DATA)
        ranges = [[size * i // 4, size * (i + 1) // 4 - 1] for i in range(4)]
        for index, length in ((0, ranges[0][1] + 1), (1, 1_000_000), (3, 5)):
            low = ranges[index][0]
            (folder / f"part-{index}").write_bytes(DATA[low:low + length])
        place = source_id(self.base + "/file.bin")
        (folder / "metadata.json").write_text(json.dumps({
            "size": size, "etag": '"v1"', "source": place, "requested_source": place, "ranges": ranges, "name": "file.bin"}))
        self.resume()
        self.finish()
        lows = {low for _, low, high, _ in Site.requests if high}
        self.assertNotIn(0, lows)
        self.assertIn(ranges[1][0] + 1_000_000, lows)

    def test_interrupted_joining_continues(self):
        self.manager.add({"urls": self.base + "/file.bin", "paused": True})
        folder = self.folder()
        folder.mkdir(parents=True)
        cuts = [0, 4_000_000, 8_000_000, len(DATA)]
        for low, high in zip(cuts, cuts[1:]):
            (folder / f"seg-{low}").write_bytes(DATA[low:high])
        (folder / "seg-0").write_bytes(DATA[:5_500_000])  # Stopped while adding the second piece.
        place = source_id(self.base + "/file.bin")
        (folder / "metadata.json").write_text(json.dumps({
            "size": len(DATA), "ranged": True, "etag": '"v1"', "modified": "", "source": place, "requested_source": place, "name": "file.bin"}))
        self.resume()
        self.finish()
        self.assertEqual([low for _, low, high, _ in Site.requests if high], [])

    def test_unreachable_server_fails_and_keeps_the_pieces(self):
        Site.options = {"pause": .03}
        old, rah.RETRIES = rah.RETRIES, 2
        try:
            self.manager.add({"urls": self.base + "/file.bin"})
            self.wait(lambda job: job["done"] >= 2_000_000)
            Site.options = {"dead": True}
            job = self.wait(lambda job: job["status"] in {"failed", "complete"})
        finally:
            rah.RETRIES = old
        self.assertEqual(job["status"], "failed")
        self.assertGreaterEqual(sum(piece[2] for piece in job["segments"]), 2_000_000)
        Site.options = {}
        Site.requests.clear()
        self.resume()
        self.finish()
        self.assertNotIn(0, [low for _, low, high, _ in Site.requests if high])

    def test_cutting_pieces_never_loses_or_repeats_bytes(self):
        folder = self.root / "pieces"
        folder.mkdir()
        plan = Segments(folder, 64 * 1024 * 1024)
        plan.divide(4)
        plan.live = 40
        taken = [plan.take() for _ in range(40)]
        pieces = plan.map()
        self.assertEqual(pieces[0][0], 0)
        self.assertEqual(pieces[-1][1], 64 * 1024 * 1024)
        self.assertTrue(all(before[1] == after[0] for before, after in zip(pieces, pieces[1:])))
        self.assertEqual(len({id(item) for item in taken if item}), len([item for item in taken if item]))
        self.assertEqual([piece[:2] for piece in Segments(folder, 64 * 1024 * 1024).map()], [piece[:2] for piece in pieces])

    def test_settings(self):
        self.manager.configure({**FAST, "connections": 32})
        with self.assertRaises(ValueError):
            self.manager.configure({**FAST, "connections": 33})
        self.manager.close()
        path = self.root / "profile/downloads.json"
        for before, after in ((4, 8), (6, 6)):
            path.write_text(json.dumps({"settings": {"parallel": 2, "connections": before, "rate": 0}, "jobs": {}}))
            self.manager = Manager(self.root / "profile", self.root / "downloads")
            self.assertEqual(self.manager.settings["connections"], after)
            self.manager.configure({**FAST, "connections": 4})
            self.manager.close()
            self.manager = Manager(self.root / "profile", self.root / "downloads")
            self.assertEqual(self.manager.settings["connections"], 4)  # A deliberate 4 stays.
            self.manager.close()
        self.manager = Manager(self.root / "profile", self.root / "downloads")


if __name__ == "__main__":
    unittest.main()
