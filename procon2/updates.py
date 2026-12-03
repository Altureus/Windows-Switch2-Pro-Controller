#!/usr/bin/env python3
r"""
updates.py -- "is there a newer release?" against the project's GitHub releases.

Standard library only. The one network call is an anonymous GET to GitHub's public
API; nothing about the user or their PC is sent beyond a generic User-Agent.
"""
import json
import re
import urllib.request

from version import REPO, __version__

API_URL = "https://api.github.com/repos/{repo}/releases/latest"


def parse_version(text):
    """'v1.2.3' / '1.2' / 'release-2.0.1-beta' -> (1, 2, 3). Unparseable -> ()."""
    m = re.search(r"(\d+(?:\.\d+)*)", str(text or ""))
    if not m:
        return ()
    return tuple(int(p) for p in m.group(1).split("."))


def is_newer(latest, current=__version__):
    a, b = parse_version(latest), parse_version(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def fetch_latest(repo=REPO, timeout=6.0, opener=urllib.request.urlopen):
    """Return {'tag', 'url', 'name'} for the latest release. Raises on any failure."""
    req = urllib.request.Request(
        API_URL.format(repo=repo),
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": "Switch2ProBridge/" + __version__})
    with opener(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return {"tag": data.get("tag_name") or "",
            "url": data.get("html_url") or "",
            "name": data.get("name") or ""}


def check(current=__version__, **kw):
    """-> ('update', info) | ('current', info) | ('error', message)."""
    try:
        info = fetch_latest(**kw)
    except Exception as e:
        return ("error", f"{type(e).__name__}: {e}")
    if not info["tag"]:
        return ("error", "no published release found")
    return ("update" if is_newer(info["tag"], current) else "current", info)
