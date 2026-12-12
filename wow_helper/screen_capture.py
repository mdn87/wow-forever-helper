"""Explicit single-window captures and locally imported images; no game input."""

import os
import json
from pathlib import Path
import subprocess
import sys
import uuid

from .chat import ChatError

MAX_PIXELS = 40_000_000
MAX_MASKS = 8
MAX_OPTIONS_CHARS = 2048


def _normalize_masks(masks):
    out = []
    if not isinstance(masks, (list, tuple)):
        return out
    for box in masks[:MAX_MASKS]:
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in box)
        except (TypeError, ValueError):
            continue
        x1, x2 = max(0.0, min(1.0, x1)), max(0.0, min(1.0, x2))
        y1, y2 = max(0.0, min(1.0, y1)), max(0.0, min(1.0, y2))
        if x2 > x1 and y2 > y1:
            out.append([round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)])
    return out


def apply_privacy_masks(image, masks):
    """Flatten normalized [x1, y1, x2, y2] privacy mask boxes to solid dark pixels before saving/sending."""
    clean_masks = _normalize_masks(masks)
    if not clean_masks:
        return image
    from PIL import ImageDraw
    out = image.copy().convert("RGB")
    draw = ImageDraw.Draw(out)
    w, h = out.size
    for x1_n, y1_n, x2_n, y2_n in clean_masks:
        x1 = max(0, min(w - 1, round(x1_n * w)))
        y1 = max(0, min(h - 1, round(y1_n * h)))
        x2 = max(0, min(w - 1, round(x2_n * w)))
        y2 = max(0, min(h - 1, round(y2_n * h)))
        if x2 > x1 and y2 > y1:
            draw.rectangle((x1, y1, x2, y2), fill="#101010")
    return out


def saved_image(storage, name):
    if not isinstance(name, str) or Path(name).name != name or not name.endswith(".png"):
        raise ChatError("Capture or open an image first.")
    folder = (Path(storage) / "captures").resolve()
    path = (folder / name).resolve()
    if path.parent != folder or not path.is_file():
        raise ChatError("The saved image is unavailable. Capture or open it again.")
    return path


def _save(image, path, *, fmt="PNG"):
    from PIL import Image
    if image.width * image.height > MAX_PIXELS or min(image.size) < 2:
        raise ChatError("Choose an image smaller than 40 megapixels.")
    # Copy pixels into a fresh image so imports do not retain EXIF or text metadata.
    clean = Image.new("RGB", image.size)
    clean.paste(image.convert("RGB"))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        if fmt == "JPEG":
            clean.save(tmp, format="JPEG", quality=85, optimize=True)
        else:
            clean.save(tmp, format="PNG")
        os.replace(tmp, path)
    except Exception:
        for candidate in (tmp, path):
            try:
                if candidate.exists():
                    candidate.unlink()
            except OSError:
                pass
        raise


def import_image(storage, source):
    from PIL import Image, ImageOps, UnidentifiedImageError
    path = Path(storage) / "captures" / (str(uuid.uuid4()) + ".png")
    try:
        if Path(source).stat().st_size > 64_000_000:
            raise ChatError("Choose an image smaller than 64 MB.")
        with Image.open(source) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ChatError("Choose an image smaller than 40 megapixels.")
            _save(ImageOps.exif_transpose(image), path)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise ChatError("That image could not be opened. Choose a PNG, JPEG, or WebP image.") from None
    return path.name


def save_edited_image(storage, image):
    """Save a sanitized derivative under a new name; never overwrite its source."""
    from PIL import Image
    if not isinstance(image, Image.Image):
        raise ChatError("The edited image is unavailable. The original remains selected.")
    path = Path(storage) / "captures" / (str(uuid.uuid4()) + ".png")
    try:
        _save(image, path)
    except (OSError, ValueError, OverflowError):
        raise ChatError("The edited copy could not be saved. The original remains selected.") from None
    return path.name


def paste_image(storage):
    """An explicit clipboard read avoids opening a file picker over the game."""
    from PIL import Image, ImageGrab
    try:
        value = ImageGrab.grabclipboard()
        if isinstance(value, Image.Image):
            path = Path(storage) / "captures" / (str(uuid.uuid4()) + ".png")
            _save(value, path)
            return path.name
        if isinstance(value, list) and len(value) == 1:
            return import_image(storage, value[0])
    except (OSError, ValueError, NotImplementedError):
        raise ChatError("The clipboard image could not be read. Copy an image or take a screen snip first.") from None
    raise ChatError("No single image is on the clipboard. Copy an image or take a screen snip first.")


def game_window(flavor):
    """Identify one visible game window by executable and edition, not its title."""
    if os.name != "nt":
        raise ChatError("Live capture requires Windows. Open an image instead.")
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.EnumWindows.restype = wintypes.BOOL
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsWindowVisible.restype = wintypes.BOOL
    user.IsIconic.argtypes = [wintypes.HWND]
    user.IsIconic.restype = wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    found = []

    @callback_type
    def visit(window, _):
        if not user.IsWindowVisible(window) or user.IsIconic(window):
            return True
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        process = kernel.OpenProcess(0x1000, False, pid.value)
        if process:
            try:
                size = wintypes.DWORD(32768)
                name = ctypes.create_unicode_buffer(size.value)
                if kernel.QueryFullProcessImageNameW(process, 0, name, ctypes.byref(size)):
                    path = Path(name.value)
                    if (path.name.casefold() in {"wow.exe", "wowb.exe", "wowclassic.exe", "wowclassicb.exe"}
                            and path.parent.name.casefold() == flavor.casefold()):
                        found.append(window)
            finally:
                kernel.CloseHandle(process)
        return True

    if not user.EnumWindows(visit, 0):
        raise ChatError("Game windows could not be listed. Open an image instead.")
    if len(found) != 1:
        raise ChatError("Open one visible WoW window for the selected edition, or open an image instead.")
    return found[0]


def crop_region(image, region, expected_size):
    try:
        if (not isinstance(region, (list, tuple)) or len(region) != 4
                or any(type(v) is not int for v in region)
                or not isinstance(expected_size, (list, tuple)) or len(expected_size) != 2
                or any(type(v) is not int for v in expected_size)
                or tuple(expected_size) != image.size):
            raise ValueError
        x, y, width, height = region
        if min(x, y) < 0 or min(width, height) < 2 or x + width > image.width or y + height > image.height:
            raise ValueError
        return image.crop((x, y, x + width, y + height))
    except (TypeError, ValueError):
        raise ChatError("The game size or region changed. Review a fresh preview before comparing.") from None


def _cleanup_partial(path):
    path = Path(path)
    for candidate in (path.with_name(path.name + ".tmp"), path):
        try:
            if candidate.exists():
                candidate.unlink()
        except OSError:
            pass


def _run_capture_worker(path, flavor, *, options=None, runner=None):
    if os.name != "nt" and runner is None:
        raise ChatError("Live capture requires Windows. Open an image instead.")
    from .runtime_paths import self_module_command
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    args = self_module_command(
        "wow_helper.screen_capture", str(path), flavor,
        internal_flag="--internal-capture",
        prefer_windowless=True,
        require_windowless=(os.name == "nt" and runner is None),
    )
    if not args:
        raise ChatError("Windowless Python (pythonw.exe) is unavailable for capture.")
    if options:
        args.append(json.dumps(options))
    run_fn = runner or subprocess.run
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        # Isolate native capture so an unresponsive game cannot hang a worker.
        result = run_fn(args, **kwargs)
    except (OSError, subprocess.TimeoutExpired):
        _cleanup_partial(path)
        raise ChatError("Capture did not finish. Keep WoW visible or open an image instead.") from None
    if result.returncode == 3:
        _cleanup_partial(path)
        raise ChatError("The game size or region changed. Review a fresh preview before comparing.")
    if result.returncode != 0 or not path.is_file():
        _cleanup_partial(path)
        raise ChatError("Capture failed. Open one visible WoW window for the selected edition, or open an image.")
    return path


def capture_game(storage, flavor, *, region=None, expected_size=None, masks=None):
    path = Path(storage) / "captures" / (str(uuid.uuid4()) + ".png")
    options = {}
    if region is not None:
        options["region"] = region
        options["size"] = expected_size
    clean_masks = _normalize_masks(masks)
    if clean_masks:
        options["masks"] = clean_masks
    _run_capture_worker(path, flavor, options=options or None)
    return path.name


def capture_masked_jpeg(dest_dir, flavor, masks=None, *, runner=None):
    """Capture one fresh game frame and apply privacy masks inside the worker before first write."""
    path = Path(dest_dir) / f"snap-{uuid.uuid4().hex}.jpg"
    options = {"format": "JPEG", "masks": _normalize_masks(masks)}
    return _run_capture_worker(path, flavor, options=options, runner=runner)


def _run_smoke_capture(dest: Path) -> int:
    """Verify frozen/source capture dependencies (windows_capture/cv2/numpy) and masked JPEG output."""
    from PIL import Image
    import windows_capture  # noqa: F401
    from .graphics_capture import grab_window  # noqa: F401
    assert hasattr(windows_capture, "WindowsCapture")
    img = Image.new("RGB", (64, 64), (240, 220, 180))
    masked = apply_privacy_masks(img, [[0.0, 0.0, 0.5, 0.5]])
    _save(masked, dest, fmt="JPEG")
    with Image.open(dest) as written:
        px = written.convert("RGB").getpixel((8, 8))
    if max(px) > 25:
        _cleanup_partial(dest)
        return 1
    return 0


def main():
    from .graphics_capture import grab_window
    from .activities import FLAVORS
    if len(sys.argv) == 3 and sys.argv[1] == "--smoke-capture":
        dest = Path(sys.argv[2])
        try:
            return _run_smoke_capture(dest)
        except Exception:
            _cleanup_partial(dest)
            return 1
    if len(sys.argv) not in (3, 4) or sys.argv[2] not in FLAVORS.values():
        return 2
    dest = Path(sys.argv[1])
    try:
        options = {}
        if len(sys.argv) == 4:
            if len(sys.argv[3]) > MAX_OPTIONS_CHARS:
                return 2
            options = json.loads(sys.argv[3])
            if not isinstance(options, dict):
                return 2
        fmt = options.get("format", "PNG")
        if fmt not in ("PNG", "JPEG"):
            return 2
        window = game_window(sys.argv[2])
        image = grab_window(window)
        if "region" in options:
            try:
                image = crop_region(image, options["region"], options.get("size"))
            except ChatError:
                return 3
        masks = options.get("masks")
        if masks:
            image = apply_privacy_masks(image, masks)
        _save(image, dest, fmt=fmt)
        return 0
    except Exception:
        _cleanup_partial(dest)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
