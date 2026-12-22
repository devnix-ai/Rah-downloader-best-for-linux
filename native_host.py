#!/usr/bin/python3
"""Rah's native messaging host: the bridge between the browser extension and the Rah app.

Chrome, Chromium and Firefox start this program when the Rah extension sends a message.
Each message is a 32-bit length followed by JSON on stdin; the reply goes to stdout the same way.
The host finds the running Rah app through the endpoint file it publishes in its profile,
starts Rah when it is not running, and forwards the request to Rah's local API.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "0.4.5"
PROFILE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "rah"
ENDPOINT = PROFILE / "endpoint.json"
LAUNCHER = shutil.which("rah-download-manager") or "/usr/bin/rah-download-manager"
ROUTES = {"add": "/api/add", "probe": "/api/media/probe", "media": "/api/media/add"}
MESSAGE_LIMIT = 8 * 1024 * 1024


def read_message(stream):
    header = stream.read(4)
    if len(header) < 4:
        return None
    (length,) = struct.unpack("=I", header)
    if length > MESSAGE_LIMIT:
        raise ValueError("Message too large.")
    return json.loads(stream.read(length).decode("utf-8"))


def write_message(stream, value):
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("=I", len(body)) + body)
    stream.flush()


def endpoint_data():
    try:
        data = json.loads(ENDPOINT.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def endpoint():
    data = endpoint_data()
    try:
        return int(data["port"]), str(data["token"])
    except (KeyError, TypeError, ValueError):
        return None


def call(target, path, payload=None, timeout=10):
    port, token = target
    base = f"http://127.0.0.1:{port}"
    if payload is None:
        request = urllib.request.Request(base + path)
    else:
        request = urllib.request.Request(
            base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base, "X-Rah-Token": token},
        )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            message = json.load(error).get("error")
        except ValueError:
            message = None
        raise RuntimeError(message or f"Rah answered with HTTP {error.code}.") from error


def running():
    target = endpoint()
    if not target:
        return None
    try:
        call(target, "/api/state", timeout=3)
        return target
    except (OSError, RuntimeError, ValueError):
        return None


def launch():
    subprocess.Popen(
        [LAUNCHER, "--desktop"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, close_fds=True,
    )


def bring_forward():
    """Show Rah's window. A second launch only brings the running window to the front, so skip it
    when Rah runs in a web browser instead of its own window."""
    if endpoint_data().get("desktop") is False and running():
        return
    try:
        launch()
    except OSError:
        pass


def ensure_running(wait=20):
    if target := running():
        return target
    launch()
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.3)
        if target := running():
            return target
    raise RuntimeError("Rah did not start. Open Rah Download Manager from the applications menu.")


def handle(message):
    if not isinstance(message, dict):
        raise ValueError("Invalid message.")
    action = message.get("action")
    if action == "status":
        target = running()
        if not target:
            return {"running": False, "version": VERSION}
        state = call(target, "/api/state", timeout=3)
        return {"running": True, "version": state.get("version", ""), "tools": state.get("tools", {})}
    if action == "show":
        if endpoint_data().get("desktop") is False and running():
            raise RuntimeError("Rah is running in a web browser tab. Switch to that tab to see it.")
        launch()  # A second launch brings the existing Rah window to the front.
        return {"ok": True}
    if action in ROUTES:
        payload = message.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("Invalid request.")
        target = ensure_running()
        timeout = 120 if action == "probe" else 15
        result = call(target, ROUTES[action], payload, timeout=timeout)
        if action != "probe" and message.get("show") is True:
            bring_forward()  # The download is already in Rah; showing the window is optional.
        return result
    raise ValueError("Unknown request.")


def main():
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    while True:
        try:
            message = read_message(stdin)
        except (ValueError, UnicodeDecodeError):
            write_message(stdout, {"error": "Invalid message."})
            return 1
        if message is None:
            return 0
        try:
            reply = handle(message)
        except (RuntimeError, ValueError) as error:
            reply = {"error": str(error)}
        except OSError:
            reply = {"error": "Could not reach Rah. Open Rah Download Manager and try again."}
        write_message(stdout, reply)


if __name__ == "__main__":
    sys.exit(main())
