"""Frozen desktop entrypoint for WoW Companion (PyInstaller --onedir).

Routes double-click launch (no arguments) straight to `wow_helper chat`, handles internal
frozen subprocess helpers (`--internal-capture`, `--internal-agent-turn`,
`--internal-open-url`), and forwards all other CLI subcommands to `wow_helper.__main__`.
"""

from __future__ import annotations

import multiprocessing
import sys


def dispatch(argv: list[str]) -> int:
    if not argv:
        from wow_helper.__main__ import main as cli_main
        return int(cli_main(["chat"]) or 0)

    head = argv[0]
    if head == "--internal-smoke-imports":
        # Test the actual frozen import graph without creating a window, opening devices,
        # reading game data or starting any agent.
        from importlib.util import find_spec
        from wow_helper import active_window, voice_transcript_ui
        from wow_helper.feedback import app_version
        if len(argv) != 2 or not getattr(sys, "frozen", False) or app_version() != argv[1]:
            return 2
        if any(find_spec(name) for name in ("sounddevice", "faster_whisper", "ctranslate2")):
            return 3
        return 0

    if head == "--internal-capture":
        from wow_helper import screen_capture
        old_argv = sys.argv
        try:
            sys.argv = ["wow_helper.screen_capture", *argv[1:]]
            return int(screen_capture.main() or 0)
        finally:
            sys.argv = old_argv

    if head == "--internal-agent-turn":
        if len(argv) != 4:
            return 2
        from wow_helper import agent_sessions
        try:
            agent_sessions.run_turn(argv[1], argv[2], argv[3])
            return 0
        except Exception:
            return 1

    if head == "--internal-open-url":
        from wow_helper import browser_links
        return int(browser_links._helper_main() or 0)

    from wow_helper.__main__ import main as cli_main
    return int(cli_main(argv) or 0)


def main() -> int:
    multiprocessing.freeze_support()
    return dispatch(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
