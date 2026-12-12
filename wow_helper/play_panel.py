"""Two player-initiated shortcuts sharing one small, dismissible space above chat."""

from . import quests, wtf
from .flow_row import FlowRow
from .play_guide import ROLES, dungeon_question
from .snap_stage import ORIGIN_STARTER
from .theme import palette, ui_font


class PlayPanel:
    def __init__(self, window):
        self.window = window
        self.mode = None
        self.frame = None
        self.name = window.tk.StringVar(master=window.root)
        self.role = window.tk.StringVar(master=window.root, value="Your role")
        self._guide = None
        self._index = 0

    def close(self, *, reset=False):
        if reset:
            self.name.set("")
            self.role.set("Your role")
        if self.frame is None:
            return
        self.frame.destroy()
        self.frame = self.mode = self._guide = None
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
        win._render_coach()
        win._clear_starters()
        colors = palette(win.root)
        self.frame = win.tk.Frame(win.body, bg=colors.TITLE, padx=8, pady=5,
                                  highlightthickness=1, highlightbackground=colors.ACCENT)
        self.title = win.tk.Label(self.frame, anchor="w", justify="left", bg=colors.TITLE,
                                  fg=colors.ACCENT, font=ui_font(9, "bold"), wraplength=300)
        self.title.pack(fill="x")
        self.detail = win.tk.Label(self.frame, anchor="w", justify="left", bg=colors.TITLE,
                                   fg=colors.TEXT, font=ui_font(8), wraplength=300)
        self.detail.pack(fill="x")
        self.frame.bind("<Configure>", self._wrap)
        if mode == "dungeon":
            self.title.configure(text=f"Dungeon or boss · {wtf.edition_label(self._edition)}")
            self.detail.configure(text="Get your job, two danger cues and one thing to tell the group.")
            inputs = win.tk.Frame(self.frame, bg=colors.TITLE)
            inputs.pack(fill="x", pady=(3, 0))
            self.roles = ttk.Combobox(inputs, values=tuple(ROLES), textvariable=self.role,
                                      width=10, state="readonly")
            self.roles.pack(side="right", padx=(4, 0))
            self.roles.bind("<<ComboboxSelected>>", lambda _event: self._role_hint())
            self._role_hint()
            self.entry = ttk.Entry(inputs, textvariable=self.name, width=12)
            self.entry.pack(fill="x", expand=True)
        else:
            self.location = ttk.Entry(self.frame, width=12)
        row = win.tk.Frame(self.frame, bg=colors.TITLE)
        row.pack(fill="x", pady=(4, 0))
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
        win._sync_cards_viewport_height()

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
        self.title.configure(fg=colors.ACCENT)
        self.detail.configure(fg=colors.TEXT)

    def _wrap(self, event):
        for label in (self.title, self.detail):
            label.configure(wraplength=max(100, event.width - 24))

    def _same_session(self):
        engine = self.window.engine
        return (engine.meta["id"] == self._session
                and engine.narrative.data["edition"] == self._edition)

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
        if guide is not self._guide:
            self._index = 0
            self._guide = guide
        fresh = guide is not None and guide.current(self._edition, now)
        # Don't change the meaning of the Ask button mid-entry when a new log arrives.
        manual = not fresh or bool(self.location.get().strip())
        self.choices = [] if manual else guide.choices()
        self.flow.show(self.another, len(self.choices) > 1)
        self.flow.show(self.setup, manual and not fresh)
        if manual and not self.location.winfo_manager():
            self.location.pack(fill="x", after=self.detail, pady=(3, 0))
        elif not manual:
            self.location.pack_forget()
        if self.choices:
            choice = self.choices[self._index % len(self.choices)]
            self.title.configure(text=choice.title)
            self.detail.configure(text=f"{choice.detail} · Saved {quests.age_text(now - guide.saved_at)}")
            self.ask.configure(text="Ask for directions")
        elif manual:
            title = "Refresh your quest log or enter your level and zone" if guide and not fresh else "Enter your level and zone"
            self.title.configure(text=title)
            self.detail.configure(text="Clear this field to see your refreshed quests." if fresh else
                                  "For saved quests, type /reload in WoW with the addon enabled, then click Sync.")
            self.ask.configure(text="Ask for an idea")
        else:
            self.title.configure(text="No easy solo quest stands out")
            hint = ("Expand quest headings in WoW and /reload to include hidden quests."
                    if guide.snapshot.collapsed else "Try a short town stop to repair and make bag space.")
            self.detail.configure(text=f"{hint} · Saved {quests.age_text(now - guide.saved_at)}")
            self.ask.configure(text="Ask for a short outing")

    def _another(self):
        self._index += 1
        self.refresh()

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
