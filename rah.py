#!/usr/bin/python3
"""Rah Download Manager — local HTTP(S) downloads on Linux."""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import fcntl
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CHUNK = 64 * 1024
MIN_SEGMENT = 2 * 1024 * 1024
BODY_LIMIT = 256 * 1024
TIMEOUT = 8
ASSETS = Path(__file__).resolve().parent / "ui"
RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")
KINDS = {
    "Video": {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"},
    "Audio": {".mp3", ".flac", ".m4a", ".wav", ".ogg"},
    "Documents": {".pdf", ".docx", ".txt", ".epub", ".xlsx", ".csv", ".pptx"},
    "Archives": {".zip", ".gz", ".xz", ".7z", ".tar", ".rar", ".bz2"},
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"},
    "Software": {".deb", ".rpm", ".appimage", ".iso", ".flatpak", ".exe"},
}


class Invalid(ValueError):
    pass


class Interrupted(Exception):
    pass


class TransferError(Exception):
    pass


def private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def write_json(path: Path, value) -> None:
    scratch = path.with_suffix(".tmp")
    with scratch.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    scratch.replace(path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def clean_url(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value.strip()
    ):
        raise Invalid("Enter a valid HTTP or HTTPS URL.")
    try:
        url = urllib.parse.urlsplit(value.strip())
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            raise ValueError()
        _ = url.port
        netloc = url.netloc.encode("idna").decode("ascii")
    except (ValueError, UnicodeError) as error:
        raise Invalid("Use an HTTP(S) URL without embedded credentials.") from error
    return urllib.parse.urlunsplit((
        url.scheme, netloc, urllib.parse.quote(url.path or "/", safe="/%:@!$&'()*+,;=-._~"),
        urllib.parse.quote(url.query, safe="/%?:@!$&'()*+,;=[]-._~"), ""
    ))


def safe_name(value: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", value.strip()).strip(". ")
    while len(name.encode("utf-8")) > 180:
        name = name[:-1]
    return name or "download"


def response_name(url: str, headers) -> str:
    message = Message()
    if headers.get("Content-Disposition"):
        message["Content-Disposition"] = headers["Content-Disposition"]
    hint = message.get_filename()
    parts = urllib.parse.urlsplit(url)
    query_name = urllib.parse.parse_qs(parts.query).get("dl", [""])[0].split(".", 2)[-1]
    if not hint and Path(query_name).suffix:
        hint = query_name
    return safe_name(hint or urllib.parse.unquote(Path(parts.path).name))


def content_range(response):
    match = RANGE.fullmatch(response.headers.get("Content-Range", ""))
    return tuple(map(int, match.groups())) if match else None


class HTTPOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        try:
            url = clean_url(url)
        except Invalid as error:
            raise TransferError("The server redirected to an unsupported address.") from error
        return super().redirect_request(request, file, code, message, headers, url)


OPENER = urllib.request.build_opener(HTTPOnlyRedirect)


def open_url(url, **headers):
    request = urllib.request.Request(
        url, headers={"Accept-Encoding": "identity", "User-Agent": "RahDownloadManager/0.1", **headers}
    )
    return OPENER.open(request, timeout=TIMEOUT)


def source_id(url):
    address = urllib.parse.urlsplit(url)
    location = urllib.parse.urlunsplit((address.scheme, address.netloc, address.path, "", ""))
    return hashlib.sha256(location.encode()).hexdigest()


def inspect_file(url, connections):
    try:
        response = open_url(url, Range="bytes=0-0")
    except urllib.error.HTTPError as error:
        if error.code not in {400, 416, 501}:
            raise
        error.close()
        response = open_url(url)
    with response:
        hint = response_name(url, {})
        suffix = Path(hint).suffix.lower()
        if response.headers.get_content_type() == "text/html" and any(
            suffix in extensions for extensions in KINDS.values()
        ):
            raise TransferError("The server returned a web page. Check for an expired link or a sign-in page.")
        metadata = content_range(response)
        tag = response.headers.get("ETag", "")
        if response.status == 206:
            if not metadata or metadata[0:2] != (0, 0) or metadata[2] <= 0:
                raise TransferError("The server sent an invalid byte range.")
            size = metadata[2]
        else:
            size = int(response.headers.get("Content-Length", "0") or "0")
        supports_range = response.status == 206 and tag.startswith('"') and tag.endswith('"')
        count = min(connections, max(1, size // MIN_SEGMENT)) if supports_range else 1
        ranges = [(size * i // count, size * (i + 1) // count - 1) for i in range(count)]
        return {
            "size": size, "etag": tag if supports_range else "",
            "source": source_id(response.geturl()), "requested_source": source_id(url),
            "ranges": [list(item) for item in ranges] if supports_range else [],
            "name": response_name(url, response.headers),
        }


class SpeedLimiter:
    def __init__(self):
        self.lock = threading.Lock()
        self.next = 0.0
        self.limit = 0

    def set_rate(self, rate):
        with self.lock:
            self.limit = rate
            self.next = 0.0

    def wait(self, length, stop):
        with self.lock:
            delay = 0.0
            if self.limit:
                now = time.monotonic()
                self.next = max(now, self.next) + length / self.limit
                delay = self.next - now
        if stop.wait(delay):
            raise Interrupted()


class Manager:
    def __init__(self, path, destination):
        self.path = path
        self.destination = destination
        private_dir(path)
        private_dir(destination)
        self.lockfile = (path / "lock").open("a")
        try:
            fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            self.lockfile.close()
            raise Invalid("Rah is already running with this profile.") from error
        self.statefile = path / "downloads.json"
        self.state = {"settings": {"parallel": 2, "connections": 4, "rate": 0}, "jobs": {}}
        if self.statefile.exists():
            self.state = json.loads(self.statefile.read_text())
        self.jobs = self.state["jobs"]
        self.settings = self.state["settings"]
        self.active = {}
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.limiter = SpeedLimiter()
        self.limiter.set_rate(self.settings["rate"] * 1024)
        for job in self.jobs.values():
            if job["status"] in {"downloading", "pausing"}:
                job["status"] = "queued" if job["status"] == "downloading" else "paused"
            job["speed"] = 0
            if job["status"] == "complete":
                self.clean_parts(self.parts(job))
        self.dispatch = threading.Thread(target=self.loop, name="scheduler", daemon=True)
        self.dispatch.start()

    def save(self):
        write_json(self.statefile, self.state)

    def snapshot(self):
        with self.lock:
            jobs = [
                {key: value for key, value in item.items() if key not in {"url", "publish"}}
                for item in self.jobs.values()
            ]
            return {"jobs": jobs, "settings": dict(self.settings), "destination": str(self.destination)}

    def configure(self, values):
        rules = {"parallel": (1, 8), "connections": (1, 8), "rate": (0, 1024 * 1024)}
        for key, (low, high) in rules.items():
            value = values.get(key)
            if type(value) is not int or not low <= value <= high:
                raise Invalid("Check the download settings.")
        if 0 < values["rate"] < 16:
            raise Invalid("Use at least 16 KiB/s or 0 for unlimited.")
        with self.lock:
            self.settings.update({key: values[key] for key in rules})
            self.limiter.set_rate(self.settings["rate"] * 1024)
            self.save()

    def add(self, values):
        lines = values.get("urls")
        if not isinstance(lines, str):
            raise Invalid("Enter one link per line.")
        urls = list(dict.fromkeys(clean_url(line) for line in lines.splitlines() if line.strip()))
        if not 1 <= len(urls) <= 150:
            raise Invalid("Add between 1 and 150 links at a time.")
        checksum = values.get("checksum", "")
        if not isinstance(checksum, str) or (checksum and (
            len(urls) != 1 or not re.fullmatch(r"[a-fA-F0-9]{64}", checksum)
        )):
            raise Invalid("A SHA-256 checksum needs one link and 64 hexadecimal characters.")
        scheduled = values.get("scheduled", 0)
        if type(scheduled) not in (int, float) or not 0 <= scheduled < 32_503_680_000:
            raise Invalid("Check the scheduled date and time.")
        paused = values.get("paused") is True
        with self.lock:
            for url in urls:
                key = uuid.uuid4().hex
                address = urllib.parse.urlsplit(url)
                self.jobs[key] = {
                    "id": key, "url": url, "host": address.netloc,
                    "name": response_name(url, {}), "path": "", "category": "Other",
                    "status": "paused" if paused else "queued", "error": "",
                    "scheduled": scheduled, "done": 0, "total": 0, "speed": 0,
                    "checksum": checksum.lower(), "created": time.time(),
                }
                self.jobs[key]["category"] = self.category(self.jobs[key]["name"])
            self.save()
        return len(urls)

    @staticmethod
    def category(name):
        suffix = Path(name).suffix.lower()
        return next((kind for kind, extensions in KINDS.items() if suffix in extensions), "Other")

    def parts(self, job):
        return self.destination / ".rah-parts" / job["id"]

    def command(self, values):
        ids = values.get("ids", [])
        action = values.get("action")
        if action not in {"pause", "start", "remove", "refresh"} or not isinstance(ids, list):
            raise Invalid("Choose a valid download action.")
        if action == "refresh":
            if len(ids) != 1:
                raise Invalid("Select one download to replace its link.")
            url = clean_url(values.get("url"))
        with self.lock:
            selected = [self.jobs[key] for key in dict.fromkeys(ids) if key in self.jobs]
            if not selected:
                raise Invalid("Select a download first.")
            if action == "remove" and any(job["id"] in self.active for job in selected):
                raise Invalid("Pause active downloads before removing them.")
            if action == "refresh" and (selected[0]["id"] in self.active or selected[0]["status"] == "complete"):
                raise Invalid("Select a paused or failed download.")
            for job in selected:
                key = job["id"]
                if action == "pause" and job["status"] in {"queued", "downloading"}:
                    job["status"] = "pausing" if key in self.active else "paused"
                    if key in self.active:
                        self.active[key][0].set()
                if action == "start" and job["status"] in {"paused", "failed", "queued"}:
                    job.update(status="queued", scheduled=0, error="")
                if action == "remove":
                    self.clean_parts(self.parts(job))
                    del self.jobs[key]
                if action == "refresh":
                    job.update(url=url, host=urllib.parse.urlsplit(url).netloc, error="", status="paused")
            self.save()

    @staticmethod
    def clean_parts(folder):
        if folder.is_dir():
            for child in folder.iterdir():
                if child.name in {"metadata.json", "metadata.tmp", "assembled", "single"} or re.fullmatch(r"part-\d+", child.name):
                    child.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                folder.rmdir()

    def loop(self):
        while not self.closed.wait(0.25):
            with self.lock:
                for job in self.jobs.values():
                    if len(self.active) >= self.settings["parallel"]:
                        break
                    if job["status"] != "queued" or job["scheduled"] > time.time():
                        continue
                    stop = threading.Event()
                    task = threading.Thread(target=self.run, args=(job, stop, self.settings["connections"]), daemon=True)
                    self.active[job["id"]] = (stop, task)
                    job.update(status="downloading", error="")
                    self.save()
                    task.start()

    def update_progress(self, job, done, started, baseline):
        with self.lock:
            job["done"] = done
            job["speed"] = int(max(0, done - baseline) / max(0.2, time.monotonic() - started))

    def download_part(self, url, path, metadata, bounds, stop, progress):
        headers = {}
        mode = "wb"
        budget = metadata["size"] or None
        if bounds:
            low, high = bounds
            saved = path.stat().st_size if path.exists() else 0
            budget = high - low + 1 - saved
            if budget == 0:
                return
            if budget < 0:
                raise TransferError("A partial download has an unexpected length.")
            headers = {"Range": f"bytes={low + saved}-{high}", "If-Range": metadata["etag"]}
            mode = "ab"
        if stop.is_set():
            raise Interrupted()
        with open_url(url, **headers) as response:
            if bounds and (
                response.status != 206
                or content_range(response) != (low + saved, high, metadata["size"])
                or response.headers.get("ETag") != metadata["etag"]
                or source_id(response.geturl()) != metadata["source"]
            ):
                raise TransferError("The file or its byte ranges changed. Start again or replace its link.")
            if not bounds and response.status != 200:
                raise TransferError("The server did not send a complete file.")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise TransferError("The server returned an unexpected content encoding.")
            with path.open(mode) as output:
                while budget is None or budget > 0:
                    if stop.is_set():
                        raise Interrupted()
                    block = response.read(CHUNK if budget is None else min(CHUNK, budget))
                    if not block:
                        if budget is not None:
                            raise TransferError("The connection ended before the file finished.")
                        break
                    self.limiter.wait(len(block), stop)
                    output.write(block)
                    progress(len(block))
                    if budget is not None:
                        budget -= len(block)
                output.flush()
                os.fsync(output.fileno())

    def finalize(self, job, folder, source, stop):
        if job["checksum"]:
            with source.open("rb") as file:
                checksum = hashlib.sha256()
                for block in iter(lambda: file.read(CHUNK), b""):
                    if stop.is_set():
                        raise Interrupted()
                    checksum.update(block)
            if checksum.hexdigest() != job["checksum"]:
                self.clean_parts(folder)
                raise TransferError("SHA-256 mismatch. No finished file was saved.")
        if stop.is_set():
            raise Interrupted()
        name = Path(job["name"])
        for index in range(10_000):
            target = self.destination / (str(name) if not index else f"{name.stem} ({index}){name.suffix}")
            if target.exists() and not source.samefile(target):
                continue
            with self.lock:
                job["publish"] = {"source": source.name, "target": target.name}
                self.save()
            try:
                os.link(source, target)
            except FileExistsError:
                if not target.is_file() or not source.samefile(target):
                    continue
            self.complete(job, folder, target)
            return
        raise TransferError("Could not allocate a unique filename.")

    def complete(self, job, folder, target):
        size = target.stat().st_size
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        with self.lock:
            job.pop("publish", None)
            job.update(status="complete", error="", path=str(target), done=size, total=size, speed=0)
            self.save()
        self.clean_parts(folder)

    def transfer(self, job, stop, connections):
        folder = self.parts(job)
        if pending := job.get("publish"):
            source = folder / pending["source"]
            target = self.destination / pending["target"]
            if source.is_file() and target.is_file() and source.samefile(target):
                self.complete(job, folder, target)
                return
            with self.lock:
                job.pop("publish", None)
                self.save()
        metadata_path = folder / "metadata.json"
        old = json.loads(metadata_path.read_text()) if metadata_path.is_file() else {}
        url = job["url"]
        if old.get("requested_source") == source_id(url) and old.get("ranges"):
            connections = len(old["ranges"])
        metadata = inspect_file(url, connections)
        if (not metadata["ranges"] or not old or any(
            old.get(field) != metadata[field] for field in ("size", "etag", "source", "requested_source", "ranges")
        )):
            self.clean_parts(folder)
        private_dir(folder.parent)
        private_dir(folder)
        write_json(metadata_path, metadata)
        with self.lock:
            name = metadata["name"]
            job.update(name=name, category=self.category(name), total=metadata["size"], done=0)
            self.save()
        ranges = metadata["ranges"]
        files = [folder / f"part-{index}" for index in range(len(ranges))] if ranges else [folder / "single"]
        baseline = sum(file.stat().st_size for file in files if file.exists())
        done = baseline
        started = time.monotonic()
        progress_lock = threading.Lock()

        def progress(length):
            nonlocal done
            with progress_lock:
                done += length
                self.update_progress(job, done, started, baseline)

        progress(0)
        if ranges:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(ranges)) as pool:
                tasks = [
                    pool.submit(self.download_part, url, path, metadata, bounds, stop, progress)
                    for path, bounds in zip(files, ranges)
                ]
                for task in concurrent.futures.as_completed(tasks):
                    try:
                        task.result()
                    except Exception:
                        stop.set()
                        raise
            if len(files) == 1:
                ready = files[0]
            else:
                ready = folder / "assembled"
                with ready.open("wb") as file:
                    for part in files:
                        with part.open("rb") as piece:
                            for block in iter(lambda: piece.read(CHUNK), b""):
                                if stop.is_set():
                                    raise Interrupted()
                                file.write(block)
                    file.flush()
                    os.fsync(file.fileno())
        else:
            ready = files[0]
            self.download_part(url, ready, metadata, None, stop, progress)
        self.finalize(job, folder, ready, stop)

    def run(self, job, stop, connections):
        failure = ""
        try:
            self.transfer(job, stop, connections)
        except Interrupted:
            pass
        except urllib.error.HTTPError as error:
            failure = f"HTTP {error.code}. Check the link or try again."
            error.close()
        except (TransferError, OSError, ValueError) as error:
            failure = str(error) if isinstance(error, TransferError) else (
                f"File or network error: {error.strerror or type(error).__name__}."
                if isinstance(error, OSError) else "The server returned invalid file metadata."
            )
        except Exception as error:
            failure = f"Download failed ({type(error).__name__})."
        finally:
            with self.lock:
                previous = job["status"]
                if previous != "complete":
                    if previous == "pausing" or self.closed.is_set():
                        job.update(status="paused" if previous == "pausing" else "queued", error="")
                    else:
                        job.update(status="failed" if failure else "paused", error=failure)
                job["speed"] = 0
                self.active.pop(job["id"], None)
                self.save()

    def close(self):
        self.closed.set()
        self.dispatch.join()
        with self.lock:
            workers = list(self.active.values())
        for stop, _ in workers:
            stop.set()
        for _, task in workers:
            task.join()
        self.lockfile.close()


def make_handler(manager, token):
    class Handler(BaseHTTPRequestHandler):
        timeout = TIMEOUT

        def log_message(self, *_):
            pass

        def respond(self, code, body, mime):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def reply_json(self, code, value):
            self.respond(code, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def trusted_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if not self.trusted_host():
                return self.reply_json(403, {"error": "Invalid host."})
            route = urllib.parse.urlsplit(self.path).path
            if route == "/api/state":
                return self.reply_json(200, manager.snapshot())
            assets = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
            if route not in assets:
                return self.reply_json(404, {"error": "Page not found."})
            path = ASSETS / assets[route]
            data = path.read_bytes()
            if route == "/":
                data = data.replace(b"{{LOCAL_TOKEN}}", token.encode())
            mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
            self.respond(200, data, mime + "; charset=utf-8")

        def do_POST(self):
            expected = f"http://127.0.0.1:{self.server.server_port}"
            if not self.trusted_host() or self.headers.get("Origin") != expected or not hmac.compare_digest(
                self.headers.get("X-Rah-Token", "").encode("latin-1"), token.encode()
            ):
                return self.reply_json(403, {"error": "Request did not originate from Rah."})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= BODY_LIMIT:
                    raise Invalid("Request exceeds the allowed size.")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise Invalid("Enter a valid request.")
                if self.path == "/api/add":
                    return self.reply_json(200, {"added": manager.add(payload)})
                if self.path == "/api/settings":
                    manager.configure(payload)
                elif self.path == "/api/action":
                    manager.command(payload)
                else:
                    return self.reply_json(404, {"error": "Page not found."})
            except (ValueError, TypeError) as error:
                message = str(error) if isinstance(error, Invalid) else "Enter a valid request."
                return self.reply_json(400, {"error": message})
            except OSError:
                return self.reply_json(500, {"error": "Rah could not write to its download or profile folder."})
            self.reply_json(200, {"ok": True})

    return Handler


@contextlib.contextmanager
def local_session(profile, destination, port):
    with contextlib.closing(Manager(profile, destination)) as manager:
        handler = make_handler(manager, secrets.token_urlsafe(32))
        with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
            server.daemon_threads = False  # Finish pending requests before closing the manager.
            address = f"http://127.0.0.1:{server.server_port}/"
            yield manager, server, address


def main():
    default_profile = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rah"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path.home() / "Downloads" / "Rah")
    parser.add_argument("--profile", type=Path, default=default_profile)
    parser.add_argument("--port", type=int, help="Local port (omit or use 0 for a free port)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--desktop", action="store_true", help="Open Rah in its own window")
    modes.add_argument("--browser", action="store_true", help="Open Rah in the default browser")
    modes.add_argument("--no-browser", action="store_true", help="Print the local address without opening a window")
    args = parser.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    profile = args.profile.expanduser().resolve()
    session = local_session(profile, args.directory.expanduser().resolve(), args.port or 0)
    desktop_mode = args.desktop or (
        not (args.browser or args.no_browser or args.port is not None)
        and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    )
    try:
        if desktop_mode:
            try:
                from desktop import run_desktop
            except (ImportError, ValueError):
                parser.exit(1, "Rah: Desktop mode requires python3-gi, gir1.2-gtk-3.0 and gir1.2-webkit2-4.1.\n")
            profile_key = None if profile == default_profile.expanduser().resolve() else profile
            return run_desktop(session, profile_key)

        with session as (_, server, address):
            print(f"Rah is running at {address}  —  Ctrl+C to stop", flush=True)
            if not args.no_browser:
                threading.Thread(target=lambda: webbrowser.open(address), daemon=True).start()
            signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
            with contextlib.suppress(KeyboardInterrupt):
                server.serve_forever()
    except (Invalid, OSError, ValueError) as error:
        parser.exit(1, f"Rah: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
