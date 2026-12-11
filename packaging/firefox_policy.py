#!/usr/bin/python3
"""Add or remove Rah's entry in Firefox's system policies, keeping every other policy as it is.

Usage: firefox_policy.py install|remove
Firefox installs force-installed extensions from ExtensionSettings; the XPI must be signed by Mozilla.
"""
import json
import os
import sys
from pathlib import Path

ADDON_ID = "rah@rahdownloadmanager.org"
XPI = "/usr/share/rah-download-manager/firefox/rah.xpi"
POLICY_FILES = [Path("/etc/firefox/policies/policies.json")]
# Some Firefox builds read the policy next to the program instead; update it there only if it exists.
POLICY_FILES += [Path(p) for p in ("/usr/lib/firefox/distribution/policies.json",) if Path(p).is_file()]


def load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None  # Leave a file we cannot read untouched.


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".rah-tmp")
    scratch.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(scratch, 0o644)
    scratch.replace(path)


def install(path):
    data = load(path)
    if data is None:
        return
    settings = data.setdefault("policies", {}).setdefault("ExtensionSettings", {})
    settings[ADDON_ID] = {"installation_mode": "normal_installed", "install_url": f"file://{XPI}"}
    save(path, data)


def remove(path):
    data = load(path)
    if not data:
        return
    settings = data.get("policies", {}).get("ExtensionSettings", {})
    if settings.pop(ADDON_ID, None) is None:
        return
    if not settings:
        data["policies"].pop("ExtensionSettings")
    if not data["policies"] and set(data) == {"policies"}:
        path.unlink()
    else:
        save(path, data)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"install", "remove"}:
        sys.exit(__doc__)
    for policy in POLICY_FILES:
        (install if sys.argv[1] == "install" else remove)(policy)
