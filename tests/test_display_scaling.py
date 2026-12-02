"""Scaled Windows displays: DPI awareness, and saved Active Companion bounds in 100%-display pixels.

Synthetic windows and settings only. The test process never changes its own Windows DPI mode;
a scaled display is simulated with Tk's scaling, as Tk sets it on a 125% display.
"""

import json
import os
import time

import pytest

from wow_helper.window_state import declare_dpi_awareness, display_workareas, scale_bounds

# Tk's scaling on a 125% (120 DPI) Windows display, as measured there.
SCALING_125 = 1.6662566625666255


def test_saved_bounds_scale_to_the_display_and_back():
    saved = {"x": -1280, "y": 40, "width": 600, "height": 840, "pin": "quests"}
    shown = scale_bounds(saved, 1.25)
    assert shown == {"x": -1600, "y": 50, "width": 750, "height": 1050, "pin": "quests"}
    assert scale_bounds(shown, 1 / 1.25) == saved
    assert scale_bounds(saved, 1.0) is saved and scale_bounds(None, 1.5) is None
    # A save and reload at the measured 125% scale keeps the size, without creeping.
    factor = SCALING_125 / (96 / 72)
    size = {"width": 601, "height": 777}
    assert scale_bounds(scale_bounds(size, factor), 1 / factor) == size


class FakeLibrary:
    def __init__(self, calls, name, results):
        self.calls, self.name, self.results = calls, name, results

    def __getattr__(self, function):
        if (self.name, function) not in self.results:
            raise AttributeError(function)

        def call(*args):
            self.calls.append((self.name, function, args))
            return self.results[(self.name, function)]
        return call


@pytest.mark.skipif(os.name != "nt", reason="DPI awareness is a Windows setting")
@pytest.mark.parametrize("results, expected, asked", [
    ({("shcore", "SetProcessDpiAwareness"): 0}, True, [("shcore", "SetProcessDpiAwareness", (1,))]),
    ({("shcore", "SetProcessDpiAwareness"): -2147024891}, True, [("shcore", "SetProcessDpiAwareness", (1,))]),
    ({("shcore", "SetProcessDpiAwareness"): -2147024809}, False, [("shcore", "SetProcessDpiAwareness", (1,))]),
    ({("user32", "SetProcessDPIAware"): 1}, True, [("user32", "SetProcessDPIAware", ())]),
    ({}, False, []),
], ids=["accepted", "already set", "refused", "older Windows", "unavailable"])
def test_dpi_awareness_asks_windows_for_the_main_display_scale(results, expected, asked):
    calls = []

    def load(name):
        if not any(library == name for library, _function in results):
            raise OSError(f"synthetic: no {name}")
        return FakeLibrary(calls, name, results)

    assert declare_dpi_awareness(load) is expected
    assert calls == asked


def test_the_companion_asks_for_sharp_text_before_tk_opens_a_window(monkeypatch):
    tkinter = pytest.importorskip("tkinter")
    from wow_helper import active_window
    from wow_helper.chat import ChatError
    order = []
    monkeypatch.setattr(active_window, "signal_existing", lambda _lock: False)
    monkeypatch.setattr(active_window, "declare_dpi_awareness", lambda: order.append("dpi"))

    def no_desktop(*_args, **_kwargs):
        order.append("tk")
        raise RuntimeError("synthetic: no desktop")

    monkeypatch.setattr(tkinter, "Tk", no_desktop)
    with pytest.raises(ChatError):
        active_window.launch_active()
    assert order == ["dpi", "tk"]


def test_the_active_window_keeps_its_saved_place_and_size_on_a_scaled_display(desktop, tmp_path):
    from test_active_companion_engine import FakeRunner
    from wow_helper.active_state import default_active_config, load_active_config, save_active_config
    from wow_helper.active_window import ActiveCompanionManager
    tk, parent = desktop
    left, top, right, bottom = display_workareas(parent)[0]
    if right - left < 900 or bottom - top < 1000:
        pytest.skip("this screen cannot hold the window at 125% display scaling")
    config_path = tmp_path / "active-companion.json"
    saved = {"x": left + 40, "y": top + 40, "width": 600, "height": 700}
    save_active_config({**default_active_config(), "bounds": saved}, config_path)
    original = parent.tk.call("tk", "scaling")
    parent.tk.call("tk", "scaling", SCALING_125)
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = None
    try:
        manager = ActiveCompanionManager(
            root, session_root=tmp_path / "sessions", config_path=config_path,
            settings_path=tmp_path / "companion.json", journal_storage=tmp_path / "chat",
            runner=FakeRunner(), roots_fn=lambda _c=None: [], lock_path=tmp_path / "active.lock")
        window = manager.window
        for _ in range(10):
            window.root.update()
            time.sleep(0.02)
        # Placed at the display's scale: the same physical place and size as at 100%.
        factor = SCALING_125 / (96 / 72)
        assert (window.root.winfo_width(), window.root.winfo_height()) == (750, 875)
        assert window.capture_bounds() == {"x": round((left + 40) * factor), "y": round((top + 40) * factor),
                                           "width": 750, "height": 875}
        assert manager.save_layout()
        assert load_active_config(config_path)["bounds"] == saved
        assert json.loads(config_path.read_text(encoding="utf-8"))["bounds"] == saved
    finally:
        if manager is not None:
            manager.close()
        parent.tk.call("tk", "scaling", original)
        root.destroy()
