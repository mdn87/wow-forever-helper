"""Two player-initiated shortcuts sharing one small, dismissible space above chat."""

from . import quests, wtf
from .flow_row import FlowRow
from .play_guide import ROLES, dungeon_question
from .snap_stage import ORIGIN_STARTER
from .theme import palette, ui_font

MAX_VISIBLE_PICKS = 4


class PlayPanel:
    def __init__(self, window):
        self.window = window
        self.mode = None
        self.frame = None
        self.name = window.tk.StringVar(master=window.root)
        self.role = window.tk.StringVar(master=window.root, value="Your role")
        self._guide = None
        self._index = 0
        self._selected_key = None
        self.choices = []
        self._pick_rows = []
        self._pick_window = (0, 0)

    def close(self, *, reset=False):
        if reset:
            self.name.set("")
            self.role.set("Your role")
        if self.frame is None:
            return
        self.frame.destroy()
        self.frame = self.mode = self._guide = None
        self._selected_key = None
        self._pick_rows = []
        self._pick_window = (0, 0)
        self.choices = []
        self.window._render_coach()
        self.window._sync_starters()
        self.window._sync_cards_viewport_height()

    def toggle(self, mode):
        from tkinter import ttk

        win = self.window
        if self.mode == mode:
            self.close()
            return
        self.close()
        if win.engine.simple_mode or win.engine.advanced_mode:
            return
        self.mode = mode
        self._session = win.engine.meta["id"]
        self._edition = win.engine.narrative.data["edition"]
        self._index = 0
        self._selected_key = None
        self._pick_rows = []
        self._pick_window = (0, 0)
        win._render_coach()
        win._clear_starters()
        colors = palette(win.root)
        self.frame = win.tk.Frame(win.body, bg=colors.TITLE, padx=8, pady=6,
                                  highlightthickness=1, highlightbackground=colors.ACCENT)
        self.meta_row = win.tk.Frame(self.frame, bg=colors.TITLE)
        self.meta_label = win.tk.Label(
            self.meta_row, anchor="w", justify="left", bg=colors.TITLE,
            fg=colors.MUTED, font=ui_font(8, "bold"),
        )
        self.meta_label.pack(side="left", fill="x", expand=True)
        self.freshness_label = win.tk.Label(
            self.meta_row, anchor="e", justify="right", bg=colors.TITLE,
            fg=colors.MUTED, font=ui_font(8),
        )
        self.freshness_label.pack(side="right", padx=(6, 0))

        self.picks_host = win.tk.Frame(self.frame, bg=colors.TITLE)
        self.picks_more = win.tk.Label(
            self.frame, anchor="w", justify="left", bg=colors.TITLE,
            fg=colors.MUTED, font=ui_font(8), wraplength=300,
        )

        self.title = win.tk.Label(self.frame, anchor="w", justify="left", bg=colors.TITLE,
                                  fg=colors.ACCENT, font=ui_font(9, "bold"), wraplength=300)
        self.title.pack(fill="x")
        self.detail = win.tk.Label(self.frame, anchor="w", justify="left", bg=colors.TITLE,
                                   fg=colors.TEXT, font=ui_font(8), wraplength=300)
        self.detail.pack(fill="x")
        self.frame.bind("<Configure>", self._wrap)
        self.frame.bind("<Escape>", self._on_escape)
        if mode == "dungeon":
            self.title.configure(text=f"Dungeon or boss · {wtf.edition_label(self._edition)}")
            self.detail.configure(text="Get your job, two danger cues and one thing to tell the group.")
            inputs = win.tk.Frame(self.frame, bg=colors.TITLE)
            inputs.pack(fill="x", pady=(4, 0))
            self.roles = ttk.Combobox(inputs, values=tuple(ROLES), textvariable=self.role,
                                      width=10, state="readonly")
            self.roles.pack(side="right", padx=(4, 0))
            self.roles.bind("<<ComboboxSelected>>", lambda _event: self._role_hint())
            self.roles.bind("<Escape>", self._on_escape)
            self._role_hint()
            self.entry = ttk.Entry(inputs, textvariable=self.name, width=12)
            self.entry.pack(fill="x", expand=True)
            self.entry.bind("<Return>", self._on_return)
            self.entry.bind("<KP_Enter>", self._on_return)
            self.entry.bind("<Escape>", self._on_escape)
        else:
            self.location = ttk.Entry(self.frame, width=12)
            self.location.bind("<Return>", self._on_return)
            self.location.bind("<KP_Enter>", self._on_return)
            self.location.bind("<Escape>", self._on_escape)
            self.frame.bind("<Up>", lambda _e: self._step(-1))
            self.frame.bind("<Down>", lambda _e: self._step(1))
        row = self._actions_row = win.tk.Frame(self.frame, bg=colors.TITLE)
        row.pack(fill="x", pady=(5, 0))
        self.flow = row._companion_flow = FlowRow(row)
        self.ask = ttk.Button(row, style="Primary.TButton", text="Ask for prep", command=self._ask)
        self.flow.add(self.ask)
        if mode == "dungeon":
            self.flow.add(ttk.Button(row, style="Agent.TButton", text="Local journal",
                                     command=lambda: win.manager.show_dungeon_journal(win, query=self.name.get().strip()[:90])))
        else:
            self.another = ttk.Button(row, style="Agent.TButton", text="Another", command=self._another)
            self.flow.add(self.another)
            self.setup = ttk.Button(row, style="Agent.TButton", text="WoW setup",
                                    command=lambda: win.manager.show_setup_health(win))
            self.flow.add(self.setup, visible=False)
        self.flow.add(ttk.Button(row, style="Agent.TButton", text="Close", command=self.close))
        self.refresh()
        target = win.cards_frame if win.cards_frame.winfo_manager() else win.chat_host
        self.frame.pack(fill="x", padx=6, pady=2, before=target)
        if mode == "dungeon":
            self.entry.focus_set()
        win._sync_cards_viewport_height()

    def _on_escape(self, _event=None):
        self.close()
        return "break"

    def _on_return(self, _event=None):
        self._ask()
        return "break"

    def _role_hint(self):
        if self.role.get() in ROLES:
            self.detail.configure(text=ROLES[self.role.get()])

    def restyle(self):
        if self.frame is None:
            return
        colors = palette(self.window.root)
        self.frame.configure(bg=colors.TITLE, highlightbackground=colors.ACCENT)
        for child in self.frame.winfo_children():
            if "bg" in child.keys():
                child.configure(bg=colors.TITLE)
        self.meta_row.configure(bg=colors.TITLE)
        self.meta_label.configure(bg=colors.TITLE, fg=colors.MUTED)
        self.freshness_label.configure(bg=colors.TITLE, fg=colors.MUTED)
        self.picks_host.configure(bg=colors.TITLE)
        self.picks_more.configure(bg=colors.TITLE, fg=colors.MUTED)
        self.title.configure(fg=colors.ACCENT)
        self.detail.configure(fg=colors.TEXT)
        if self.mode == "next" and self.choices:
            self._render_pick_rows()

    def _wrap(self, event):
        wrap = max(100, event.width - 24)
        for label in (self.title, self.detail, self.picks_more):
            label.configure(wraplength=wrap)
        row_wrap = max(100, event.width - 175)
        for row in self._pick_rows:
            if row["name_lbl"].winfo_exists():
                row["name_lbl"].configure(wraplength=row_wrap)

    def _same_session(self):
        engine = self.window.engine
        return (engine.meta["id"] == self._session
                and engine.narrative.data["edition"] == self._edition)

    def _choice_key(self, choice):
        return choice.key or f"title:{choice.title.casefold()}"

    def _resolve_index(self, choices):
        if not choices:
            self._index = 0
            self._selected_key = None
            return
        if self._selected_key:
            for idx, choice in enumerate(choices):
                if self._choice_key(choice) == self._selected_key:
                    self._index = idx
                    return
        self._index = self._index % len(choices) if self._guide is self.window.engine.play_guide else 0
        self._selected_key = self._choice_key(choices[self._index])

    def _visible_slice(self, total, selected):
        if total <= MAX_VISIBLE_PICKS:
            return 0, total
        start, end = self._pick_window
        if end - start != MAX_VISIBLE_PICKS or start < 0 or end > total:
            start = 0
            end = MAX_VISIBLE_PICKS
        if selected < start:
            start = selected
            end = start + MAX_VISIBLE_PICKS
        elif selected >= end:
            end = selected + 1
            start = end - MAX_VISIBLE_PICKS
        start = max(0, min(start, total - MAX_VISIBLE_PICKS))
        return start, start + MAX_VISIBLE_PICKS

    def _clear_pick_rows(self):
        for row in self._pick_rows:
            if row["frame"].winfo_exists():
                row["frame"].destroy()
        self._pick_rows = []
        if self.picks_host.winfo_manager():
            self.picks_host.pack_forget()
        if self.picks_more.winfo_manager():
            self.picks_more.pack_forget()

    def _render_pick_rows(self):
        for row in self._pick_rows:
            if row["frame"].winfo_exists():
                row["frame"].destroy()
        self._pick_rows = []

        if len(self.choices) <= 1:
            if self.picks_host.winfo_manager():
                self.picks_host.pack_forget()
            if self.picks_more.winfo_manager():
                self.picks_more.pack_forget()
            return

        win = self.window
        colors = palette(win.root)
        total = len(self.choices)
        start, end = self._visible_slice(total, self._index)
        self._pick_window = (start, end)
        frame_w = self.frame.winfo_width()
        row_wrap = max(120, (frame_w if frame_w > 1 else 460) - 175)

        if not self.picks_host.winfo_manager():
            self.picks_host.pack(fill="x", before=self.title, pady=(3, 4))

        for idx in range(start, end):
            choice = self.choices[idx]
            selected = idx == self._index
            is_turnin = choice.action == "turn_in" or choice.title.startswith("Turn in ")
            bg = colors.SELECT if selected else colors.PANEL
            border = colors.ACCENT if selected else colors.EDGE
            bar_color = colors.ACCENT if selected else (colors.SECONDARY if is_turnin else colors.EDGE)

            card = win.tk.Frame(
                self.picks_host, bg=bg, cursor="hand2", takefocus=1,
                highlightthickness=1, highlightbackground=border, highlightcolor=colors.ACCENT,
            )
            card.pack(fill="x", pady=(0, 2))

            stripe = win.tk.Frame(card, bg=bar_color, width=3)
            stripe.pack(side="left", fill="y")

            inner = win.tk.Frame(card, bg=bg, padx=6, pady=3)
            inner.pack(side="left", fill="both", expand=True)

            badge_text = choice.progress or ("Turn in" if is_turnin else "Next")
            badge_fg = colors.ACCENT if (selected or is_turnin) else colors.MUTED
            badge_lbl = win.tk.Label(
                inner, text=badge_text.upper(), bg=bg, fg=badge_fg,
                font=ui_font(7, "bold"), width=7, anchor="w", cursor="hand2",
            )
            badge_lbl.pack(side="left", padx=(0, 5))

            short_name = choice.name or choice.title
            name_lbl = win.tk.Label(
                inner, text=short_name, bg=bg,
                fg=colors.TEXT if selected else colors.TEXT,
                font=ui_font(8, "bold" if selected else "normal"),
                anchor="w", justify="left", wraplength=row_wrap, cursor="hand2",
            )
            name_lbl.pack(side="left", fill="x", expand=True)

            if choice.local:
                loc_text = f"Here · {choice.distance} yd" if choice.distance is not None else "Here"
                loc_fg = colors.ACCENT if selected else colors.SECONDARY
            else:
                loc_text = choice.zone or ""
                loc_fg = colors.MUTED
            loc_lbl = win.tk.Label(
                inner, text=loc_text, bg=bg, fg=loc_fg,
                font=ui_font(7, "bold" if choice.local else "normal"),
                anchor="e", cursor="hand2",
            )
            loc_lbl.pack(side="right", padx=(6, 0))

            widgets = (card, stripe, inner, badge_lbl, name_lbl, loc_lbl)
            for widget in widgets:
                widget.bind("<Button-1>", lambda _e, i=idx: self._select_index(i, focus_row=True))
                widget.bind("<Up>", lambda _e: self._step(-1, focus_row=True))
                widget.bind("<Down>", lambda _e: self._step(1, focus_row=True))
                widget.bind("<Return>", self._on_return)
                widget.bind("<KP_Enter>", self._on_return)
                widget.bind("<Escape>", self._on_escape)

            self._pick_rows.append({
                "index": idx,
                "key": self._choice_key(choice),
                "frame": card,
                "name_lbl": name_lbl,
            })

        if total > MAX_VISIBLE_PICKS:
            self.picks_more.configure(
                text=f"Showing {start + 1}–{end} of {total} · click a row, ↑/↓, or Another for more",
            )
            if not self.picks_more.winfo_manager():
                self.picks_more.pack(fill="x", before=self.title, pady=(0, 3))
        elif self.picks_more.winfo_manager():
            self.picks_more.pack_forget()

    def _select_index(self, idx, *, focus_row=False):
        if not self.choices:
            return
        self._index = idx % len(self.choices)
        self._selected_key = self._choice_key(self.choices[self._index])
        self._apply_choice_view()
        if focus_row:
            self._focus_selected_row()

    def _focus_selected_row(self):
        for row in self._pick_rows:
            if row["index"] == self._index and row["frame"].winfo_exists():
                row["frame"].focus_set()
                break

    def _step(self, delta, *, focus_row=False):
        if self.choices:
            self._select_index(self._index + delta, focus_row=focus_row)
        return "break"

    def _apply_choice_view(self):
        guide = self._guide
        now = self.window.engine.clock()
        choice = self.choices[self._index]
        total = len(self.choices)
        zone = (guide.snapshot.zone or "").strip() if guide else ""
        if total > 1:
            where = f" · {zone}" if zone else ""
            self.meta_label.configure(text=f"WHAT NEXT? · {self._index + 1} of {total} solo picks{where}")
        else:
            where = f" · {zone}" if zone else ""
            self.meta_label.configure(text=f"WHAT NEXT? · 1 solo pick{where}")
        if guide is not None:
            self.freshness_label.configure(text=f"Saved {quests.age_text(now - guide.saved_at)}")
        if not self.meta_row.winfo_manager():
            self.meta_row.pack(fill="x", before=self.title, pady=(0, 2))

        self._render_pick_rows()
        self.title.configure(text=choice.title)
        extra = f" · {choice.distance} yd" if (choice.local and choice.distance is not None) else ""
        self.detail.configure(text=f"{choice.detail}{extra}")
        self.ask.configure(text="Ask for directions")
        self.window._sync_cards_viewport_height()

    def refresh(self):
        if not self.mode:
            return
        if not self._same_session():
            self.close(reset=True)
            return
        if self.mode != "next":
            return
        engine = self.window.engine
        guide = engine.play_guide
        now = engine.clock()
        fresh = guide is not None and guide.current(self._edition, now)
        # Don't change the meaning of the Ask button mid-entry when a new log arrives.
        manual = not fresh or bool(self.location.get().strip())
        self.choices = [] if manual else guide.choices()
        self._resolve_index(self.choices)
        self._guide = guide
        self.flow.show(self.another, len(self.choices) > 1)
        self.flow.show(self.setup, manual and not fresh)
        if manual and not self.location.winfo_manager():
            self.location.pack(fill="x", after=self.detail, pady=(3, 0))
        elif not manual and self.location.winfo_manager():
            self.location.pack_forget()
        if self.choices:
            self._apply_choice_view()
        elif manual:
            if self.meta_row.winfo_manager():
                self.meta_row.pack_forget()
            self._clear_pick_rows()
            title = "Refresh your quest log or enter your level and zone" if guide and not fresh else "Enter your level and zone"
            self.title.configure(text=title)
            self.detail.configure(text="Clear this field to see your refreshed quests." if fresh else
                                  "For saved quests, type /reload in WoW with the addon enabled, then click Sync.")
            self.ask.configure(text="Ask for an idea")
            self.window._sync_cards_viewport_height()
        else:
            if self.meta_row.winfo_manager():
                self.meta_row.pack_forget()
            self._clear_pick_rows()
            self.title.configure(text="No easy solo quest stands out")
            hint = ("Expand quest headings in WoW and /reload to include hidden quests."
                    if guide.snapshot.collapsed else "Try a short town stop to repair and make bag space.")
            self.detail.configure(text=f"{hint} · Saved {quests.age_text(now - guide.saved_at)}")
            self.ask.configure(text="Ask for a short outing")
            self.window._sync_cards_viewport_height()

    def _another(self):
        if self.choices:
            self._select_index(self._index + 1)

    def _ask(self):
        win = self.window
        if not self._same_session():
            self.close(reset=True)
            return
        if self.mode == "dungeon":
            try:
                question = dungeon_question(self.name.get(), self.role.get(), self._edition)
            except ValueError as error:
                self.detail.configure(text=str(error))
                return
        elif self.location.winfo_manager():
            location = " ".join(self.location.get().split())
            if not location or len(location) > 90:
                self.detail.configure(text="Enter a level and zone in up to 90 characters.")
                return
            question = (f"What should I do next in WoW {wtf.edition_label(self._edition)}? "
                        f"My level and zone are {location}. I have about 15 minutes to play solo.")
        else:
            guide = self._guide
            if guide is not win.engine.play_guide:
                self.refresh()
                return  # New log. Let the player see the new suggestion before sending.
            if guide is None or not guide.current(self._edition, win.engine.clock()):
                self.refresh()
                return
            question = (self.choices[self._index % len(self.choices)].question if self.choices else
                        "Suggest one easy 15-minute solo outing near me. Give a first step and a stopping point.")
        if win.send_text(question, origin=ORIGIN_STARTER, typed_question=""):
            self.close()
