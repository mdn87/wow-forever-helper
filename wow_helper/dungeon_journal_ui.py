"""Dungeon journal window: browse the game's own journal as the companion addon last saved it.

Read-only. The window lists dungeons, raids and their bosses, shows a boss's abilities and loot,
and can copy the visible text or put it in the chat draft for the player to edit. Nothing is sent
from here and nothing reaches the game. The text is the game's own and is shown as data only.
"""

from concurrent.futures import ThreadPoolExecutor

from . import dungeon_journal, wtf
from .journal_ui import JournalDialog, style_journal_tree
from .local_commands import NO_SNAPSHOT
from .notes_ui import DRAFT_MAX
from .quests import age_text
from .savedvars import SavedVariablesError
from .task_window import replace_text
from .theme import palette, scaled_px, ui_font

ALL_KINDS, DUNGEONS, RAIDS = "Dungeons and raids", "Dungeons", "Raids"
KINDS = (ALL_KINDS, DUNGEONS, RAIDS)
READ_WAIT = 0.3
# The most of one tab that goes into the draft; a long boss is cut at a line end.
DRAFT_CUT = 4_000
LOADING = "Reading the Dungeon Journal…"
LOAD_FAILED = "The Dungeon Journal could not be read."
LOOT_HINT = "Select a boss to see its loot."
NOTHING_MORE = "Nothing more can be done in game."
BOTH_KINDS_HINT = f"Choose {ALL_KINDS} to look in both."
HOW_TO = "\n".join((
    "To fill this window:",
    "1. In ⚙ → WoW setup & addon health…, install the WoW Companion addon (0.5.0 or newer).",
    '2. In game, out of combat, type /wdj and wait for the "Dungeon Journal saved" line.',
    "3. Type /reload.",
    "4. Press Refresh here.",
))
# Missing-journal reasons the steps above answer; another layout needs a newer app instead.
STEPS_FOR = ("addon", "not_exported", "failed")
COPIED = "Copied the text to the clipboard."
COPY_FAILED = "Could not copy the text. Select it and copy it manually."
DRAFTED = "Put it in your draft. Nothing was sent; edit it and press Send when ready."
DRAFTED_CUT = ("Put the first part in your draft; the rest was too long. "
               "Nothing was sent; edit it and press Send when ready.")
DRAFT_FULL = "The draft is too long to add this. Nothing was changed."
DRAFT_GONE = "The draft is not available. Copy the text instead."


class NoSnapshot(Exception):
    """No companion SavedVariables file was found; the message is the fixed, path-free notice."""


def read_journal(flavor, roots):
    """(Snapshot, mtime) from the newest companion SavedVariables file of one game edition.

    The default reader. It runs on the dialog's worker and only reads.
    """
    found = wtf.newest(roots, only=flavor)
    if not found:
        raise NoSnapshot(NO_SNAPSHOT.format(edition=wtf.edition_label(flavor)))
    return dungeon_journal.read_cached(found[1], wait=READ_WAIT)


def failure_text(error):
    """The notice for a failed read. Only messages known to be path-free are shown as they are."""
    if isinstance(error, (NoSnapshot, SavedVariablesError)) and str(error):
        return str(error)
    return LOAD_FAILED


def kind_of(label):
    """The reader's kind for a Show choice: "dungeon", "raid", or None for both."""
    return {DUNGEONS: "dungeon", RAIDS: "raid"}.get(label)


def _key(row):
    return (row.id, row.name)


def listing(journal, query="", kind=None):
    """What the lists show for a filter and a kind: (rows, pick).

    Each row is (instance, named, bosses), in the journal's own order. `named` says the dungeon
    or raid matched by its own name and `bosses` are its bosses that matched; without a filter
    every instance of the kind is listed as named. `pick` is (instance, boss or None) when one
    match is better than every other, else None.
    """
    if journal is None:
        return [], None
    kind = kind if kind in dungeon_journal.KINDS else None
    instances = [item for item in journal.instances if kind is None or item.raid == (kind == "raid")]
    query = dungeon_journal.clean(query, dungeon_journal.NAME_MAX) or ""
    if not query:
        return [(item, True, ()) for item in instances], None
    found = dungeon_journal.search(journal, query, kind=kind, limit=None)
    hits = {}
    for match in found:
        hit = hits.setdefault(id(match.instance), [False, []])
        if match.encounter is None:
            hit[0] = True
        else:
            hit[1].append(match.encounter)
    rows = [(item, hits[id(item)][0], tuple(hits[id(item)][1])) for item in instances if id(item) in hits]
    best = [match for match in found if match.rank == found[0].rank]
    return rows, ((best[0].instance, best[0].encounter) if len(best) == 1 else None)


def instance_view(instance):
    """(Abilities text, Loot text) for a dungeon or raid with no boss selected."""
    return "\n".join(dungeon_journal.instance_lines(instance)), LOOT_HINT


def boss_view(instance, encounter, *, filtered=False):
    """(Abilities text, Loot text) for one boss. `filtered` adds the class-filter warning to the loot."""
    head, abilities, loot = dungeon_journal.boss_lines(instance, encounter)
    if not instance.detail:     # each part is the one line that says details were not saved
        return "\n".join(head + [""] + abilities), "\n".join(head + [""] + loot)
    # The loot tab keeps the boss's name and the difficulty it was read at, not the boss's story.
    short = head[:1] + head[(2 if encounter.text else 1):]
    loot = short + ["", "Loot:"] + loot + (["", dungeon_journal.WARN_FILTER] if filtered else [])
    return "\n".join(head + ["", "Abilities:"] + abilities), "\n".join(loot)


def _count(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


def _totals(counts, kind):
    """ "2 dungeons and 1 raid" for the kinds listed; a kind the journal has none of is left out."""
    parts = [_count(counts[key], word) for key, word, other in
             (("dungeons", "dungeon", "raid"), ("raids", "raid", "dungeon")) if kind != other and counts[key]]
    return " and ".join(parts)


def notice_text(info, shown, *, query="", kind=None):
    """The line above the lists for a journal report: what is listed, how old it is, and its warnings.

    `shown` is how many dungeons and raids the lists hold for `query` and `kind`. A missing or
    unsupported journal gives its own message.
    """
    if info["status"] not in ("ok", "stale"):
        message = info.get("message") or LOAD_FAILED
        return f"{message} {NOTHING_MORE}" if info.get("reason") in ("no_api", "disabled") else message
    kind = kind if kind in dungeon_journal.KINDS else None
    counts = info["counts"]
    total = sum(counts[key] for key, other in (("dungeons", "raid"), ("raids", "dungeon")) if kind != other)
    query = dungeon_journal.clean(query, dungeon_journal.NAME_MAX) or ""
    if not total:
        text = f"The saved Dungeon Journal lists no {kind + 's' if kind else 'dungeons or raids'}."
    elif query and not shown:
        text = dungeon_journal.NO_MATCH.format(query=query) + (f" {BOTH_KINDS_HINT}" if kind else "")
    elif query:
        matches = "1 match" if shown == 1 else f"{shown} matches"
        text = f'{matches} for "{query}" in {_totals(counts, kind)}. Select one, then a boss.'
    else:
        age = info.get("saved_age_seconds")
        age = info.get("age_seconds") if age is None else age
        saved = f", saved {age_text(age)}" if age is not None else ""
        text = f"{_totals(counts, kind)} from the game's Dungeon Journal{saved}. Select one, then a boss."
    return " ".join([text] + list(info.get("warnings") or ()))


def draft_text(text, limit=DRAFT_CUT):
    """(text for the draft, whether it was cut). A long text is cut at a line end and ends with "…"."""
    text = str(text)
    if len(text) <= limit:
        return text, False
    kept = text[:max(0, limit - 2)]
    if "\n" in kept:
        kept = kept[:kept.rindex("\n")]
    return kept.rstrip() + "\n…", True


class DungeonJournalDialog(JournalDialog):
    """Read-only browser for the saved Dungeon Journal. Copy and Put in chat draft are the only actions."""

    def __init__(self, manager, window, *, query="", reader=None):
        self.manager, self.window = manager, window
        self.parent = window.root
        self.closed = False
        self.future = None
        self.after = None
        self._again = False
        self.reader = reader or read_journal
        self.snap = self.mtime = self.info = self.flavor = None
        self.shown = []             # listed rows: (instance, named, matching bosses)
        self._loaded = False
        self._query = ""
        self._picked = None         # the (filter, kind) the selection was last chosen for
        self._boss_owner = None     # index of the listed row whose bosses the boss list holds
        self._bodies = {"abilities": "", "loot": ""}
        self._empty = ""            # the Abilities pane's text when there is nothing to select
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dungeon-journal")
        view = window.view or getattr(window.display, "views", {}).get(getattr(window.display, "active", None))
        if view is None:
            from types import SimpleNamespace
            from .appearance import DEFAULTS
            view = SimpleNamespace(tk=manager.tk, root=window.root, appearance=dict(DEFAULTS))
        super().__init__(view, "Dungeon journal", size=(700, 660), minimum=(480, 540))
        colors = palette(self.root)

        kind_row = self.frame(self.surface)
        kind_row.pack(fill="x", padx=10, pady=(2, 0))
        self.label(kind_row, "Show").pack(side="left")
        self.kind = self.tk.StringVar(master=self.root, value=ALL_KINDS)
        # Wide enough for the longest choice beside the arrow; the width is in the box's own characters.
        self.kind_choice = self.ttk.Combobox(kind_row, textvariable=self.kind, values=KINDS,
                                             state="readonly", width=21)
        self.kind_choice.pack(side="left", padx=(6, 0))
        self.kind_choice.bind("<<ComboboxSelected>>", self._kind_changed)
        self.refresh_button = self.ttk.Button(kind_row, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right")

        filter_row = self.frame(self.surface)
        filter_row.pack(fill="x", padx=10, pady=(6, 0))
        self.label(filter_row, "Filter").pack(side="left")
        # A one-line Text, not an Entry: hands-free voice reads and sets named Text fields.
        self.filter = self.tk.Text(
            filter_row, height=1, width=1, wrap="none", undo=True, relief="flat", borderwidth=0,
            padx=6, pady=3, bg=colors.EDITOR, fg=colors.TEXT, insertbackground=colors.TEXT,
            highlightthickness=1, highlightbackground=colors.EDGE, highlightcolor=colors.ACCENT,
            font=ui_font(10, root=self.root),
        )
        self.filter.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.filter.bind("<Return>", self._filter_enter)
        self.filter.bind("<KP_Enter>", self._filter_enter)
        self.filter.bind("<Tab>", self._filter_tab)
        self.filter.bind("<KeyRelease>", self._filter_changed, add="+")
        self.filter.bind("<<Modified>>", self._filter_changed, add="+")

        # The lists and the reading pane share the height evenly, so neither is squeezed out
        # at the minimum size.
        halves = self.frame(self.surface)
        halves.pack(fill="both", expand=True, padx=10, pady=(6, 2))
        halves.columnconfigure(0, weight=1)
        halves.rowconfigure((0, 1), weight=1, uniform="half")
        listing_frame = self.frame(halves)
        listing_frame.grid(row=0, column=0, sticky="nsew")
        listing_frame.rowconfigure(0, weight=1)
        listing_frame.columnconfigure(0, weight=3)
        listing_frame.columnconfigure(2, weight=2)
        self.tree = self.ttk.Treeview(listing_frame, columns=("name", "kind"), show="headings", height=4,
                                      selectmode="browse", style="Journal.Treeview")
        style_journal_tree(self.tree)
        self.tree.heading("name", text="Dungeon or raid", anchor="w")
        self.tree.heading("kind", text="Type", anchor="w")
        scroll = self.ttk.Scrollbar(listing_frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", self._instance_selected)
        self.boss_tree = self.ttk.Treeview(listing_frame, columns=("boss",), show="headings", height=4,
                                           selectmode="browse", style="Journal.Treeview")
        style_journal_tree(self.boss_tree)
        self.boss_tree.heading("boss", text="Boss", anchor="w")
        boss_scroll = self.ttk.Scrollbar(listing_frame, command=self.boss_tree.yview)
        self.boss_tree.configure(yscrollcommand=boss_scroll.set)
        self.boss_tree.grid(row=0, column=2, sticky="nsew", padx=(6, 0))
        boss_scroll.grid(row=0, column=3, sticky="ns")
        self.boss_tree.bind("<<TreeviewSelect>>", self._boss_selected)
        self._size_columns()
        # Column widths are pixels, so they follow a text-size change made while the window is open.
        listing_frame._companion_text_refresh = self._size_columns

        pane = self.frame(halves)
        pane.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.tabs = self.ttk.Notebook(pane)
        self.tabs.pack(fill="both", expand=True)
        self.abilities_tab, self.loot_tab = self.frame(self.tabs), self.frame(self.tabs)
        self.tabs.add(self.abilities_tab, text="Abilities")
        self.tabs.add(self.loot_tab, text="Loot")
        self.abilities_text = self.text(self.abilities_tab, "")
        self.loot_text = self.text(self.loot_tab, "")
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed, add="+")

        self.copy_button = self.ttk.Button(self.actions, text="Copy", command=self.copy_text, state="disabled")
        self.copy_button.pack(side="left")
        self.draft_button = self.ttk.Button(self.actions, text="Put in chat draft", command=self.put_in_draft,
                                            state="disabled")
        self.draft_button.pack(side="left", padx=(6, 0))

        self.set_query(query, show=False)
        self.refresh()
        self.show()

    def _size_columns(self):
        self.tree.column("name", width=scaled_px(170), minwidth=scaled_px(110), stretch=True)
        self.tree.column("kind", width=scaled_px(72), minwidth=scaled_px(60), stretch=False)
        self.boss_tree.column("boss", width=scaled_px(150), minwidth=scaled_px(100), stretch=True)

    # -- Tabs ------------------------------------------------------------------------------------

    def visible_tab(self):
        """ "abilities" or "loot": the tab the player is looking at."""
        try:
            selected = self.tabs.select()
            return "loot" if selected and self.tabs.index(selected) == 1 else "abilities"
        except self.tk.TclError:
            return "abilities"

    @property
    def editors(self):
        """The fields hands-free voice reads and sets: the filter and the visible tab only.

        Voice "read" joins every named field and stops after a fixed length, so naming both tabs
        would mean the loot is never spoken.
        """
        if self.closed:
            return {}
        name = self.visible_tab()
        return {"filter": self.filter, name: self.loot_text if name == "loot" else self.abilities_text}

    def _tab_changed(self, _event=None):
        if not self.closed:
            self._set_actions()

    # -- Loading ---------------------------------------------------------------------------------

    def refresh(self, query=None):
        """Read the saved journal again; `query` replaces the filter when given."""
        if self.closed:
            return
        if query is not None:
            self.set_query(query, show=False)
            self._picked = None     # a new request chooses what to select again
        try:
            # Captured here, on the Tk thread; the worker only gets plain values.
            engine = self.window.engine
            flavor = engine.narrative.data["edition"]
            roots = list(engine._wow_roots())
        except Exception:
            self._failed(LOAD_FAILED)
            return
        reader = self.reader
        self.notice.set(LOADING)

        def done(result):
            try:
                snap, mtime = result
                info = dungeon_journal.report(snap, mtime, flavor=flavor)
            except Exception:
                self._failed(LOAD_FAILED)
                return
            self.snap, self.mtime, self.info, self.flavor = snap, mtime, info, flavor
            self._loaded = True
            self._show()

        if not self._run_bg(lambda: reader(flavor, roots), done):
            self._again = True  # a load is running; read once more when it ends, for the newest request

    def _set_busy(self, busy):
        self.refresh_button.configure(state="disabled" if busy else "normal")

    def _run_bg(self, work, on_done):
        if self.future is not None or self.closed:
            return False
        self._set_busy(True)
        self.future = (self.worker.submit(work), on_done)
        self._poll()
        return True

    def _poll(self):
        if self.closed or self.future is None:
            return
        fut, on_done = self.future
        if not fut.done():
            self.after = self.root.after(60, self._poll)
            return
        self.future = None
        self.after = None
        self._set_busy(False)
        if self._again:
            self._again = False
            self.refresh()
            return
        try:
            result = fut.result()
        except Exception as error:
            self._failed(failure_text(error), steps=isinstance(error, NoSnapshot))
            return
        on_done(result)

    def _failed(self, text, *, steps=False):
        """Show a failed read: empty lists and the reason. `steps` adds how to fill the window."""
        self.snap = self.mtime = self.info = None
        self._loaded = False
        self._picked = None
        self.shown = []
        self.tree.delete(*self.tree.get_children())
        self._empty = HOW_TO if steps else ""
        self._fill_bosses(None)
        self.notice.set(text)

    # -- Filter and lists ------------------------------------------------------------------------

    def query_text(self):
        return " ".join(self.filter.get("1.0", "end-1c").split())

    def set_query(self, query, *, show=True):
        """Replace the filter text. The lists follow at once unless a load is about to redraw them."""
        text = " ".join(str(query or "").split())
        self.filter.delete("1.0", "end")
        self.filter.insert("1.0", text)
        self.filter.edit_modified(False)
        self._query = text
        if show and self._loaded:
            self._show()

    def _filter_enter(self, _event=None):
        self._filter_changed()
        return "break"

    def _filter_tab(self, _event=None):
        # The field holds one line: Tab moves on instead of typing a tab character.
        following = self.filter.tk_focusNext()
        if following is not None:
            following.focus_set()
        return "break"

    def _filter_changed(self, _event=None):
        if self.closed:
            return
        if self.filter.edit_modified():
            self.filter.edit_modified(False)
        text = self.query_text()
        if text == self._query:
            return
        self._query = text
        if self._loaded:
            self._show()

    def _kind_changed(self, _event=None):
        if not self.closed and self._loaded:
            self._show()

    def current(self):
        """The selected row, (instance, named, matching bosses), or None."""
        selection = self.tree.selection()
        if not selection:
            return None
        index = int(selection[0])
        return self.shown[index] if 0 <= index < len(self.shown) else None

    def current_instance(self):
        row = self.current()
        return row[0] if row else None

    def current_boss(self):
        """The selected boss of the selected dungeon or raid, or None."""
        row, selection = self.current(), self.boss_tree.selection()
        if row is None or not selection:
            return None
        index = int(selection[0])
        return row[0].encounters[index] if 0 <= index < len(row[0].encounters) else None

    def _show(self):
        """Fill the lists for the loaded journal, the filter and the kind, and say what is shown."""
        info = self.info
        journal = self.snap.journal if info["status"] in ("ok", "stale") else None
        previous, previous_boss = self.current_instance(), self.current_boss()
        kind = kind_of(self.kind.get())
        rows, pick = listing(journal, self._query, kind)
        fresh = self._picked != (self._query, kind)
        self._picked = (self._query, kind)
        self.shown = rows
        self.tree.delete(*self.tree.get_children())
        for index, (instance, _named, _bosses) in enumerate(rows):
            self.tree.insert("", "end", iid=str(index),
                             values=(instance.name, "Raid" if instance.raid else "Dungeon"))
        chosen = boss = None
        if rows:
            if pick is not None and (fresh or previous is None):
                # One best match: a new filter goes straight to it, and to its boss when it is one.
                chosen = next((index for index, row in enumerate(rows) if row[0] is pick[0]), None)
                boss = pick[1]
            if chosen is None and previous is not None:
                chosen = next((index for index, row in enumerate(rows) if _key(row[0]) == _key(previous)), None)
                if chosen is not None and previous_boss is not None:
                    boss = next((item for item in rows[chosen][0].encounters
                                 if _key(item) == _key(previous_boss)), None)
            if chosen is None:
                chosen = 0
            self.tree.selection_set(str(chosen))
            self.tree.focus(str(chosen))
            self.tree.see(str(chosen))
        self._empty = HOW_TO if info["status"] == "missing" and info["reason"] in STEPS_FOR else ""
        self._fill_bosses(chosen, boss)
        self.notice.set(notice_text(info, len(rows), query=self._query, kind=kind))

    def _fill_bosses(self, index, want=None):
        """List the bosses of the row at `index` and select `want`, or the one boss the filter found."""
        self._boss_owner = index
        self.boss_tree.delete(*self.boss_tree.get_children())
        if index is not None:
            instance, named, bosses = self.shown[index]
            for number, encounter in enumerate(instance.encounters):
                self.boss_tree.insert("", "end", iid=str(number), values=(encounter.name,))
            if want is None and not named and len(bosses) == 1:
                want = bosses[0]    # listed only for this boss, so show it
            chosen = next((number for number, encounter in enumerate(instance.encounters)
                           if encounter is want), None) if want is not None else None
            if chosen is not None:
                self.boss_tree.selection_set(str(chosen))
                self.boss_tree.focus(str(chosen))
                self.boss_tree.see(str(chosen))
        self._render()

    def _instance_selected(self, _event=None):
        if self.closed:
            return
        selection = self.tree.selection()
        index = int(selection[0]) if selection else None
        if index is not None and not 0 <= index < len(self.shown):
            index = None
        # Tk also reports a selection this window made itself; the boss list is already right then.
        if index != self._boss_owner:
            self._fill_bosses(index)

    def _boss_selected(self, _event=None):
        if not self.closed:
            self._render()

    def _render(self):
        instance, boss = self.current_instance(), self.current_boss()
        if instance is None:
            abilities, loot = self._empty, ""
        elif boss is None:
            abilities, loot = instance_view(instance)
        else:
            filtered = bool(self.info) and self.info["sources"].get("lootFilter") == "player"
            abilities, loot = boss_view(instance, boss, filtered=filtered)
        self._bodies = {"abilities": abilities, "loot": loot}
        replace_text(self.abilities_text, abilities)
        replace_text(self.loot_text, loot)
        self._set_actions()

    # -- Actions ---------------------------------------------------------------------------------

    def visible_text(self):
        """The visible tab's text when it holds something from the journal, else ""."""
        tab = self.visible_tab()
        if self.current_instance() is None or (tab == "loot" and self.current_boss() is None):
            return ""       # nothing selected, or only the hint to select a boss
        return self._bodies[tab]

    def _set_actions(self):
        state = "normal" if self.visible_text() else "disabled"
        self.copy_button.configure(state=state)
        self.draft_button.configure(state=state)

    def copy_text(self):
        text = self.visible_text()
        if not text:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.notice.set(COPIED)
        except self.tk.TclError:
            self.notice.set(COPY_FAILED)

    def put_in_draft(self):
        """Put the visible tab's text in the chat draft for the player to edit. It is never sent from here."""
        text, cut = draft_text(self.visible_text())
        if not text:
            return
        try:
            editor = self.window.editor
            current = editor.get("1.0", "end-1c")
            if len(current) + len(text) + 1 > DRAFT_MAX:
                self.notice.set(DRAFT_FULL)
                return
            if current.strip():
                editor.insert("end", ("" if current.endswith("\n") else "\n") + text)
            else:
                editor.delete("1.0", "end")
                editor.insert("1.0", text)
            editor.see("end")
            # The same follow-up as a typed or dictated draft change: fit the box, note the change.
            for owner, name in ((self.window, "_resize_editor"), (self.window.view, "on_change")):
                hook = getattr(owner, name, None)
                if callable(hook):
                    hook()
        except self.tk.TclError:
            self.notice.set(DRAFT_GONE)
            return
        self.notice.set(DRAFTED_CUT if cut else DRAFTED)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.after is not None:
            try:
                self.root.after_cancel(self.after)
            except Exception:
                pass
            self.after = None
        self.worker.shutdown(wait=False)
        if getattr(self.manager, "_dungeon_journal_dialog", None) is self:
            self.manager._dungeon_journal_dialog = None
        self.root.destroy()
