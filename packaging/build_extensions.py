#!/usr/bin/env python3
"""Build Rah's browser extensions and browser registration files into a package staging folder.

Usage: build_extensions.py <project-dir> <stage-dir> <output-dir> <version>

Chrome / Chromium: a signed .crx plus "external extension" files, which make Chrome on Linux
install it automatically. Firefox: a .zip to have Mozilla sign, and the signed .xpi when present.
Both browsers get a native messaging manifest pointing at Rah's browser helper.
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

HOST_NAME = "org.rahdownloadmanager.host"
HOST_PATH = "/usr/lib/rah-download-manager/native_host.py"
SHARE = "/usr/share/rah-download-manager"
FIREFOX_ID = "rah@rahdownloadmanager.org"
SOURCE_FILES = [
    "background.js", "common.js", "content.js", "media.js", "ui.css",
    "popup.html", "popup.js", "chooser.html", "chooser.js", "links.html", "links.js",
    "options.html", "options.js",
]


def put(stage, path, content, mode=0o644):
    target = stage / path.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, (dict, list)):
        content = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    target.write_text(content, encoding="utf-8")
    target.chmod(mode)
    return target


def copy_tree(source, target, manifest):
    target.mkdir(parents=True)
    for name in SOURCE_FILES:
        shutil.copy2(source / name, target / name)
    shutil.copytree(source / "icons", target / "icons")
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def zip_tree(folder, output):
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                info = zipfile.ZipInfo(str(path.relative_to(folder)), date_time=(2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, path.read_bytes())


def signed_xpi(path, version):
    """True for a Mozilla-signed XPI of this version."""
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            manifest = json.loads(archive.read("manifest.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return False
    return "META-INF/mozilla.rsa" in names and manifest.get("version") == version


def main(project, stage, output, version):
    project, stage, output = Path(project), Path(stage), Path(output)
    source = project / "extension"
    sys.path.insert(0, str(project / "packaging"))
    import make_crx

    chrome_manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    firefox_manifest = json.loads((source / "manifest.firefox.json").read_text(encoding="utf-8"))
    for manifest in (chrome_manifest, firefox_manifest):
        if manifest["version"] != version:
            sys.exit(f"Extension version {manifest['version']} does not match package version {version}.")

    key = project / "packaging" / "keys" / "chrome-extension.pem"
    if not key.is_file():
        sys.exit(f"Missing {key}. It signs the Chrome extension; without the same key the extension ID changes.")

    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        # Chrome and Chromium
        chrome_dir = scratch / "chrome"
        copy_tree(source, chrome_dir, chrome_manifest)
        crx = stage / SHARE.lstrip("/") / "chrome" / "rah.crx"
        crx.parent.mkdir(parents=True, exist_ok=True)
        der = make_crx.public_key(str(key))
        extension_id = make_crx.extension_id(der)
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            make_crx.main(str(chrome_dir), str(key), str(crx))
        crx.chmod(0o644)
        shutil.copytree(chrome_dir, crx.parent / "unpacked")  # For "Load unpacked" if needed.
        external = {"external_crx": f"{SHARE}/chrome/rah.crx", "external_version": version}
        for folder in ("/usr/share/google-chrome/extensions", "/usr/share/chromium/extensions"):
            put(stage, f"{folder}/{extension_id}.json", external)
        chrome_host = {
            "name": HOST_NAME, "description": "Rah Download Manager browser helper",
            "path": HOST_PATH, "type": "stdio", "allowed_origins": [f"chrome-extension://{extension_id}/"],
        }
        for folder in ("/etc/opt/chrome/native-messaging-hosts", "/etc/chromium/native-messaging-hosts"):
            put(stage, f"{folder}/{HOST_NAME}.json", chrome_host)

        # Firefox
        firefox_dir = scratch / "firefox"
        copy_tree(source, firefox_dir, firefox_manifest)
        upload = output / f"rah-firefox-{version}.zip"
        zip_tree(firefox_dir, upload)
        firefox_share = stage / SHARE.lstrip("/") / "firefox"
        firefox_share.mkdir(parents=True, exist_ok=True)
        signed = project / "packaging" / "firefox" / "rah-firefox-signed.xpi"
        if signed_xpi(signed, version):
            shutil.copy2(signed, firefox_share / "rah.xpi")
            state = "signed"
        else:
            shutil.copy2(upload, firefox_share / "rah-unsigned.xpi")
            state = "unsigned"
        put(stage, f"/usr/lib/mozilla/native-messaging-hosts/{HOST_NAME}.json", {
            "name": HOST_NAME, "description": "Rah Download Manager browser helper",
            "path": HOST_PATH, "type": "stdio", "allowed_extensions": [FIREFOX_ID],
        })
    print(f"Chrome extension ID: {extension_id}")
    print(f"Firefox add-on: {state}" + ("" if state == "signed" else f" — have Mozilla sign {upload.name} (see packaging/FIREFOX-SIGNING.md)"))


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
