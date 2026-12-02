import tkinter

import pytest

from wow_helper import theme


class FakePhoto:
    attempts = []
    failures = []

    def __init__(self, master=None, file=None):
        FakePhoto.attempts.append(file)
        if FakePhoto.failures:
            raise tkinter.TclError(FakePhoto.failures.pop(0))

    def subsample(self, factor):
        return ("subsampled", factor)


@pytest.fixture
def fake_photo(monkeypatch):
    FakePhoto.attempts, FakePhoto.failures = [], []
    monkeypatch.setattr(tkinter, "PhotoImage", FakePhoto)
    return FakePhoto


def test_texture_retries_once_after_empty_tk_decode_error(fake_photo):
    fake_photo.failures = [""]
    assert theme._load_texture(None, "dark-leather.png") == ("subsampled", 3)
    assert fake_photo.attempts == [str(theme.ASSETS / "dark-leather.png")] * 2


def test_texture_reports_a_described_tk_error_without_retrying(fake_photo):
    fake_photo.failures = ["couldn't open file"]
    with pytest.raises(tkinter.TclError, match="couldn't open"):
        theme._load_texture(None, "dark-leather.png")
    assert len(fake_photo.attempts) == 1


def test_texture_retries_only_once(fake_photo):
    fake_photo.failures = ["", ""]
    with pytest.raises(tkinter.TclError):
        theme._load_texture(None, "dark-leather.png")
    assert len(fake_photo.attempts) == 2


def test_tooltip_toggle_scoping_clamping_and_noactivate(desktop, monkeypatch):
    import ctypes
    import os
    from wow_helper import window_state

    tk, parent = desktop
    win_a = tk.Toplevel(parent)
    win_b = tk.Toplevel(parent)
    try:
        # Place win_a near the right-bottom edge of a bounded monitor workarea!
        monkeypatch.setattr(window_state, "display_workareas", lambda _r: [(0, 0, 640, 480), (-1920, -200, 0, 880)])
        win_a.geometry("180x80+450+410")
        win_b.geometry("180x80+60+60")
        btn_a = tk.Button(win_a, text="Edge")
        btn_a.pack(side="right")
        btn_b = tk.Button(win_b, text="Other")
        btn_b.pack()
        win_a.update()
        win_b.update()

        theme.attach_tooltip(btn_a, "Long synthetic tooltip copy that wraps cleanly and never overflows off monitor.")
        theme.attach_tooltip(btn_b, "Independent window tooltip")

        # Showing tooltip sets _companion_tooltip=True, WS_EX_NOACTIVATE, and clamps inside monitor workarea.
        btn_a._tooltip_show()
        win_a.update()
        tips = [w for w in btn_a.winfo_children() if getattr(w, "_companion_tooltip", False)]
        assert len(tips) == 1
        tip = tips[0]
        tx, ty = tip.winfo_x(), tip.winfo_y()
        tw, th = tip.winfo_reqwidth(), tip.winfo_reqheight()
        assert 0 <= tx and tx + tw <= 640
        assert 0 <= ty and ty + th <= 480
        # Also verify negative-x secondary monitor clamping math directly!
        monkeypatch.setattr(btn_a, "winfo_rootx", lambda: -40)
        monkeypatch.setattr(btn_a, "winfo_rooty", lambda: 860)
        nx, ny = theme._clamp_tooltip_pos(btn_a, 240, 48)
        assert -1920 <= nx and nx + 240 <= 0
        assert -200 <= ny and ny + 48 <= 880
        if os.name == "nt":
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            ex = u32.GetWindowLongPtrW(int(tip.frame(), 0), -20)
            assert bool(ex & 0x08000000)

        # Disabling tooltips on win_a immediately destroys its open popup & blocks new ones,
        # WITHOUT leaking disabled state to win_b (which shares pytest's session desktop root!).
        theme.set_tooltips_enabled(win_a, False)
        win_a.update()
        assert not any(w.winfo_exists() for w in tips)
        btn_a._tooltip_show()
        assert not [w for w in btn_a.winfo_children() if getattr(w, "_companion_tooltip", False)]
        assert "Long synthetic tooltip" in btn_a._tooltip_text()

        # win_b remains unaffected!
        assert theme.tooltips_enabled(btn_b) is True
        btn_b._tooltip_show()
        tips_b = [w for w in btn_b.winfo_children() if getattr(w, "_companion_tooltip", False)]
        assert len(tips_b) == 1
        theme.hide_tooltips(win_b)
    finally:
        win_a.destroy()
        win_b.destroy()
