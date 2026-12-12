"""Local CLI for explicit requests from a person or their voice-command adapter."""

import argparse
import json
from pathlib import Path
import sqlite3
import time

from .assist import ACTION, Assistant, AssistError
from .runtime_paths import runtime_root

SETTINGS = runtime_root() / "companion.json"
# live_test_guide.MOMENTS keys, listed here so building the parser imports nothing more.
LIVE_TEST_MOMENTS = ("login", "play", "fight", "town", "logout", "anytime")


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
    chat.add_argument("--simple", action="store_true",
                      help="Launch in Simple chat mode (chat-only with Quick/Medium/Thinking and fresh session on relog)")
    chat.add_argument("--byos", nargs="?", const="auto", choices=("auto", "claude", "codex", "agy"), default=None,
                      help="Launch in local subscription (BYOS) mode (optional provider: claude, codex, agy)")
    review = commands.add_parser("session-review", help="Print a path-free calibration summary from Active Companion session traces")
    review.add_argument("--session", help="Specific session UUID (omit to aggregate across all sessions)")
    active_tools = commands.add_parser("active-tools", help="Serve local read-only Active Companion tools over MCP stdio")
    active_tools.add_argument("--session-root", required=True)
    active_tools.add_argument("--session-id", required=True)
    active_tools.add_argument("--settings-path")
    active_tools.add_argument("--config-path")
    active_tools.add_argument("--journal-storage")
    active_tools.add_argument("--allowed-tools", required=True)
    active_tools.add_argument("--tools-sig", required=True)
    poll = commands.add_parser("chat-poll", help="Read one queued chat message from an existing Claude or Agy session")
    poll.add_argument("--provider", choices=("claude", "agy"), default="claude", help="Attached session provider (claude or agy)")
    poll.add_argument("--session", required=True, help="Session selected in the chat window's connection instructions")
    poll.add_argument("--wait", type=float, default=25, help="Wait for a message, at most 50 seconds")
    ack = commands.add_parser("chat-ack", help="Acknowledge a chat message after Claude or Agy has replied")
    ack.add_argument("--provider", choices=("claude", "agy"), default="claude", help="Attached session provider (claude or agy)")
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
    quests.add_argument("--enrich-bnet", action="store_true", help="Attach Forever quest rewards and repeatability from Battle.net API")
    quests.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    character = commands.add_parser("character", help="Show gold, rested XP, gear, durability, and bag space from the companion addon")
    character.add_argument("--file", help="Read this SavedVariables file instead of searching the install")
    character.add_argument("--flavor", help="Search only this game folder for this report, for example _forever_; cannot combine with --file")
    character.add_argument("--wow-root", help="WoW install folder; remembered")
    character.add_argument("--enrich-bnet", action="store_true", help="Resolve equipped item IDs via Battle.net Forever item API (with 404 fallback)")
    character.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    market = commands.add_parser("market", help="Read-only Forever Auction House and commodity price lookup via Battle.net API")
    market.add_argument("--region", default="us", choices=("us", "eu", "kr", "tw"))
    market.add_argument("--ruleset", type=int, default=1, help="Forever ruleset ID (default 1)")
    market.add_argument("--house", type=int, help="Auction house ID from --list-houses")
    market.add_argument("--item", type=int, help="Numeric item ID to price")
    market.add_argument("--query", help="Item name search query")
    market.add_argument("--list-rulesets", action="store_true", help="List Forever rulesets")
    market.add_argument("--list-houses", action="store_true", help="List auction houses for --ruleset")
    market.add_argument("--compare-houses", action="store_true", help="Compare one item across auction houses for --ruleset (useful for matching your in-game AH)")
    market.add_argument("--faction", choices=("alliance", "horde", "blackwater"), help="Filter --compare-houses to one auction house faction")
    market.add_argument("--include-auctions", action="store_true", help="Also scan non-commodity auctions during --compare-houses")
    market.add_argument("--ttl", type=int, default=900, help="Cache TTL in seconds (max 30 days)")
    market.add_argument("--cache-only", action="store_true", help="Read local runtime cache only; do not call network")
    market.add_argument("--force-refresh", action="store_true", help="Bypass fresh cache and fetch anew")
    market.add_argument("--text", action="store_true", help="Print readable lines instead of JSON")
    catalog = commands.add_parser("catalog", help="Read-only Forever ruleset status and static reference catalogs via Battle.net API")
    catalog.add_argument("--region", default="us", choices=("us", "eu", "kr", "tw"))
    catalog_actions = catalog.add_subparsers(dest="catalog_action", required=True)
    cat_rs = catalog_actions.add_parser("ruleset", help="Show Forever ruleset UP status")
    cat_rs.add_argument("--ruleset", type=int, help="Specific ruleset ID (omit for all)")
    cat_rs.add_argument("--cache-only", action="store_true")
    cat_rs.add_argument("--force-refresh", action="store_true")
    cat_rs.add_argument("--text", action="store_true")
    cat_list = catalog_actions.add_parser("list", help="List or search one Forever static catalog")
    cat_list.add_argument("kind", choices=("races", "specs", "professions", "item-classes", "achievements", "mounts", "pets", "creature-families", "quest-areas", "quest-categories"))
    cat_list.add_argument("--query", help="Optional case-insensitive filter")
    cat_list.add_argument("--limit", type=int, default=20)
    cat_list.add_argument("--cache-only", action="store_true")
    cat_list.add_argument("--force-refresh", action="store_true")
    cat_list.add_argument("--text", action="store_true")
    live_test = commands.add_parser("live-test", help="Spoken walkthrough and local result log for the runbook's play-time checks")
    live_test_actions = live_test.add_subparsers(dest="live_test_action", required=True)
    lt_list = live_test_actions.add_parser("list", help="List all play-time tests and current status")
    lt_list.add_argument("--chip", help="Filter by Dias chip number, for example 21, 22, or 23")
    lt_list.add_argument("--moment", choices=LIVE_TEST_MOMENTS, help="Filter by moment in play")
    lt_list.add_argument("--text", action="store_true")
    lt_next = live_test_actions.add_parser("next", help="Print the spoken instructions for the next pending test")
    lt_next.add_argument("--text", action="store_true")
    lt_goto = live_test_actions.add_parser("goto", help="Select a test by number and print its spoken instructions")
    lt_goto.add_argument("number", type=int)
    lt_goto.add_argument("--text", action="store_true")
    lt_moment = live_test_actions.add_parser("moment", help="Select the first open test for a moment in play and print it")
    lt_moment.add_argument("moment", choices=LIVE_TEST_MOMENTS)
    lt_moment.add_argument("--text", action="store_true")
    lt_edition = live_test_actions.add_parser("edition", help="Offer one edition's tests and those that need no game, or any")
    lt_edition.add_argument("edition", choices=("retail", "forever", "any"))
    lt_edition.add_argument("--text", action="store_true")
    lt_rec = live_test_actions.add_parser("record", help="Record pass, fail, or skipped for a test")
    lt_rec.add_argument("outcome", choices=("pass", "fail", "skipped"))
    lt_rec.add_argument("--id", dest="item_id", help="Test number or runbook ID, for example 7 or 2.15 (defaults to the current test)")
    lt_rec.add_argument("--note", default="", help="Optional short observation note (never include real character names)")
    lt_rec.add_argument("--text", action="store_true")
    lt_status = live_test_actions.add_parser("status", help="Show live-test pass/fail/pending counts")
    lt_status.add_argument("--text", action="store_true")
    live_test_actions.add_parser("reset", help="Clear saved local live-test results")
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
    api_cmd = commands.add_parser("api", help="Configure Sponsored Tester Key, BYOK, or BYOS access and check credit")
    api_actions = api_cmd.add_subparsers(dest="api_action", required=True)
    api_status = api_actions.add_parser("status", help="Show configured AI access mode and key status (never prints keys or paths)")
    api_status.add_argument("--check", action="store_true", help="Test live API connectivity and fetch remaining credit")
    api_byos = api_actions.add_parser("set-byos", help="Use local Claude Code, Codex, or Agy subscription CLI")
    api_byos.add_argument("--provider", choices=("claude", "codex", "agy"), default="claude")
    api_cfg = api_actions.add_parser("configure", help="Save an invite token or BYOK API key read from stdin (encrypted locally)")
    api_cfg.add_argument("--preset", choices=("gateway", "anthropic", "openrouter", "openai", "gemini", "custom"))
    api_cfg.add_argument("--base-url", help="HTTPS endpoint URL (required for gateway/custom unless using wfh1: invite)")
    api_cfg.add_argument("--protocol", choices=("anthropic", "openai"))
    api_cfg.add_argument("--label", default="")
    api_cfg.add_argument("--ack-privacy", action="store_true", help="Confirm awareness that API mode sends questions/armed screenshots")
    api_actions.add_parser("clear-key", help="Remove the locally saved encrypted API key")
    api_inv = api_actions.add_parser("make-invite", help="Encode a single-paste wfh1: tester invite token (reads raw key from stdin)")
    api_inv.add_argument("--url", required=True, help="HTTPS URL of your deployed Cloudflare Worker gateway")
    api_inv.add_argument("--protocol", choices=("anthropic", "openai"), default="openai")
    api_inv.add_argument("--label", default="", help="Safe tester display label (e.g. tester-01)")
    fb_cmd = commands.add_parser("feedback", help="Submit, list, or export sanitized tester feedback reports")
    fb_actions = fb_cmd.add_subparsers(dest="feedback_action", required=True)
    fb_submit = fb_actions.add_parser("submit", help="Save locally and upload sanitized tester feedback to the Sponsored Gateway when connected")
    fb_submit.add_argument("message", help="Feedback or bug description (do not include real character names or passwords)")
    fb_submit.add_argument("--category", choices=("bug", "wrong_info", "ux", "idea", "other"), default=None)
    fb_submit.add_argument("--area", choices=("auto", "scouts", "chat", "observer", "ui", "addon", "commands", "memory", "setup", "general"), default="auto")
    fb_submit.add_argument("--no-behavioral", action="store_true", help="Send note only without feature behavioral tracking")
    fb_submit.add_argument("--include-turns", action="store_true", help="Include last 2 scrubbed chat turns")
    fb_list = fb_actions.add_parser("list", help="List locally stored tester feedback submissions (path-free)")
    fb_list.add_argument("--limit", type=int, default=20)
    fb_export = fb_actions.add_parser("export", help="Print one clean Markdown feedback report ready to paste")
    fb_export.add_argument("--id", dest="feedback_id", help="Local or remote feedback ID (defaults to most recent)")
    args = parser.parse_args(argv)
    if args.command == "api":
        return api_cli(args)
    if args.command == "feedback":
        return feedback_cli(args)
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
            allowed_tools_csv=args.allowed_tools,
            tools_sig=args.tools_sig,
            require_signed_allowlist=True,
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
                    launch_kwargs = {
                        "hotkey": args.hotkey,
                        "restart": args.restart,
                        "simple": getattr(args, "simple", False),
                    }
                    byos_arg = getattr(args, "byos", None)
                    if byos_arg is not None:
                        launch_kwargs["byos"] = byos_arg
                    launch_active(**launch_kwargs)
            elif args.command == "chat-poll":
                print(json.dumps(poll_claude(args.session, wait=args.wait, provider=args.provider)))
            else:
                print(json.dumps(acknowledge_claude(args.session, args.request_id, provider=args.provider)))
            return 0
        except ChatError as error:
            print(json.dumps({"status": "refused", "message": str(error)}))
            return 2
        except OSError:
            print(json.dumps({"status": "error", "message": "Local chat storage is unavailable."}))
            return 3
    if args.command == "market":
        from .bnet_api import BnetApiError, BnetClient
        from . import bnet_market
        try:
            client = BnetClient(region=args.region)
            if args.list_rulesets:
                result = bnet_market.list_rulesets(client, cache_only=args.cache_only, force_refresh=args.force_refresh)
            elif args.list_houses:
                result = bnet_market.list_houses(client, args.ruleset, cache_only=args.cache_only, force_refresh=args.force_refresh)
            elif args.compare_houses:
                result = bnet_market.compare_houses(
                    client,
                    ruleset_id=args.ruleset,
                    faction=args.faction,
                    item_id=args.item,
                    query=args.query,
                    ttl_seconds=args.ttl,
                    include_auctions=args.include_auctions,
                    cache_only=args.cache_only,
                    force_refresh=args.force_refresh,
                )
            else:
                if args.house is None:
                    raise BnetApiError("Specify --house <id> (or use --list-houses to inspect available auction houses).")
                result = bnet_market.price_summary(
                    client,
                    ruleset_id=args.ruleset,
                    house_id=args.house,
                    item_id=args.item,
                    query=args.query,
                    ttl_seconds=args.ttl,
                    cache_only=args.cache_only,
                    force_refresh=args.force_refresh,
                )
            print(bnet_market.as_text(result) if args.text else json.dumps(result, allow_nan=False))
            return 0
        except (BnetApiError, ValueError) as error:
            print(json.dumps({"status": "error", "message": str(error)}))
            return 2
    if args.command == "catalog":
        from .bnet_api import BnetApiError, BnetClient
        from . import bnet_catalogs
        try:
            client = BnetClient(region=args.region)
            if args.catalog_action == "ruleset":
                result = bnet_catalogs.ruleset_status(
                    client,
                    args.ruleset,
                    cache_only=args.cache_only,
                    force_refresh=args.force_refresh,
                )
            elif args.query:
                result = bnet_catalogs.search_catalog(
                    client,
                    args.kind,
                    args.query,
                    limit=args.limit,
                    cache_only=args.cache_only,
                )
            else:
                result = bnet_catalogs.fetch_catalog(
                    client,
                    args.kind,
                    cache_only=args.cache_only,
                    force_refresh=args.force_refresh,
                )
            print(bnet_catalogs.as_text(result) if args.text else json.dumps(result, allow_nan=False))
            return 0
        except (BnetApiError, ValueError) as error:
            print(json.dumps({"status": "error", "message": str(error)}))
            return 2
    if args.command == "live-test":
        from . import live_test_guide
        guide = live_test_guide.LiveTestGuide()
        if args.live_test_action == "list":
            info = guide.summary(chip=args.chip, moment=args.moment)
            print(live_test_guide.as_text(info) if args.text else json.dumps(info, allow_nan=False))
            return 0
        if args.live_test_action == "next":
            spoken = guide.next_prompt()
            print(spoken if args.text else json.dumps({"status": "ok", "spoken": spoken}, allow_nan=False))
            return 0
        if args.live_test_action == "goto":
            spoken = guide.goto(args.number)
            print(spoken if args.text else json.dumps({"status": "ok", "spoken": spoken}, allow_nan=False))
            return 0
        if args.live_test_action in {"moment", "edition"}:
            if args.live_test_action == "moment":
                spoken = guide.moment(args.moment)
            else:
                spoken = guide.set_edition(None if args.edition == "any" else args.edition)
            print(spoken if args.text else json.dumps({"status": "ok", "spoken": spoken}, allow_nan=False))
            return 0
        if args.live_test_action == "record":
            state, spoken = guide.record(args.outcome, item_id=args.item_id, note=args.note)
            print(spoken if args.text else json.dumps({"status": "ok", "spoken": spoken, "current": state.get("current")}, allow_nan=False))
            return 0
        if args.live_test_action == "status":
            info = guide.summary()
            print(guide.status_spoken() if args.text else json.dumps(info, allow_nan=False))
            return 0
        spoken = guide.reset()
        print(json.dumps({"status": "ok", "spoken": spoken}, allow_nan=False))
        return 0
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
        # Anchor to runtime root, not caller CWD: retries share one deduplication store.
        store = runtime_root() / "assist.sqlite"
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
            # A newer copy already in place (e.g. an addon-site update) is kept, never downgraded.
            skipped = [{"flavor": flavor, "installed": version, "reason": "newer than bundled"}
                       for flavor, version in getattr(installed, "skipped", None) or ()]
            if not installed and not skipped:
                raise SavedVariablesError("No WoW install that has been run was found; pass --wow-root.")
            follow = ("Enable WoW Companion Probe at character select, then /reload once and type /wfhprobe."
                      if args.probe else "Enable WoW Companion at character select, then /reload once.")
            report = {"status": "installed" if installed else "skipped", "flavors": list(installed), "next": follow}
            if skipped:
                report["skipped"] = skipped
                if not installed:
                    report["next"] = "The newer addon already installed was kept; nothing was copied."
            print(json.dumps(report))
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
            if getattr(args, "enrich_bnet", False):
                from .bnet_api import BnetClient
                from .bnet_items import enrich_character_report
                result = enrich_character_report(result, BnetClient())
            print(character.as_text(result) if args.text else json.dumps(result))
            return 0
        result = quests.report(quests.load(parsed), mtime, flavor=flavor, now=now)
        if getattr(args, "enrich_bnet", False):
            from .bnet_api import BnetClient
            from .bnet_quests import enrich_quest_report
            result = enrich_quest_report(result, BnetClient())
        print(quests.as_text(result) if args.text else json.dumps(result))
        return 0
    except SavedVariablesError as error:
        print(json.dumps({"status": "refused", "message": str(error)}))
        return 2
    except OSError:
        print(json.dumps({"status": "error", "message": "The WoW folder could not be read or written."}))
        return 3


def api_cli(args, *, config_path=None, credential_path=None, stdin_text=None, transport=None):
    """CLI handler for Sponsored Tester Key, BYOK, and BYOS configuration (never prints secrets or paths)."""
    import sys
    from .active_state import ACTIVE_CONFIG_PATH, load_active_config, save_active_config
    from .api_client import (
        API_PRESETS,
        check_api_access,
        default_api_config,
        gateway_models_for_protocol,
        normalize_api_config,
    )
    from .api_keys import CredentialStore, detect_key_input, encode_invite_token, redact_secrets
    from .chat import ChatError

    cfg_path = Path(ACTIVE_CONFIG_PATH if config_path is None else config_path)
    cred_path = Path(credential_path) if credential_path is not None else cfg_path.with_name("api-credentials.json")
    creds = CredentialStore(cred_path)
    try:
        if args.api_action == "status":
            cfg = load_active_config(cfg_path)
            api_cfg = normalize_api_config(cfg.get("api"))
            status = {
                "access_mode": cfg.get("access_mode", "byos"),
                "provider": cfg.get("provider", "claude"),
                "preset": api_cfg["preset"],
                "protocol": api_cfg["protocol"],
                "label": api_cfg["label"],
                "models": {
                    "main": api_cfg["main_model"],
                    "kickoff": api_cfg["kickoff_model"],
                    "vision": api_cfg["vision_model"],
                    "scout": api_cfg["scout_model"],
                },
                "privacy_acknowledged": api_cfg["privacy_acknowledged"],
                "credentials": creds.status(),
            }
            if args.check and status["access_mode"] in ("sponsored", "byok"):
                key = creds.load()
                if not key:
                    raise ChatError("No API key is configured.")
                status["check"] = check_api_access(
                    api_cfg, key, access_mode=status["access_mode"], transport=transport,
                )
            print(json.dumps(status, allow_nan=False))
            return 0
        if args.api_action == "set-byos":
            cfg = load_active_config(cfg_path)
            cfg["access_mode"] = "byos"
            cfg["provider"] = args.provider
            save_active_config(cfg, cfg_path)
            print(json.dumps({"status": "ok", "access_mode": "byos", "provider": args.provider}))
            return 0
        if args.api_action == "clear-key":
            removed = creds.clear()
            print(json.dumps({"status": "ok", "removed": removed}))
            return 0
        if args.api_action == "make-invite":
            raw_key = (sys.stdin.read() if stdin_text is None else stdin_text).strip()
            invite = encode_invite_token(args.url, raw_key, protocol=args.protocol, label=args.label)
            print(json.dumps({"status": "ok", "invite_token": invite}))
            return 0
        if args.api_action == "configure":
            raw_input = (sys.stdin.read() if stdin_text is None else stdin_text).strip()
            detected = detect_key_input(raw_input)
            cfg = load_active_config(cfg_path)
            if detected["kind"] == "invite":
                mode = "sponsored"
                api_cfg = default_api_config("gateway")
                api_cfg["base_url"] = detected["base_url"]
                api_cfg["protocol"] = detected["protocol"]
                api_cfg.update(gateway_models_for_protocol(detected["protocol"]))
                api_cfg["label"] = args.label or detected.get("label", "")
            else:
                preset = args.preset or detected.get("preset") or "openai"
                mode = "sponsored" if preset == "gateway" else "byok"
                api_cfg = default_api_config(preset)
                if args.base_url:
                    api_cfg["base_url"] = args.base_url
                if args.protocol:
                    api_cfg["protocol"] = args.protocol
                if args.label:
                    api_cfg["label"] = args.label
            if not api_cfg["base_url"]:
                raise ChatError("Pass --base-url or provide a wfh1: invite token.")
            api_cfg["privacy_acknowledged"] = bool(args.ack_privacy)
            saved_meta = creds.save(detected["api_key"])
            cfg["access_mode"] = mode
            cfg["provider"] = "api"
            cfg["api"] = normalize_api_config(api_cfg)
            save_active_config(cfg, cfg_path)
            print(json.dumps({
                "status": "ok",
                "access_mode": mode,
                "preset": cfg["api"]["preset"],
                "protocol": cfg["api"]["protocol"],
                "label": cfg["api"]["label"],
                "credentials": saved_meta,
            }))
            return 0
        return 2
    except ChatError as error:
        print(json.dumps({"status": "refused", "message": redact_secrets(str(error))}))
        return 2
    except OSError:
        print(json.dumps({"status": "error", "message": "Local API configuration storage is unavailable."}))
        return 3


def feedback_cli(args, *, config_path=None, session_root=None, feedback_root=None, credential_path=None, transport=None):
    from .active_state import ACTIVE_CONFIG_PATH, ACTIVE_ROOT, ActiveSessionStore, load_active_config
    from .api_keys import CredentialStore, redact_secrets
    from .chat import ChatError
    from .feedback import FeedbackStore, format_markdown_report, submit_feedback

    cfg_path = Path(ACTIVE_CONFIG_PATH if config_path is None else config_path)
    sroot = Path(ACTIVE_ROOT if session_root is None else session_root)
    froot = Path(feedback_root) if feedback_root is not None else (cfg_path.parent / "feedback")
    creds = CredentialStore(credential_path or cfg_path.with_name("api-credentials.json"))
    store = FeedbackStore(froot)
    try:
        if args.feedback_action == "list":
            items = store.list(limit=max(1, min(100, int(args.limit or 20))))
            summary = [
                {
                    "local_id": item.get("local_id"),
                    "remote_id": item.get("remote_id"),
                    "created_at": item.get("created_at"),
                    "category": item.get("category"),
                    "feature_area": item.get("feature_area"),
                    "source": item.get("source"),
                    "delivery_status": item.get("delivery_status"),
                    "message": str(item.get("message") or "")[:160],
                }
                for item in items
            ]
            print(json.dumps({"count": len(summary), "items": summary}, allow_nan=False))
            return 0
        if args.feedback_action == "export":
            target = store.get(args.feedback_id) if args.feedback_id else None
            if target is None and not args.feedback_id:
                recent = store.list(limit=1)
                target = recent[0] if recent else None
            if target is None:
                raise ChatError("No matching local feedback submission found.")
            print(format_markdown_report(target), end="")
            return 0
        if args.feedback_action == "submit":
            cfg = load_active_config(cfg_path)
            meta = None
            sid = cfg.get("active_session_id")
            if sid:
                try:
                    meta = ActiveSessionStore(sroot).load(sid)
                except ChatError:
                    meta = None
            saved = submit_feedback(
                args.message,
                category=args.category,
                feature_area=args.area,
                source="cli",
                include_behavioral=not bool(args.no_behavioral),
                include_recent_turns=True if args.include_turns else None,
                config=cfg,
                session_meta=meta,
                narrative=(meta or {}).get("narrative"),
                session_root=sroot,
                config_path=cfg_path,
                feedback_root=froot,
                credential_store=creds,
                transport=transport,
            )
            print(json.dumps({
                "status": saved.get("delivery_status"),
                "local_id": saved.get("local_id"),
                "remote_id": saved.get("remote_id"),
                "category": saved.get("category"),
                "feature_area": saved.get("feature_area"),
                "behavioral_summary": saved.get("behavioral_summary"),
                "delivery_error": saved.get("delivery_error") or None,
            }, allow_nan=False))
            return 0
        return 2
    except ChatError as error:
        print(json.dumps({"status": "refused", "message": redact_secrets(str(error))}))
        return 2
    except OSError:
        print(json.dumps({"status": "error", "message": "Local feedback storage is unavailable."}))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
