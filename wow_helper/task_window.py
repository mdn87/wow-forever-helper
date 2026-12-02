"""Companion reports, local journals, image previews, and explicit agent setup."""

from datetime import datetime
from collections import deque
from pathlib import Path
import re
import uuid

from .activities import FLAVORS, SKILLS, STEPS, TYPES, ActivityService, current_edition, packet_overview, packet_preview, profile_settings
from .appearance import style_text
from .chat import ChatError, ChatService, read_json, write_json
from .chat_window import ChatWindow, BACKGROUND_JOBS
from .flow_row import FlowRow
from .guidance import guidance, quest_tier
from .theme import BusyBar, palette, ui_font, scaled_px
from .quest_chat import MAX_QUEST_CHATS, OPENING, QuestChat, quest_context, quest_identity
from .quests import age_text
from .window_frame import WindowFrame, setup_dialog


def text_box(tk, parent, **options):
    from tkinter import ttk
    frame = tk.Frame(parent, bg=palette(parent).PANEL)
    frame.pack(fill="both", expand=True)
    text = tk.Text(frame, wrap="word", width=1, height=1, relief="flat", padx=8, pady=5, **options)
    scroll = ttk.Scrollbar(frame, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    return text


def replace_text(widget, body):
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", body)
    widget.configure(state="disabled")


class TaskWindow(ChatWindow):
    def __init__(self, root, service, *, kind="chat", activity=None, window_id=None,
                 service_factory=ChatService, resume_conversation=None, touch=False, **kwargs):
        import tkinter as tk
        from tkinter import ttk
        state = kwargs.get("state")
        state = state if isinstance(state, dict) else {}
        self.kind = kind
        self.touch = bool(touch)
        self.window_id = str(uuid.UUID(window_id)) if self._valid_id(window_id) else str(uuid.uuid4())
        self.resume_conversation = resume_conversation
        self._resume_dialog = None
        self.activity = activity or ActivityService()
        self.profile = profile_settings(kind, state.get("profile"))
        raw = state.get("activity")
        raw = raw if isinstance(raw, dict) else {}
        from .notebook_ui import notebook_drafts
        self.notebook_drafts = notebook_drafts(raw.get("notebooks"))
        self._notebooks = {}
        self._chain_dialog = None
        self._gear_dialog = None
        self.chain_keys = {k: v for k, v in raw.get('chain_keys', {}).items()
                           if isinstance(k, str) and isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', k)
                           and re.fullmatch('[0-9a-f]{64}', v)} if isinstance(raw.get('chain_keys'), dict) else {}
        self.chain_keys = dict(list(self.chain_keys.items())[-32:])
        self.journal_id = str(uuid.UUID(raw.get("journal_id", window_id))) if self._valid_id(raw.get("journal_id", window_id)) else str(uuid.uuid4())
        self.image_name = raw.get("image") if isinstance(raw.get("image"), str) else None
        self.last_setup = raw.get("last_setup") if isinstance(raw.get("last_setup"), str) else ""
        pending = raw.get("pending_note")
        self.pending_note = (pending if isinstance(pending, dict) and self._valid_id(pending.get("id"))
                             and isinstance(pending.get("body"), str) and isinstance(pending.get("name"), str) else None)
        self._setup_dialog = self._request_dialog = None
        self._markup_dialog = None
        self._bookmark_dialog = None
        self._open_journal_dialog = None
        self._preview_image = None
        self._source_image = None
        self._image_after = None
        self.buttons = []
        self.quest_chats = {}
        self.service_factory = service_factory
        self.shared_toolbar = kwargs.get("toolbar")
        self._saved_quest_chats = {}
        self.panel_report = {}
        self._panel_base = ""
        self._view_ready = False
        self._fresh_refresh = "activity" not in state and self.profile["refresh_on_open"] and kind in {"quests", "character"}
        self._guide_queue = deque()
        self._guidance = guidance(self.activity.storage)
        self.guide_keys = {k: v for k, v in raw.get("guide_keys", {}).items()
                           if isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)} if isinstance(raw.get("guide_keys"), dict) else {}
        self.gear_key = raw.get("gear_key") if isinstance(raw.get("gear_key"), str) and re.fullmatch(r"[0-9a-f]{64}", raw["gear_key"]) else None
        self._gear_guide = None
        self._report_generation = 0
        self.book = None
        self.outer = root
        self.activity_notice = tk.StringVar(master=root, value=self.last_setup)
        self.journal_name = tk.StringVar(master=root, value="My journal")
        chat_root = root
        if kind != "chat":
            self.book = ttk.Notebook(root, style="Touch.TNotebook" if self.touch else "TNotebook")
            self.book.pack(fill="both", expand=True)
            self.panel = tk.Frame(self.book, bg=palette(root).PANEL)
            chat_root = tk.Frame(self.book, bg=palette(root).PANEL)
            self.book.add(self.panel, text=TYPES[kind][0])
            self.book.add(chat_root, text="Chat")
        super().__init__(chat_root, service, **kwargs)
        if self.book is None:
            self.activity_notice.trace_add("write", self._mirror_activity_notice)
        menus = self.menus
        menus.top.insert_command(0, label="Bookmark this moment…", command=self.bookmark_moment)
        menus.top.insert_command(1, label="Ask about the last fight…", command=self.show_fight_question)
        menus.conversation.add_command(label="Prepare opening request…", command=self.prepare_request)
        menus.windows.add_command(label="Window setup…", command=self.show_setup)
        menus.windows.add_command(label="Save window preset…", command=self.save_preset)
        menus.windows.add_command(label="Load window preset…", command=self.load_preset)
        menus.tools.add_command(label="Live gear comparison…", command=self.show_live_gear)
        menus.tools.add_command(label="Post-fight coaching…", command=self.show_combat_coaching)
        menus.tools.add_command(label="Goals and wishlist…", command=self.show_goals)
        menus.tools.add_command(label="Edit reviewed image…", command=self.edit_image,
                                state="normal" if kind == "screen" else "disabled")
        menus.tools.add_separator()
        menus.tools.add_command(label="Session economy analysis…", command=self.show_economy_notebook)
        menus.tools.add_command(label="Addon troubleshooting…", command=self.show_addon_troubleshooting)
        menus.tools.add_command(label="Build tutor and experiments…", command=self.show_build_tutor)
        menus.tools.add_command(label="Dungeon route walkthrough…", command=self.show_route_notebook)
        if self.book is not None:
            self._build_panel(raw)
            if kind == "quests":
                self._restore_quest_chats(raw.get("quest_chats"))
            index = raw.get("tab", 0)
            self.book.select(index if type(index) is int and 0 <= index < len(self.book.tabs()) else 0)
            self.book.bind("<<NotebookTabChanged>>", self._tab_changed)
            self.book.bind("<Configure>", lambda _: self._quest_tab_labels(), add="+")
        self._view_ready = True
        self._tab_changed()

    def _mirror_activity_notice(self, *_):
        if not self.closed and self.book is None:
            message = self.activity_notice.get()
            if message:
                self.status.set(message)

    @staticmethod
    def _valid_id(raw):
        try:
            uuid.UUID(raw)
            return True
        except (ValueError, TypeError, AttributeError):
            return False

    def _button(self, parent, label, command):
        from tkinter import ttk
        options = {"style": "Touch.TButton"} if self.touch else {}
        button = ttk.Button(parent, text=label, command=command, **options)
        row = getattr(parent, "_flow_row", None)
        if row is not None:
            row.add(button)
        else:
            button.pack(side="left", padx=(0, 4))
        self.buttons.append(button)
        return button

    def _build_panel(self, raw):
        from tkinter import ttk
        tk = self.tk
        actions = tk.Frame(self.panel, bg=palette(self.root).PANEL, padx=8, pady=5)
        actions.pack(fill="x")
        # Wraps at the 440 px minimum instead of cutting off Setup and the setup prompt.
        actions._flow_row = self.action_row = FlowRow(actions)
        if self.kind == "screen":
            self.capture_button = self._button(actions, "Capture WoW", self.capture)
            self.import_button = self._button(actions, "Open image", self.open_image)
            self.paste_button = self._button(actions, "Paste", self.paste_image)
            self.markup_button = self._button(actions, "Edit image", self.edit_image)
        else:
            self.report_button = self._button(actions, "Refresh", self.refresh_panel)
        if self.kind == "character":
            self.gear_button = self._button(actions, "Find better gear", self.find_gear)
        if self.kind == "quests":
            self.quest_chat_button = self._button(actions, "Quest chat", self.open_quest_chat)
            self.menus.conversation.add_command(label="Pin selected quest step as card…", command=self.pin_quest_step)
            self.menus.tools.add_command(label="Research selected quest chain…", command=self.show_quest_chain)
        self.ask_button = self._button(actions, "Ask agent", lambda: self.prepare_request(review=False))
        self.setup_button = self._button(actions, "Setup", self.show_setup)
        self.setup_health_button = ttk.Button(
            actions, text="WoW setup & addon…", style="Primary.TButton",
            command=self.open_setup_health,
        )
        self.action_row.add(self.setup_health_button, visible=False)
        footer = tk.Label(self.panel, textvariable=self.activity_notice, bg=palette(self.root).PANEL, fg=palette(self.root).ACCENT,
                          anchor="w", justify="left", wraplength=scaled_px(370), padx=8, pady=5, font=ui_font(9))
        footer.pack(side="bottom", fill="x")
        self.busy_bar = BusyBar(self.panel, side="bottom", fill="x", padx=8, after=footer)
        self.panel.bind("<Configure>", lambda e: footer.configure(wraplength=max(220, e.width - 24)), add="+")
        if self.kind == "journal":
            choices = tk.Frame(self.panel, bg=palette(self.root).PANEL, padx=8, pady=3)
            choices.pack(fill="x")
            choices._flow_row = FlowRow(choices)
            self.journal_name_entry = name = ttk.Entry(choices, textvariable=self.journal_name, width=16)
            choices._flow_row.add(name)
            name.bind("<KeyRelease>", lambda _: self.on_change())
            name.bind("<Return>", lambda _: self.rename_journal())
            self.rename_button = self._button(choices, "Rename", self.rename_journal)
            self._button(choices, "Open journal", self.open_journal)
            self._button(choices, "New", self.new_journal)
            self._button(choices, "Resume session", self.resume_session)
            composer = tk.Frame(self.panel, bg=palette(self.root).PANEL, padx=8, pady=5)
            composer.pack(side="bottom", fill="x")
            self.note_button = ttk.Button(composer, text="Add note", command=self.add_note)
            self.note_button.pack(side="right", padx=(5, 0))
            self.buttons.append(self.note_button)
            self.note = tk.Text(composer, height=3, width=1, wrap="word", relief="flat", borderwidth=0,
                                highlightthickness=1, highlightbackground=palette(self.root).EDGE, highlightcolor=palette(self.root).ACCENT)
            self.note.pack(side="left", fill="x", expand=True)
            style_text(self.note, self.appearance, composer=True)
            self.note.insert("1.0", raw.get("note_draft", "") if isinstance(raw.get("note_draft"), str) else "")
            self.note.bind("<<Modified>>", self._note_edited)
            self.menus.conversation.add_command(label="Copy latest agent reply into note", command=self.reply_to_note)
        if self.kind == "quests":
            from .quest_tree import QuestTree
            options = tk.Frame(self.panel, bg=palette(self.root).PANEL, padx=8, pady=3)
            options.pack(fill="x")
            self.guide_auto = tk.BooleanVar(master=self.root, value=self.profile["guide_auto"])
            ttk.Checkbutton(options, text="Guide on expand", variable=self.guide_auto,
                            command=self._guide_settings).pack(side="left")
            self.guide_tier = tk.StringVar(master=self.root, value=self.profile["guide_tier"].title())
            tier = ttk.Combobox(options, values=["Auto", "Obvious", "Easy", "Complicated"], width=11,
                               state="readonly", textvariable=self.guide_tier)
            tier.pack(side="left", padx=5)
            tier.bind("<<ComboboxSelected>>", lambda _: self._guide_settings())
            self._button(options, "Retry guide", self.retry_guide)
            opened = raw.get("opened_quests") if isinstance(raw.get("opened_quests"), list) else []
            self.quest_tree = QuestTree(self.panel, on_expand=self._expand_quest, on_change=self.on_change,
                                        on_research=self.research_selected_quest, opened=opened)
            self.quest_tree.set_appearance(self.appearance)
            self.activity_notice.set("Refresh reads the saved quest log. Select a quest for details or press Research quest.")
        elif self.kind == "screen":
            self.image_label = tk.Label(self.panel, bg=palette(self.root).PANEL, fg=palette(self.root).MUTED,
                                       text="Capture WoW or open an image.\nReview it before asking the agent.")
            self.image_label.pack(fill="both", expand=True, padx=8, pady=8)
            self.image_label.bind("<Configure>", self.queue_image)
            self.image_label.bind("<Destroy>", lambda _: setattr(self, "_preview_image", None), add="+")
            self.activity_notice.set("Capture is manual. Nothing is recorded or sent in the background.")
            self.render_image()
        else:
            if self.kind == "character":
                from .character import SLOTS, COSMETIC
                options = tk.Frame(self.panel, bg=palette(self.root).PANEL, padx=8, pady=3)
                options.pack(fill="x")
                slots = ["All gear"] + list(dict.fromkeys(v for k, v in SLOTS.items() if k not in COSMETIC))
                self.gear_slot = tk.StringVar(master=self.root, value=raw.get("gear_slot") if raw.get("gear_slot") in slots else "All gear")
                ttk.Combobox(options, values=slots, textvariable=self.gear_slot, state="readonly", width=11).pack(side="left")
                tk.Label(options, text="Build / goal", bg=palette(self.root).PANEL, fg=palette(self.root).MUTED).pack(side="left", padx=5)
                self.gear_goal = tk.StringVar(master=self.root, value=raw.get("gear_goal", "Leveling") if isinstance(raw.get("gear_goal", ""), str) else "Leveling")
                ttk.Entry(options, textvariable=self.gear_goal, width=8).pack(side="left", fill="x", expand=True)
                self.gear_goal.trace_add("write", lambda *_: self.on_change())
                self.gear_slot.trace_add("write", lambda *_: self.on_change())
                self.character_book = ttk.Notebook(self.panel)
                self.character_book.pack(fill="both", expand=True)
                self.character_status_tab = tk.Frame(self.character_book, bg=palette(self.root).PANEL)
                self.gear_research_tab = tk.Frame(self.character_book, bg=palette(self.root).PANEL)
                self.character_book.add(self.character_status_tab, text="Character & gear")
                self.character_book.add(self.gear_research_tab, text="Gear research")
                summary_holder = tk.Frame(self.character_status_tab, bg=palette(self.root).PANEL)
                summary_holder.pack(fill="x")
                self.report_text = text_box(tk, summary_holder)
                self.report_text.configure(height=4)
                self.gear_repair_notice = tk.StringVar(master=self.root, value="")
                self.gear_repair_label = tk.Label(
                    self.character_status_tab, textvariable=self.gear_repair_notice,
                    bg=palette(self.root).PANEL, fg=palette(self.root).ACCENT,
                    anchor="w", justify="left", padx=8, pady=2, font=ui_font(9, "bold"),
                )
                self._gear_frame = tk.Frame(self.character_status_tab, bg=palette(self.root).PANEL, padx=6, pady=4)
                self._gear_frame.pack(fill="both", expand=True)
                self.gear_tree = ttk.Treeview(
                    self._gear_frame, columns=("ilvl", "durability"), show="tree headings",
                    selectmode="browse", height=6, style="Journal.Treeview",
                )
                self.gear_tree.heading("#0", text="Slot")
                self.gear_tree.heading("ilvl", text="Item level")
                self.gear_tree.heading("durability", text="Durability")
                self.gear_tree.column("#0", width=150, minwidth=95, stretch=True)
                self.gear_tree.column("ilvl", width=85, minwidth=65, anchor="e", stretch=False)
                self.gear_tree.column("durability", width=110, minwidth=80, anchor="e", stretch=False)
                gear_scroll = ttk.Scrollbar(self._gear_frame, command=self.gear_tree.yview)
                self.gear_tree.configure(yscrollcommand=gear_scroll.set)
                gear_scroll.pack(side="right", fill="y")
                self.gear_tree.pack(side="left", fill="both", expand=True)
                self._gear_links = {}
                self._refresh_gear_theme()
                self.gear_tree.bind("<Double-1>", self._open_gear_link)
                self.gear_tree.bind("<Return>", self._open_gear_link)
                self.gear_research_text = text_box(tk, self.gear_research_tab)
                style_text(self.gear_research_text, self.appearance)
                replace_text(self.gear_research_text, "Choose a slot and build/goal above, then press Find better gear to research upgrades.")
            else:
                self.report_text = text_box(tk, self.panel)
            style_text(self.report_text, self.appearance)
            replace_text(self.report_text, "Press Refresh to read the selected edition's saved snapshot.\n\n"
                         "For current data, /reload in WoW first. No agent connection is needed to view this report.")
            if self.kind == "journal":
                try:
                    journal = self.activity.journal(self.journal_id)
                    self.show_journal(journal)
                    if self.pending_note and any(e.get("id") == self.pending_note["id"] for e in journal["entries"]):
                        if self.note.get("1.0", "end-1c") == self.pending_note["body"]:
                            self.note.delete("1.0", "end")
                        self.pending_note = None
                except ChatError as error:
                    self.activity_notice.set(str(error))
                if isinstance(raw.get("journal_name"), str):
                    self.journal_name.set(raw["journal_name"][:80])
        self._update_controls()

    def _update_controls(self):
        super()._update_controls()
        if self.active_quest_chat():
            self.menus.conversation.entryconfigure(self.setup_menu_index, state="disabled")
        for button in self.buttons:
            button.configure(state="disabled" if self.jobs - BACKGROUND_JOBS else "normal")
        if hasattr(self, "busy_bar"):
            self.busy_bar.set("activity" in self.jobs)

    def set_appearance(self, settings):
        super().set_appearance(settings)
        for name in ("report_text", "gear_research_text", "note"):
            if hasattr(self, name):
                style_text(getattr(self, name), self.appearance, composer=name == "note")
        if hasattr(self, "quest_tree"):
            self.quest_tree.set_appearance(self.appearance)
        if hasattr(self, "gear_tree"):
            self._refresh_gear_theme()
        for view in self.quest_chats.values():
            view.set_appearance(self.appearance)

    def snapshot(self, remember=True):
        data = super().snapshot(remember)
        data["profile"] = self.profile
        data["activity"] = {"journal_id": self.journal_id, "image": self.image_name,
                            "last_setup": self.last_setup}
        if remember:
            data["activity"]["notebooks"] = self.notebook_drafts
        if self.book:
            data["activity"]["tab"] = self.book.index("current")
        if self.kind == "journal":
            data["activity"]["note_draft"] = self.note.get("1.0", "end-1c")
            data["activity"]["journal_name"] = self.journal_name.get()[:80]
            data["activity"]["pending_note"] = self.pending_note
        if self.kind == "quests" and hasattr(self, "quest_tree"):
            data['activity']['chain_keys'] = self.chain_keys
            data["activity"].update(opened_quests=self.quest_tree.open_ids(), guide_keys=self.guide_keys)
            # Separate bounded files keep multi-tab histories out of the layout's size limit.
            data["activity"]["quest_chats"] = list(self.quest_chats)
            for tab_id, view in self.quest_chats.items():
                saved = view.snapshot(remember)
                if saved != self._saved_quest_chats.get(tab_id):
                    write_json(self._quest_chat_path(tab_id), saved)
                    self._saved_quest_chats[tab_id] = saved
        if self.kind == "character" and hasattr(self, "gear_goal"):
            data["activity"].update(gear_key=self.gear_key, gear_goal=self.gear_goal.get()[:200], gear_slot=self.gear_slot.get())
        return data

    def _quest_chat_path(self, tab_id):
        return self.activity.storage / "quest-chats" / (str(uuid.UUID(tab_id)) + ".json")

    def active_quest_chat(self):
        if self.book:
            selected = self.book.select()
            return next((view for view in self.quest_chats.values() if str(view.root) == selected), None)
        return None

    def _tab_changed(self, _event=None):
        if not self._view_ready:
            return
        if self.shared_toolbar is not None:
            active = self.active_quest_chat() or self
            for view in [self, *self.quest_chats.values()]:
                view.selector.pack_forget()
            active.selector.pack(side="left", fill="x", expand=True)
        self._update_controls()
        self._quest_tab_labels()
        self.on_change()

    def _quest_tab_labels(self):
        if self.book and self.quest_chats:
            available = max(200, self.book.winfo_width() - 155)
            length = max(6, min(24, int(available / len(self.quest_chats) / 8) - 3))
            for view in self.quest_chats.values():
                title = view.quest_title
                self.book.tab(view.root, text=title if len(title) <= length else title[:length - 1] + "…")

    def _add_quest_chat(self, tab_id, context, state=None):
        from tkinter import ttk
        surface = self.tk.Frame(self.book, bg=palette(self.root).PANEL)
        self.book.add(surface, text=str(context["quest"]["title"])[:18])
        state = state or {"provider": self.selected.provider if self.selected else self.default_provider,
                          "appearance": self.appearance}
        view = QuestChat(surface, self.service_factory(), activity=self.activity, context=context,
                         profile=state.get("profile", self.profile), origin_window_id=self.window_id,
                         state=state, embedded=True,
                         on_change=self.on_change, toolbar=self.shared_toolbar, pin_advice=self.pin_advice)
        self.quest_chats[tab_id] = view
        if self.shared_toolbar is not None:
            view.menu_button.pack_forget()  # The window's cog controls appearance for all its tabs.
            view.selector.pack_forget()
        view.close_tab_button = ttk.Button(view.selector, text="×", style="Window.TButton",
                                           command=lambda: self.close_quest_chat(tab_id))
        view.close_tab_button.pack(side="right", before=view.refresh_button, padx=(3, 0))
        view.actions_menu.add_command(label="Close quest chat tab", command=lambda: self.close_quest_chat(tab_id))
        return view

    def _restore_quest_chats(self, raw):
        if not isinstance(raw, list):
            return
        for tab_id in raw[:MAX_QUEST_CHATS]:
            if not self._valid_id(tab_id) or tab_id in self.quest_chats:
                continue
            try:
                path = self._quest_chat_path(tab_id)
                saved = read_json(path) if path.stat().st_size <= 2_000_000 else {}
            except OSError:
                saved = {}
            context = saved.get("context")
            if isinstance(context, dict) and "edition" in context:
                context["edition"] = current_edition(context["edition"])
            if (not isinstance(context, dict) or not isinstance(context.get("quest"), dict)
                    or not isinstance(context["quest"].get("title"), str)
                    or not isinstance(context.get("edition"), str) or context["edition"] not in FLAVORS):
                self.activity_notice.set("A saved quest tab could not be loaded. Its local file has been kept.")
                continue
            self._add_quest_chat(tab_id, context, saved)
            self._saved_quest_chats[tab_id] = saved

    def open_quest_chat(self):
        key = self.quest_tree.selected()
        if key is None:
            self.activity_notice.set("Select a quest, then click Quest chat.")
            return
        quest = self.quest_tree.quests[key]
        edition = next(k for k, v in FLAVORS.items() if v == self.quest_tree.edition)
        identity = quest_identity(quest, edition)
        for view in self.quest_chats.values():
            if quest_identity(view.context["quest"], view.context["edition"]) == identity:
                self.book.select(view.root)
                return
        if len(self.quest_chats) >= MAX_QUEST_CHATS:
            self.activity_notice.set("Four quest chats are open. Use × in a quest chat's toolbar to close a tab first.")
            return
        context = quest_context(quest, self.quest_tree.report, self.quest_tree.guides.get(key, {}), edition,
                                self.panel_report.get("quests", {}).get("snapshot_at"))
        view = self._add_quest_chat(str(uuid.uuid4()), context)
        self.book.select(view.root)
        # Wait for initial session discovery, then perform this explicit request once.
        # The callback is deliberately not persisted or replayed after a restart.
        def opened(_result, _error):
            view.start_session(on_ready=lambda: view.send_message(OPENING))
        view.job_callbacks["sessions"] = opened
        self.on_change()

    def close_quest_chat(self, tab_id):
        view = self.quest_chats.pop(tab_id, None)
        if view is None:
            return
        self.book.forget(view.root)
        view.close()
        self._saved_quest_chats.pop(tab_id, None)
        self._tab_changed()

    def refresh(self):
        active = self.active_quest_chat()
        if active:
            active.refresh()
        else:
            super().refresh()

    def create_session(self, provider, creation_id):
        from .capabilities import CapabilityStore, build_manifest
        profile = profile_settings(self.kind, self.profile)
        prep_kind = self.kind
        if not profile["startup_context"]:
            profile.update(steps=[], skills=[], skill_files=[], context_files=[])
            prep_kind = "chat"
        elif prep_kind == "screen" and not self.image_name:
            prep_kind = "chat"
        approved, generation = (False, 0)
        try:
            approved, generation = CapabilityStore(self.activity.storage).window_approval(self.window_id)
        except ChatError:
            approved, generation = (False, 0)
        manifest = build_manifest(
            kind=self.kind,
            origin_window_id=self.window_id,
            web_research=profile["web_research"],
            browser_approved=approved,
            browser_generation=generation,
            purpose="interactive",
        )
        task = None if profile["startup_opening"] else "Use this context to answer the user's message."
        packet = self.activity.prepare(prep_kind, profile, journal_id=self.journal_id, image=self.image_name, task=task)
        startup = self.activity.request_message(packet, creation_id, allow_browser=manifest["browser_links"])
        startup = "Startup context for the user's first request; do not run a separate turn:\n" + startup
        kwargs = {"title": TYPES[self.kind][0], "startup": startup, "creation_id": creation_id}
        try:
            return self.service.create(provider, manifest=manifest, **kwargs), packet
        except TypeError:
            return self.service.create(provider, **kwargs), packet

    def session_started(self, preparation):
        if preparation and self.kind in preparation.get("reports", {}):
            self._fresh_refresh = False
            self._report_result(preparation["reports"], None)

    def on_tick(self):
        if not self._view_ready or self.closed:
            return
        if self._fresh_refresh and not self.busy:
            self._fresh_refresh = False
            self.refresh_panel()
        if self._guide_queue and not self.busy:
            key, quest, retry = self._guide_queue.popleft()
            self._request_quest(key, quest, retry)
        if self.auto_refresh % 10 == 0 and not self.busy and (self.guide_keys or self.gear_key or self._guidance.active or self._guidance.waiting):
            keys, gear = dict(self.guide_keys), self.gear_key
            def read():
                self._guidance.poll()
                return {key: self._guidance.get(value) for key, value in keys.items()}, self._guidance.get(gear) if gear else None
            def done(result, error):
                if error:
                    self.activity_notice.set(error)
                    return
                guides, equipment = result
                if self.kind == "quests":
                    for key, record in guides.items():
                        if self.guide_keys.get(key) == keys[key]:
                            self.quest_tree.set_guide(key, record)
                elif self.kind == "character" and self.gear_key == gear and equipment != self._gear_guide:
                    self._gear_guide = equipment
                    self._render_gear()
            self._submit("guides", read, on_result=done)

    def _guide_settings(self):
        self.profile["guide_auto"] = self.guide_auto.get()
        self.profile["guide_tier"] = self.guide_tier.get().lower()
        self.quest_tree.tier = self.profile["guide_tier"]
        self.on_change()

    def _expand_quest(self, key, quest):
        if not self.profile["guide_auto"]:
            return
        if key not in self.guide_keys and not any(item[0] == key for item in self._guide_queue):
            if len(self._guide_queue) >= 8:
                self.activity_notice.set("Eight quests are waiting. Expand this one again after a guide starts.")
                return
            self._guide_queue.append((key, quest, False))
            self.quest_tree.set_guide(key, {"status": "queued", "tier": quest_tier(quest, self.profile["guide_tier"])})

    def retry_guide(self):
        key = self.quest_tree.selected()
        if key and not any(item[0] == key for item in self._guide_queue):
            if len(self._guide_queue) >= 8:
                self.activity_notice.set("Eight quests are waiting. Retry after a guide starts.")
                return
            self._guide_queue.append((key, self.quest_tree.quests[key], True))

    def research_selected_quest(self):
        key = self.quest_tree.selected()
        if not key:
            self.activity_notice.set("Select a quest first.")
            return
        if any(item[0] == key for item in self._guide_queue):
            return
        if len(self._guide_queue) >= 8:
            self.activity_notice.set("Eight quests are waiting. Try again after a guide starts.")
            return
        retry = key in self.guide_keys
        self._guide_queue.append((key, self.quest_tree.quests[key], retry))
        self.quest_tree.set_guide(key, {"status": "queued", "tier": quest_tier(self.quest_tree.quests[key], self.profile["guide_tier"])})
        self.activity_notice.set("Queued guide research for the selected quest.")

    def open_setup_health(self):
        manager = getattr(self.root.winfo_toplevel(), "_companion_manager", None)
        if manager is not None and hasattr(manager, "show_setup_health"):
            window = next((w for w in manager.windows if w.root == self.root.winfo_toplevel()), None)
            if window is not None:
                manager.show_setup_health(window)
                return
        self.activity_notice.set("Open Preferences → WoW setup & addon health… from the Settings menu.")

    def _request_quest(self, key, quest, retry=False):
        context = {"quest": quest, "player": self.quest_tree.report.get("player", {})}
        edition = next(k for k, v in FLAVORS.items() if v == self.profile["flavor"])
        tier = quest_tier(quest, self.profile["guide_tier"])
        provider = self.selected.provider if self.selected else self.default_provider
        generation = self._report_generation
        def done(result, error):
            if error:
                self.quest_tree.set_guide(key, {"status": "failed", "error": error, "tier": tier})
            elif generation == self._report_generation:
                self.guide_keys[key] = result
                self.quest_tree.set_guide(key, {"status": "queued", "tier": tier})
                self.on_change()
        self._submit("research", lambda: self._guidance.request("quest", context, edition, tier, provider, retry=retry), on_result=done)

    def find_gear(self):
        flavor, slot, goal = self.profile["flavor"], self.gear_slot.get(), self.gear_goal.get()[:200]
        provider = self.selected.provider if self.selected else self.default_provider
        def prepare():
            reports = self.activity.reports(["character"], flavor)
            data = dict(reports["character"]["data"])
            data.pop("age_seconds", None)
            context = {"character": data, "slot": slot, "build_or_goal": goal}
            edition = next(k for k, v in FLAVORS.items() if v == flavor)
            key = self._guidance.request("gear", context, edition, "complicated", provider, retry_failed=True)
            return reports, key
        def done(result, error):
            if error:
                self.activity_notice.set(error)
            else:
                self._report_result(result[0], None)
                self.gear_key, self._gear_guide = result[1], None
                self.activity_notice.set("Researching upgrades, requirements, and where to obtain them…")
                self.on_change()
        self._submit("research", prepare, on_result=done)

    def _render_gear(self):
        record = self._gear_guide or {}
        guide = record.get("guide")
        lines = ["GEAR RESEARCH"]
        if guide:
            lines += [guide["summary"]] + [f"{i}. {step}" for i, step in enumerate(guide["steps"], 1)]
            lines += ["Note: " + c for c in guide["caveats"]]
            lines += [source["title"] + "\n" + source["url"] for source in guide["sources"]]
        else:
            lines += [record.get("error") or record.get("notice") or "Researching upgrades on the web…"]
        body = "\n\n".join(lines)
        if hasattr(self, "gear_research_text"):
            replace_text(self.gear_research_text, body)
            if hasattr(self, "character_book") and guide:
                self.character_book.select(self.gear_research_tab)
        else:
            replace_text(self.report_text, self._panel_base + "\n\n" + body)

    def refresh_panel(self):
        if self.kind == "journal":
            self._submit("activity", lambda: self.activity.journal(self.journal_id), on_result=self._journal_result)
            return
        flavor = self.profile["flavor"]
        if self._submit("activity", lambda: self.activity.reports([self.kind], flavor), on_result=self._report_result):
            self.activity_notice.set("Reading snapshot…")

    def _refresh_gear_theme(self):
        from .journal_ui import style_journal_tree
        if not hasattr(self, "gear_tree"):
            return
        style_journal_tree(self.gear_tree)
        colors = palette(self.gear_tree)
        self.gear_tree.tag_configure("low", foreground=colors.ACCENT)
        self.gear_tree._companion_theme_refresh = self._refresh_gear_theme
        if hasattr(self, "gear_repair_label"):
            self.gear_repair_label.configure(bg=colors.PANEL, fg=colors.ACCENT)

    def _open_gear_link(self, _event=None):
        import webbrowser
        from .markdown_text import valid_http_url
        if not hasattr(self, "gear_tree"):
            return
        sel = self.gear_tree.selection()
        url = self._gear_links.get(sel[0]) if sel else None
        safe = valid_http_url(url or "")
        if safe:
            try:
                webbrowser.open(safe)
            except (OSError, webbrowser.Error):
                pass
            return "break"

    def _populate_gear_table(self, gear):
        if not hasattr(self, "gear_tree"):
            return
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
                iid = f"gear-{idx}"
                self.gear_tree.insert("", "end", iid=iid, text=slot, values=(ilvl, dur_str), tags=tags)
                if item.get("link"):
                    self._gear_links[iid] = item["link"]
        if low_slots:
            self.gear_repair_notice.set(f"Repair check: low durability (<35%) on {', '.join(low_slots)}.")
            if not self.gear_repair_label.winfo_manager():
                self.gear_repair_label.pack(fill="x", before=self._gear_frame)
        else:
            self.gear_repair_notice.set("")
            if self.gear_repair_label.winfo_manager():
                self.gear_repair_label.pack_forget()

    @staticmethod
    def _format_equipment_table(gear):
        if not gear:
            return "EQUIPMENT\nNo equipped gear recorded in this snapshot."
        has_names = any(isinstance(item, dict) and item.get("name") for item in gear)
        if has_names:
            header = f"{'Slot':<14} {'Item':<28} {'Item ID':<8} {'iLvl':<6} {'Durability'}"
        else:
            header = f"{'Slot':<14} {'Item ID':<10} {'iLvl':<7} {'Durability'}"
        rule = "-" * len(header)
        rows = [header, rule]
        low_slots = []
        for item in gear:
            slot = str(item.get("slot") or "").title()[:14]
            item_id = str(item.get("id") or item.get("item_id") or "—")[:10]
            ilvl = str(item.get("ilvl") or "—")[:7]
            dur = item.get("durability_percent")
            if dur is None:
                dur_str = "—"
            elif dur == 0:
                dur_str = "Broken [LOW]"
                low_slots.append(slot)
            elif dur < 35:
                dur_str = f"{dur}% [LOW]"
                low_slots.append(slot)
            else:
                dur_str = f"{dur}%"
            if has_names:
                name = str(item.get("name") or f"#{item_id}")[:28]
                rows.append(f"{slot:<14} {name:<28} {item_id:<8} {ilvl:<6} {dur_str}")
            else:
                rows.append(f"{slot:<14} {item_id:<10} {ilvl:<7} {dur_str}")
        if low_slots:
            rows.append(f"\nRepair check: low durability (<35%) on {', '.join(low_slots)}.")
        return "EQUIPMENT\n" + "\n".join(rows)

    def _report_result(self, result, error):
        if error:
            self.activity_notice.set(error)
            if hasattr(self, "setup_health_button"):
                self.action_row.show(self.setup_health_button)
            if self.kind == "quests":
                self.quest_tree.failed(error)
            return
        if hasattr(self, "setup_health_button"):
            self.action_row.show(self.setup_health_button, False)
        self.panel_report = result
        self._report_generation += 1
        report = result[self.kind]
        if self.kind == "quests":
            from .quests import _age as snapshot_age
            self._guide_queue.clear()
            data = report["data"]
            self.quest_tree.load(data, self.profile["flavor"], self.profile["guide_tier"])
            self.guide_keys = {key: value for key, value in self.guide_keys.items() if key in self.quest_tree.quests}
            extra = [w for w in data["warnings"] if not (isinstance(w, str) and w.startswith("The snapshot is "))]
            stale = any(isinstance(w, str) and w.startswith("The snapshot is ") for w in data["warnings"])
            hint = "Snapshot is stale; /reload in game, then Refresh." if stale else "/reload in game, then Refresh for current quests."
            parts = [f"{data['quest_count']} quests", f"Snapshot {snapshot_age(data['age_seconds'])}", hint, *extra]
            self.activity_notice.set(" · ".join(parts))
            self.on_change()
            return
        body = report["text"]
        if self.kind == "character":
            self._populate_gear_table(report["data"].get("gear", []))
            if (report["data"].get("bnet_summary") or {}).get("resolved", 0) > 0 and report["data"].get("bnet_attribution"):
                body += "\n\n" + report["data"]["bnet_attribution"]
        replace_text(self.report_text, body)
        self._panel_base = body
        if self.kind == "character" and self._gear_guide:
            self._render_gear()
        self.activity_notice.set(next(k for k, v in FLAVORS.items() if v == self.profile["flavor"]) +
                                 " · /reload in game, then Refresh for current data.")

    def _journal_result(self, result, error):
        if error:
            self.activity_notice.set(error)
        else:
            self.show_journal(result)

    def show_journal(self, data):
        from .journal_ui import note_summary
        self.journal_name.set(data["name"])
        def date(raw):
            try:
                return datetime.fromisoformat(raw).astimezone().strftime("%b %d, %H:%M")
            except ValueError:
                return "Saved note"
        replace_text(self.report_text, "\n\n".join(date(e["at"]) + "\n" + (note_summary(e) if e.get('goal') or e.get('bookmark') else e['text']) for e in data["entries"])
                     or "Add your first note below. Notes remain on this machine when this window closes.")
        self.report_text.see("end")
        self.activity_notice.set(f"{len(data['entries'])} notes · Saved locally · Ask agent prepares a summary request.")

    def _note_edited(self, _=None):
        if self.note.edit_modified():
            self.note.edit_modified(False)
            self.on_change()

    def add_note(self):
        body, name, journal_id = self.note.get("1.0", "end-1c"), self.journal_name.get(), self.journal_id
        pending = self.pending_note
        request_id = pending["id"] if pending and pending["body"] == body and pending["name"] == name else str(uuid.uuid4())
        def done(result, error):
            if error:
                self.activity_notice.set(error)
            else:
                self.pending_note = None
                if self.note.get("1.0", "end-1c") == body:
                    self.note.delete("1.0", "end")
                self.show_journal(result)
                self.on_change()
        if self._submit("activity", lambda: self.activity.add_note(journal_id, name, body, request_id), on_result=done):
            self.pending_note = {"id": request_id, "body": body, "name": name}
            self.activity_notice.set("Saving note…")
            self.on_change()

    def _can_switch_journal(self):
        if self.note.get("1.0", "end-1c").strip():
            self.activity_notice.set("Add your current note before switching journals.")
            return False
        return not self.jobs - BACKGROUND_JOBS

    def new_journal(self):
        if self._can_switch_journal():
            self.journal_id = str(uuid.uuid4())
            self.show_journal({"name": "My journal", "entries": []})
            self.on_change()

    def rename_journal(self):
        if self.jobs - BACKGROUND_JOBS:
            self.activity_notice.set("Wait for the current action to finish before renaming this journal.")
            return
        try:
            data = self.activity.rename_journal(self.journal_id, self.journal_name.get())
        except ChatError as error:
            self.activity_notice.set(str(error))
            return
        self.show_journal(data)
        self.activity_notice.set(f'Journal renamed to "{data["name"]}".')
        self.on_change()

    def open_journal(self):
        if not self._can_switch_journal():
            return
        if self._open_journal_dialog:
            self._open_journal_dialog.reload()
            self._open_journal_dialog.root.lift()
            return
        from .journal_ui import OpenJournalDialog
        self._open_journal_dialog = OpenJournalDialog(self, self._load_journal_by_id)

    def _load_journal_by_id(self, journal_id):
        if not self._can_switch_journal():
            return
        try:
            data = self.activity.journal(journal_id)
        except ChatError as error:
            self.activity_notice.set(str(error))
            return
        self.journal_id = journal_id
        self.show_journal(data)
        self.on_change()

    def reply_to_note(self):
        replies = [m for m in self.history_cache.get(self.selection_key, []) if m.role == "assistant"]
        if replies:
            self.note.insert("end", ("\n\n" if self.note.get("1.0", "end-1c") else "") + replies[-1].text)
            self.book.select(self.panel)
        else:
            self.status.set("There is no agent reply to copy yet.")

    def bookmark_moment(self):
        if self._bookmark_dialog:
            self._bookmark_dialog.root.lift()
            return
        from .journal_ui import BookmarkDialog
        try:
            self._bookmark_dialog = BookmarkDialog(self)
        except ChatError as error:
            self.activity_notice.set(str(error))

    def pin_quest_step(self):
        from .pinned_advice import PinAdviceDialog
        import json
        if self._pin_dialog:
            self._pin_dialog.root.lift()
            return
        key = self.quest_tree.selected()
        if key is None or self.pin_advice is None:
            self.activity_notice.set("Select a quest in the companion workspace before pinning a step.")
            return
        quest = self.quest_tree.quests[key]
        edition = next(k for k, v in FLAVORS.items() if v == self.quest_tree.edition)
        context = quest_context(quest, self.quest_tree.report, self.quest_tree.guides.get(key, {}), edition,
                                self.panel_report.get("quests", {}).get("snapshot_at"))
        step = next(iter(quest.get("remaining", [])), quest["action"])
        selection = {"text": quest["title"] + "\n" + quest["action"] + "\n" + "\n".join(quest.get("remaining", [])),
                     "objective": quest["title"], "next_step": step,
                     "evidence": {"text": json.dumps(context, ensure_ascii=False, indent=2), "edition": edition,
                                  "snapshot_at": context["snapshot_at"],
                                  "gaps": ["Saved quest snapshot; live progress and conversation source unknown."]}}
        if quest.get("id"):
            selection["evidence"]["quest_id"] = quest["id"]
        self._pin_dialog = PinAdviceDialog(self, selection)

    def pin_to_play(self):
        active = self.active_quest_chat()
        if active:
            active.pin_to_play()
        else:
            super().pin_to_play()

    def save_to_journal(self):
        active = self.active_quest_chat()
        if active:
            active.save_to_journal()
        else:
            super().save_to_journal()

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
            if journal_id and self._resume_dialog.journal_id != journal_id:
                raise ChatError('Close the current Journal review before opening another journal’s goals. Your draft is kept.')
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

    def capture(self):
        from .screen_capture import capture_game
        flavor = self.profile["flavor"]
        if self._submit("activity", lambda: capture_game(self.activity.storage, flavor), on_result=self._image_result):
            self.record_usage("screen", "capture")
            self.activity_notice.set("Capturing the selected edition's game window…")

    def open_image(self):
        from tkinter import filedialog
        from .screen_capture import import_image
        path = filedialog.askopenfilename(parent=self.root, title="Choose an image to discuss",
                                          filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp")])
        if path:
            self._submit("activity", lambda: import_image(self.activity.storage, path), on_result=self._image_result)

    def paste_image(self):
        from .screen_capture import paste_image
        self._submit("activity", lambda: paste_image(self.activity.storage), on_result=self._image_result)

    def edit_image(self):
        if not self.image_name:
            self.activity_notice.set("Capture, paste, or open an image before editing.")
            return
        if self._markup_dialog:
            self._markup_dialog.root.lift()
            return
        from .image_markup import ImageMarkupDialog
        try:
            self._markup_dialog = ImageMarkupDialog(self)
        except ChatError as error:
            self.activity_notice.set(str(error))

    def _image_result(self, result, error):
        if error:
            self.activity_notice.set(error)
            return
        self.image_name = result
        self._source_image = None
        self._render_size = None
        self.render_image()
        self.activity_notice.set("Review this image, then Ask agent. Nothing has been sent yet.")
        self.on_change()

    def queue_image(self, _event=None):
        if self._image_after is not None:
            self.root.after_cancel(self._image_after)
        self._image_after = self.root.after(100, self.render_image)

    def render_image(self, _event=None):
        if self._image_after is not None:
            self.root.after_cancel(self._image_after)
        self._image_after = None
        if not self.image_name:
            return
        from PIL import Image, ImageTk
        from .screen_capture import saved_image
        size = (max(100, self.image_label.winfo_width() - 12), max(100, self.image_label.winfo_height() - 12))
        if getattr(self, "_render_size", None) == (self.image_name, size):
            return
        try:
            path = saved_image(self.activity.storage, self.image_name)
            if self._source_image is None:
                with Image.open(path) as image:
                    if image.width * image.height > 40_000_000:
                        raise ChatError("Saved image exceeds the preview size limit.")
                    self._source_image = image.copy()
            image = self._source_image.copy()
            image.thumbnail(size)
            self._preview_image = ImageTk.PhotoImage(image, master=self.root)
            self.image_label.configure(image=self._preview_image, text="")
            self._render_size = (self.image_name, size)
        except (OSError, ChatError, Image.DecompressionBombError):
            self.image_label.configure(image="", text="The saved image is unavailable. Open or capture it again.")

    def show_setup(self):
        if self._setup_dialog is None:
            self._setup_dialog = SetupDialog(self)
        else:
            self._setup_dialog.root.lift()

    def prepare_request(self, *, review=True):
        if self._request_dialog is not None:
            self._request_dialog.root.lift()
            return
        if not self.selected:
            if self.desired_key:
                self.activity_notice.set("The saved session is unavailable. Choose an available chat or start a new chat.")
            elif self.kind == "screen" and not self.image_name:
                self.activity_notice.set("Capture, paste, or open an image first.")
            else:
                self.start_session(on_ready=lambda: self.prepare_request(review=review))
            return
        profile = profile_settings(self.kind, self.profile)
        key, journal_id, image = self.selected.key, self.journal_id, self.image_name
        def done(result, error):
            if error:
                self.activity_notice.set(error)
                self.status.set(error)
            elif self.selection_key != key or self.profile != profile:
                self.activity_notice.set("Setup changed during preparation. Prepare the request again.")
            else:
                if review:
                    self._request_dialog = RequestDialog(self, result, key)
                    self.activity_notice.set("Prepared for review. No message has been sent.")
                else:
                    self.send_prepared(result, key, str(uuid.uuid4()))
        if self._submit("activity", lambda: self.activity.prepare(self.kind, profile, journal_id=journal_id, image=image),
                        on_result=done):
            self.activity_notice.set("Running preparation steps…")
            self.status.set("Preparing this window's opening request…")

    def send_prepared(self, packet, session_key, request_id):
        if not self.selected or self.selected.key != session_key:
            self.activity_notice.set("The selected session changed. Prepare a new request.")
            return False
        if self.jobs - BACKGROUND_JOBS:
            self.activity_notice.set("Wait for the current action to finish, then try again.")
            return False
        try:
            message = self.activity.request_message(packet, request_id)
        except (OSError, ValueError):
            self.activity_notice.set("The preparation bundle could not be saved. Nothing was sent.")
            return False
        def delivered(result, error):
            self.last_setup = ("Delivery uncertain. Check the original session before sending again." if error
                               else "Request " + result + ". Waiting for the agent's reply.")
            self.activity_notice.set(self.last_setup)
            self.on_change()
        if self.send_message(message, request_id=request_id, on_delivery=delivered):
            self.last_setup = "Request attempted. Check the original session if delivery is interrupted."
            self.activity_notice.set(self.last_setup)
            self.on_change()
            if self.book:
                self.book.select(self.root)
            return True
        return False

    def sync_profile_controls(self):
        if self.kind == "quests":
            self.guide_auto.set(self.profile["guide_auto"])
            self.guide_tier.set(self.profile["guide_tier"].title())
            self.quest_tree.tier = self.profile["guide_tier"]
        self.on_change()

    def save_preset(self):
        from tkinter import simpledialog
        from .capabilities import strip_local_approvals
        name = simpledialog.askstring("Save window preset", "Preset name:", parent=self.root)
        if name and name.strip():
            try:
                label = re.sub(r'[^\w .-]', '_', name).strip('. ')[:60] or "Preset"
                path = self.activity.storage / "presets" / (label + "-" + uuid.uuid4().hex[:8] + ".json")
                write_json(path, {"version": 1, "name": name.strip()[:80], "kind": self.kind,
                                  "profile": strip_local_approvals(self.profile)})
                self.status.set("Window preset saved locally. Load it from another window's cog menu.")
            except OSError:
                self.status.set("The preset could not be saved. Your window settings remain available.")

    def load_preset(self):
        from tkinter import filedialog
        from .capabilities import strip_local_approvals
        path = filedialog.askopenfilename(parent=self.root, initialdir=self.activity.storage / "presets",
                                          title="Load window preset", filetypes=[("Window presets", "*.json")])
        if path:
            try:
                if Path(path).stat().st_size > 256_000:
                    raise ChatError("That preset is too large.")
                data = read_json(Path(path))
                if data.get("version") != 1 or data.get("kind") != self.kind:
                    raise ChatError("Choose a preset for this window type.")
                self.profile = profile_settings(self.kind, strip_local_approvals(data.get("profile")))
                self.sync_profile_controls()
                if self._setup_dialog is not None:
                    self._setup_dialog.close()
                self.show_setup()
            except (OSError, ChatError) as error:
                self.status.set(str(error) if isinstance(error, ChatError) else "The preset could not be read.")

    def show_build_tutor(self):
        self.record_usage("build", "open")
        from .notebook_ui import DiscussionNotebook
        if 'build' in self._notebooks:
            self._notebooks['build'].root.lift()
        else:
            self._notebooks['build'] = DiscussionNotebook(self)

    def show_route_notebook(self):
        self.record_usage("route", "open")
        from .route_notebook import RouteNotebook
        if 'route' in self._notebooks:
            self._notebooks['route'].root.lift()
        else:
            self._notebooks['route'] = RouteNotebook(self)

    def show_addon_troubleshooting(self):
        self.record_usage("addon", "open")
        from .addon_troubleshoot import AddonNotebook
        if 'addon' in self._notebooks:
            self._notebooks['addon'].root.lift()
        else:
            self._notebooks['addon'] = AddonNotebook(self)

    def show_economy_notebook(self):
        from .economy_notebook import EconomyNotebook
        if 'economy' in self._notebooks:
            self._notebooks['economy'].root.lift()
        else:
            self._notebooks['economy'] = EconomyNotebook(self)

    def show_combat_coaching(self):
        self.record_usage("combat", "open")
        from .combat_coach import CombatNotebook
        if 'combat' in self._notebooks:
            self._notebooks['combat'].root.lift()
        else:
            self._notebooks['combat'] = CombatNotebook(self)

    def show_fight_question(self):
        self.record_usage("fight", "open")
        from .fight_question import FightQuestion
        if 'fight' in self._notebooks:
            self._notebooks['fight'].root.lift()
        else:
            self._notebooks['fight'] = FightQuestion(self)

    def show_quest_chain(self):
        from .chain_ui import ChainDialog
        if self._chain_dialog:
            self._chain_dialog.root.lift()
            return
        key = self.quest_tree.selected()
        if key is None:
            self.activity_notice.set('Select a quest before researching its prerequisites and next quests.')
            return
        self.record_usage("chain", "open")
        edition = next(k for k, v in FLAVORS.items() if v == self.quest_tree.edition)
        self._chain_dialog = ChainDialog(self, self.quest_tree.quests[key], edition)

    def record_usage(self, feature, action):
        from .usage_study import record
        record(self.activity.storage, feature, action)

    def show_live_gear(self):
        from .gear_ui import GearDialog
        if self._gear_dialog:
            self._gear_dialog.root.lift()
        else:
            self._gear_dialog = GearDialog(self)

    def close(self):
        self._view_ready = False
        if self._gear_dialog:
            self._gear_dialog.close()
        if self._chain_dialog:
            self._chain_dialog.close()
        for dialog in list(self._notebooks.values()):
            dialog.close()
        for view in self.quest_chats.values():
            view.close()
        if hasattr(self, "quest_tree"):
            self.quest_tree.close()
        for dialog in (self._setup_dialog, self._request_dialog, self._resume_dialog,
                       self._bookmark_dialog, self._markup_dialog, self._open_journal_dialog):
            if dialog is not None:
                dialog.close()
        self._preview_image = None
        self._source_image = None
        if self._image_after is not None:
            self.root.after_cancel(self._image_after)
            self._image_after = None
        super().close()


class SetupDialog:
    def __init__(self, view):
        from tkinter import ttk
        self.view = view
        tk = view.tk
        self.root = tk.Toplevel(view.root)
        self.root.withdraw()
        self.chrome = setup_dialog(self.root, view.root, title="Window setup · " + TYPES[view.kind][0],
                                   close=self.close, minimum=(460, 480), size=(620, 650))
        self.root.title("Window setup")
        surface = self.chrome.content
        buttons = tk.Frame(surface, bg=palette(self.root).PANEL, padx=10, pady=10)
        buttons.pack(side="bottom", fill="x")
        self.save_button = ttk.Button(buttons, text="Save setup", command=self.save)
        self.save_button.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.close).pack(side="right", padx=6)
        tk.Label(surface, text="Per-window settings. Ask agent sends; use the cog menu to preview.",
                 wraplength=scaled_px(420), bg=palette(self.root).PANEL, fg=palette(self.root).MUTED, justify="left", padx=10, pady=8).pack(fill="x")
        book = ttk.Notebook(surface)
        self.book = book
        book.pack(fill="both", expand=True, padx=10)
        startup, prompts, prep, skills, caps = [tk.Frame(book, bg=palette(self.root).PANEL, padx=10, pady=10) for _ in range(5)]
        for pane, name in ((startup, "Startup"), (prompts, "Prompts"), (prep, "Preparation"), (skills, "Skills"), (caps, "Capabilities")):
            book.add(pane, text=name)
        from .capabilities import (
            BROWSER_APPROVAL_HELP, RESEARCH_SCOPE_HELP, CapabilityStore, platform_supports_browser,
        )
        self.web_research = tk.BooleanVar(master=self.root, value=bool(view.profile.get("web_research", True)))
        ttk.Checkbutton(caps, text="Built-in web research tools", variable=self.web_research).pack(anchor="w", pady=(2, 2))
        research_note = tk.Label(caps, text=RESEARCH_SCOPE_HELP, bg=palette(self.root).PANEL,
                                 fg=palette(self.root).MUTED, justify="left", wraplength=scaled_px(380), anchor="w")
        research_note.pack(fill="x", pady=(0, 10))
        try:
            current_browser, _ = CapabilityStore(view.activity.storage).window_approval(view.window_id)
            self._cap_error = ""
        except ChatError as error:
            current_browser, self._cap_error = False, str(error)
        self.browser_links = tk.BooleanVar(master=self.root, value=current_browser)
        self.browser_check = ttk.Checkbutton(
            caps, text="Allow agent chats from this window to open web links",
            variable=self.browser_links,
            state="normal" if (platform_supports_browser() and not self._cap_error) else "disabled",
        )
        self.browser_check.pack(anchor="w", pady=(2, 2))
        browser_note = self._cap_error or (
            BROWSER_APPROVAL_HELP if platform_supports_browser()
            else "Manual links only — automatic browser opening is disabled on this platform."
        )
        browser_label = tk.Label(caps, text=browser_note, bg=palette(self.root).PANEL, fg=palette(self.root).MUTED,
                                 justify="left", wraplength=scaled_px(380), anchor="w")
        browser_label.pack(fill="x", pady=(0, 8))
        # A fixed 420 px wrap ran past the tab at the 460 px minimum width.
        caps.bind("<Configure>", lambda e: [note.configure(wraplength=max(200, e.width - 24))
                                            for note in (research_note, browser_label)], add="+")
        self.startup = {}
        for key, label in (("refresh_on_open", "Refresh reports when creating a window"),
                           ("startup_context", "Load preparation, skills and context for new chats"),
                           ("startup_opening", "Include the opening request in new chats")):
            variable = tk.BooleanVar(master=self.root, value=view.profile[key])
            ttk.Checkbutton(startup, text=label, variable=variable).pack(anchor="w", pady=5)
            self.startup[key] = variable
        tk.Label(startup, text="New chat sequence\n\n1. Read selected reports and local files.\n"
                 "2. Load skills and standing instructions.\n3. Include the opening request, if enabled.\n"
                 "4. Start the CLI with your first request.\n\n"
                 "Restore never resends requests.\n/reload in WoW saves current snapshot data.",
                 bg=palette(self.root).PANEL, fg=palette(self.root).MUTED, justify="left", wraplength=scaled_px(390)).pack(fill="x", pady=12)
        self.fields = {}
        for key, label in (("instructions", "Standing instructions"), ("opening", "Opening request")):
            tk.Label(prompts, text=label, bg=palette(self.root).PANEL, fg=palette(self.root).TEXT, anchor="w").pack(fill="x", pady=(4, 2))
            field = text_box(tk, prompts, undo=True)
            style_text(field, view.appearance, composer=True)
            field.insert("1.0", view.profile[key])
            self.fields[key] = field
        self.flavor = tk.StringVar(master=self.root, value=next(k for k, v in FLAVORS.items() if v == view.profile["flavor"]))
        tk.Label(prep, text="Game edition", bg=palette(self.root).PANEL, fg=palette(self.root).TEXT).pack(anchor="w")
        ttk.Combobox(prep, values=list(FLAVORS), textvariable=self.flavor, state="readonly").pack(fill="x", pady=(3, 10))
        self.steps, self.skills = {}, {}
        for key, label in STEPS.items():
            variable = tk.BooleanVar(master=self.root, value=key in view.profile["steps"])
            ttk.Checkbutton(prep, text=label, variable=variable).pack(anchor="w", pady=3)
            self.steps[key] = variable
        tk.Label(prep, text="These preparation steps read snapshots; they do not reload the game.\n"
                 "They run for new chats when enabled, or when you prepare a request.",
                 bg=palette(self.root).PANEL, fg=palette(self.root).MUTED, justify="left", wraplength=scaled_px(400)).pack(fill="x", pady=8)
        self.files = {key: list(view.profile[key]) for key in ("context_files", "skill_files")}
        self.file_lists = {}
        self.file_buttons = {}
        self._file_picker(prep, "context_files", "Context files")
        for key, label in SKILLS.items():
            variable = tk.BooleanVar(master=self.root, value=key in view.profile["skills"])
            ttk.Checkbutton(skills, text=label, variable=variable).pack(anchor="w", pady=2)
            self.skills[key] = variable
        tk.Label(skills, text="Skills accompany this request; they are not installed.\n"
                 "Custom skills: self-contained UTF-8 text, up to 64 KB.",
                 bg=palette(self.root).PANEL, fg=palette(self.root).MUTED, justify="left", wraplength=scaled_px(400)).pack(fill="x", pady=5)
        self._file_picker(skills, "skill_files", "Additional skill files")
        self.root.deiconify()
        self.chrome.apply_native()

    def _file_picker(self, parent, key, title):
        from tkinter import ttk
        tk = self.view.tk
        tk.Label(parent, text=title, bg=palette(self.root).PANEL, fg=palette(self.root).TEXT, anchor="w").pack(fill="x", pady=(10, 3))
        holder = tk.Frame(parent, bg=palette(self.root).PANEL)
        holder.pack(fill="both", expand=True)
        actions = tk.Frame(holder, bg=palette(self.root).PANEL)
        actions.pack(side="bottom", fill="x", pady=5)
        add = ttk.Button(actions, text="Add…", command=lambda: self.add_files(key))
        add.pack(side="left")
        remove = ttk.Button(actions, text="Remove selected", command=lambda: self.remove_file(key))
        remove.pack(side="left", padx=5)
        self.file_buttons[key] = (add, remove)
        box = tk.Listbox(holder, height=4, width=1, bg=palette(self.root).BACKGROUND,
                         fg=palette(self.root).TEXT, selectbackground=palette(self.root).SELECT,
                         selectforeground=palette(self.root).TEXT)
        box.pack(fill="both", expand=True)
        self.file_lists[key] = box
        for path in self.files[key]:
            box.insert("end", Path(path).name)

    def add_files(self, key):
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(parent=self.root, title="Select local text files",
                                            filetypes=[("Text", "*.md *.txt *.json")])
        for path in paths:
            if path not in self.files[key] and len(self.files[key]) < 8:
                self.files[key].append(path)
                self.file_lists[key].insert("end", Path(path).name)

    def remove_file(self, key):
        selection = self.file_lists[key].curselection()
        if selection:
            self.files[key].pop(selection[0])
            self.file_lists[key].delete(selection[0])

    def save(self):
        from .capabilities import CapabilityStore, platform_supports_browser
        raw = {**self.view.profile, "flavor": FLAVORS[self.flavor.get()], "steps": [k for k, v in self.steps.items() if v.get()],
               "skills": [k for k, v in self.skills.items() if v.get()], **self.files,
               "web_research": self.web_research.get(),
               **{k: v.get() for k, v in self.startup.items()},
               **{k: field.get("1.0", "end-1c") for k, field in self.fields.items()}}
        if any(len(raw[k]) > 8000 for k in self.fields):
            from tkinter import messagebox
            messagebox.showerror("Setup too long", "Keep each prompt under 8,000 characters.", parent=self.root)
            return
        if platform_supports_browser() and not self._cap_error:
            try:
                CapabilityStore(self.view.activity.storage).set_window_browser_approval(
                    self.view.window_id, self.browser_links.get(),
                )
            except ChatError as error:
                from tkinter import messagebox
                messagebox.showerror("Could not save capabilities", str(error), parent=self.root)
                return
        self.view.profile = profile_settings(self.view.kind, raw)
        self.view.sync_profile_controls()
        if hasattr(self.view, "refresh_capabilities"):
            self.view.refresh_capabilities()
        self.view.status.set("Setup saved for the next new chat or prepared request.")
        self.close()

    def close(self):
        self.view._setup_dialog = None
        self.root.destroy()


class RequestDialog:
    def __init__(self, view, packet, session_key):
        from tkinter import ttk
        from .journal_ui import OPEN_DIALOGS, review_notebook
        self.view, self.packet, self.session_key = view, packet, session_key
        self.request_id = str(uuid.uuid4())
        self.attempted = False
        tk = view.tk
        self.root = tk.Toplevel(view.root)
        self.root.withdraw()
        OPEN_DIALOGS.add(self)
        self.chrome = setup_dialog(self.root, view.root, title="Review agent request",
                                   close=self.close, minimum=(440, 420), size=(640, 660))
        surface = self.chrome.content
        self.notice = tk.StringVar(master=self.root, value="Prepared for " + view.session_title + ". Nothing has been sent.")
        tk.Label(surface, textvariable=self.notice, bg=palette(self.root).PANEL, fg=palette(self.root).ACCENT, justify="left", wraplength=scaled_px(400),
                 padx=10, pady=8).pack(fill="x")
        actions = tk.Frame(surface, bg=palette(self.root).PANEL, padx=10, pady=10)
        actions.pack(side="bottom", fill="x")
        self.send_button = ttk.Button(actions, text="Send request", style="Primary.TButton", command=self.send)
        self.send_button.pack(side="right")
        ttk.Button(actions, text="Cancel", command=self.close).pack(side="right", padx=6)
        holder = tk.Frame(surface, bg=palette(self.root).PANEL, padx=8)
        holder.pack(fill="both", expand=True)
        model_summary = view.model_summary.get() if hasattr(view, "model_summary") else ""
        self.review_book, self.overview, self.preview = review_notebook(
            tk, ttk, holder, view.appearance,
            packet_overview(packet, destination=view.session_title, model_summary=model_summary),
            packet_preview(packet),
        )
        self.root.deiconify()
        self.chrome.apply_native()

    def send(self):
        view = self.view
        if self.attempted:
            return
        if not view.selected or view.selected.key != self.session_key:
            self.send_button.configure(state="disabled")
            self.notice.set("The selected session changed. Close this preview and prepare a new request.")
            return
        if view.jobs - BACKGROUND_JOBS:
            self.notice.set("Wait for the current action to finish, then send this request.")
            return
        if view.send_prepared(self.packet, self.session_key, self.request_id):
            self.attempted = True
            self.send_button.configure(state="disabled")
            self.close()
        else:
            self.notice.set(view.activity_notice.get())

    def close(self):
        self.view._request_dialog = None
        self.root.destroy()
