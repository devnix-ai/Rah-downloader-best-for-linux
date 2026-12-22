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
import platform
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "0.4.5"
CHUNK = 64 * 1024
MIN_SEGMENT = 2 * 1024 * 1024
BODY_LIMIT = 4 * 1024 * 1024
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
DOWNLOAD_SUFFIXES = set().union(*KINDS.values()) - {".svg", ".txt", ".csv"}
FORMAT_SELECTOR = re.compile(r"[A-Za-z0-9_\[\]<>=+/.*:,\-]{1,200}")
YTDLP_RELEASE = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
DENO_RELEASE = "https://github.com/denoland/deno/releases/latest/download/"
STREAM_SUFFIXES = {".m3u8", ".mpd"}


def is_download_link(text: str) -> bool:
    """True for a single HTTP(S) URL that points at a file type Rah handles."""
    try:
        url = urllib.parse.urlsplit(text.strip())
    except ValueError:
        return False
    if url.scheme not in {"http", "https"} or not url.hostname or any(c.isspace() for c in text.strip()):
        return False
    suffix = Path(urllib.parse.unquote(url.path)).suffix.lower()
    return suffix in DOWNLOAD_SUFFIXES or suffix == ".m3u8"


def clean_text(value, limit, label):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise Invalid(f"The browser sent an invalid {label}.")
    return value


def browser_headers(values) -> dict:
    """Referrer, cookies and user agent that the browser used, so signed-in downloads work."""
    headers = {}
    referrer = clean_text(values.get("referrer"), 4096, "referrer")
    if referrer:
        with contextlib.suppress(Invalid):
            headers["Referer"] = clean_url(referrer)
    if cookie := clean_text(values.get("cookie"), 16384, "cookie"):
        headers["Cookie"] = cookie
    if agent := clean_text(values.get("user_agent"), 512, "user agent"):
        headers["User-Agent"] = agent
    return headers


def clean_cookies(values) -> list:
    """Cookie records from the browser extension, for yt-dlp's cookie file."""
    cookies = values.get("cookies") or []
    if not isinstance(cookies, list) or len(cookies) > 300:
        raise Invalid("The browser sent invalid cookies.")
    result = []
    for item in cookies:
        if not isinstance(item, dict):
            raise Invalid("The browser sent invalid cookies.")
        record = {
            "domain": clean_text(item.get("domain"), 255, "cookie"),
            "path": clean_text(item.get("path") or "/", 1024, "cookie"),
            "name": clean_text(item.get("name"), 1024, "cookie"),
            "value": clean_text(item.get("value"), 8192, "cookie"),
            "secure": item.get("secure") is True,
            "expires": int(item["expires"]) if type(item.get("expires")) in (int, float) and item["expires"] > 0 else 0,
            "host_only": item.get("hostOnly") is True,
        }
        if record["domain"] and record["name"] and "\t" not in "".join(map(str, record.values())):
            result.append(record)
    return result


CLOSE_MODES = {"minimize", "tray", "quit"}
DEFAULT_DESTINATION = Path.home() / "Downloads" / "Rah"


def usable_folder(value) -> Path:
    """A save folder the user picked: absolute, created if needed, and writable."""
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\0" in value:
        raise Invalid("Choose a folder to save downloads in.")
    folder = Path(value.strip()).expanduser()
    if not folder.is_absolute():
        raise Invalid("Use a full folder path, for example /home/you/Downloads.")
    folder = folder.resolve()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise Invalid(f"Rah could not create that folder ({error.strerror or 'error'}).") from error
    if not folder.is_dir() or not os.access(folder, os.W_OK | os.X_OK):
        raise Invalid("Rah cannot save files in that folder. Choose a folder you own.")
    return folder


def autostart_file() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config) / "autostart" / "rah-download-manager.desktop"


def autostart_enabled() -> bool:
    try:
        text = autostart_file().read_text(encoding="utf-8")
    except OSError:
        return False
    # Startup Applications in Cinnamon, GNOME and MATE switch an entry off with these keys.
    return not re.search(r"^(Hidden=true|X-GNOME-Autostart-enabled=false)\s*$", text, re.M | re.I)


def set_autostart(enabled: bool) -> None:
    """Start Rah, minimized, when the user logs in (the freedesktop autostart folder)."""
    path = autostart_file()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    launcher = shutil.which("rah-download-manager")
    command = [launcher] if launcher else [sys.executable, str(Path(__file__).resolve())]
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".tmp")
    scratch.write_text("\n".join([
        "[Desktop Entry]", "Type=Application", "Name=Rah Download Manager",
        "Comment=Start Rah minimized so scheduled downloads run",
        "Exec=" + " ".join(shlex.quote(part) for part in command) + " --desktop --hidden",
        "Icon=rah-download-manager", "Terminal=false", "X-GNOME-Autostart-enabled=true", "",
    ]), encoding="utf-8")
    scratch.replace(path)


def find_tool(profile: Path, name: str):
    """Rah's own copy first, then the user's ~/.local/bin, then the system."""
    for candidate in (profile / "bin" / name, Path.home() / ".local" / "bin" / name):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(name)


def find_ytdlp(profile: Path):
    return find_tool(profile, "yt-dlp")


def tool_environment(profile: Path):
    """yt-dlp looks for Deno (needed for YouTube) on PATH, so put Rah's tools first."""
    environment = dict(os.environ)
    environment["PATH"] = os.pathsep.join([str(profile / "bin"), environment.get("PATH", "/usr/bin:/bin")])
    return environment


def tool_version(command, pattern=r"\S+"):
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        output = subprocess.run(command, capture_output=True, text=True, timeout=30).stdout
        if match := re.search(pattern, output):
            return match.group(match.lastindex or 0)[:40]
    return ""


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
        follow = super().redirect_request(request, file, code, message, headers, url)
        if follow is not None and urllib.parse.urlsplit(url).hostname != urllib.parse.urlsplit(request.full_url).hostname:
            follow.remove_header("Cookie")  # Never send a site's cookies to another host.
        return follow


OPENER = urllib.request.build_opener(HTTPOnlyRedirect)


def open_url(url, extra=None, **headers):
    request = urllib.request.Request(
        url, headers={"Accept-Encoding": "identity", "User-Agent": f"RahDownloadManager/{VERSION}", **(extra or {}), **headers}
    )
    return OPENER.open(request, timeout=TIMEOUT)


def source_id(url):
    address = urllib.parse.urlsplit(url)
    location = urllib.parse.urlunsplit((address.scheme, address.netloc, address.path, "", ""))
    return hashlib.sha256(location.encode()).hexdigest()


def inspect_file(url, connections, extra=None):
    try:
        response = open_url(url, extra, Range="bytes=0-0")
    except urllib.error.HTTPError as error:
        if error.code not in {400, 416, 501}:
            raise
        error.close()
        response = open_url(url, extra)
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


def desktop_command(command, wait=6) -> bool:
    """Run a desktop helper on its own, so closing Rah never closes the program it opened."""
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    try:
        return process.wait(timeout=wait) == 0
    except subprocess.TimeoutExpired:
        # Some helpers stay until the program they opened closes. That is a success.
        threading.Thread(target=process.wait, daemon=True).start()
        return True


def open_file(path: Path) -> None:
    if not desktop_command(["xdg-open", str(path)]):
        raise Invalid(f"No program on this computer could open {path.name}.")


def show_in_folder(path: Path) -> None:
    """Open the file manager with the file selected; plain folder if it cannot select."""
    if path.is_file() and desktop_command([
        "gdbus", "call", "--session", "--timeout", "5", "--dest", "org.freedesktop.FileManager1",
        "--object-path", "/org/freedesktop/FileManager1",
        "--method", "org.freedesktop.FileManager1.ShowItems", f"['{path.as_uri()}']", "",
    ]):
        return
    folder = path if path.is_dir() else path.parent
    if not desktop_command(["xdg-open", str(folder)]):
        raise Invalid(f"Rah could not open the folder {folder}.")


def move_to_trash(path: Path) -> None:
    if not desktop_command(["gio", "trash", "--", str(path)], wait=60) or path.exists():
        raise Invalid(f"Rah could not move {path.name} to the Trash. The file was not deleted.")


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
    def __init__(self, path, destination=None):
        """destination=None uses the folder chosen in Settings (default ~/Downloads/Rah)."""
        self.path = path
        self.folder_picker = None  # Set by the desktop window: opens a folder chooser.
        self.clipboard_writer = None  # Set by the desktop window: copies text.
        private_dir(path)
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
        self.settings.setdefault("clipboard", True)
        self.settings.setdefault("on_close", "minimize")
        self.destination = destination
        if destination is None:
            try:
                self.destination = usable_folder(self.settings.get("destination") or str(DEFAULT_DESTINATION))
            except Invalid:
                self.destination = DEFAULT_DESTINATION  # The saved folder is gone (an unplugged drive, say).
        self.destination.mkdir(parents=True, exist_ok=True)
        self.tool_info = {"ytdlp": "", "deno": "", "ffmpeg": bool(shutil.which("ffmpeg")), "installing": False, "error": ""}
        self.active = {}
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.limiter = SpeedLimiter()
        self.limiter.set_rate(self.settings["rate"] * 1024)
        for job in self.jobs.values():
            if job["status"] in {"downloading", "pausing"}:
                job["status"] = "queued" if job["status"] == "downloading" else "paused"
            job["speed"] = 0
            job.setdefault("folder", str(self.destination))
            if job["status"] == "complete":
                self.clean_parts(self.parts(job))
                if "finished" not in job:
                    with contextlib.suppress(OSError):
                        job["finished"] = Path(job["path"]).stat().st_mtime
        self.dispatch = threading.Thread(target=self.loop, name="scheduler", daemon=True)
        self.dispatch.start()
        threading.Thread(target=self.check_tools, name="tools", daemon=True).start()

    def save(self):
        write_json(self.statefile, self.state)

    def snapshot(self):
        with self.lock:
            jobs = [
                {key: value for key, value in item.items() if key not in {"url", "publish", "headers", "cookies"}}
                for item in self.jobs.values()
            ]
            return {
                "jobs": jobs, "settings": dict(self.settings), "destination": str(self.destination),
                "tools": dict(self.tool_info), "version": VERSION, "autostart": autostart_enabled(),
            }

    VIEW_COLUMNS = {"name", "status", "progress", "speed", "created", "tried", "finished"}

    def save_view(self, values):
        """Remember how the list looks: sort order and column widths (survives restarts)."""
        sort = values.get("sort")
        columns = values.get("columns")
        view = dict(self.settings.get("view") or {})
        if sort is not None:
            if (not isinstance(sort, dict) or sort.get("key") not in self.VIEW_COLUMNS
                    or not isinstance(sort.get("descending"), bool)):
                raise Invalid("Invalid sort order.")
            view["sort"] = {"key": sort["key"], "descending": sort["descending"]}
        if columns is not None:
            if not isinstance(columns, dict) or any(
                key not in self.VIEW_COLUMNS or type(width) is not int or not 40 <= width <= 4000
                for key, width in columns.items()
            ):
                raise Invalid("Invalid column widths.")
            if columns:
                view["columns"] = dict(columns)
            else:
                view.pop("columns", None)
        with self.lock:
            self.settings["view"] = view
            self.save()

    def configure(self, values):
        rules = {"parallel": (1, 8), "connections": (1, 8), "rate": (0, 1024 * 1024)}
        for key, (low, high) in rules.items():
            value = values.get(key)
            if type(value) is not int or not low <= value <= high:
                raise Invalid("Check the download settings.")
        if 0 < values["rate"] < 16:
            raise Invalid("Use at least 16 KiB/s or 0 for unlimited.")
        clipboard = values.get("clipboard", self.settings["clipboard"])
        on_close = values.get("on_close", self.settings["on_close"])
        autostart = values.get("autostart")
        if not isinstance(clipboard, bool) or on_close not in CLOSE_MODES or autostart not in (None, True, False):
            raise Invalid("Check the download settings.")
        destination = self.destination
        if values.get("destination") not in (None, str(self.destination)):
            destination = usable_folder(values["destination"])
        if autostart is not None:
            set_autostart(autostart)
        with self.lock:
            self.settings.update(clipboard=clipboard, on_close=on_close)
            if destination != self.destination:
                # New downloads go here; unfinished ones finish in the folder they started in.
                self.destination = destination
                self.settings["destination"] = str(destination)
            self.settings.update({key: values[key] for key in rules})
            self.limiter.set_rate(self.settings["rate"] * 1024)
            self.save()

    def add(self, values):
        items = values.get("items")
        if items is not None:
            # Links handed over by the browser extension, with the browser's referrer and cookies.
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise Invalid("The browser sent an invalid download.")
            extras = {}
            for item in items:
                url = clean_url(item.get("url"))
                hint = clean_text(item.get("filename"), 1024, "file name")
                extras.setdefault(url, {"headers": browser_headers(item), "hint": safe_name(Path(hint).name) if hint else ""})
            urls = list(extras)
        else:
            lines = values.get("urls")
            if not isinstance(lines, str):
                raise Invalid("Enter one link per line.")
            urls = list(dict.fromkeys(clean_url(line) for line in lines.splitlines() if line.strip()))
            extras = {}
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
        streams = [url for url in urls if Path(urllib.parse.urlsplit(url).path).suffix.lower() in STREAM_SUFFIXES]
        for url in streams:
            # HLS and DASH playlists are videos in pieces: yt-dlp and ffmpeg put them together.
            extra = extras.get(url, {})
            self.add_media({
                "url": url, "title": Path(urllib.parse.unquote(urllib.parse.urlsplit(url).path)).stem or "video",
                "format": "bestvideo+bestaudio/best" if self.tool_info["ffmpeg"] else "best",
                "label": "Stream", "paused": paused, "scheduled": scheduled,
                "referrer": extra.get("headers", {}).get("Referer", ""),
                "user_agent": extra.get("headers", {}).get("User-Agent", ""),
            })
        with self.lock:
            for url in urls:
                if url in streams:
                    continue
                key = uuid.uuid4().hex
                address = urllib.parse.urlsplit(url)
                self.jobs[key] = {
                    "id": key, "url": url, "host": address.netloc,
                    "name": response_name(url, {}), "path": "", "category": "Other",
                    "status": "paused" if paused else "queued", "error": "",
                    "scheduled": scheduled, "done": 0, "total": 0, "speed": 0,
                    "checksum": checksum.lower(), "created": time.time(), "folder": str(self.destination),
                }
                if extra := extras.get(url):
                    self.jobs[key]["headers"] = extra["headers"]
                    if extra["hint"]:
                        self.jobs[key]["hint"] = extra["hint"]
                        if not Path(self.jobs[key]["name"]).suffix:
                            self.jobs[key]["name"] = extra["hint"]
                self.jobs[key]["category"] = self.category(self.jobs[key]["name"])
            self.save()
        return len(urls)

    @staticmethod
    def category(name):
        suffix = Path(name).suffix.lower()
        return next((kind for kind, extensions in KINDS.items() if suffix in extensions), "Other")

    def folder(self, job):
        """The folder chosen when the download was added; partial files live there too."""
        return Path(job.get("folder") or self.destination)

    def parts(self, job):
        return self.folder(job) / ".rah-parts" / job["id"]

    def command(self, values):
        ids = values.get("ids", [])
        action = values.get("action")
        if action not in {"pause", "start", "remove", "refresh", "redownload", "trash"} or not isinstance(ids, list):
            raise Invalid("Choose a valid download action.")
        if action == "refresh":
            if len(ids) != 1:
                raise Invalid("Select one download to replace its link.")
            url = clean_url(values.get("url"))
        if action == "trash":
            return self.trash(ids)
        with self.lock:
            selected = [self.jobs[key] for key in dict.fromkeys(ids) if key in self.jobs]
            if not selected:
                raise Invalid("Select a download first.")
            if action == "remove" and any(job["id"] in self.active for job in selected):
                raise Invalid("Pause active downloads before removing them.")
            if action == "redownload" and any(job["id"] in self.active for job in selected):
                raise Invalid("Pause active downloads before downloading them again.")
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
                if action == "redownload":
                    self.start_over(job)
                if action == "remove":
                    self.drop_parts(job)
                    del self.jobs[key]
                if action == "refresh":
                    if job.get("kind") == "media":
                        raise Invalid("Video downloads keep their page address. Remove and add the video again.")
                    job.update(url=url, host=urllib.parse.urlsplit(url).netloc, error="", status="paused")
            self.save()

    def drop_parts(self, job):
        if job.get("kind") == "media":
            shutil.rmtree(self.parts(job), ignore_errors=True)
        else:
            self.clean_parts(self.parts(job))

    def start_over(self, job):
        """Download again from the beginning. A finished file that is still there is kept."""
        self.drop_parts(job)
        old = Path(job["path"]) if job["path"] else None
        if job.get("kind") == "media" and old and old.exists():
            # yt-dlp skips a file that exists, so give the new copy its own number.
            base = old.stem.removesuffix(f" ({job['copy']})") if job.get("copy") else old.stem
            taken = {item.stem for item in old.parent.iterdir()}
            job["copy"] = next(index for index in range(1, 10_000) if f"{base} ({index})" not in taken)
        job.pop("publish", None)
        job.pop("finished", None)
        job.update(status="queued", scheduled=0, error="", path="", done=0, total=0, speed=0)

    def find(self, key):
        with self.lock:
            job = self.jobs.get(key) if isinstance(key, str) else None
            if job is None:
                raise Invalid("Select a download first.")
            return dict(job)

    def open(self, values):
        """Open a finished file, or show where a download is saved."""
        job = self.find(values.get("id"))
        target = values.get("target")
        path = Path(job["path"]) if job["path"] else None
        if target == "file":
            if job["status"] != "complete" or path is None:
                raise Invalid("This download is not finished yet.")
            if not path.is_file():
                raise Invalid(f"{path.name} was moved or deleted. Choose Redownload to get it again.")
            open_file(path)
        elif target == "folder":
            place = path if path is not None and path.is_file() else path.parent if path is not None else self.folder(job)
            if not place.exists():
                raise Invalid(f"The folder {place} does not exist.")
            show_in_folder(place)
        else:
            raise Invalid("Choose a valid download action.")

    def links(self, values):
        """The full addresses, which the list leaves out. With copy, put them on the clipboard."""
        ids = values.get("ids")
        if not isinstance(ids, list) or not ids:
            raise Invalid("Select a download first.")
        links = [self.find(key)["url"] for key in ids]
        copied = values.get("copy") is True and self.clipboard_writer is not None
        if copied:
            self.clipboard_writer("\n".join(links))
        return {"links": links, "copied": copied}

    def trash(self, ids):
        """Move finished files to the Trash and take them off the list."""
        jobs = [self.find(key) for key in dict.fromkeys(ids)]
        if not jobs or any(job["status"] != "complete" or not job["path"] for job in jobs):
            raise Invalid("Select finished downloads to delete their files.")
        for job in jobs:
            path = Path(job["path"])
            if path.is_file():
                move_to_trash(path)
            with self.lock:
                self.jobs.pop(job["id"], None)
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

    def download_part(self, url, path, metadata, bounds, stop, progress, extra=None):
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
        with open_url(url, extra, **headers) as response:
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
            target = self.folder(job) / (str(name) if not index else f"{name.stem} ({index}){name.suffix}")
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
            job.update(status="complete", error="", path=str(target), name=target.name,
                       done=size, total=size, speed=0, finished=time.time())
            self.save()
        self.clean_parts(folder)

    def transfer(self, job, stop, connections):
        folder = self.parts(job)
        if pending := job.get("publish"):
            source = folder / pending["source"]
            target = self.folder(job) / pending["target"]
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
        extra = job.get("headers") or {}
        metadata = inspect_file(url, connections, extra)
        if (not metadata["ranges"] or not old or any(
            old.get(field) != metadata[field] for field in ("size", "etag", "source", "requested_source", "ranges")
        )):
            self.clean_parts(folder)
        private_dir(folder.parent)
        private_dir(folder)
        write_json(metadata_path, metadata)
        with self.lock:
            name = metadata["name"]
            if job.get("hint") and not Path(name).suffix:
                name = job["hint"]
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
                    pool.submit(self.download_part, url, path, metadata, bounds, stop, progress, extra)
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
            self.download_part(url, ready, metadata, None, stop, progress, extra)
        self.finalize(job, folder, ready, stop)

    def run(self, job, stop, connections):
        failure = ""
        with self.lock:
            job["tried"] = time.time()  # "Last tried": every start, resume or retry.
        try:
            if job.get("kind") == "media":
                self.transfer_media(job, stop)
            else:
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
                job.pop("note", None)
                self.active.pop(job["id"], None)
                self.save()

    # ---- Video and audio from web pages (yt-dlp) -------------------------------------------

    def check_tools(self):
        ytdlp = find_ytdlp(self.path)
        deno = find_tool(self.path, "deno")
        info = {
            "ytdlp": tool_version([ytdlp, "--version"]) if ytdlp else "",
            "deno": tool_version([deno, "--version"], r"deno (\S+)") if deno else "",
            "ffmpeg": bool(shutil.which("ffmpeg")),
        }
        with self.lock:
            self.tool_info.update(info)

    def choose_folder(self):
        """Open the desktop's folder chooser (desktop window only). Returns the path or ""."""
        if self.folder_picker is None:
            raise Invalid("Type the folder path; the folder chooser works in Rah's own window.")
        return self.folder_picker(str(self.destination)) or ""

    def tools(self, values):
        if values.get("action") != "install-ytdlp":
            raise Invalid("Choose a valid tool action.")
        with self.lock:
            if self.tool_info["installing"]:
                return
            self.tool_info.update(installing=True, error="")
        threading.Thread(target=self.install_tools, name="install-tools", daemon=True).start()

    def fetch_verified(self, url, checksum_url, pick, target):
        """Download a release file, check its published SHA-256, then move it into place."""
        with open_url(checksum_url) as response:
            sums = response.read(65536).decode("utf-8", "replace")
        expected = pick(sums)
        if not re.fullmatch(r"[0-9a-f]{64}", expected or ""):
            raise TransferError("The release has no checksum, so Rah did not install it.")
        digest = hashlib.sha256()
        with open_url(url) as response, target.open("wb") as output:
            for block in iter(lambda: response.read(CHUNK), b""):
                digest.update(block)
                output.write(block)
        if digest.hexdigest() != expected:
            target.unlink(missing_ok=True)
            raise TransferError("A downloaded tool did not match its checksum, so Rah did not install it.")

    def install_tools(self):
        """Install or update yt-dlp, and Deno, which yt-dlp needs to read YouTube."""
        error = ""
        folder = self.path / "bin"
        scratch = folder / "download.tmp"
        try:
            private_dir(folder)
            self.fetch_verified(
                YTDLP_RELEASE + "yt-dlp", YTDLP_RELEASE + "SHA2-256SUMS",
                lambda sums: next((line.split()[0].lower() for line in sums.splitlines()
                                   if line.split()[-1:] == ["yt-dlp"]), ""),
                scratch,
            )
            scratch.chmod(0o755)
            scratch.replace(folder / "yt-dlp")
            machine = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine().lower())
            if machine and ((folder / "deno").exists() or not find_tool(self.path, "deno")):
                archive = f"deno-{machine}-unknown-linux-gnu.zip"
                self.fetch_verified(
                    DENO_RELEASE + archive, DENO_RELEASE + archive + ".sha256sum",
                    lambda sums: (re.search(r"\b[0-9a-fA-F]{64}\b", sums) or [""])[0].lower(), scratch,
                )
                with zipfile.ZipFile(scratch) as bundle, bundle.open("deno") as source, (folder / "deno.tmp").open("wb") as output:
                    shutil.copyfileobj(source, output)
                (folder / "deno.tmp").chmod(0o755)
                (folder / "deno.tmp").replace(folder / "deno")
        except (OSError, TransferError, urllib.error.URLError, zipfile.BadZipFile, KeyError) as problem:
            error = str(problem) if isinstance(problem, TransferError) else "Could not download the video tools. Check your internet connection."
        finally:
            scratch.unlink(missing_ok=True)
            (folder / "deno.tmp").unlink(missing_ok=True)
        self.check_tools()
        with self.lock:
            self.tool_info.update(installing=False, error=error)

    def run_ytdlp(self, arguments, timeout=90):
        tool = find_ytdlp(self.path)
        if not tool:
            raise Invalid("Video downloads need yt-dlp. Open Settings in Rah and choose Install under Video downloads.")
        try:
            result = subprocess.run([tool, *arguments], capture_output=True, text=True, timeout=timeout,
                                    env=tool_environment(self.path))
        except subprocess.TimeoutExpired as error:
            raise Invalid("The site took too long to answer. Try again.") from error
        if result.returncode:
            message = next((line[7:] for line in reversed(result.stderr.splitlines()) if line.startswith("ERROR: ")), "")
            raise Invalid(message[:300] or "yt-dlp could not read this page.")
        return result.stdout

    def cookie_file(self, folder, cookies):
        if not cookies:
            return None
        private_dir(folder)
        path = folder / "cookies.txt"
        lines = ["# Netscape HTTP Cookie File"]
        for item in cookies:
            domain = item["domain"] if item["host_only"] or item["domain"].startswith(".") else "." + item["domain"]
            lines.append("\t".join([
                domain, "FALSE" if item["host_only"] else "TRUE", item["path"],
                "TRUE" if item["secure"] else "FALSE", str(item["expires"]), item["name"], item["value"],
            ]))
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
        return path

    def probe(self, values):
        """List the qualities a page offers, the way IDM's "Download this video" panel does."""
        url = clean_url(values.get("url"))
        cookies = clean_cookies(values)
        headers = browser_headers(values)
        scratch = self.path / "probe" / uuid.uuid4().hex
        arguments = ["-J", "--no-playlist", "--no-warnings", "--no-progress"]
        if "Referer" in headers:
            arguments += ["--referer", headers["Referer"]]
        if "User-Agent" in headers:
            arguments += ["--user-agent", headers["User-Agent"]]
        try:
            if cookie_path := self.cookie_file(scratch, cookies):
                arguments += ["--cookies", str(cookie_path)]
            info = json.loads(self.run_ytdlp([*arguments, "--", url]))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if info.get("_type") == "playlist":
            entries = [entry for entry in info.get("entries") or [] if entry]
            if not entries:
                raise Invalid("No video was found on this page.")
            info = entries[0]
        formats = info.get("formats") or [info]
        merge = self.tool_info["ffmpeg"]

        def has(item, field):
            return item.get(field) not in (None, "none")

        def size(item):
            return int(item.get("filesize") or item.get("filesize_approx") or 0) if item else 0

        videos = [item for item in formats if has(item, "vcodec")]
        audios = [item for item in formats if not has(item, "vcodec") and has(item, "acodec")]
        best_audio = max(audios, key=lambda item: (item.get("abr") or 0, item.get("tbr") or 0), default=None)
        options = []
        heights = sorted({item["height"] for item in videos if isinstance(item.get("height"), int)}, reverse=True)
        for height in heights[:8]:
            candidates = [item for item in videos if item.get("height") == height]
            if not merge:
                candidates = [item for item in candidates if has(item, "acodec")]
                if not candidates:
                    continue
            best = max(candidates, key=lambda item: (has(item, "acodec") and not merge, item.get("tbr") or 0))
            complete = has(best, "acodec")
            fps = best.get("fps") or 0
            options.append({
                "id": f"video-{height}", "kind": "video",
                "label": f"{height}p" + (f" {round(fps)}fps" if fps and fps > 31 else ""),
                "detail": "MP4" if merge else (best.get("ext") or "video").upper(),
                "size": size(best) + (0 if complete else size(best_audio)),
                "format": (f"bestvideo[height<={height}]+bestaudio/best[height<={height}]" if merge
                           else f"best[height<={height}]"),
            })
        if not options and (videos or not audios):
            options.append({"id": "video-best", "kind": "video", "label": "Best available",
                            "detail": str(info.get("ext") or "video").upper(),
                            "size": size(max(formats, key=lambda item: item.get("tbr") or 0)),
                            "format": "bestvideo+bestaudio/best" if merge else "best"})
        if merge and (best_audio or not videos):
            options.append({"id": "audio-mp3", "kind": "audio", "label": "Audio only", "detail": "MP3",
                            "size": size(best_audio), "format": "bestaudio/best", "audio": "mp3"})
        if best_audio:
            options.append({"id": "audio-original", "kind": "audio", "label": "Audio only",
                            "detail": (best_audio.get("ext") or "original").upper(),
                            "size": size(best_audio), "format": "bestaudio/best"})
        if not options:
            raise Invalid("No downloadable video or audio was found on this page.")
        return {
            "title": str(info.get("title") or "video")[:300],
            "url": info.get("webpage_url") if isinstance(info.get("webpage_url"), str) and info["webpage_url"].startswith(("http://", "https://")) else url,
            "thumbnail": info.get("thumbnail") if isinstance(info.get("thumbnail"), str) and info["thumbnail"].startswith("https://") else "",
            "duration": int(info.get("duration") or 0),
            "site": str(info.get("extractor_key") or urllib.parse.urlsplit(url).netloc)[:60],
            "options": options, "merge": merge,
        }

    def add_media(self, values):
        url = clean_url(values.get("url"))
        selector = values.get("format")
        audio = values.get("audio", "")
        if not isinstance(selector, str) or not FORMAT_SELECTOR.fullmatch(selector) or audio not in ("", "mp3"):
            raise Invalid("Choose a quality from the list.")
        if audio and not self.tool_info["ffmpeg"]:
            raise Invalid("MP3 conversion needs ffmpeg. Install it with: sudo apt install ffmpeg")
        title = safe_name(clean_text(values.get("title"), 1024, "title") or "video")
        label = clean_text(values.get("label"), 80, "quality")
        cookies = clean_cookies(values)
        headers = browser_headers(values)
        scheduled = values.get("scheduled", 0)
        if type(scheduled) not in (int, float) or not 0 <= scheduled < 32_503_680_000:
            raise Invalid("Check the scheduled date and time.")
        key = uuid.uuid4().hex
        name = f"{title}.{'mp3' if audio else 'mp4'}"
        with self.lock:
            self.jobs[key] = {
                "id": key, "kind": "media", "url": url, "host": urllib.parse.urlsplit(url).netloc,
                "name": name, "path": "", "category": "Audio" if audio or selector.startswith("bestaudio") else "Video",
                "status": "paused" if values.get("paused") is True else "queued", "error": "",
                "scheduled": scheduled, "done": 0, "total": 0, "speed": 0, "checksum": "",
                "created": time.time(), "folder": str(self.destination), "format": selector, "audio": audio, "quality": label,
                "headers": headers, "cookies": cookies,
            }
            self.save()
        return 1

    def transfer_media(self, job, stop):
        tool = find_ytdlp(self.path)
        if not tool:
            raise TransferError("yt-dlp is not installed. Open Settings and choose Install under Video downloads.")
        folder = self.parts(job)
        private_dir(folder.parent)
        private_dir(folder)
        copy = f" ({job['copy']})" if job.get("copy") else ""
        quality = "" if job.get("audio") or job["category"] == "Audio" else "%(height& - {}p|)s"
        arguments = [
            tool, "--no-playlist", "--newline", "--no-colors", "--progress", "--continue", "--no-mtime", "--no-simulate",
            "-f", job["format"], "--paths", f"home:{self.folder(job)}", "--paths", f"temp:{folder}",
            "-o", f"%(title).150B{quality}{copy}.%(ext)s",
            "--progress-template",
            "download:RAH|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s",
            "--progress-template", "postprocess:RAHPP|%(progress.postprocessor)s",
            "--print", "after_move:RAHFILE|%(filepath)s",
        ]
        if job.get("audio") == "mp3":
            arguments += ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
        else:
            # Within the chosen resolution, prefer H.264 video and AAC audio: they play everywhere.
            arguments += ["-S", "res,fps,vcodec:h264,acodec:m4a"]
            if self.tool_info["ffmpeg"] and "+" in job["format"]:
                arguments += ["--merge-output-format", "mp4/mkv"]
        if rate := self.settings["rate"]:
            arguments += ["--limit-rate", f"{rate}K"]
        headers = job.get("headers") or {}
        if "Referer" in headers:
            arguments += ["--referer", headers["Referer"]]
        if "User-Agent" in headers:
            arguments += ["--user-agent", headers["User-Agent"]]
        if cookie_path := self.cookie_file(folder, job.get("cookies")):
            arguments += ["--cookies", str(cookie_path)]
        arguments += ["--", job["url"]]

        process = subprocess.Popen(
            arguments, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, errors="replace", bufsize=1, start_new_session=True, env=tool_environment(self.path),
        )

        def watch():
            stop.wait()
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)

        threading.Thread(target=watch, daemon=True).start()
        final_path, failures = [], []
        with process.stdout:
            self.read_media_output(job, process.stdout, lambda path: final_path.append(path), failures)
        process.wait()
        final = final_path[-1] if final_path else ""
        failure = failures[-1] if failures else ""
        if stop.is_set():
            raise Interrupted()
        if process.returncode or not final:
            raise TransferError((failure or "yt-dlp could not download this video.")[:300])
        target = Path(final)
        size = target.stat().st_size
        with self.lock:
            job.update(status="complete", error="", path=str(target), name=target.name,
                       category=self.category(target.name), done=size, total=size, speed=0, finished=time.time())
            job.pop("cookies", None)
            self.save()
        shutil.rmtree(folder, ignore_errors=True)

    def read_media_output(self, job, lines, finished, failures):
        for line in lines:
            line = line.rstrip()
            if line.startswith("RAH|"):
                fields = [int(float(value)) if re.fullmatch(r"\d+(\.\d+)?", value) else 0 for value in line.split("|")[1:5]]
                done, total, estimate, speed = fields + [0] * (4 - len(fields))
                with self.lock:
                    job.update(done=done, total=total or estimate, speed=speed)
                    job.pop("note", None)
            elif line.startswith("RAHFILE|"):
                finished(line[8:])
            elif line.startswith("RAHPP|"):
                step = line[6:]
                if step in {"Merger", "ExtractAudio", "VideoConvertor", "FFmpegFixupM3u8"}:
                    with self.lock:
                        job.update(note="Merging" if step == "Merger" else "Converting", speed=0)
            elif line.startswith("ERROR: "):
                failures.append(line[7:])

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
        server_version = f"Rah/{VERSION}"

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
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' https:; frame-ancestors 'none'; base-uri 'none'")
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
            assets = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css", "/icon.svg": "icon.svg"}
            if route not in assets:
                return self.reply_json(404, {"error": "Page not found."})
            path = ASSETS / assets[route]
            data = path.read_bytes()
            if route == "/":
                data = data.replace(b"{{LOCAL_TOKEN}}", token.encode())
            mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if path.suffix == ".svg":
                mime = "image/svg+xml"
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
                if self.path == "/api/media/probe":
                    return self.reply_json(200, {"media": manager.probe(payload)})
                if self.path == "/api/media/add":
                    return self.reply_json(200, {"added": manager.add_media(payload)})
                if self.path == "/api/choose-folder":
                    return self.reply_json(200, {"folder": manager.choose_folder()})
                if self.path == "/api/links":
                    return self.reply_json(200, manager.links(payload))
                if self.path == "/api/open":
                    manager.open(payload)
                    return self.reply_json(200, {"ok": True})
                if self.path == "/api/tools":
                    manager.tools(payload)
                    return self.reply_json(200, {"ok": True})
                if self.path == "/api/view":
                    manager.save_view(payload)
                    return self.reply_json(200, {"ok": True})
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

    Handler.token = token
    return Handler


@contextlib.contextmanager
def published_endpoint(profile, port, token, desktop):
    """Tell the browser helper (native messaging host) where this Rah instance listens."""
    path = profile / "endpoint.json"
    body = json.dumps({"port": port, "token": token, "pid": os.getpid(), "version": VERSION, "desktop": desktop}).encode()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(body)
    try:
        yield
    finally:
        with contextlib.suppress(OSError, ValueError):
            if json.loads(path.read_text()).get("pid") == os.getpid():
                path.unlink()


@contextlib.contextmanager
def local_session(profile, destination, port, desktop=False):
    with contextlib.closing(Manager(profile, destination)) as manager:
        handler = make_handler(manager, secrets.token_urlsafe(32))
        with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
            server.daemon_threads = False  # Finish pending requests before closing the manager.
            address = f"http://127.0.0.1:{server.server_port}/"
            with published_endpoint(profile, server.server_port, handler.token, desktop):
                yield manager, server, address


def main():
    default_profile = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rah"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=None,
                        help="Save to this folder for this session (default: the folder chosen in Settings)")
    parser.add_argument("--profile", type=Path, default=default_profile)
    parser.add_argument("--port", type=int, help="Local port (omit or use 0 for a free port)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--desktop", action="store_true", help="Open Rah in its own window")
    modes.add_argument("--browser", action="store_true", help="Open Rah in the default browser")
    modes.add_argument("--no-browser", action="store_true", help="Print the local address without opening a window")
    parser.add_argument("--hidden", action="store_true", help="With --desktop: start minimized (used at login)")
    args = parser.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    profile = args.profile.expanduser().resolve()
    desktop_mode = bool(args.desktop or (
        not (args.browser or args.no_browser or args.port is not None)
        and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    ))
    directory = args.directory.expanduser().resolve() if args.directory else None
    session = local_session(profile, directory, args.port or 0, desktop_mode)
    try:
        if desktop_mode:
            try:
                from desktop import run_desktop
            except (ImportError, ValueError):
                parser.exit(1, "Rah: Desktop mode requires python3-gi, gir1.2-gtk-3.0 and gir1.2-webkit2-4.1.\n")
            profile_key = None if profile == default_profile.expanduser().resolve() else profile
            return run_desktop(session, profile_key, start_hidden=args.hidden)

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
