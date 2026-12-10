"""Tell whether the game is running from one edition folder. Read-only.

The addon list may only be changed while the game is closed, because the game rewrites it
on exit. The answer here is therefore three-valued: closed, running, or unknown. Anything
short of a positive "closed" has to block a write.

Processes are named from a process snapshot and a query-only handle. No window is
enumerated, nothing is started, and no executable path leaves `game_status`.
"""

import os
from pathlib import PureWindowsPath

# A superset of the names used elsewhere on purpose: a gate should over-match.
GAME_EXECUTABLES = frozenset({
    "wow.exe", "wowb.exe", "wowt.exe", "wowclassic.exe", "wowclassicb.exe", "wowclassict.exe",
})
CLOSED, RUNNING, UNKNOWN = "closed", "running", "unknown"

_SNAPSHOT_PROCESSES = 0x2
_QUERY_LIMITED = 0x1000
_NO_MORE_ENTRIES = 18


def _image_path(kernel, ctypes, wintypes, pid):
    """The full executable path behind one process id, or None when it cannot be named."""
    process = kernel.OpenProcess(_QUERY_LIMITED, False, pid)
    if not process:
        return None
    try:
        size = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(process, 0, name, ctypes.byref(size)):
            return name.value or None
        return None
    finally:
        kernel.CloseHandle(process)


def process_images():
    """(executable name, full path or None) for every running game executable.

    Returns None when the process list itself cannot be taken, or off Windows. A path of
    None means the process exists but could not be named, for example an elevated game.
    """
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    snapshot = kernel.CreateToolhelp32Snapshot(_SNAPSHOT_PROCESSES, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return None
    rows = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        if not more:
            return None
        while more:
            name = PureWindowsPath(entry.szExeFile).name
            if name.casefold() in GAME_EXECUTABLES:
                rows.append((name, _image_path(kernel, ctypes, wintypes, entry.th32ProcessID)))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        # The walk must end because the list ran out, not because a call failed part-way.
        if ctypes.get_last_error() != _NO_MORE_ENTRIES:
            return None
    finally:
        kernel.CloseHandle(snapshot)
    return rows


def long_path(path):
    """The long form of a path that may hold 8.3 short names, or None when it cannot be expanded."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetLongPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetLongPathNameW.restype = wintypes.DWORD
    size = 260
    for _ in range(2):
        buffer = ctypes.create_unicode_buffer(size)
        needed = kernel.GetLongPathNameW(path, buffer, size)
        if not needed:
            return None
        if needed < size:
            return buffer.value or None
        size = needed + 1
    return None


def _named_folder(path, long_path_fn):
    """The folder an executable runs from, with short names expanded, or None when unsure.

    A game started through a short path such as `_FOREV~1` reports that short folder name.
    It has to be expanded before the comparison, and a path that cannot be expanded counts
    as unnamed so the answer is UNKNOWN rather than CLOSED.
    """
    if "~" in path:
        try:
            path = long_path_fn(path)
        except Exception:
            return None
        if not isinstance(path, str) or not path:
            return None
        if "~" in PureWindowsPath(path).parent.name:
            return None
    return PureWindowsPath(path).parent.name.casefold()


def game_status(flavor, *, images_fn=None, long_path_fn=None):
    """CLOSED, RUNNING or UNKNOWN for the game in one edition folder such as `_forever_`.

    RUNNING: a game executable is running from a folder with that name. UNKNOWN: the
    process list failed, or a game executable is running that could not be named, including
    one started through a short path that cannot be expanded. CLOSED: neither. A game
    running from another edition folder does not block.
    """
    if not isinstance(flavor, str) or not flavor.strip():
        return UNKNOWN
    try:
        rows = (images_fn or process_images)()
    except Exception:
        return UNKNOWN
    if rows is None:
        return UNKNOWN
    wanted, unnamed = flavor.strip().casefold(), False
    try:
        for name, path in rows:
            if not isinstance(name, str) or PureWindowsPath(name).name.casefold() not in GAME_EXECUTABLES:
                continue
            if not isinstance(path, str) or not path:
                unnamed = True
                continue
            folder = _named_folder(path, long_path_fn or long_path)
            if folder is None:
                unnamed = True
                continue
            if folder == wanted:
                return RUNNING
    except (TypeError, ValueError):
        return UNKNOWN
    return UNKNOWN if unnamed else CLOSED
