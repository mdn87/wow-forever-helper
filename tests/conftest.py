"""One Tk interpreter for all synthetic UI tests, matching the application."""

import os
import gc
import sys

import pytest


def pytest_addoption(parser):
    parser.addoption("--visible-ui", action="store_true",
                     help="Show UI test windows on the current desktop (Windows isolation opt-out).")


@pytest.fixture(autouse=True)
def isolate_host_agy_env(monkeypatch, tmp_path):
    """Ensure synthetic unit/UI tests never read real local Antigravity sessions or servers."""
    monkeypatch.setenv("AGY_HOME", str(tmp_path / "_no_agy_home"))
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def collect_closed_tk_views():
    # Tests pump update() instead of running Tk's mainloop. Collect previous
    # tests' widget cycles on this thread before a new provider worker starts;
    # Tk variable finalizers cannot marshal calls from workers without mainloop.
    if "tkinter" in sys.modules:
        gc.collect()


@pytest.fixture(scope="session")
def desktop(request):
    if os.name == "nt" and not request.config.getoption("--visible-ui"):
        from ui_desktop import isolate_windows_desktop
        isolate_windows_desktop()
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        if os.name == "nt":
            raise
        pytest.skip("Tk requires a graphical desktop")
    root.withdraw()
    yield tk, root
    root.destroy()
