import hashlib
import json
import os
import re
import shutil
import io
import struct
import subprocess
import zipfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import rah
from rah import Manager, is_download_link, local_session, make_handler

ROOT = Path(__file__).resolve().parent.parent

DATA = bytes(range(251)) * 42000
DIGEST = hashlib.sha256(DATA).hexdigest()


class Fixture(BaseHTTPRequestHandler):
    ranges = []
    seen = []
    clip = b""
    files = {}
    etag = '"fixture-v1"'
    record_lock = threading.Lock()

    def log_message(self, *_):
        pass

    def do_GET(self):
        with self.record_lock:
            Fixture.seen.append((self.path, self.headers.get("Cookie"), self.headers.get("Referer"), self.headers.get("User-Agent")))
        if self.path.startswith("/hop"):
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/single?moved")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path in self.files:
            body = self.files[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/clip.mp4"):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(self.clip)))
            self.end_headers()
            self.wfile.write(self.clip)
            return
        if self.path.startswith("/private") and self.headers.get("Cookie") != "session=s1":
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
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
            Fixture.seen.clear()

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
                while self.manager.active and all(job["status"] == "complete" for job in snapshot):
                    time.sleep(0.01)  # A finished worker needs a moment to sign off.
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

    def test_browser_downloads_keep_cookies_and_never_leak_them(self):
        added = self.manager.add({"items": [
            {"url": self.base + "/private.zip", "cookie": "session=s1", "referrer": self.base + "/page",
             "user_agent": "Browser/1.0", "filename": "private.zip"},
            {"url": self.base + "/hop", "cookie": "session=s1"},
        ]})
        self.assertEqual(added, 2)
        jobs = self.wait_for(lambda jobs: all(job["status"] == "complete" for job in jobs))
        self.assertTrue(all("headers" not in job for job in jobs))
        with Fixture.record_lock:
            seen = list(Fixture.seen)
        private = [entry for entry in seen if entry[0].startswith("/private")]
        self.assertTrue(private and all(entry[1:] == ("session=s1", self.base + "/page", "Browser/1.0") for entry in private))
        moved = [entry for entry in seen if entry[0] == "/single?moved"]
        self.assertTrue(moved and all(entry[1] is None for entry in moved))
        with self.assertRaises(ValueError):
            self.manager.add({"items": [{"url": self.base + "/x.zip", "cookie": "a=b\r\nInjected: 1"}]})

    def test_clipboard_links(self):
        self.assertTrue(is_download_link("https://example.com/files/setup.iso"))
        self.assertTrue(is_download_link(" https://example.com/live/index.m3u8 "))
        self.assertFalse(is_download_link("https://example.com/article.html"))
        self.assertFalse(is_download_link("look at https://example.com/a.zip"))
        self.manager.configure({"parallel": 2, "connections": 4, "rate": 0, "clipboard": False})
        self.assertFalse(self.manager.snapshot()["settings"]["clipboard"])

    def test_video_qualities_like_idm(self):
        info = {"title": "Clip", "webpage_url": "https://video.example/watch?v=1", "duration": 75,
                "extractor_key": "Example", "formats": [
                    {"format_id": "18", "ext": "mp4", "height": 360, "vcodec": "avc1", "acodec": "mp4a", "tbr": 500, "filesize": 5_000_000},
                    {"format_id": "137", "ext": "mp4", "height": 1080, "vcodec": "avc1", "acodec": "none", "tbr": 4000, "filesize": 40_000_000},
                    {"format_id": "136", "ext": "mp4", "height": 720, "vcodec": "avc1", "acodec": "none", "tbr": 2000, "filesize": 20_000_000},
                    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128, "filesize": 1_000_000},
                ]}
        self.manager.run_ytdlp = lambda arguments, timeout=90: json.dumps(info)
        self.manager.tool_info["ffmpeg"] = True
        media = self.manager.probe({"url": "https://video.example/watch?v=1"})
        labels = [(option["label"], option["detail"]) for option in media["options"]]
        self.assertEqual(labels[:3], [("1080p", "MP4"), ("720p", "MP4"), ("360p", "MP4")])
        self.assertEqual(media["options"][0]["size"], 41_000_000)
        self.assertIn(("Audio only", "MP3"), labels)
        self.manager.tool_info["ffmpeg"] = False
        media = self.manager.probe({"url": "https://video.example/watch?v=1"})
        self.assertEqual([option["format"] for option in media["options"] if option["kind"] == "video"], ["best[height<=360]"])
        with self.assertRaises(ValueError):
            self.manager.add_media({"url": "https://video.example/watch?v=1", "format": "best --exec rm"})
        self.assertEqual(self.manager.add_media({"url": "https://video.example/watch?v=1", "format": "best[height<=360]",
                                                 "title": "Clip", "label": "360p", "paused": True}), 1)
        job = self.manager.snapshot()["jobs"][0]
        self.assertEqual((job["kind"], job["category"], job["quality"]), ("media", "Video", "360p"))
        self.assertNotIn("cookies", job)

    @unittest.skipUnless(shutil.which("yt-dlp") and shutil.which("ffmpeg"), "needs yt-dlp and ffmpeg")
    def test_video_download_with_ytdlp(self):
        clip = self.root / "clip.mp4"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15",
                        "-f", "lavfi", "-i", "sine", "-t", "2", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(clip)], check=True)
        Fixture.clip = clip.read_bytes()
        media = self.manager.probe({"url": self.base + "/clip.mp4"})
        option = media["options"][0]
        self.manager.add_media({"url": media["url"], "format": option["format"], "title": media["title"]})
        job = self.wait_for(lambda jobs: jobs and jobs[0]["status"] in {"complete", "failed"}, timeout=60)[0]
        self.assertEqual(job["status"], "complete", job["error"])
        self.assertTrue(Path(job["path"]).is_file())
        first = Path(job["path"])
        first.write_bytes(b"kept")
        for number in (1, 2):  # yt-dlp must really download again, next to the files that exist.
            self.manager.command({"action": "redownload", "ids": [job["id"]]})
            again = self.wait_for(lambda jobs: jobs[0]["status"] in {"complete", "failed"}, timeout=60)[0]
            self.assertEqual((again["status"], again["name"]), ("complete", f"{first.stem} ({number}){first.suffix}"), again["error"])
            self.assertGreater(Path(again["path"]).stat().st_size, 1000)
        self.assertEqual(first.read_bytes(), b"kept")

    def test_native_host_reaches_running_rah(self):
        state = self.root / "state"
        profile = state / "rah"
        with local_session(profile, self.downloads, 0) as (manager, server, _):
            service = threading.Thread(target=server.serve_forever, daemon=True)
            service.start()
            try:
                endpoint = json.loads((profile / "endpoint.json").read_text())
                self.assertIs(endpoint["desktop"], False)
                self.assertEqual(os.stat(profile / "endpoint.json").st_mode & 0o777, 0o600)
                self.assertEqual(endpoint["port"], server.server_port)

                def ask(message):
                    body = json.dumps(message).encode()
                    result = subprocess.run(
                        [os.sys.executable, str(ROOT / "native_host.py")], input=struct.pack("=I", len(body)) + body,
                        capture_output=True, env={**os.environ, "XDG_STATE_HOME": str(state)}, timeout=30,
                    )
                    length = struct.unpack("=I", result.stdout[:4])[0]
                    return json.loads(result.stdout[4:4 + length])

                self.assertTrue(ask({"action": "status"})["running"])
                reply = ask({"action": "add", "payload": {"items": [{"url": self.base + "/private.zip", "cookie": "session=s1"}]}})
                self.assertEqual(reply, {"added": 1})
                self.assertIn("error", ask({"action": "add", "payload": {"items": [{"url": "file:///etc/passwd"}]}}))
                self.assertIn("error", ask({"action": "unknown"}))
            finally:
                server.shutdown()
                service.join()
        self.assertFalse((profile / "endpoint.json").exists())

    def test_install_video_tools_checks_checksums(self):
        ytdlp = b"#!/bin/sh\necho 2099.01.01\n"
        deno = b"#!/bin/sh\necho 'deno 9.9.9 (stable)'\n"
        bundle = io.BytesIO()
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("deno", deno)
        bundle = bundle.getvalue()
        name = "deno-x86_64-unknown-linux-gnu.zip"
        Fixture.files = {
            "/rel/yt-dlp": ytdlp,
            "/rel/SHA2-256SUMS": f"{'0' * 64}  yt-dlp.exe\n{hashlib.sha256(ytdlp).hexdigest()}  yt-dlp\n".encode(),
            f"/deno/{name}": bundle,
            f"/deno/{name}.sha256sum": f"{hashlib.sha256(bundle).hexdigest()}  {name}\n".encode(),
        }
        old = rah.YTDLP_RELEASE, rah.DENO_RELEASE
        rah.YTDLP_RELEASE, rah.DENO_RELEASE = self.base + "/rel/", self.base + "/deno/"
        original_which = shutil.which
        try:
            shutil.which = lambda command, *args, **kwargs: None if command == "deno" else original_which(command, *args, **kwargs)
            self.manager.install_tools()
            info = self.manager.snapshot()["tools"]
            self.assertEqual((info["ytdlp"], info["deno"], info["error"]), ("2099.01.01", "9.9.9", ""))
            self.assertEqual((self.profile / "bin" / "deno").read_bytes(), deno)
            Fixture.files["/rel/yt-dlp"] = b"#!/bin/sh\necho tampered\n"
            self.manager.install_tools()
            info = self.manager.snapshot()["tools"]
            self.assertIn("checksum", info["error"])
            self.assertEqual(info["ytdlp"], "2099.01.01")
            self.assertEqual(sorted(path.name for path in (self.profile / "bin").iterdir()), ["deno", "yt-dlp"])
        finally:
            shutil.which = original_which
            rah.YTDLP_RELEASE, rah.DENO_RELEASE = old
            Fixture.files = {}

    def test_stream_playlists_become_video_jobs(self):
        self.manager.add({"urls": "https://video.example/live/master.m3u8?token=1\n" + self.base + "/movie.mp4", "paused": True})
        jobs = {job["name"]: job for job in self.manager.snapshot()["jobs"]}
        self.assertEqual(jobs["master.mp4"]["kind"], "media")
        self.assertNotIn("kind", jobs["movie.mp4"])

    def test_close_behaviour_and_start_at_login(self):
        config = self.root / "config"
        previous = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = str(config)
        try:
            base = {"parallel": 2, "connections": 4, "rate": 0}
            self.assertEqual(self.manager.snapshot()["settings"]["on_close"], "minimize")
            self.manager.configure({**base, "on_close": "tray", "autostart": True})
            snapshot = self.manager.snapshot()
            self.assertEqual((snapshot["settings"]["on_close"], snapshot["autostart"]), ("tray", True))
            entry = (config / "autostart" / "rah-download-manager.desktop").read_text()
            self.assertIn("--desktop --hidden", entry)
            # Turning it off in the desktop's Startup Applications counts as off.
            (config / "autostart" / "rah-download-manager.desktop").write_text(entry.replace("enabled=true", "enabled=false"))
            self.assertFalse(self.manager.snapshot()["autostart"])
            self.manager.configure({**base, "autostart": False})
            self.assertFalse((config / "autostart" / "rah-download-manager.desktop").exists())
            with self.assertRaises(ValueError):
                self.manager.configure({**base, "on_close": "explode"})
        finally:
            if previous is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = previous

    def test_dates_and_changing_the_save_folder(self):
        base = {"parallel": 2, "connections": 4, "rate": 0}
        self.manager.add({"urls": self.base + "/single", "paused": True})
        first = self.manager.snapshot()["jobs"][0]
        self.assertTrue(first["created"] and "tried" not in first and "finished" not in first)
        elsewhere = self.root / "elsewhere" / "new"
        with self.assertRaises(ValueError):
            self.manager.configure({**base, "destination": "relative/folder"})
        self.manager.configure({**base, "destination": str(elsewhere)})
        self.assertEqual(self.manager.snapshot()["destination"], str(elsewhere.resolve()))
        self.manager.add({"urls": self.base + "/multi"})
        self.manager.command({"action": "start", "ids": [first["id"]]})
        jobs = self.wait_for(lambda jobs: all(job["status"] == "complete" for job in jobs))
        paths = {job["id"]: Path(job["path"]).parent for job in jobs}
        # The paused download keeps the folder it was added with; the new one uses the new folder.
        self.assertEqual(paths.pop(first["id"]), self.downloads)
        self.assertEqual(list(paths.values()), [elsewhere.resolve()])
        for job in jobs:
            self.assertGreaterEqual(job["tried"], job["created"])
            self.assertGreaterEqual(job["finished"], job["tried"])
        self.manager.close()
        self.manager = Manager(self.profile)  # Restart without --directory: the saved folder is used.
        self.assertEqual(self.manager.snapshot()["destination"], str(elsewhere.resolve()))

    def helpers(self):
        """Stand-ins for the desktop's own programs. Each logs its arguments."""
        folder = self.root / "helpers"
        folder.mkdir()
        log = self.root / "helpers.log"
        for name, body in {
            "xdg-open": 'case "$1" in *.mp4|*/downloads) exit 0;; esac; exit 3',
            "gdbus": "exit 0",
            "gio": 'mv -- "$3" "$3.trashed"',
        }.items():
            script = folder / name
            script.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n{body}\n')
            script.chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{folder}{os.pathsep}{old}"
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        return folder, lambda: log.read_text().splitlines() if log.exists() else []

    def finished(self, count=1):
        return self.wait_for(lambda jobs: len(jobs) == count and all(job["status"] == "complete" for job in jobs))

    def test_open_file_and_its_location(self):
        folder, log = self.helpers()
        self.manager.add({"urls": self.base + "/single", "paused": True})
        job = self.manager.snapshot()["jobs"][0]
        with self.assertRaisesRegex(ValueError, "not finished"):
            self.manager.open({"id": job["id"], "target": "file"})
        self.manager.open({"id": job["id"], "target": "folder"})
        self.assertEqual(log(), [f"xdg-open {self.downloads}"])  # Nothing to select yet: the folder opens.
        self.manager.command({"action": "start", "ids": [job["id"]]})
        path = Path(self.finished()[0]["path"])
        self.manager.open({"id": job["id"], "target": "file"})
        self.manager.open({"id": job["id"], "target": "folder"})
        self.assertEqual(log()[1], f"xdg-open {path}")
        self.assertIn(f"ShowItems ['{path.as_uri()}']", log()[2])
        (folder / "gdbus").write_text("#!/bin/sh\nexit 1\n")  # No file manager on D-Bus.
        self.manager.open({"id": job["id"], "target": "folder"})
        self.assertEqual(log()[-1], f"xdg-open {self.downloads}")
        path.unlink()
        with self.assertRaisesRegex(ValueError, "moved or deleted"):
            self.manager.open({"id": job["id"], "target": "file"})
        for wrong in ({"id": "nope", "target": "file"}, {"id": [], "target": "file"}, {"id": job["id"], "target": "/etc"}):
            with self.assertRaises(ValueError):
                self.manager.open(wrong)

    def test_redownload_starts_over_and_keeps_the_old_file(self):
        self.manager.add({"urls": self.base + "/multi"})
        job = self.finished()[0]
        first = Path(job["path"])
        first.write_bytes(b"edited by the user")
        self.manager.command({"action": "redownload", "ids": [job["id"]]})
        again = self.wait_for(lambda jobs: jobs[0]["status"] == "complete" and jobs[0]["path"])[0]
        self.assertEqual(again["id"], job["id"])
        self.assertEqual(first.read_bytes(), b"edited by the user")
        self.assertEqual((again["name"], Path(again["path"]).name), ("example (1).mp4", "example (1).mp4"))
        self.assertEqual(hashlib.sha256(Path(again["path"]).read_bytes()).hexdigest(), DIGEST)
        # With both files gone, the original name is free again.
        first.unlink()
        Path(again["path"]).unlink()
        self.manager.command({"action": "redownload", "ids": [job["id"]]})
        self.wait_for(lambda jobs: jobs[0]["status"] == "complete" and first.is_file())
        self.assertEqual(self.manager.snapshot()["jobs"][0]["name"], "example.mp4")

    def test_copy_link_and_move_to_trash(self):
        _, log = self.helpers()
        self.manager.add({"urls": f"{self.base}/multi?key=1\n{self.base}/single"})
        jobs = self.finished(2)
        ids = [job["id"] for job in jobs]
        expected = [f"{self.base}/multi?key=1", f"{self.base}/single"]
        self.assertEqual(self.manager.links({"ids": ids, "copy": True}), {"links": expected, "copied": False})
        written = []
        self.manager.clipboard_writer = written.append
        self.assertTrue(self.manager.links({"ids": ids, "copy": True})["copied"])
        self.assertEqual(written, ["\n".join(expected)])
        path = Path(jobs[0]["path"])
        self.manager.command({"action": "trash", "ids": ids[:1]})
        self.assertEqual(log(), [f"gio trash -- {path}"])
        self.assertFalse(path.exists())
        self.assertEqual([job["id"] for job in self.manager.snapshot()["jobs"]], ids[1:])
        (self.root / "helpers" / "gio").write_text("#!/bin/sh\nexit 1\n")
        with self.assertRaisesRegex(ValueError, "not deleted"):
            self.manager.command({"action": "trash", "ids": ids[1:]})
        self.assertTrue(Path(jobs[1]["path"]).exists())
        self.assertEqual(len(self.manager.snapshot()["jobs"]), 1)

    def test_list_layout_is_remembered(self):
        self.manager.save_view({"sort": {"key": "finished", "descending": False}})
        self.manager.save_view({"columns": {"name": 320, "speed": 90}})
        with self.assertRaises(ValueError):
            self.manager.save_view({"columns": {"name": 5}})
        with self.assertRaises(ValueError):
            self.manager.save_view({"sort": {"key": "password", "descending": True}})
        self.manager.close()
        self.manager = Manager(self.profile, self.downloads)
        view = self.manager.snapshot()["settings"]["view"]
        self.assertEqual(view, {"sort": {"key": "finished", "descending": False}, "columns": {"name": 320, "speed": 90}})
        self.manager.save_view({"columns": {}})
        self.assertNotIn("columns", self.manager.snapshot()["settings"]["view"])


if __name__ == "__main__":
    unittest.main()
