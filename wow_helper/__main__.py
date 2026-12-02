"""Local CLI for explicit requests from a person or their voice-command adapter."""

import argparse
import json
from pathlib import Path
import sqlite3
import time

from .assist import ACTION, Assistant, AssistError

SETTINGS = Path(__file__).resolve().parents[1] / ".runtime" / "companion.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description="WoW Forever Helper: one human request, one mapped key chord; plus a read-only quest companion.")
    commands = parser.add_subparsers(dest="command", required=True)
    usage = commands.add_parser("usage-study", help="Start, stop or report local companion action counts")
    usage.add_argument("action", choices=["start", "stop", "report"])
    usage.add_argument("--days", type=int, default=7, help="Testing period, 1 to 30 days; defaults to 7")
    chat = commands.add_parser("chat", help="Open or reveal the Active Agentic Companion window (use --legacy for previous multi-window UI)")
    chat.add_argument("--restart", action="store_true", help="Save and restart the running companion to load updates (Windows)")
    chat.add_argument("--hotkey", choices=["H", "F10"], default="H",
                      help="Windows reopen shortcut: Ctrl+Alt+H (default) or Ctrl+Alt+F10")
    chat.add_argument("--legacy", action="store_true",
                      help="Launch the legacy Play/Dev multi-window workspace instead of the Active Companion UI")
    review = commands.add_parser("session-review", help="Print a path-free calibration summary from Active Companion session traces")
    review.add_argument("--session", help="Specific session UUID (omit to aggregate across all sessions)")
    active_tools = commands.add_parser("active-tools", help="Serve local read-only Active Companion tools over MCP stdio")
    active_tools.add_argument("--session-root", required=True)
    active_tools.add_argument("--session-id", required=True)
    active_tools.add_argument("--settings-path")
    active_tools.add_argument("--config-path")
    active_tools.add_argument("--journal-storage")
    poll = commands.add_parser("chat-poll", help="Read one queued chat message from an existing Claude session")
    poll.add_argument("--session", required=True, help="Session selected in the chat window's connection instructions")
    poll.add_argument("--wait", type=float, default=25, help="Wait for a message, at most 50 seconds")
    ack = commands.add_parser("chat-ack", help="Acknowledge a chat message after Claude has replied")
    ack.add_argument("--session", required=True)
    ack.add_argument("--request-id", required=True)
    bind = commands.add_parser("bind", help="Map a supported spell to its existing in-game keybind")
    bind.add_argument("action", choices=[ACTION])
    bind.add_argument("--key", required=True)
    commands.add_parser("enable", help="Enable explicit assistive requests")
    commands.add_parser("stop", help="Disable subsequent input; cannot undo a key already sent")
    stub = commands.add_parser("stub", help="Record key presses instead of sending them (testing without a character)")
    stub.add_argument("state", choices=["on", "off"])
    commands.add_parser("status", help="Show enabled state, stub mode and local key mappings")
    request = commands.add_parser("request", help="Preview a transcribed command; add --execute to send once")
    request.add_argument("text")
    request.add_argument("--execute", action="store_true")
    request.add_argument("--request-id", help="Stable event ID; reuse it for every delivery of the same utterance")
    request.add_argument("--issued-at", type=float, help="Unix timestamp of the original human command (15 second expiry)")
    quests = commands.add_parser("quests", help="List the current quests from the companion addon, with a suggested order")
    quests.add_argument("--file", help="Read this SavedVariables file instead of searching the install")
    quests.add_argument("--flavor", help="Search only this game folder for this report, for example _forever_; cannot combine with --file")
    quests.add_argument("--wow-root", help="WoW install folder (the one holding _retail_ or _classic_ folders); remembered")
    quests.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    character = commands.add_parser("character", help="Show gold, rested XP, gear, durability, and bag space from the companion addon")
    character.add_argument("--file", help="Read this SavedVariables file instead of searching the install")
    character.add_argument("--flavor", help="Search only this game folder for this report, for example _forever_; cannot combine with --file")
    character.add_argument("--wow-root", help="WoW install folder; remembered")
    character.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    check = commands.add_parser("check-snapshot", help="Report which addon assumptions the newest snapshot confirms; prints no names or paths")
    check.add_argument("--file", help="Read this SavedVariables file instead of searching the install")
    check.add_argument("--flavor", help="Search only this game folder for this report, for example _forever_; cannot combine with --file")
    check.add_argument("--wow-root", help="WoW install folder; remembered")
    check.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    addon = commands.add_parser("install-addon", help="Copy the read-only companion addon into the game's AddOns folder")
    addon.add_argument("--wow-root", help="WoW install folder; remembered")
    addon.add_argument("--flavor", help="Only this game folder, for example _forever_")
    addon.add_argument("--probe", action="store_true", help="Install the separate context-channel probe addon instead")
    probe = commands.add_parser("context-probe", help="Read one context packet from the clipboard, the game window or an image and report what arrived; prints no game text unless asked")
    probe.add_argument("--source", choices=("clipboard", "window", "image"), required=True)
    probe.add_argument("--flavor", help="Game folder to capture for --source window, for example _retail_ or _forever_")
    probe.add_argument("--image", help="Image file for --source image")
    probe.add_argument("--corner", choices=("topleft", "topright", "bottomleft", "bottomright", "full"), default="topleft", help="Where on the frame to look for the strip")
    probe.add_argument("--max-age", type=int, default=120, help="Seconds after which a packet counts as stale")
    probe.add_argument("--show", action="store_true", help="Include the cleaned packet content in the report")
    probe.add_argument("--no-state", action="store_true", help="Do not remember the last packet, so every run is treated as the first")
    probe.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    recording = commands.add_parser("recording-observe", help="Measure a selected recording directory; output omits names and paths")
    recording.add_argument("--directory", required=True, help="Local source directory to observe without modifying files")
    recording.add_argument("--seconds", type=int, default=60, help="Observation duration, 1 to 3600 seconds")
    recording.add_argument("--interval", type=int, default=2, help="Metadata polling interval, 1 to 60 seconds")
    recording.add_argument("--quiet-seconds", type=int, default=10, help="Quiet period before an optional format probe, at least two intervals")
    recording.add_argument("--probe-format", action="store_true", help="Allow bounded ffprobe metadata reads after quiescence; finalization remains unverified")
    publications = commands.add_parser("published-tools", help="Manage explicit conversation-scoped Journal publications and the local read-only tool server")
    publication_actions = publications.add_subparsers(dest="publication_action", required=True)
    grant = publication_actions.add_parser("create", help="Create a private launch descriptor; provider integration remains unverified")
    grant.add_argument("--provider", choices=("codex", "claude"), required=True)
    grant.add_argument("--session-id", required=True, help="The selected source conversation UUID; never printed")
    grant.add_argument("--hours", type=int, default=24)
    publish = publication_actions.add_parser("publish", help="Explicitly publish one saved, reviewed Journal evidence selection")
    publish.add_argument("--grant-id", required=True)
    publish.add_argument("--journal-id", required=True)
    publish.add_argument("--note-id", required=True)
    revoke = publication_actions.add_parser("revoke", help="Remove future tool access; retained notes and publication snapshots are kept")
    revoke.add_argument("--grant-id", required=True)
    revoke.add_argument("--record-id", help="Omit to remove the whole grant's access")
    publication_status = publication_actions.add_parser("status", help="Show publication IDs and access state without source text or credentials")
    publication_status.add_argument("--grant-id", required=True)
    publication_server = publication_actions.add_parser("serve", help="Serve a single authenticated grant over MCP stdio")
    publication_server.add_argument("--grant-id", required=True)
    args = parser.parse_args(argv)
    if args.command == "published-tools":
        from .publications import PublicationService
        from .chat import ChatError
        if args.publication_action == "serve":
            from .published_tools import serve
            return serve(args.grant_id)
        try:
            service = PublicationService()
            if args.publication_action == "create":
                result = service.create(args.provider, args.session_id, hours=args.hours)
            elif args.publication_action == "publish":
                result = service.publish(args.grant_id, args.journal_id, args.note_id)
            elif args.publication_action == "revoke":
                result = service.revoke(args.grant_id, args.record_id)
            else:
                result = service.status(args.grant_id)
            print(json.dumps(result, allow_nan=False))
            return 0
        except (ChatError, OSError) as error:
            print(json.dumps({"status": "error", "message": str(error) if isinstance(error, ChatError)
                              else "Tool publication storage is unavailable. Existing files are kept."}))
            return 2
    if args.command == "recording-observe":
        from .recording_observer import observe
        from .chat import ChatError
        try:
            result = observe(args.directory, seconds=args.seconds, interval=args.interval,
                             quiet_seconds=args.quiet_seconds, probe=args.probe_format)
            print(json.dumps(result, allow_nan=False))
            return 0 if result["finished_reason"] in {"duration_complete", "user_stopped"} else 3
        except KeyboardInterrupt:
            print(json.dumps({"status": "stopped", "message": "Recording observation stopped before a report was available."}))
            return 130
        except (ChatError, OSError) as error:
            print(json.dumps({"status": "error", "message": str(error) if isinstance(error, ChatError)
                              else "Recording metadata is unavailable. Source files were kept."}))
            return 2
    if args.command == "usage-study":
        from .usage_study import UsageStudy
        from .chat import ChatError
        try:
            study = UsageStudy()
            result = study.start(args.days) if args.action == "start" else getattr(study, args.action)()
            print(json.dumps(result))
            return 0
        except (ChatError, OSError) as error:
            print(json.dumps({"status": "error", "message": str(error) if isinstance(error, ChatError) else "Usage study storage is unavailable."}))
            return 2
    if args.command == "session-review":
        from .active_state import session_review
        from .chat import ChatError
        try:
            print(json.dumps(session_review(session_id=args.session), allow_nan=False))
            return 0
        except (ChatError, OSError) as error:
            print(json.dumps({"status": "error", "message": str(error) if isinstance(error, ChatError) else "Session traces unavailable."}))
            return 2
    if args.command == "active-tools":
        from .active_tools import serve_active_tools
        from .active_state import ACTIVE_CONFIG_PATH
        from .chat import CHAT_STATE
        return serve_active_tools(
            args.session_root, args.session_id,
            settings_path=args.settings_path,
            config_path=args.config_path or ACTIVE_CONFIG_PATH,
            journal_storage=args.journal_storage or CHAT_STATE,
        )
    if args.command in {"chat", "chat-poll", "chat-ack"}:
        from .chat import ChatError, acknowledge_claude, poll_claude
        try:
            if args.command == "chat":
                if getattr(args, "legacy", False):
                    from .chat_window import launch
                    launch(hotkey=args.hotkey, restart=args.restart)
                else:
                    from .active_window import launch_active
                    launch_active(hotkey=args.hotkey, restart=args.restart)
            elif args.command == "chat-poll":
                print(json.dumps(poll_claude(args.session, wait=args.wait)))
            else:
                print(json.dumps(acknowledge_claude(args.session, args.request_id)))
            return 0
        except ChatError as error:
            print(json.dumps({"status": "refused", "message": str(error)}))
            return 2
        except OSError:
            print(json.dumps({"status": "error", "message": "Local chat storage is unavailable."}))
            return 3
    if args.command in {"quests", "character", "check-snapshot", "install-addon"}:
        return companion(args)
    if args.command == "context-probe":
        from .context import probe as context_probe
        code, report = context_probe.run(
            args.source, flavor=args.flavor, image_path=args.image, corner=args.corner, max_age=args.max_age, show=args.show,
            state_file=None if args.no_state else context_probe.DEFAULT_STATE)
        print(context_probe.as_text(report) if args.text else json.dumps(report))
        return code
    try:
        # Anchor to the checkout, not caller CWD: retries share one deduplication store.
        store = Path(__file__).resolve().parents[1] / ".runtime" / "assist.sqlite"
        assistant = Assistant(store, None)
        if args.command == "request" and args.execute:
            if assistant.stubbed():
                from .stub_input import StubInput
                assistant.desktop = StubInput(assistant.path.parent / "stub-presses.jsonl")
            else:
                from .windows_input import WindowsInput
                assistant.desktop = WindowsInput()
        if args.command == "bind":
            result = assistant.bind(args.action, args.key)
        elif args.command in {"enable", "stop"}:
            result = assistant.enable(args.command == "enable")
        elif args.command == "stub":
            result = assistant.set_stub(args.state == "on")
        elif args.command == "status":
            result = assistant.status()
        else:
            result = assistant.request(args.text, execute=args.execute, request_id=args.request_id, issued_at=args.issued_at)
        print(json.dumps(result))
        return 0
    except AssistError as error:
        print(json.dumps({"status": "refused", "message": str(error)}))
        return 2
    except (OSError, sqlite3.Error):
        print(json.dumps({"status": "error", "message": "Local input or state storage is unavailable; no automatic retry."}))
        return 3


def companion(args, *, now=None, wait=1.0):
    """Quest and character reading, and addon install. Read-only toward the game; never touches input."""
    from . import character, check, quests, wtf
    from .savedvars import SavedVariablesError, read_stable
    settings = SETTINGS
    try:
        if args.command != "install-addon" and args.file and args.flavor is not None:
            raise SavedVariablesError("Choose either an explicit snapshot file or a game edition, not both.")
        if args.wow_root:
            wtf.save_settings(settings, wow_root=str(Path(args.wow_root).resolve()))
        install_roots = wtf.roots(wtf.load_settings(settings).get("wow_root"))
        if args.command == "install-addon":
            installed = wtf.install_addon(install_roots, args.flavor, probe=args.probe)
            if not installed:
                raise SavedVariablesError("No WoW install that has been run was found; pass --wow-root.")
            follow = ("Enable WoW Companion Probe at character select, then /reload once and type /wfhprobe."
                      if args.probe else "Enable WoW Companion at character select, then /reload once.")
            print(json.dumps({"status": "installed", "flavors": installed, "next": follow}))
            return 0
        if args.file:
            path, flavor = Path(args.file), wtf.flavor_of(args.file)
        else:
            found = wtf.newest(install_roots, only=args.flavor)
            if not found:
                if args.flavor is not None:
                    raise SavedVariablesError("No snapshot found for the selected game edition. Install the addon there, then /reload in that edition.")
                raise SavedVariablesError("No quest snapshot found. Install the addon, then /reload in game.")
            flavor, path = found
        parsed, mtime = read_stable(path, wait=wait)
        if args.command == "check-snapshot":
            result = check.report(parsed, mtime, flavor=flavor, now=time.time() if now is None else now)
            print(check.as_text(result) if args.text else json.dumps(result))
            return 0
        if args.command == "character":
            result = character.report(parsed, mtime, flavor=flavor, now=time.time() if now is None else now)
            print(character.as_text(result) if args.text else json.dumps(result))
            return 0
        result = quests.report(quests.load(parsed), mtime, flavor=flavor, now=now)
        print(quests.as_text(result) if args.text else json.dumps(result))
        return 0
    except SavedVariablesError as error:
        print(json.dumps({"status": "refused", "message": str(error)}))
        return 2
    except OSError:
        print(json.dumps({"status": "error", "message": "The WoW folder could not be read or written."}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
