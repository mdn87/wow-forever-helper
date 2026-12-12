"""In-app updater. Every network call goes to a fake fetch; release payloads are synthetic."""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error

import pytest

from wow_helper import updater
from wow_helper.updater import (
    AVAILABLE, SOURCE_CHECKOUT, UNAVAILABLE, UP_TO_DATE, UpdateError, UpdateInfo, check, download,
    launch_installer, load_prefs, parse_version, save_prefs, startup_check_due,
)

PAGE = "https://github.com/mdn87/wow-forever-helper/releases/tag/v0.1.8"
DL = "https://github.com/mdn87/wow-forever-helper/releases/download/v0.1.8/"
SETUP = "WoWCompanion-Setup-v0.1.8.exe"
PAYLOAD = b"synthetic installer bytes " * 100


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)


def release(**overrides):
    data = {
        "tag_name": "v0.1.8",
        "html_url": PAGE,
        "draft": False,
        "prerelease": False,
        "body": "Synthetic notes.\r\n\r\n\r\n\r\n- Fixed a thing.<!-- hidden -->\x07",
        "assets": [
            {"name": SETUP, "size": len(PAYLOAD), "browser_download_url": DL + SETUP},
            {"name": "WoWCompanion-win64-v0.1.8.zip", "size": 10, "browser_download_url": DL + "x.zip"},
            {"name": "SHA256SUMS.txt", "size": 200, "browser_download_url": DL + "SHA256SUMS.txt"},
        ],
    }
    data.update(overrides)
    return data


class Fetch:
    """Answers URLs from a table and records what was asked for."""

    def __init__(self, table):
        self.table = table
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append(url)
        value = self.table[url]
        if isinstance(value, Exception):
            raise value
        return io.BytesIO(value)


def json_fetch(data):
    return Fetch({updater.LATEST_URL: json.dumps(data).encode()})


def sums_for(payload, name=SETUP):
    return f"{hashlib.sha256(payload).hexdigest()}  {name}\n{'0' * 64}  other.zip\n".encode()


def available_info():
    return UpdateInfo(status=AVAILABLE, current="0.1.7", latest="0.1.8", page_url=PAGE,
                      setup_name=SETUP, setup_url=DL + SETUP, setup_size=len(PAYLOAD),
                      sums_url=DL + "SHA256SUMS.txt")


def assert_path_free(message, tmp_path):
    assert str(tmp_path) not in message
    assert "\\" not in message and "/" not in message


# ---------------------------------------------------------------- versions


def test_parse_version_accepts_plain_and_v_prefixed():
    assert parse_version("v0.1.8") == (0, 1, 8)
    assert parse_version("0.1.8") == (0, 1, 8)
    assert parse_version(" 1.20.3 ") == (1, 20, 3)
    assert parse_version("v0.1.10") > parse_version("0.1.9")


@pytest.mark.parametrize("text", ["", "0.1", "0.1.8.1", "V0.1.8", "v0.1.8-beta", "0.1.x", "vv0.1.8",
                                  "addon-v0.1.8", None, 18, "0.1.8\n1", "0.1.\u0663"])
def test_parse_version_rejects_anything_else(text):
    assert parse_version(text) is None


# ---------------------------------------------------------------- check


def test_source_checkout_never_touches_the_network(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)

    def explode(url, timeout):
        raise AssertionError("network used")

    info = check("0.1.7", fetch=explode)
    assert info.status == SOURCE_CHECKOUT


def test_newer_release_is_available(frozen):
    fetch = json_fetch(release())
    info = check("0.1.7", fetch=fetch)
    assert fetch.calls == [updater.LATEST_URL]
    assert info.status == AVAILABLE
    assert info.latest == "0.1.8"
    assert info.page_url == PAGE
    assert info.setup_name == SETUP
    assert info.setup_url == DL + SETUP
    assert info.sums_url == DL + "SHA256SUMS.txt"
    assert info.setup_size == len(PAYLOAD)
    assert info.notes == "Synthetic notes.\n\n- Fixed a thing."


def test_same_or_older_release_is_up_to_date(frozen):
    assert check("0.1.8", fetch=json_fetch(release())).status == UP_TO_DATE
    assert check("v0.2.0", fetch=json_fetch(release())).status == UP_TO_DATE


def test_notes_are_capped(frozen):
    info = check("0.1.7", fetch=json_fetch(release(body="word " * 1000)))
    assert len(info.notes) == updater.NOTES_LIMIT
    assert info.notes.endswith("…")


@pytest.mark.parametrize("page", [
    "https://github.com/someone-else/wow-forever-helper/releases/tag/v0.1.8",
    "http://github.com/mdn87/wow-forever-helper/releases/tag/v0.1.8",
    "https://github.com.example.com/mdn87/wow-forever-helper/releases/tag/v0.1.8",
    "https://github.com/mdn87/wow-forever-helper/pulls",
    None,
])
def test_odd_release_page_is_refused(frozen, page):
    info = check("0.1.7", fetch=json_fetch(release(html_url=page)))
    assert info.status == UNAVAILABLE
    assert info.setup_url == ""


@pytest.mark.parametrize("url", [
    "https://evil.example.com/" + SETUP,
    "http://github.com/mdn87/wow-forever-helper/releases/download/v0.1.8/" + SETUP,
    "https://github.com/someone-else/repo/releases/download/v0.1.8/" + SETUP,
    "https://objects.githubusercontent.com.example.net/" + SETUP,
    "https://user" + "@" + "github.com/mdn87/wow-forever-helper/releases/download/v0.1.8/" + SETUP,  # userinfo; split so the leak check does not read it as an email
    "https://github.com:8443/mdn87/wow-forever-helper/releases/download/v0.1.8/" + SETUP,
])
def test_foreign_asset_hosts_are_refused(frozen, url):
    data = release()
    data["assets"][0]["browser_download_url"] = url
    info = check("0.1.7", fetch=json_fetch(data))
    assert info.status == UNAVAILABLE


@pytest.mark.parametrize("url", [
    DL + "../../../../someone-else/repo/releases/download/v0.1.8/" + SETUP,
    DL.replace("/v0.1.8/", "/v0.1.8/%2e%2e/") + SETUP,
    DL + "%2e%2e/" + SETUP,
    DL + SETUP + "?redirect=https://example.com/x.exe",
    DL + SETUP + "#x",
    DL + "WoWCompanion-Setup-v0.1.9.exe",
    DL.replace("/v0.1.8/", "/nightly/") + SETUP,
    DL.replace("/v0.1.8/", "/") + SETUP,
])
def test_github_asset_urls_must_be_exactly_this_repos_release_file(frozen, url, tmp_path):
    data = release()
    data["assets"][0]["browser_download_url"] = url
    assert check("0.1.7", fetch=json_fetch(data)).status == UNAVAILABLE
    info = UpdateInfo(status=AVAILABLE, current="0.1.7", latest="0.1.8", setup_name=SETUP,
                      setup_url=url, sums_url=DL + "SHA256SUMS.txt")
    with pytest.raises(UpdateError):
        download(info, tmp_path, fetch=download_fetch())
    assert list(tmp_path.iterdir()) == []


def test_sums_url_must_name_the_sums_file(frozen):
    data = release()
    data["assets"][2]["browser_download_url"] = DL + SETUP
    assert check("0.1.7", fetch=json_fetch(data)).status == UNAVAILABLE


def test_an_addon_release_marked_latest_is_not_offered(frozen):
    data = release(tag_name="addon-v0.5.1",
                   html_url="https://github.com/mdn87/wow-forever-helper/releases/tag/addon-v0.5.1",
                   assets=[{"name": "WoWCompanion-addon-v0.5.1.zip", "size": 10,
                            "browser_download_url": DL + "WoWCompanion-addon-v0.5.1.zip"}])
    info = check("0.1.7", fetch=json_fetch(data))
    assert info.status == UNAVAILABLE and info.setup_url == ""


def _http_error(code, remaining=None):
    import http.client
    headers = http.client.HTTPMessage()
    if remaining is not None:
        headers["X-RateLimit-Remaining"] = remaining
    return urllib.error.HTTPError(updater.LATEST_URL, code, "synthetic", headers, None)


@pytest.mark.parametrize("error, message", [
    (_http_error(429), updater.MSG_RATE_LIMITED),
    (_http_error(403, "0"), updater.MSG_RATE_LIMITED),
    (_http_error(403), updater.MSG_OFFLINE),
    (_http_error(404), updater.MSG_OFFLINE),
    (_http_error(500), updater.MSG_OFFLINE),
    (TimeoutError("synthetic"), updater.MSG_OFFLINE),
])
def test_rate_limits_and_timeouts_come_back_unavailable_without_retry(frozen, error, message):
    fetch = Fetch({updater.LATEST_URL: error})
    info = check("0.1.7", fetch=fetch)
    assert info.status == UNAVAILABLE and info.message == message
    assert fetch.calls == [updater.LATEST_URL]


def test_a_timeout_mid_download_leaves_nothing(tmp_path):
    class Slow(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise TimeoutError("synthetic")
            return super().read(10)

    class SlowFetch(Fetch):
        def __call__(self, url, timeout):
            if url == DL + SETUP:
                self.calls.append(url)
                return Slow(PAYLOAD)
            return super().__call__(url, timeout)

    fetch = SlowFetch({DL + "SHA256SUMS.txt": sums_for(PAYLOAD)})
    with pytest.raises(UpdateError) as caught:
        download(available_info(), tmp_path, fetch=fetch)
    assert str(caught.value) == updater.MSG_DOWNLOAD_FAILED
    assert list(tmp_path.iterdir()) == []


def test_objects_host_is_accepted(frozen):
    data = release()
    data["assets"][0]["browser_download_url"] = "https://objects.githubusercontent.com/synthetic/" + SETUP
    assert check("0.1.7", fetch=json_fetch(data)).status == AVAILABLE


@pytest.mark.parametrize("change", [
    {"draft": True}, {"prerelease": True}, {"tag_name": "nightly"}, {"assets": []},
    {"assets": [{"name": SETUP, "browser_download_url": DL + SETUP}]},
])
def test_unusable_releases_are_unavailable(frozen, change):
    assert check("0.1.7", fetch=json_fetch(release(**change))).status == UNAVAILABLE


def test_oversized_setup_asset_is_refused(frozen):
    data = release()
    data["assets"][0]["size"] = updater.SETUP_LIMIT + 1
    assert check("0.1.7", fetch=json_fetch(data)).status == UNAVAILABLE


def test_check_failures_are_unavailable_not_raised(frozen):
    offline = Fetch({updater.LATEST_URL: urllib.error.URLError("synthetic")})
    info = check("0.1.7", fetch=offline)
    assert info.status == UNAVAILABLE and info.message == updater.MSG_OFFLINE
    assert check("0.1.7", fetch=Fetch({updater.LATEST_URL: b"not json"})).status == UNAVAILABLE
    assert check("0.1.7", fetch=Fetch({updater.LATEST_URL: b"[1, 2]"})).status == UNAVAILABLE
    assert check("dev", fetch=json_fetch(release())).message == updater.MSG_BAD_VERSION


def test_deeply_nested_json_is_unavailable_not_raised(frozen):
    nested = b"[" * 200_000 + b"]" * 200_000
    info = check("0.1.7", fetch=Fetch({updater.LATEST_URL: nested}))
    assert info.status == UNAVAILABLE and info.message == updater.MSG_BAD_RELEASE


def test_json_read_is_bounded(frozen):
    big = b'{"body": "' + b"x" * updater.JSON_LIMIT + b'"}'
    info = check("0.1.7", fetch=Fetch({updater.LATEST_URL: big}))
    assert info.status == UNAVAILABLE


def test_read_bounded_reads_at_most_one_byte_past_the_limit():
    class Counting(io.BytesIO):
        taken = 0

        def read(self, size=-1):
            data = super().read(size)
            Counting.taken += len(data)
            return data

    with pytest.raises(UpdateError):
        updater._read_bounded(Counting(b"x" * 5000), 100)
    assert Counting.taken == 101
    assert updater._read_bounded(io.BytesIO(b"x" * 100), 100) == b"x" * 100


def test_redirects_only_go_to_github_download_hosts():
    allowed = updater._host_allowed
    assert allowed("https://release-assets.githubusercontent.com/synthetic", updater.REDIRECT_HOSTS)
    assert allowed("https://objects.githubusercontent.com/synthetic", updater.REDIRECT_HOSTS)
    assert not allowed("http://release-assets.githubusercontent.com/synthetic", updater.REDIRECT_HOSTS)
    assert not allowed("https://example.com/synthetic", updater.REDIRECT_HOSTS)
    guard = updater._RedirectGuard()
    with pytest.raises(urllib.error.HTTPError):
        guard.redirect_request(None, None, 302, "Found", {}, "https://example.com/x.exe")


# ---------------------------------------------------------------- download


def download_fetch(payload=PAYLOAD, sums=None):
    return Fetch({DL + "SHA256SUMS.txt": sums if sums is not None else sums_for(PAYLOAD),
                  DL + SETUP: payload})


def test_download_verifies_and_keeps_only_the_newest(tmp_path):
    dest = tmp_path / "updates"
    dest.mkdir()
    (dest / "WoWCompanion-Setup-v0.1.6.exe").write_bytes(b"old")
    (dest / "WoWCompanion-Setup-v0.1.7.exe.part").write_bytes(b"stale")
    (dest / "updates.json").write_text("{}", encoding="utf-8")
    seen = []
    path = download(available_info(), dest, fetch=download_fetch(),
                    progress=lambda done, total: seen.append((done, total)))
    assert path == dest / SETUP
    assert path.read_bytes() == PAYLOAD
    assert sorted(p.name for p in dest.iterdir()) == [SETUP, "updates.json"]
    assert seen[-1] == (len(PAYLOAD), len(PAYLOAD))


def test_checksum_mismatch_deletes_the_download(tmp_path):
    fetch = download_fetch(payload=b"tampered bytes")
    with pytest.raises(UpdateError) as caught:
        download(available_info(), tmp_path, fetch=fetch)
    assert str(caught.value) == "The download did not match its published checksum, so it was deleted."
    assert list(tmp_path.iterdir()) == []
    assert_path_free(str(caught.value), tmp_path)


def test_bytes_changed_on_disk_during_the_download_are_caught(tmp_path):
    # The stream itself is correct, but another writer changes the .part file while it is open
    # (for example an earlier, cancelled download of the same file). Only verified bytes may be kept.
    payload = bytes(range(256)) * 4096  # 1 MiB, written in two chunks larger than the file buffer
    part = tmp_path / (SETUP + ".part")

    class Interfered:
        def __init__(self):
            self.chunks = [payload[:512 * 1024], payload[512 * 1024:]]

        def read(self, _size=-1):
            if len(self.chunks) == 1:
                with part.open("r+b") as other:
                    other.write(b"synthetic other writer")
            return self.chunks.pop(0) if self.chunks else b""

    fetch = Fetch({DL + "SHA256SUMS.txt": sums_for(payload)})
    interfering = lambda url, timeout: Interfered() if url == DL + SETUP else fetch(url, timeout)
    with pytest.raises(UpdateError) as caught:
        download(available_info(), tmp_path, fetch=interfering)
    assert str(caught.value) == updater.MSG_MISMATCH
    assert list(tmp_path.iterdir()) == []


def test_sums_must_name_the_exact_file(tmp_path):
    sums = sums_for(PAYLOAD, name="WoWCompanion-Setup-v0.1.8.exe.bak")
    with pytest.raises(UpdateError) as caught:
        download(available_info(), tmp_path, fetch=download_fetch(sums=sums))
    assert str(caught.value) == updater.MSG_NO_SUM
    assert list(tmp_path.iterdir()) == []


def test_sums_read_is_bounded(tmp_path):
    sums = sums_for(PAYLOAD) + b"#" * updater.SUMS_LIMIT
    with pytest.raises(UpdateError):
        download(available_info(), tmp_path, fetch=download_fetch(sums=sums))
    assert list(tmp_path.iterdir()) == []


def test_installer_read_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "SETUP_LIMIT", 1000)
    monkeypatch.setattr(updater, "CHUNK", 64)
    with pytest.raises(UpdateError) as caught:
        download(available_info(), tmp_path, fetch=download_fetch())
    assert str(caught.value) == updater.MSG_TOO_LARGE
    assert list(tmp_path.iterdir()) == []


def test_network_failure_mid_download_leaves_nothing(tmp_path):
    class Broken(io.BytesIO):
        def read(self, size=-1):
            raise ConnectionResetError("synthetic")

    fetch = download_fetch()
    fetch.table[DL + SETUP] = b""
    fetch_broken = lambda url, timeout: Broken() if url == DL + SETUP else fetch(url, timeout)
    with pytest.raises(UpdateError) as caught:
        download(available_info(), tmp_path, fetch=fetch_broken)
    assert str(caught.value) == updater.MSG_DOWNLOAD_FAILED
    assert list(tmp_path.iterdir()) == []


def test_verified_existing_download_is_reused(tmp_path):
    (tmp_path / SETUP).write_bytes(PAYLOAD)
    fetch = download_fetch()
    assert download(available_info(), tmp_path, fetch=fetch) == tmp_path / SETUP
    assert fetch.calls == [DL + "SHA256SUMS.txt"]


def test_download_refuses_unusable_info(tmp_path):
    for info in (UpdateInfo(status=UP_TO_DATE),
                 UpdateInfo(status=AVAILABLE, setup_name="..\\evil.exe", setup_url=DL + SETUP,
                            sums_url=DL + "SHA256SUMS.txt"),
                 UpdateInfo(status=AVAILABLE, setup_name=SETUP, setup_url="https://example.com/" + SETUP,
                            sums_url=DL + "SHA256SUMS.txt")):
        with pytest.raises(UpdateError) as caught:
            download(info, tmp_path, fetch=download_fetch())
        assert str(caught.value) == updater.MSG_NOT_AVAILABLE


# ---------------------------------------------------------------- launch


def test_launch_installer_passes_silent_upgrade_flags(tmp_path):
    exe = tmp_path / SETUP
    exe.write_bytes(PAYLOAD)
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)

    launch_installer(exe, popen=fake_popen)
    assert captured["args"] == [str(exe), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                                "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/WFHRELAUNCH=1"]
    assert captured["close_fds"] is True
    assert captured["stdin"] is subprocess.DEVNULL
    assert "shell" not in captured
    if os.name == "nt":
        assert captured["creationflags"] == subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        assert not captured["creationflags"] & subprocess.CREATE_NO_WINDOW


def test_launch_installer_refuses_other_files_and_reports_failure(tmp_path):
    other = tmp_path / "other.exe"
    other.write_bytes(b"x")
    with pytest.raises(UpdateError) as caught:
        launch_installer(other, popen=lambda *a, **k: None)
    assert_path_free(str(caught.value), tmp_path)
    with pytest.raises(UpdateError):
        launch_installer(tmp_path / SETUP, popen=lambda *a, **k: None)

    exe = tmp_path / SETUP
    exe.write_bytes(PAYLOAD)

    def failing(*args, **kwargs):
        raise OSError(f"cannot run {exe}")

    with pytest.raises(UpdateError) as caught:
        launch_installer(exe, popen=failing)
    assert str(caught.value) == updater.MSG_LAUNCH_FAILED
    assert_path_free(str(caught.value), tmp_path)


# ---------------------------------------------------------------- settings


def test_prefs_default_round_trip_and_reject_bad_values(tmp_path):
    path = tmp_path / "updates" / "updates.json"
    assert load_prefs(path) == {"check_at_startup": True, "skipped_version": None, "last_checked": 0.0}
    save_prefs(path, check_at_startup=False, skipped_version="v0.1.8")
    save_prefs(path, last_checked=1000)
    assert load_prefs(path) == {"check_at_startup": False, "skipped_version": "0.1.8", "last_checked": 1000.0}
    assert save_prefs(path, skipped_version=None)["skipped_version"] is None
    for bad in ({"check_at_startup": "yes"}, {"skipped_version": "latest"}, {"last_checked": -1},
                {"last_checked": True}, {"surprise": 1}):
        with pytest.raises(UpdateError):
            save_prefs(path, **bad)
    assert load_prefs(path)["check_at_startup"] is False
    assert [p.name for p in path.parent.iterdir()] == ["updates.json"]


def test_damaged_prefs_fall_back_to_defaults(tmp_path):
    path = tmp_path / "updates.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_prefs(path)["check_at_startup"] is True
    path.write_text(json.dumps({"check_at_startup": "no", "skipped_version": 5, "last_checked": "x"}),
                    encoding="utf-8")
    assert load_prefs(path) == updater.PREF_DEFAULTS


def test_startup_check_runs_at_most_every_twelve_hours():
    hours = 60 * 60
    prefs = {"check_at_startup": True, "skipped_version": None, "last_checked": 100 * hours}
    assert startup_check_due({**prefs, "last_checked": 0.0}, now=100 * hours)
    assert not startup_check_due(prefs, now=100 * hours + 11 * hours)
    assert startup_check_due(prefs, now=100 * hours + 12 * hours)
    assert startup_check_due(prefs, now=50 * hours)  # clock moved back
    assert not startup_check_due({**prefs, "check_at_startup": False, "last_checked": 0.0}, now=100 * hours)


def test_skipped_version_matches_only_that_version():
    info = available_info()
    assert updater.is_skipped(info, {"skipped_version": "0.1.8"})
    assert not updater.is_skipped(info, {"skipped_version": "0.1.7"})
    assert not updater.is_skipped(UpdateInfo(status=UP_TO_DATE, latest="0.1.8"), {"skipped_version": "0.1.8"})


def test_updates_dir_is_under_runtime_root(monkeypatch, tmp_path):
    monkeypatch.setenv("WFH_DATA_DIR", str(tmp_path))
    assert updater.updates_dir() == tmp_path / "updates"
    assert updater.prefs_path() == tmp_path / "updates" / "updates.json"


# ---------------------------------------------------------------- installer script


def test_installer_relaunches_only_for_the_updater():
    iss = (Path(__file__).resolve().parents[1] / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "AppId=WoWForeverHelper.Companion" in iss
    assert "CloseApplications=yes" in iss
    assert ('Filename: "{app}\\WoWCompanion.exe"; Description: "Launch WoW Companion"; '
            "Flags: nowait postinstall skipifsilent") in iss
    assert 'Flags: nowait runasoriginaluser; Check: RelaunchAfterUpdate' in iss
    assert "ExpandConstant('{param:WFHRELAUNCH|0}') = '1'" in iss
    assert "WizardSilent" in iss


def test_module_has_no_print_or_tk():
    source = Path(updater.__file__).read_text(encoding="utf-8")
    assert "print(" not in source
    assert "tkinter" not in source


def test_mismatched_release_asset_tag_urls_are_refused(frozen):
    """Medium #14 regression: both setup_url and sums_url must match the release's tag_name."""
    bad_setup = release()
    bad_setup["assets"][0]["browser_download_url"] = (
        "https://github.com/mdn87/wow-forever-helper/releases/download/v0.1.7/" + SETUP
    )
    info1 = check("0.1.7", fetch=json_fetch(bad_setup))
    assert info1.status == UNAVAILABLE
    assert info1.setup_url == ""

    bad_sums = release()
    bad_sums["assets"][2]["browser_download_url"] = (
        "https://github.com/mdn87/wow-forever-helper/releases/download/v0.1.7/SHA256SUMS.txt"
    )
    info2 = check("0.1.7", fetch=json_fetch(bad_sums))
    assert info2.status == UNAVAILABLE
    assert info2.sums_url == ""
