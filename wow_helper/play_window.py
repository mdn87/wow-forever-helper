"""Play mode: one compact always-on-top WoW companion window with Next up, Character, Quests, Ask, and Actions."""

from copy import deepcopy
from pathlib import Path
import time
import uuid

from . import wtf
from .activities import FLAVORS, profile_settings
from .chat import ChatError
from .chat_window import ChatWindow
from .interface import WindowOpacity
from .journal_ui import style_journal_tree
from .play_state import (
    PLAY_DEFAULT_BOUNDS,
    PLAY_MINIMUM,
    character_strip_summary,
    next_up_summary,
    pick_provider,
)
from .theme import BusyBar, menu as themed_menu, palette, settings_icon
from .window_frame import WindowFrame
from .window_state import window_bounds

RESTART_LABEL = "Restart companion (load updates)"


class PlayChatView(ChatWindow):
    """Single rolling Ask conversation embedded in the Play window, without Dev pickers/plumbing."""

    play_mode = True

    def __init__(self, root, service, *, activity, window_id, edition="_forever_",
                 journal_id=None, state=None, on_change=None, open_session_keys=None,
                 provider_probe=None, preferred_provider=None, on_tick_cb=None):
        self.kind = "chat"
        self.activity = activity
        self.window_id = str(window_id)
        self.journal_id = str(uuid.UUID(journal_id)) if self._valid_id(journal_id) else str(uuid.uuid4())
        self.profile = profile_settings("chat", {"flavor": edition, "web_research": True})
        self.notebook_drafts = {}
        self._notebooks = {}
        self._gear_dialog = None
        self._bookmark_dialog = None
        self._resume_dialog = None
        self._open_journal_dialog = None
        self._screen_dialog = None
        self._journal_sheet = None
        self._markup_dialog = None
        self.image_name = None
        self.quest_chats = {}
        self.book = None
        self.resume_conversation = None
        self.provider_probe = provider_probe
        self.preferred_provider = preferred_provider
        self._provider_list = []
        self._on_tick_cb = on_tick_cb
        self.activity_notice = None
        super().__init__(
            root, service, embedded=True, state=state, on_change=on_change,
            open_session_keys=open_session_keys,
        )
        self.activity_notice = self.tk.StringVar(master=root, value="")
        self.activity_notice.trace_add("write", self._mirror_notice)
        # Hide Dev-mode session/model/ID plumbing chrome while keeping widgets intact for compatibility.
        self.selector.pack_forget()
        self.subtitle_label.pack_forget()
        self.draft_anchor.pack_forget()
        self._reply_pin_btn.pack_forget()
        self.status.set("Ready · Ask any WoW question")

    def on_tick(self):
        if not self.closed and self._on_tick_cb is not None:
            self._on_tick_cb()

    @staticmethod
    def _valid_id(raw):
        try:
            uuid.UUID(str(raw))
            return True
        except (ValueError, TypeError, AttributeError):
            return False

    def _mirror_notice(self, *_):
        if not self.closed:
            msg = self.activity_notice.get()
            if msg:
                self.status.set(msg)

    def active_quest_chat(self):
        return None

    def set_edition(self, flavor):
        self.profile["flavor"] = flavor

    def record_usage(self, feature, action):
        from .usage_study import record
        record(self.activity.storage, feature, action)

    def send_prepared(self, packet, session_key, request_id):
        if not self.selected or self.selected.key != session_key:
            self.activity_notice.set("The conversation changed. Prepare a new request.")
            return False
        if self.jobs - {"history", "guides", "active-sessions"}:
            self.activity_notice.set("Wait for the current action to finish, then try again.")
            return False
        try:
            message = self.activity.request_message(packet, request_id)
        except (OSError, ValueError):
            self.activity_notice.set("The preparation bundle could not be saved. Nothing was sent.")
            return False
        return self.send_message(message, request_id=request_id)

    def show_live_gear(self):
        from .gear_ui import GearDialog
        if self._gear_dialog:
            self._gear_dialog.root.lift()
        else:
            self._gear_dialog = GearDialog(self)

    def show_fight_question(self):
        self.record_usage("fight", "open")
        from .fight_question import FightQuestion
        if "fight" in self._notebooks:
            self._notebooks["fight"].root.lift()
        else:
            self._notebooks["fight"] = FightQuestion(self)

    def show_combat_coaching(self):
        self.record_usage("combat", "open")
        from .combat_coach import CombatNotebook
        if "combat" in self._notebooks:
            self._notebooks["combat"].root.lift()
        else:
            self._notebooks["combat"] = CombatNotebook(self)

    def bookmark_moment(self):
        if self._bookmark_dialog:
            self._bookmark_dialog.root.lift()
            return
        from .journal_ui import BookmarkDialog
        try:
            self._bookmark_dialog = BookmarkDialog(self)
        except ChatError as error:
            self.activity_notice.set(str(error))

    def resume_session(self):
        from .journal_ui import ResumeDialog
        if self._resume_dialog:
            self._resume_dialog.root.lift()
            return
        try:
            self._resume_dialog = ResumeDialog(self)
        except ChatError as error:
            self.activity_notice.set(str(error))

    def show_goals(self, journal_id=None, note_id=None):
        self.record_usage("goals", "open")
        from .journal_ui import ResumeDialog
        if self._resume_dialog:
            self._resume_dialog.goals_only = True
            self._resume_dialog.reload(note_id)
            self._resume_dialog.root.lift()
            return
        try:
            self._resume_dialog = ResumeDialog(self, goals_only=True, journal_id=journal_id)
            if note_id:
                self._resume_dialog.reload(note_id)
        except ChatError as error:
            self.activity_notice.set(str(error))

    def close(self):
        if self._gear_dialog:
            self._gear_dialog.close()
        for dialog in list(self._notebooks.values()):
            dialog.close()
        for dialog in (self._bookmark_dialog, self._resume_dialog, self._open_journal_dialog,
                       self._screen_dialog, self._journal_sheet, self._markup_dialog):
            if dialog is not None:
                dialog.close()
        super().close()


class PlayWindow:
    """Single compact always-on-top window for WoW Play mode."""

    def __init__(self, manager, state):
        from tkinter import ttk

        self.manager = manager
        self.id = str(uuid.uuid4())
        self.layout_key = self.id
        self.number = 1
        self.kind = "play_mode"
        self.card = None
        self.display = None
        self.display_area = None
        self.pin = None
        self.closed = False
        self.state = deepcopy(state)
        self.edition = state.get("edition", "_forever_")
        self.preferred_provider = state.get("provider")
        self.bounds = window_bounds(state.get("bounds") or PLAY_DEFAULT_BOUNDS, manager.areas, PLAY_MINIMUM)
        self.caption = f"WoW Forever Helper · {wtf.edition_label(self.edition)}"
        self.quest_report = None
        self.char_report = None
        self._gear_links = {}
        self._snapshot_busy = False
        self._pending_snapshot_refresh = True

        tk = manager.tk
        self.tk = tk
        self.root = tk.Toplevel(manager.root)
        self.root._companion_manager = manager
        self.root.withdraw()
        colors = palette(self.root)
        self.root.configure(bg=colors.BACKGROUND)
        self.root.minsize(*PLAY_MINIMUM)
        self.topmost = tk.BooleanVar(master=self.root, value=state.get("topmost", True))
        self.remember = tk.BooleanVar(master=self.root, value=state.get("remember", True))
        self.auto_refresh = tk.BooleanVar(master=self.root, value=state.get("auto_refresh", True))
        self.edition_var = tk.StringVar(master=self.root, value=wtf.edition_label(self.edition))
        self.root.attributes("-topmost", self.topmost.get())
        self.root.protocol("WM_DELETE_WINDOW", lambda: manager.close_window(self))
        self.root.bind("<Configure>", self._configure, add="+")
        self._place()

        self.chrome = WindowFrame(self.root, title=self.caption,
                                  close=lambda: manager.close_window(self), minimum=PLAY_MINIMUM)
        self.root.title(self.caption)
        surface = self.chrome.content

        # Compact Play toolbar (no + New, no session combobox, no + Chat, no Search clutter).
        bar = self.toolbar = tk.Frame(surface, bg=colors.BACKGROUND, padx=8, pady=5)
        bar.pack(fill="x")
        self.quests_button = ttk.Button(bar, text="Quests", command=self.toggle_quests)
        self.quests_button.pack(side="left", padx=(0, 4))

        self.actions_button = ttk.Menubutton(bar, text="Actions", style="TMenubutton")
        self.actions_menu = themed_menu(self.actions_button)
        self.actions_button.configure(menu=self.actions_menu)
        self.actions_button.pack(side="left", padx=(0, 4))

        options = self.menu_button = ttk.Menubutton(
            bar, text="Settings", image=settings_icon(self.root), style="Settings.TMenubutton",
        )
        options.pack(side="right", padx=(4, 0))
        self.refresh_snapshot_button = ttk.Button(
            bar, text="↻ Refresh", style="Agent.TButton", command=self.refresh_snapshot,
        )
        self.refresh_snapshot_button.pack(side="right", padx=(4, 0))

        # Flat, scannable Play Settings menu.
        self.options_menu = themed_menu(options)
        options.configure(menu=self.options_menu)
        self.edition_menu = themed_menu(self.options_menu)
        for label, flavor in FLAVORS.items():
            self.edition_menu.add_radiobutton(
                label=label, variable=self.edition_var, value=label,
                command=lambda f=flavor: self.set_edition(f),
            )
        self.options_menu.add_checkbutton(
            label="Keep above other windows", variable=self.topmost, command=self.set_topmost,
        )
        self.options_menu.add_checkbutton(
            label="Remember draft and recent chat", variable=self.remember, command=manager.schedule_save,
        )
        self.options_menu.add_checkbutton(
            label="Auto-refresh snapshot after /reload", variable=self.auto_refresh, command=manager.schedule_save,
        )
        self.options_menu.add_cascade(label="Game edition", menu=self.edition_menu)
        self.options_menu.add_separator()
        self.options_menu.add_command(
            label="WoW setup & addon health…", command=lambda: manager.show_setup_health(self),
        )
        self.options_menu.add_command(
            label="Voice input…  Keypad -", command=lambda: manager.show_voice_input(self),
        )
        self.options_menu.add_command(
            label="Hands-free voice (Lugos Voice)…", command=lambda: manager.show_handsfree_voice(self),
        )
        self.options_menu.add_command(
            label="Interface & transparency…", command=lambda: manager.show_interface(self),
        )
        self.options_menu.add_command(
            label="Chat appearance…", command=lambda: self.view.show_appearance(),
        )
        self.options_menu.add_command(
            label="Start fresh conversation", command=self.start_fresh_conversation,
        )
        self.options_menu.add_separator()
        self.options_menu.add_command(
            label="Switch to Dev mode", command=lambda: manager.switch_mode("dev"),
        )
        self.options_menu.add_command(
            label="Hide helper", command=manager.hide_all, state="disabled",
        )
        self.hide_menu_index = self.options_menu.index("end")
        self.options_menu.add_command(
            label=RESTART_LABEL, command=manager.restart, state="disabled",
        )
        self.options_menu.add_command(
            label="Quit companion (stops shortcut)", command=manager.close,
        )

        # Notice & active-mode badge strips.
        self.notice = tk.StringVar(master=self.root)
        self._system_notice = ""
        self._user_notice = ""
        self.notice_label = tk.Label(
            surface, textvariable=self.notice, bg=colors.BACKGROUND, fg=colors.MUTED,
            anchor="w", justify="left", padx=8, pady=3, wraplength=400, font=("Segoe UI", 8),
        )
        self.mode_bar = tk.Frame(surface, bg=colors.BACKGROUND, padx=8, pady=2)
        self._mode_badges = []

        self.body = tk.Frame(surface, bg=colors.PANEL)
        self.body.pack(fill="both", expand=True)

        # Next up card (reusing quests.plan ordering).
        self.next_card = tk.Frame(
            self.body, bg=colors.PANEL, padx=10, pady=8,
            highlightthickness=1, highlightbackground=colors.EDGE,
        )
        self.next_card.pack(fill="x", padx=8, pady=(6, 4))
        next_hdr = tk.Frame(self.next_card, bg=colors.PANEL)
        next_hdr.pack(fill="x")
        tk.Label(
            next_hdr, text="NEXT UP", bg=colors.PANEL, fg=colors.ACCENT,
            font=("Segoe UI", 8, "bold"), anchor="w",
        ).pack(side="left")
        self.freshness_var = tk.StringVar(master=self.root, value="Loading snapshot…")
        self.freshness_label = tk.Label(
            next_hdr, textvariable=self.freshness_var, bg=colors.PANEL, fg=colors.MUTED,
            font=("Segoe UI", 8), anchor="e",
        )
        self.freshness_label.pack(side="right")
        self.next_title_var = tk.StringVar(master=self.root, value="Reading your WoW snapshot…")
        self.next_title_label = tk.Label(
            self.next_card, textvariable=self.next_title_var, bg=colors.PANEL, fg=colors.TEXT,
            font=("Segoe UI", 10, "bold"), anchor="w", justify="left", wraplength=410,
        )
        self.next_title_label.pack(fill="x", pady=(3, 1))
        self.next_detail_var = tk.StringVar(master=self.root, value="")
        self.next_detail_label = tk.Label(
            self.next_card, textvariable=self.next_detail_var, bg=colors.PANEL, fg=colors.MUTED,
            font=("Segoe UI", 9), anchor="w", justify="left", wraplength=410,
        )
        self.next_detail_label.pack(fill="x")
        next_actions = tk.Frame(self.next_card, bg=colors.PANEL)
        next_actions.pack(fill="x", pady=(5, 0))
        self.ask_how_button = ttk.Button(
            next_actions, text="Ask how", style="Agent.TButton", command=self.ask_next_how, state="disabled",
        )
        self.ask_how_button.pack(side="left", padx=(0, 4))
        self.ask_why_button = ttk.Button(
            next_actions, text="Ask why", style="Agent.TButton", command=self.ask_next_why, state="disabled",
        )
        self.ask_why_button.pack(side="left", padx=(0, 4))
        self.setup_cta_button = ttk.Button(
            next_actions, text="Set up WoW addon…", style="Primary.TButton",
            command=lambda: manager.show_setup_health(self),
        )
        self.snapshot_busy_bar = BusyBar(self.next_card, fill="x", pady=(4, 0))

        # Compact Character strip + collapsible aligned gear table.
        self.char_wrap = tk.Frame(
            self.body, bg=colors.PANEL, padx=10, pady=5,
            highlightthickness=1, highlightbackground=colors.EDGE,
        )
        self.char_wrap.pack(fill="x", padx=8, pady=(0, 4))
        char_row = tk.Frame(self.char_wrap, bg=colors.PANEL)
        char_row.pack(fill="x")
        self.char_strip_var = tk.StringVar(master=self.root, value="Character: waiting for snapshot…")
        self.char_strip_label = tk.Label(
            char_row, textvariable=self.char_strip_var, bg=colors.PANEL, fg=colors.TEXT,
            font=("Segoe UI", 9), anchor="w", justify="left", wraplength=330,
        )
        self.char_strip_label.pack(side="left", fill="x", expand=True)
        self.char_expanded = bool(state.get("character_expanded", False))
        self.gear_toggle_button = ttk.Button(
            char_row, text="Gear ▴" if self.char_expanded else "Gear ▾",
            style="Agent.TButton", command=self.toggle_gear_drawer,
        )
        self.gear_toggle_button.pack(side="right", padx=(4, 0))

        self.gear_drawer = tk.Frame(self.char_wrap, bg=colors.PANEL, pady=4)
        self.gear_repair_var = tk.StringVar(master=self.root, value="")
        self.gear_repair_label = tk.Label(
            self.gear_drawer, textvariable=self.gear_repair_var, bg=colors.PANEL, fg=colors.ACCENT,
            font=("Segoe UI", 8, "bold"), anchor="w",
        )
        gear_table_wrap = tk.Frame(self.gear_drawer, bg=colors.PANEL)
        gear_table_wrap.pack(fill="both", expand=True)
        self.gear_tree = ttk.Treeview(
            gear_table_wrap, columns=("ilvl", "durability"), show="tree headings",
            selectmode="browse", height=5, style="Journal.Treeview",
        )
        self.gear_tree.heading("#0", text="Slot")
        self.gear_tree.heading("ilvl", text="Item level")
        self.gear_tree.heading("durability", text="Durability")
        self.gear_tree.column("#0", width=130, minwidth=85, stretch=True)
        self.gear_tree.column("ilvl", width=75, minwidth=55, anchor="e", stretch=False)
        self.gear_tree.column("durability", width=95, minwidth=70, anchor="e", stretch=False)
        gear_scroll = ttk.Scrollbar(gear_table_wrap, command=self.gear_tree.yview)
        self.gear_tree.configure(yscrollcommand=gear_scroll.set)
        gear_scroll.pack(side="right", fill="y")
        self.gear_tree.pack(side="left", fill="both", expand=True)
        self.gear_tree.bind("<Double-1>", self._open_gear_link)
        self.gear_tree.bind("<Return>", self._open_gear_link)
        self._refresh_gear_theme()
        if self.char_expanded:
            self.gear_drawer.pack(fill="x", pady=(4, 0))

        # Ask conversation host (fills remaining height).
        self.chat_host = tk.Frame(self.body, bg=colors.PANEL)
        self.chat_host.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.view = PlayChatView(
            self.chat_host, manager.service_factory(),
            activity=manager.activity_factory(),
            window_id=self.id,
            edition=self.edition,
            journal_id=state.get("journal_id"),
            state=state.get("chat"),
            on_change=lambda: manager.schedule_save(),
            open_session_keys=manager.open_session_keys,
            provider_probe=manager.provider_probe,
            preferred_provider=self.preferred_provider,
            on_tick_cb=self._on_tick,
        )

        # Populate Actions popup menu (wired to PlayChatView dialogs).
        self.actions_menu.add_command(label="Gear compare…  Ctrl+Alt+F9", command=self.view.show_live_gear)
        self.actions_menu.add_command(label="Fight question… (combat log)", command=self.view.show_fight_question)
        self.actions_menu.add_command(label="Bookmark this moment…", command=self.view.bookmark_moment)
        self.actions_menu.add_command(label="Goals & resume…", command=self.view.resume_session)

        self.root.deiconify()
        self.chrome.apply_native()
        self.opacity = WindowOpacity(self.root, lambda: manager.display_settings)
        self.refresh_menu()

    @property
    def minimum(self):
        return PLAY_MINIMUM

    @property
    def restart_menu_index(self):
        return self.options_menu.index(RESTART_LABEL)

    def _refresh_gear_theme(self):
        style_journal_tree(self.gear_tree)
        colors = palette(self.gear_tree)
        self.gear_tree.tag_configure("low", foreground=colors.ACCENT)
        self.gear_tree._companion_theme_refresh = self._refresh_gear_theme
        self.gear_repair_label.configure(bg=colors.PANEL, fg=colors.ACCENT)

    def refresh_menu(self):
        self.options_menu.entryconfigure(
            self.hide_menu_index,
            state="normal" if self.manager.can_reopen else "disabled",
            label=(f"Hide helper ({self.manager.access.shortcut} reopens)"
                   if self.manager.can_reopen else "Hide helper (shortcut unavailable)"),
        )
        self.options_menu.entryconfigure(
            self.restart_menu_index,
            state="normal" if self.manager.can_restart else "disabled",
        )

    def set_topmost(self):
        self.root.update_idletasks()
        self.root.attributes("-topmost", self.topmost.get())
        self.manager.schedule_save()

    def set_edition(self, flavor):
        if flavor not in FLAVORS.values() or flavor == self.edition:
            return
        self.edition = flavor
        self.edition_var.set(wtf.edition_label(flavor))
        self.caption = f"WoW Forever Helper · {wtf.edition_label(flavor)}"
        self.root.title(self.caption)
        self.chrome.caption.set(self.caption)
        self.view.set_edition(flavor)
        self.manager.schedule_save()
        self.refresh_snapshot()

    def set_notice(self, message, *, system=False):
        if system:
            self._system_notice = message or ""
        else:
            self._user_notice = message or ""
        shown = self._system_notice or self._user_notice
        self.notice.set(shown)
        if shown:
            self.notice_label.pack(side="bottom", fill="x", before=self.body)
        else:
            self.notice_label.pack_forget()

    def refresh_mode_badges(self):
        from tkinter import ttk
        if self.closed:
            return
        for badge in self._mode_badges:
            badge.destroy()
        self._mode_badges = []
        items = []
        if self.manager.handsfree.connected and self.manager.handsfree.window is self:
            items.append(("● Hands-free", lambda: self.manager.show_handsfree_voice(self)))
        voice = self.manager._voice_dialog
        if voice is not None and voice.window is self and voice.dictation is not None:
            items.append(("● Mic (Keypad -)", lambda: self.manager.show_voice_input(self)))
        gear = getattr(self.view, "_gear_dialog", None)
        if gear is not None and not gear.closed and gear.key is not None and gear.key.available:
            items.append(("● Live gear (Ctrl+Alt+F9)", self.view.show_live_gear))
        for label, command in items:
            btn = ttk.Button(self.mode_bar, text=label, style="Agent.TButton", command=command)
            btn.pack(side="left", padx=(0, 4))
            self._mode_badges.append(btn)
        if items:
            if not self.mode_bar.winfo_manager():
                self.mode_bar.pack(before=self.body, fill="x")
        elif self.mode_bar.winfo_manager():
            self.mode_bar.pack_forget()

    def toggle_gear_drawer(self):
        self.char_expanded = not self.char_expanded
        if self.char_expanded:
            self.gear_drawer.pack(fill="x", pady=(4, 0))
            self.gear_toggle_button.configure(text="Gear ▴")
        else:
            self.gear_drawer.pack_forget()
            self.gear_toggle_button.configure(text="Gear ▾")
        self.manager.schedule_save()

    def toggle_quests(self):
        # Implemented in Slice 4; safe no-op notice in Slice 2 shell.
        self.set_notice("Refresh reads your saved quests; quest targeting drawer lands in the next slice.")

    def ask_next_how(self):
        # Implemented in Slice 3.
        self.set_notice("Ask how will send to Play chat once Ask is wired.")

    def ask_next_why(self):
        # Implemented in Slice 3.
        self.set_notice("Ask why will send to Play chat once Ask is wired.")

    def start_fresh_conversation(self):
        self.view.selected = None
        self.view.desired_key = None
        self.view.session_title = ""
        self.view.last_messages = None
        self.view._show([])
        self.view.status.set("Ready for a fresh conversation.")
        self.manager.schedule_save()

    def _on_tick(self):
        if self.closed:
            return
        if self._pending_snapshot_refresh and not self.view.busy and not self._snapshot_busy:
            self._pending_snapshot_refresh = False
            self.refresh_snapshot()

    def refresh_snapshot(self):
        if self.closed:
            return
        if self._snapshot_busy or self.view.busy:
            self._pending_snapshot_refresh = True
            return
        flavor = self.edition
        self._snapshot_busy = True
        self.refresh_snapshot_button.configure(state="disabled")
        self.snapshot_busy_bar.set(True)

        def read():
            return self.view.activity.reports(["quests", "character"], flavor)

        def done(result, error):
            self._snapshot_busy = False
            if self.closed:
                return
            self.refresh_snapshot_button.configure(state="normal")
            self.snapshot_busy_bar.set(False)
            if error:
                self._render_missing_snapshot(error)
                return
            self._apply_reports(result)

        if not self.view._submit("play-snapshot", read, on_result=done):
            self._snapshot_busy = False
            self._pending_snapshot_refresh = True
            self.refresh_snapshot_button.configure(state="normal")
            self.snapshot_busy_bar.set(False)

    def _render_missing_snapshot(self, error):
        self.quest_report = None
        self.char_report = None
        self.quests_button.configure(text="Quests")
        self.freshness_var.set(f"{wtf.edition_label(self.edition)} · no snapshot yet")
        self.next_title_var.set("Connect your WoW snapshot to see Next up")
        self.next_detail_var.set(str(error))
        self.ask_how_button.configure(state="disabled")
        self.ask_why_button.configure(state="disabled")
        if not self.setup_cta_button.winfo_manager():
            self.setup_cta_button.pack(side="right")
        self.char_strip_var.set("Character: no snapshot yet")
        self._populate_gear_table([])

    def _apply_reports(self, reports):
        self.quest_report = reports.get("quests")
        self.char_report = reports.get("character")
        if self.setup_cta_button.winfo_manager():
            self.setup_cta_button.pack_forget()
        qdata = self.quest_report.get("data") if isinstance(self.quest_report, dict) else None
        summary = next_up_summary(qdata)
        if summary:
            count = summary["quest_count"]
            self.quests_button.configure(text=f"Quests ({count})" if count else "Quests")
            self.freshness_var.set(summary["freshness"])
            colors = palette(self.root)
            self.freshness_label.configure(fg=colors.ACCENT if summary["stale"] else colors.MUTED)
            self.next_title_var.set(summary["title"])
            self.next_detail_var.set(summary["detail"])
            has_quest = summary["quest"] is not None
            self.ask_how_button.configure(state="normal" if has_quest else "disabled")
            self.ask_why_button.configure(state="normal" if has_quest else "disabled")
        cdata = self.char_report.get("data") if isinstance(self.char_report, dict) else None
        strip = character_strip_summary(cdata)
        self.char_strip_var.set(strip["text"])
        colors = palette(self.root)
        self.char_strip_label.configure(fg=colors.ACCENT if strip["warn"] else colors.TEXT)
        self._populate_gear_table(cdata.get("gear", []) if isinstance(cdata, dict) else [])

    def _populate_gear_table(self, gear):
        self.gear_tree.delete(*self.gear_tree.get_children())
        self._gear_links.clear()
        low_slots = []
        if not gear:
            self.gear_tree.insert("", "end", text="No equipped gear recorded in this snapshot.", values=("", ""))
        else:
            for idx, item in enumerate(gear):
                slot = str(item.get("slot") or "").title()
                ilvl = str(item.get("ilvl")) if item.get("ilvl") else "—"
                dur = item.get("durability_percent")
                tags = ()
                if dur is None:
                    dur_str = "—"
                elif dur == 0:
                    dur_str = "Broken [LOW]"
                    low_slots.append(slot)
                    tags = ("low",)
                elif dur < 35:
                    dur_str = f"{dur}% [LOW]"
                    low_slots.append(slot)
                    tags = ("low",)
                else:
                    dur_str = f"{dur}%"
                iid = f"pgear-{idx}"
                self.gear_tree.insert("", "end", iid=iid, text=slot, values=(ilvl, dur_str), tags=tags)
                if item.get("link"):
                    self._gear_links[iid] = item["link"]
        if low_slots:
            self.gear_repair_var.set(f"Repair check: low durability (<35%) on {', '.join(low_slots)}.")
            if not self.gear_repair_label.winfo_manager():
                self.gear_repair_label.pack(fill="x", before=self.gear_tree.master)
        else:
            self.gear_repair_var.set("")
            if self.gear_repair_label.winfo_manager():
                self.gear_repair_label.pack_forget()

    def _open_gear_link(self, _event=None):
        import webbrowser
        from .markdown_text import valid_http_url
        sel = self.gear_tree.selection()
        url = self._gear_links.get(sel[0]) if sel else None
        safe = valid_http_url(url or "")
        if safe:
            try:
                webbrowser.open(safe)
            except (OSError, webbrowser.Error):
                pass
            return "break"

    def _place(self):
        b = self.bounds
        geometry = f"{b['width']}x{b['height']}+{b['x']}+{b['y']}"
        if hasattr(self, "chrome"):
            self.chrome.place(geometry)
        else:
            self.root.geometry(geometry)

    def _configure(self, event):
        if event.widget is not self.root or self.closed:
            return
        wrap = max(180, event.width - 44)
        if getattr(self, "_wrap_width", None) != wrap:
            self._wrap_width = wrap
            self.notice_label.configure(wraplength=max(200, event.width - 24))
            self.next_title_label.configure(wraplength=wrap)
            self.next_detail_label.configure(wraplength=wrap)
            self.char_strip_label.configure(wraplength=max(160, event.width - 110))
        if self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.capture_bounds()
            self.manager.schedule_save()

    def capture_bounds(self):
        if self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.bounds = {
                "width": self.root.winfo_width(), "height": self.root.winfo_height(),
                "x": self.root.winfo_x(), "y": self.root.winfo_y(),
            }
        return dict(self.bounds)

    def play_snapshot(self):
        return {
            "version": 1,
            "bounds": self.capture_bounds(),
            "topmost": self.topmost.get(),
            "remember": self.remember.get(),
            "edition": self.edition,
            "provider": self.preferred_provider,
            "auto_refresh": self.auto_refresh.get(),
            "quests_drawer_open": self.state.get("quests_drawer_open", False),
            "quests_popout_open": self.state.get("quests_popout_open", False),
            "quests_popout_bounds": self.state.get("quests_popout_bounds"),
            "character_expanded": self.char_expanded,
            "onboarding_dismissed": self.state.get("onboarding_dismissed", False),
            "journal_id": self.view.journal_id,
            "chat": self.view.snapshot(self.remember.get()),
        }

    def dispose(self):
        if self.closed:
            return
        self.closed = True
        if self.manager._voice_dialog and self.manager._voice_dialog.window is self:
            self.manager._voice_dialog.close()
        if self.manager._handsfree_dialog and self.manager._handsfree_dialog.window is self:
            self.manager._handsfree_dialog.close()
        self.manager.handsfree.window_closed(self)
        for attr in ("_interface_dialog", "_layouts_dialog", "_command_library_dialog",
                     "_search_dialog", "_activity_dialog", "_usage_dialog", "_setup_health_dialog"):
            dialog = getattr(self.manager, attr, None)
            if dialog is not None and getattr(dialog, "parent", None) is self.root:
                dialog.close()
        self.opacity.close()
        if self.view:
            self.view.close()
        self.root.destroy()
