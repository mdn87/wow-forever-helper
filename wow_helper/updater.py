"""Desktop companion updates from the project's public GitHub Releases.

Checking may run on its own (at most once per 12 hours at startup, when the player leaves that on).
Downloading and installing happen only after an explicit player click. Nothing here prints, opens
windows, or retries on its own; every failure is an ``UpdateError`` with fixed, path-free text.

Facts this module relies on (checked 2026-12-10):
- ``GET /repos/{owner}/{repo}/releases/latest`` returns the newest non-draft, non-prerelease
  release with ``tag_name``, ``html_url``, ``body`` and ``assets[].name``/``browser_download_url``/``size``
  (https://docs.github.com/en/rest/releases/releases#get-the-latest-release). No token is sent.
- ``browser_download_url`` lives on github.com and answers with a 302 to a signed URL on
  release-assets.githubusercontent.com (observed on this repo's v0.1.7 assets; older releases used
  objects.githubusercontent.com), so redirects are allowed to those hosts only, over https only.
- Inno Setup 6 command line: /SILENT shows only the progress window, /SUPPRESSMSGBOXES needs /SILENT,
  /NORESTART prevents a reboot, /CLOSEAPPLICATIONS and /RESTARTAPPLICATIONS drive the Restart
  Manager (https://jrsoftware.org/ishelp/topic_setupcmdline.htm). Restart Manager only restarts apps
  that call RegisterApplicationRestart, which this app does not, so the installer's own
  ``/WFHRELAUNCH=1`` [Run] entry starts the new version instead (see packaging/installer.iss).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from . import runtime_paths

REPO = "mdn87/wow-forever-helper"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE_PREFIX = f"https://github.com/{REPO}/releases/"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
USER_AGENT = "wow-forever-helper-updater"

ASSET_HOSTS = frozenset({"github.com", "objects.githubusercontent.com"})
# Hosts a download may be redirected to. release-assets.githubusercontent.com is where github.com
# release downloads redirect today; it never appears as an asset URL in the release JSON.
REDIRECT_HOSTS = ASSET_HOSTS | {"release-assets.githubusercontent.com"}

SUMS_NAME = "SHA256SUMS.txt"
SETUP_PATTERN = re.compile(r"WoWCompanion-Setup-v([0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6})\.exe")
JSON_LIMIT = 1024 * 1024
SUMS_LIMIT = 64 * 1024
SETUP_LIMIT = 300 * 1024 * 1024
NOTES_LIMIT = 1500
CHUNK = 1024 * 1024
STARTUP_INTERVAL = 12 * 60 * 60

INSTALLER_ARGS = (
    "/SILENT",
    "/SUPPRESSMSGBOXES",
    "/NORESTART",
    "/CLOSEAPPLICATIONS",
    "/RESTARTAPPLICATIONS",
    "/WFHRELAUNCH=1",
)

UP_TO_DATE = "up_to_date"
AVAILABLE = "available"
UNAVAILABLE = "unavailable"
SOURCE_CHECKOUT = "source_checkout"

MSG_OFFLINE = "Could not reach GitHub to check for updates."
MSG_RATE_LIMITED = "GitHub is limiting update checks right now. Try again later."
MSG_BAD_RELEASE = "The latest release could not be read."
MSG_NO_INSTALLER = "The latest release has no installer yet."
MSG_BAD_VERSION = "This copy's version number could not be read."
MSG_SOURCE = "Updates are only checked in the installed app."
MSG_NOT_AVAILABLE = "There is no update to download."
MSG_DOWNLOAD_FAILED = "The download failed. Check your connection and try again."
MSG_TOO_LARGE = "The download was larger than expected, so it was stopped and deleted."
MSG_NO_SUM = "The published checksum list does not include this installer."
MSG_MISMATCH = "The download did not match its published checksum, so it was deleted."
MSG_SAVE_FAILED = "The installer could not be saved."
MSG_NO_FILE = "The downloaded installer was not found."
MSG_LAUNCH_FAILED = "The installer could not be started."
MSG_BAD_PREF = "That update setting is not recognised."

PREF_DEFAULTS = {"check_at_startup": True, "skipped_version": None, "last_checked": 0.0}


class UpdateError(Exception):
    """An update step failed; the message is fixed, path-free text fit to show the player."""


@dataclass(frozen=True)
class UpdateInfo:
    status: str
    current: str = ""
    latest: str = ""
    page_url: str = ""
    setup_name: str = ""
    setup_url: str = ""
    setup_size: int = 0
    sums_url: str = ""
    notes: str = ""
    message: str = ""


def parse_version(text) -> tuple[int, ...] | None:
    """Parse ``v0.1.8`` or ``0.1.8`` into ``(0, 1, 8)``; anything else gives None."""
    if not isinstance(text, str):
        return None
    match = re.fullmatch(r"v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})", text.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def updates_dir() -> Path:
    """Where downloaded installers and update settings live (ignored local runtime data)."""
    return runtime_paths.runtime_root() / "updates"


def prefs_path() -> Path:
    return updates_dir() / "updates.json"


# ---------------------------------------------------------------- network


def _host_allowed(url: str, hosts) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return (parts.scheme == "https" and (parts.hostname or "") in hosts
            and parts.port is None and not parts.username and not parts.password)


class _RedirectGuard(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to https GitHub download hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _host_allowed(newurl, REDIRECT_HOSTS):
            raise urllib.error.HTTPError(newurl, code, "redirect refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_fetch(url: str, timeout: float):
    accept = "application/vnd.github+json" if url == LATEST_URL else "application/octet-stream"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    opener = urllib.request.build_opener(_RedirectGuard())
    return opener.open(request, timeout=timeout)


def _open(fetch, url: str, timeout: float):
    if not _host_allowed(url, REDIRECT_HOSTS | {"api.github.com"}):
        raise UpdateError(MSG_DOWNLOAD_FAILED)
    return (fetch or _default_fetch)(url, timeout)


def _close(response) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _read_bounded(response, limit: int) -> bytes:
    """Read at most ``limit`` bytes; more than that is an error, not a truncation."""
    data = bytearray()
    while True:
        chunk = response.read(min(CHUNK, limit + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
        if len(data) > limit:
            raise UpdateError(MSG_TOO_LARGE)


# ---------------------------------------------------------------- check


def clean_notes(body) -> str:
    """Release notes as plain short text: no control characters or HTML comments, capped."""
    if not isinstance(body, str):
        return ""
    text = re.sub(r"<!--.*?-->", "", body.replace("\r\n", "\n").replace("\r", "\n"), flags=re.S)
    text = "".join(ch for ch in text if ch in "\n\t" or ch.isprintable())
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > NOTES_LIMIT:
        text = text[:NOTES_LIMIT - 1].rstrip() + "…"
    return text


def _asset_url_ok(url, name: str, *, expected_tag: str | None = None, expected_version: tuple | None = None) -> bool:
    """A github.com asset URL must be exactly ``DOWNLOAD_PREFIX<tag>/<name>`` for the expected
    release version tag of this repository: no dot segments, %-escapes, query or fragment."""
    if not isinstance(url, str) or not _host_allowed(url, ASSET_HOSTS):
        return False
    parts = urllib.parse.urlsplit(url)
    if parts.hostname != "github.com":
        return True
    if not url.startswith(DOWNLOAD_PREFIX) or parts.query or parts.fragment or "%" in url:
        return False
    tag, sep, file_name = url[len(DOWNLOAD_PREFIX):].partition("/")
    parsed = parse_version(tag)
    if not (bool(sep) and parsed is not None and tag == tag.strip() and file_name == name):
        return False
    if expected_version is not None and parsed != expected_version:
        return False
    if expected_tag is not None and tag != expected_tag.strip():
        return False
    return True


def _unavailable(current: str, message: str) -> UpdateInfo:
    return UpdateInfo(status=UNAVAILABLE, current=current, message=message)


def read_release(data: dict, current: str) -> UpdateInfo:
    """Turn a parsed ``releases/latest`` payload into an UpdateInfo, refusing anything odd."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return _unavailable(current, MSG_BAD_RELEASE)
    latest = parse_version(data.get("tag_name"))
    page_url = data.get("html_url")
    if latest is None or not isinstance(page_url, str) or not page_url.startswith(RELEASES_PAGE_PREFIX):
        return _unavailable(current, MSG_BAD_RELEASE)
    if not _host_allowed(page_url, {"github.com"}):
        return _unavailable(current, MSG_BAD_RELEASE)
    installed = parse_version(current)
    if installed is None:
        return _unavailable(current, MSG_BAD_VERSION)
    latest_text = ".".join(str(part) for part in latest)
    if latest <= installed:
        return UpdateInfo(status=UP_TO_DATE, current=current, latest=latest_text, page_url=page_url)
    setup_name = f"WoWCompanion-Setup-v{latest_text}.exe"
    setup = sums = None
    assets = data.get("assets")
    for asset in assets if isinstance(assets, list) else []:
        if not isinstance(asset, dict):
            continue
        if asset.get("name") == setup_name:
            setup = asset
        elif asset.get("name") == SUMS_NAME:
            sums = asset
    if setup is None or sums is None:
        return _unavailable(current, MSG_NO_INSTALLER)
    setup_url, sums_url = setup.get("browser_download_url"), sums.get("browser_download_url")
    release_tag = str(data.get("tag_name") or "").strip()
    if (
        not _asset_url_ok(setup_url, setup_name, expected_tag=release_tag, expected_version=latest)
        or not _asset_url_ok(sums_url, SUMS_NAME, expected_tag=release_tag, expected_version=latest)
    ):
        return _unavailable(current, MSG_BAD_RELEASE)
    size = setup.get("size")
    size = size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else 0
    if size > SETUP_LIMIT:
        return _unavailable(current, MSG_BAD_RELEASE)
    return UpdateInfo(
        status=AVAILABLE, current=current, latest=latest_text, page_url=page_url,
        setup_name=setup_name, setup_url=setup_url, setup_size=size, sums_url=sums_url,
        notes=clean_notes(data.get("body")),
    )


def _rate_limited(exc) -> bool:
    """GitHub answers 429, or 403 with ``x-ratelimit-remaining: 0``, when unauthenticated requests
    are over the limit: https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api"""
    if exc.code == 429:
        return True
    headers = getattr(exc, "headers", None)
    remaining = headers.get("x-ratelimit-remaining") if headers is not None else None
    return exc.code == 403 and str(remaining).strip() == "0"


def check(current: str, *, fetch=None, timeout: float = 10, frozen: bool | None = None) -> UpdateInfo:
    """Ask GitHub for the latest release. Never raises: failures come back as ``unavailable``.

    ``fetch(url, timeout)`` returns a readable response (tests pass a fake). A source checkout
    returns ``source_checkout`` without touching the network. ``frozen`` None asks
    ``runtime_paths.is_frozen()``; the app's tests pass it so they never change the process state.
    """
    if not (runtime_paths.is_frozen() if frozen is None else frozen):
        return UpdateInfo(status=SOURCE_CHECKOUT, current=current, message=MSG_SOURCE)
    if parse_version(current) is None:
        return _unavailable(current, MSG_BAD_VERSION)
    try:
        response = _open(fetch, LATEST_URL, timeout)
        try:
            raw = _read_bounded(response, JSON_LIMIT)
        finally:
            _close(response)
    except UpdateError as exc:
        return _unavailable(current, MSG_BAD_RELEASE if str(exc) == MSG_TOO_LARGE else MSG_OFFLINE)
    except urllib.error.HTTPError as exc:
        return _unavailable(current, MSG_RATE_LIMITED if _rate_limited(exc) else MSG_OFFLINE)
    except (OSError, ValueError, http.client.HTTPException):
        return _unavailable(current, MSG_OFFLINE)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return _unavailable(current, MSG_BAD_RELEASE)
    return read_release(data, current)


# ---------------------------------------------------------------- download


def _expected_digest(sums_text: str, name: str) -> str | None:
    for line in sums_text.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line.strip())
        if match and match.group(2).strip() == name:
            return match.group(1).lower()
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _remove_older(dest_dir: Path, keep: Path) -> None:
    for pattern in ("WoWCompanion-Setup-*.exe", "WoWCompanion-Setup-*.exe.part"):
        for old in dest_dir.glob(pattern):
            if old.name != keep.name and old.is_file():
                _unlink(old)


def download(info: UpdateInfo, dest_dir, *, fetch=None, progress=None, timeout: float = 30) -> Path:
    """Download and verify the installer named in ``info`` into ``dest_dir``; return its path.

    Only the newest installer is kept in ``dest_dir``. ``progress(done_bytes, total_bytes)`` is
    called as data arrives (total is 0 when unknown), on the calling thread: run this in the worker
    and hand progress to Tk with ``root.after``. Runs only after an explicit player click.
    """
    if (info.status != AVAILABLE or not SETUP_PATTERN.fullmatch(info.setup_name or "")
            or not _asset_url_ok(info.setup_url, info.setup_name)
            or not _asset_url_ok(info.sums_url, SUMS_NAME)):
        raise UpdateError(MSG_NOT_AVAILABLE)
    dest_dir = Path(dest_dir)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise UpdateError(MSG_SAVE_FAILED) from None

    try:
        response = _open(fetch, info.sums_url, timeout)
        try:
            sums_raw = _read_bounded(response, SUMS_LIMIT)
        finally:
            _close(response)
    except UpdateError as exc:
        raise UpdateError(MSG_NO_SUM if str(exc) == MSG_TOO_LARGE else MSG_DOWNLOAD_FAILED) from None
    except (OSError, ValueError, http.client.HTTPException):
        raise UpdateError(MSG_DOWNLOAD_FAILED) from None
    expected = _expected_digest(sums_raw.decode("utf-8", errors="replace"), info.setup_name)
    if expected is None:
        raise UpdateError(MSG_NO_SUM)

    final = dest_dir / info.setup_name
    if final.is_file():
        try:
            if _sha256(final) == expected:
                _remove_older(dest_dir, final)
                return final
        except OSError:
            pass
        _unlink(final)

    part = dest_dir / (info.setup_name + ".part")
    digest = hashlib.sha256()
    done = 0
    try:
        response = _open(fetch, info.setup_url, timeout)
        try:
            with part.open("wb") as handle:
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > SETUP_LIMIT:
                        raise UpdateError(MSG_TOO_LARGE)
                    digest.update(chunk)
                    handle.write(chunk)
                    if progress is not None:
                        progress(done, info.setup_size)
        finally:
            _close(response)
    except UpdateError:
        _unlink(part)
        raise
    except (OSError, ValueError, http.client.HTTPException):
        _unlink(part)
        raise UpdateError(MSG_DOWNLOAD_FAILED) from None

    # Check the stream and the bytes on disk: what is renamed and later started must be exactly what
    # was verified, even if something else wrote to the .part file while it was open.
    try:
        on_disk = _sha256(part)
    except OSError:
        on_disk = None
    if digest.hexdigest() != expected or on_disk != expected:
        _unlink(part)
        raise UpdateError(MSG_MISMATCH)
    try:
        os.replace(part, final)
    except OSError:
        _unlink(part)
        raise UpdateError(MSG_SAVE_FAILED) from None
    _remove_older(dest_dir, final)
    return final


# ---------------------------------------------------------------- install


def installer_command(path) -> list[str]:
    return [str(Path(path)), *INSTALLER_ARGS]


def launch_installer(path, *, popen=None) -> None:
    """Start the downloaded installer detached; the caller then quits the app.

    Flags: the installer is a GUI program that shows its own progress window, so
    CREATE_NO_WINDOW (a console-only flag) is not used. DETACHED_PROCESS keeps it from attaching
    to any console this process may have, and CREATE_NEW_PROCESS_GROUP keeps it out of our
    process group, so it keeps running after the companion exits. close_fds and DEVNULL handles
    make sure it inherits no handles that would hold our files open while it replaces them.
    """
    path = Path(path)
    if not SETUP_PATTERN.fullmatch(path.name) or not path.is_file():
        raise UpdateError(MSG_NO_FILE)
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
    try:
        (popen or subprocess.Popen)(
            installer_command(path),
            cwd=str(path.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    except (OSError, ValueError):
        raise UpdateError(MSG_LAUNCH_FAILED) from None


# ---------------------------------------------------------------- settings


def _clean_prefs(raw) -> dict:
    prefs = dict(PREF_DEFAULTS)
    if not isinstance(raw, dict):
        return prefs
    if isinstance(raw.get("check_at_startup"), bool):
        prefs["check_at_startup"] = raw["check_at_startup"]
    skipped = raw.get("skipped_version")
    if isinstance(skipped, str) and parse_version(skipped) is not None:
        prefs["skipped_version"] = skipped.strip().lstrip("v")
    last = raw.get("last_checked")
    if isinstance(last, (int, float)) and not isinstance(last, bool) and last >= 0:
        prefs["last_checked"] = float(last)
    return prefs


def load_prefs(path) -> dict:
    """Read update settings; a missing or damaged file gives the defaults."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raw = None
    return _clean_prefs(raw)


def _pref_value(key: str, value):
    """Validate one setting value, or raise UpdateError."""
    if key == "check_at_startup" and isinstance(value, bool):
        return value
    if key == "skipped_version":
        if value is None:
            return None
        if isinstance(value, str) and parse_version(value) is not None:
            return value.strip().lstrip("v")
    if (key == "last_checked" and isinstance(value, (int, float)) and not isinstance(value, bool)
            and value >= 0):
        return float(value)
    raise UpdateError(MSG_BAD_PREF)


def save_prefs(path, **values) -> dict:
    """Update the named settings (``check_at_startup``, ``skipped_version``, ``last_checked``)."""
    if set(values) - set(PREF_DEFAULTS):
        raise UpdateError(MSG_BAD_PREF)
    prefs = load_prefs(path)
    for key, value in values.items():
        prefs[key] = _pref_value(key, value)
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(prefs, indent=2), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        _unlink(temp)
        raise UpdateError(MSG_SAVE_FAILED) from None
    return prefs


def startup_check_due(prefs: dict, now: float | None = None) -> bool:
    """True when the player allows startup checks and the last one was 12 hours ago or more."""
    if not prefs.get("check_at_startup", True):
        return False
    now = time.time() if now is None else now
    elapsed = now - float(prefs.get("last_checked") or 0.0)
    return elapsed < 0 or elapsed >= STARTUP_INTERVAL


def is_skipped(info: UpdateInfo, prefs: dict) -> bool:
    """True when the player chose to skip exactly this available version."""
    return info.status == AVAILABLE and bool(info.latest) and prefs.get("skipped_version") == info.latest
