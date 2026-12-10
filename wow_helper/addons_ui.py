"""Addons window: installed addons, one character's choices, and changes staged for review.

Check boxes, sets and copies from another character only stage changes in memory. The one
write of a character's addon list happens in `addons.apply`, after Review and one press of
Apply changes, and `addons.undo` puts the saved bytes back. Scanning and reading run on a
single worker thread that never touches Tk. Notices carry counts, addon titles and the
player's own set names only: no path, account, realm or character text.
"""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from types import SimpleNamespace
import unicodedata

from . import addons, game_process, theme, wtf
from .journal_ui import JournalDialog
from .task_window import replace_text
from .theme import palette, scaled_px, ui_font

VIEW_ALL, VIEW_ENABLED, VIEW_DISABLED, VIEW_UNSET, VIEW_PROBLEMS = (
    "All", "Enabled", "Disabled", "Not set", "Problems")
VIEWS = (VIEW_ALL, VIEW_ENABLED, VIEW_DISABLED, VIEW_UNSET, VIEW_PROBLEMS)
ROWS_MAX = 400
# How long a resize must rest before row titles are wrapped to the new width.
RESTYLE_DELAY_MS = 90
# How long typing in the filter must pause before the list follows, so each key stays quick.
FILTER_DELAY_MS = 120
# The engine keeps at most this much of one message, so a longer draft would be cut on send.
DRAFT_MAX = 12_000
# Seconds a character's addon list must hold still before it is read.
READ_WAIT = 0.3
ROW_STYLE = "Addons.TCheckbutton"
ROW_CHECK = "AddonRow.check"
THEME_CHECK = "Companion.check"
COPY_PREFIX = "Copy from "
SETUP_LABEL = "WoW setup & addon health…"

LOADING = "Reading addons…"
LOAD_FAILED = "Addons could not be read."
BUSY = "Wait for the current read to finish."
RUNNING_NOTICE = ("WoW is running: view only. The game rewrites this list when it exits, "
                  "so close WoW to change addons.")
UNKNOWN_NOTICE = "Could not confirm WoW is closed: view only."
NO_INSTALL = ("No WoW addon folder was found for {edition}. Open WoW setup & addon health to "
              "choose your game folder, then press Refresh.")
NO_CHARACTERS = "No characters were found for this edition. Log in once, then press Refresh."
CHANGED_ON_DISK = "The addon list changed on disk. Check the list, then review again."
COPY_FAILED = "The other character's addon list could not be read, so nothing was copied."
UNDO_DONE = "Restored the addon list from before the last apply. Start WoW to load it."
RECEIPT_UNSAVED = "The undo record could not be saved, so Undo works only until this window closes."
REVIEW_HINT = "Nothing is written until you press Apply changes."
NO_CHANGES = "There are no changes to apply."
CHECKING = "Checking that WoW is closed…"
SET_PROMPT = ("Name this set. It keeps the selected character's addon choices, with pending "
              "changes, on this computer.")
STATUS_TEXT = {game_process.CLOSED: "WoW is closed", game_process.RUNNING: "WoW is running"}
COMPAT_TEXT = {"ok": "Made for this game version.",
               "older": "Out of date: made for an older game version.",
               "newer": "Made for a newer game version."}


# ---- pure helpers (no Tk) ----

def folded(text):
    return " ".join(unicodedata.normalize("NFKC", str(text)).casefold().split())


def _count(number, one, many):
    return f"{number} {one if number == 1 else many}"


def safe_status(status_fn):
    """'closed' or 'running' only when the check says exactly that; anything else is 'unknown'."""
    try:
        status = status_fn()
    except Exception:
        return game_process.UNKNOWN
    return status if status in (game_process.CLOSED, game_process.RUNNING) else game_process.UNKNOWN


def character_labels(characters):
    """One label per character for the local window: 'Name - Realm', with the account number
    only when more than one account folder exists."""
    several = len({person.account_index for person in characters}) > 1
    labels, seen = [], {}
    for person in characters:
        label = f"{addons.clean_title(person.name, '?')} - {addons.clean_title(person.realm, '?')}"
        if several:
            label += f" (account {person.account_index})"
        seen[label] = seen.get(label, 0) + 1
        labels.append(label if seen[label] == 1 else f"{label} ({seen[label]})")
    return labels


def pick_character(characters, prefer="", last=""):
    """The character to show: the one already selected, the one used last, the first with an
    addon list, else the first."""
    for key in (prefer, last):
        for person in characters if key else ():
            if person.key == key:
                return person
    return next((person for person in characters if person.has_state), characters[0] if characters else None)


def _pending(wanted):
    return {folder.casefold(): bool(value) for folder, value in (wanted or {}).items()}


def _current(state, folder, pending):
    choice = pending.get(folder.casefold())
    if choice is None:
        return addons.state_of(state, folder)
    return addons.ENABLED if choice else addons.DISABLED


def issues_by_folder(inventory, state, wanted=None):
    """addon folder (casefolded) -> its Problems, from `addons.problems`."""
    found = {}
    for issue in addons.problems(inventory, state, wanted):
        found.setdefault(issue.folder.casefold(), []).append(issue)
    return found


def _title(inventory, folder):
    addon = inventory.get(folder) if inventory is not None else None
    return addon.title if addon is not None else addons.clean_title(folder, "another addon")


def row_badges(addon, current, issues, inventory, *, pending=False, listed=True):
    """Short labels beside one addon. `listed` False means there is no addon list to compare."""
    found = []
    if pending:
        found.append("Pending")
    if listed and current == addons.UNLISTED:
        found.append("Not set")
    if addon.kind == "companion":
        found.append("Companion")
    if addon.toc is None:
        found.append("No toc file")
    elif addon.compat == "older":
        found.append("Out of date")
    needs = [issue for issue in issues if issue.kind in ("disabled_dep", "missing_dep")]
    for issue in needs[:3]:
        name = _title(inventory, issue.other)
        found.append(f"Needs {name} (disabled)" if issue.kind == "disabled_dep" else f"Missing {name}")
    if len(needs) > 3:
        found.append(f"+{len(needs) - 3} more")
    return tuple(found)


def matching_addons(inventory, state, wanted=None, *, query="", view=VIEW_ALL, issues=None):
    """Installed addons for one filter text and view, sorted by title."""
    needle, pending = folded(query), _pending(wanted)
    issues = issues_by_folder(inventory, state, wanted) if issues is None else issues
    wanted_state = {VIEW_ENABLED: addons.ENABLED, VIEW_DISABLED: addons.DISABLED,
                    VIEW_UNSET: addons.UNLISTED}.get(view)
    found = []
    for addon in inventory.addons:
        if needle:
            author = addon.toc.author if addon.toc is not None else ""
            if needle not in folded(f"{addon.title} {addon.folder} {author}"):
                continue
        if view == VIEW_PROBLEMS and addon.folder.casefold() not in issues:
            continue
        if wanted_state is not None and _current(state, addon.folder, pending) != wanted_state:
            continue
        found.append(addon)
    return sorted(found, key=lambda addon: (addon.title.casefold(), addon.folder.casefold()))


def state_counts(inventory, state, wanted=None):
    pending = _pending(wanted)
    counts = {addons.ENABLED: 0, addons.DISABLED: 0, addons.UNLISTED: 0}
    for addon in inventory.addons:
        counts[_current(state, addon.folder, pending)] += 1
    return counts


def summary_line(inventory, state, wanted=None, issues=None):
    """One sentence of counts for the notice."""
    total = len(inventory.addons)
    if not total:
        return "No addons are installed for this edition."
    counts = state_counts(inventory, state, wanted)
    text = (f"{_count(total, 'addon', 'addons')}: {counts[addons.ENABLED]} enabled, "
            f"{counts[addons.DISABLED]} disabled, {counts[addons.UNLISTED]} not set.")
    issues = issues_by_folder(inventory, state, wanted) if issues is None else issues
    if issues:
        text += f" {_count(len(issues), 'addon has', 'addons have')} problems."
    return text


def summary_text(inventory, state, wanted=None, issues=None):
    """The details pane when no addon is selected."""
    total = len(inventory.addons)
    lines = [f"{_count(total, 'addon', 'addons')} installed for {wtf.edition_label(inventory.flavor)}."]
    if state is not None and total:
        counts = state_counts(inventory, state, wanted)
        lines.append(f"In this character's list: {counts[addons.ENABLED]} enabled, "
                     f"{counts[addons.DISABLED]} disabled, {counts[addons.UNLISTED]} not set.")
        lines.append("Not set means the list has no line for the addon, so the game decides.")
    absent = len(addons.listed_not_installed(inventory, state)) if state is not None else 0
    if absent:
        lines.append(f"{_count(absent, 'addon in the list is', 'addons in the list are')} not installed here.")
    issues = issues_by_folder(inventory, state, wanted) if issues is None else issues
    if issues:
        lines.append(f"{_count(len(issues), 'addon has', 'addons have')} problems. "
                     "Choose Problems under Show to list them.")
    if total:
        lines.append("Select an addon to see its details.")
    return "\n".join(lines)


def detail_text(addon, inventory, state, wanted=None, issues=()):
    """The details pane for one addon: `.toc` header fields and its place in the list."""
    info, pending = addon.toc, _pending(wanted)
    lines = [addon.title + (f"  {info.version}" if info is not None and info.version else "")]
    if addon.title != addon.folder:
        lines.append(f"Folder: {addon.folder}")
    if state is not None:
        line = "In this character's list: " + addons.STATE_LABELS[addons.state_of(state, addon.folder)] + "."
        choice = pending.get(addon.folder.casefold())
        if choice is not None:
            line += f" Pending: {'enable' if choice else 'disable'}."
        lines.append(line)
    if addon.kind == "companion":
        lines.append("This is the companion's own addon.")
    if info is None:
        lines.append("This folder has no toc file the game can load.")
        return "\n".join(lines)

    def named(dep):
        if addons.is_blizzard(dep):
            return dep
        target = inventory.get(dep)
        if target is None:
            return f"{addons.clean_title(dep, 'another addon')} (not installed)"
        if state is None:
            return target.title
        return f"{target.title} ({addons.STATE_LABELS[_current(state, target.folder, pending)]})"

    if info.author:
        lines.append(f"Author: {info.author}")
    if info.notes:
        lines.append(info.notes)
    if COMPAT_TEXT.get(addon.compat):
        lines.append(COMPAT_TEXT[addon.compat])
    if info.load_on_demand:
        lines.append("Loads on demand.")
    if info.required:
        lines.append("Requires: " + ", ".join(named(dep) for dep in info.required))
    if info.optional:
        lines.append("Optional: " + ", ".join(named(dep) for dep in info.optional))
    if info.saved_variables:
        lines.append("Saved variables: " + ", ".join(info.saved_variables))
    for issue in issues:
        if issue.kind == "disabled_dep":
            lines.append(f"Problem: it needs {_title(inventory, issue.other)}, which is disabled.")
        elif issue.kind == "missing_dep":
            lines.append(f"Problem: it needs {_title(inventory, issue.other)}, which is not installed.")
    return "\n".join(lines)


def review_text(plan, inventory=None):
    """What a plan would change, in plain lines that use addon titles only."""
    def was(change):
        return " (was not set)" if change.before == addons.UNLISTED else ""

    enable = [item for item in plan.changes if item.reason != "dependency" and item.after == addons.ENABLED]
    also = [item for item in plan.changes if item.reason == "dependency"]
    disable = [item for item in plan.changes if item.reason != "dependency" and item.after == addons.DISABLED]
    lines = []
    if enable:
        lines.append(f"Enable ({len(enable)}):")
        lines += [f"  {_title(inventory, item.folder)}{was(item)}" for item in enable]
    if also:
        lines.append(f"Also enabling ({len(also)}):")
        for item in also:
            reason = f"needed by {_title(inventory, item.needed_by)}" if item.needed_by else "required"
            lines.append(f"  {_title(inventory, item.folder)} ({reason}{', was not set' if was(item) else ''})")
    if disable:
        lines.append(f"Disable ({len(disable)}):")
        lines += [f"  {_title(inventory, item.folder)}{was(item)}" for item in disable]
    if not plan.changes:
        lines.append("No changes to apply.")
    if plan.notes:
        lines += ["", "Notes:"] + [f"  {note}" for note in plan.notes]
    return "\n".join(lines)


def setup_choices(store, characters, labels, current=None):
    """Rows for the Setup list: saved sets first, then one copy source per other character
    that has an addon list. Each row is (label, 'set' or 'copy', set name or Character)."""
    rows = [(name, "set", name) for name in addons.set_names(store)]
    for person, label in zip(characters, labels):
        if person.has_state and (current is None or person.key != current.key):
            rows.append((COPY_PREFIX + label, "copy", person))
    return rows


def applied_text(changed):
    return (f"Applied {_count(changed, 'change', 'changes')}. "
            f"Start WoW to load {'it' if changed == 1 else 'them'}.")


def _one_line_field(dialog, parent):
    """A one-line Text, not an Entry: hands-free voice reads and sets named Text fields."""
    colors = palette(dialog.root)
    return dialog.tk.Text(
        parent, height=1, width=1, wrap="none", undo=True, relief="flat", borderwidth=0,
        padx=6, pady=3, bg=colors.EDITOR, fg=colors.TEXT, insertbackground=colors.TEXT,
        highlightthickness=1, highlightbackground=colors.EDGE, highlightcolor=colors.ACCENT,
        font=ui_font(10, root=dialog.root),
    )


def _tab_onward(widget):
    def move(_event=None):
        following = widget.tk_focusNext()
        if following is not None:
            following.focus_set()
        return "break"
    return move


def _wrap_to(holder, label, spare=8):
    """Keep a label's wrap width inside its holder's width, so long text wraps and is never cut.

    `spare` covers the label's own border and padding, which sit outside the wrap width.
    """
    holder.bind("<Configure>", lambda event: label.configure(wraplength=max(120, event.width - spare)), add="+")


def _swap_element(layout, old, new):
    """A ttk layout with one element name replaced, at any depth."""
    found = []
    for name, options in layout:
        options = dict(options)
        if "children" in options:
            options["children"] = _swap_element(options["children"], old, new)
        found.append((new if name == old else name, options))
    return found


def _rename_close(dialog, text="Cancel"):
    for child in dialog.actions.winfo_children():
        try:
            if child.cget("text") == "Close":
                child.configure(text=text)
        except Exception:
            pass


def _child_view(owner):
    """A view for a dialog that belongs to another dialog: placed over it and stacked above it."""
    return SimpleNamespace(tk=owner.tk, root=owner.root, appearance=dict(owner.view.appearance))


class _Row:
    """One addon's widgets, and what was last drawn on them so unchanged rows are not redrawn."""

    __slots__ = ("addon", "frame", "mark", "var", "check", "meta", "badges", "box", "label", "marked")

    def __init__(self, addon, frame, mark, var, check, meta):
        self.addon, self.frame, self.mark, self.var, self.check, self.meta = addon, frame, mark, var, check, meta
        self.badges = ()
        self.box = self.label = self.marked = None


class AddonsDialog(JournalDialog):
    """Installed addons for the active edition and one character's enabled list.

    For callers and tests. Methods: `refresh(query=None)` reads everything again and can
    replace the filter text; `set_filter(text)`; `select(folder)`; `stage(folder, enable)`.
    Attributes: `filter` (the one-line filter field, also `editors['filter']`), `view_choice`,
    `character_choice`, `setup_choice`, `rows` (addon folder, casefolded -> row with `.check`,
    `.var`, `.meta`, `.badges`), `shown` (rows on screen, in order), `wanted` (pending toggles
    for the selected character), `review` (the open AddonReviewDialog or None), `set_prompt`
    (the open SaveSetDialog or None) and `confirm` (the open delete confirmation or None).
    """

    def __init__(self, manager, window, *, settings_path=None, roots_fn=None, status_fn=None,
                 backup_root=None, store_path=None, query=""):
        self.manager, self.window = manager, window
        self.parent = window.root
        self.settings_path = Path(settings_path) if settings_path else Path(
            getattr(manager, "settings_path", None) or manager.activity_factory().settings)
        # The window's own install lookup first, so this dialog and the chat agree on the game folder.
        self.roots_fn = roots_fn or getattr(getattr(window, "engine", None), "roots_fn", None) or wtf.roots
        self.status_fn = status_fn      # None: the process check for the edition shown
        self.backup_root = Path(backup_root) if backup_root else addons.default_backup_root()
        self.store_path = Path(store_path) if store_path else addons.default_store_path()
        self.closed = False
        self.future = None
        self.after = None
        self._again = False
        self._wrap_after = None
        self._filter_after = None
        self._wraps = None
        self._row_theme = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="addons")
        self.flavor = self._edition()
        self.inventory = None
        self.characters, self._labels = (), []
        self.character = None
        self.state, self.state_error = None, ""
        self.status = game_process.UNKNOWN
        self.store = {}
        self._changes = {}        # character key -> {addon folder: bool}; memory only
        self._session_receipts = {}
        self.rows, self.shown = {}, []
        self.selected = None
        self._query = ""
        self._choices = []
        self.review = None
        self.set_prompt = None
        self.confirm = None
        self._confirm_host = None
        self._discard_asked = False
        view = window.view or getattr(getattr(window, "display", None), "views", {}).get(
            getattr(getattr(window, "display", None), "active", None))
        if view is None:
            from .appearance import DEFAULTS
            view = SimpleNamespace(tk=manager.tk, root=window.root, appearance=dict(DEFAULTS))
        super().__init__(view, "Addons", size=(620, 720), minimum=(460, 600))
        colors = palette(self.root)
        tk, ttk = self.tk, self.ttk

        # Shown only when no addon folder was found.
        self.setup_row = self.frame(self.surface)
        self.setup_button = ttk.Button(self.setup_row, text=SETUP_LABEL, command=self.open_setup)
        self.setup_button.pack(side="left")

        self.character_row = self.frame(self.surface)
        self.character_row.pack(fill="x", padx=10, pady=(2, 0))
        self.label(self.character_row, "Character").pack(side="left")
        self.refresh_button = ttk.Button(self.character_row, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right")
        self.character_choice = ttk.Combobox(self.character_row, values=(), state="disabled", width=12)
        self.character_choice.pack(side="left", fill="x", expand=True, padx=6)
        self.character_choice.bind("<<ComboboxSelected>>", self._character_chosen)
        # Choosing by voice answers with the entry's position, so no character name is spoken back.
        self.character_choice.voice_private = "character"

        context_row = self.frame(self.surface)
        context_row.pack(fill="x", padx=10, pady=(2, 0))
        self.context = tk.StringVar(master=self.root)
        context_label = tk.Label(context_row, textvariable=self.context, bg=colors.PANEL, fg=colors.MUTED,
                                 anchor="w", justify="left", wraplength=scaled_px(400, self.root))
        context_label.pack(fill="x")
        _wrap_to(context_row, context_label)

        filter_row = self.frame(self.surface)
        filter_row.pack(fill="x", padx=10, pady=(6, 0))
        self.label(filter_row, "Filter").pack(side="left")
        self.view_choice = ttk.Combobox(filter_row, values=VIEWS, state="readonly", width=9)
        self.view_choice.set(VIEW_ALL)
        self.view_choice.pack(side="right")
        self.view_choice.bind("<<ComboboxSelected>>", lambda _event: self._view_changed())
        self.label(filter_row, "Show").pack(side="right", padx=(8, 6))
        self.filter = _one_line_field(self, filter_row)
        self.filter.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.filter.bind("<Return>", self._filter_enter)
        self.filter.bind("<KP_Enter>", self._filter_enter)
        self.filter.bind("<Tab>", _tab_onward(self.filter))
        self.filter.bind("<KeyRelease>", self._filter_changed, add="+")
        self.filter.bind("<<Modified>>", self._filter_changed, add="+")
        self.editors = {"filter": self.filter}

        setup_row = self.frame(self.surface)
        setup_row.pack(fill="x", padx=10, pady=(6, 0))
        self.label(setup_row, "Setup").pack(side="left")
        self.setup_choice = ttk.Combobox(setup_row, values=(), state="disabled", width=12)
        self.setup_choice.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.setup_choice.bind("<<ComboboxSelected>>", lambda _event: self._refresh_controls())
        self.setup_choice.voice_private = "setup entry"
        set_buttons = self.frame(self.surface)
        set_buttons.pack(fill="x", padx=10, pady=(4, 0))
        self.load_button = ttk.Button(set_buttons, text="Load", command=self.load_setup, state="disabled")
        self.load_button.pack(side="left")
        self.save_set_button = ttk.Button(set_buttons, text="Save as set…", command=self.save_as_set,
                                          state="disabled")
        self.save_set_button.pack(side="left", padx=(6, 0))
        self.delete_set_button = ttk.Button(set_buttons, text="Delete set", command=self.delete_set,
                                            state="disabled")
        self.delete_set_button.pack(side="left", padx=(6, 0))

        # Packed before the list so the list, not these buttons, gives way in a short window.
        pending_box = self.frame(self.surface)
        pending_box.pack(side="bottom", fill="x", padx=10, pady=(6, 0))
        self.pending_text = tk.StringVar(master=self.root, value="No changes pending")
        pending_label = tk.Label(pending_box, textvariable=self.pending_text, bg=colors.PANEL, fg=colors.TEXT,
                                 anchor="w", justify="left", wraplength=scaled_px(400, self.root))
        pending_label.pack(fill="x")
        _wrap_to(pending_box, pending_label)
        pending_buttons = self.frame(pending_box)
        pending_buttons.pack(fill="x", pady=(3, 0))
        self.review_button = ttk.Button(pending_buttons, text="Review changes…", style="Primary.TButton",
                                        command=self.review_changes, state="disabled")
        self.review_button.pack(side="left")
        self.discard_button = ttk.Button(pending_buttons, text="Discard changes", command=self.discard_changes,
                                         state="disabled")
        self.discard_button.pack(side="left", padx=(6, 0))
        self.undo_button = ttk.Button(pending_buttons, text="Undo last apply", command=self.undo_last,
                                      state="disabled")
        self.undo_button.pack(side="left", padx=(6, 0))

        # The list takes two thirds of the spare height and the details pane one third.
        middle = self.frame(self.surface)
        middle.pack(fill="both", expand=True, padx=10, pady=(6, 0))
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(0, weight=2, uniform="pane")
        middle.rowconfigure(1, weight=1, uniform="pane")
        listing = self.frame(middle)
        listing.grid(row=0, column=0, sticky="nsew")
        self.canvas = tk.Canvas(listing, bg=colors.PANEL, width=1, height=1, borderwidth=0,
                                highlightthickness=1, highlightbackground=colors.EDGE,
                                yscrollincrement=scaled_px(20, self.root))
        self.scroll = ttk.Scrollbar(listing, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.rows_frame = tk.Frame(self.canvas, bg=colors.PANEL)
        self._rows_window = self.canvas.create_window(0, 0, window=self.rows_frame, anchor="nw")
        self.rows_frame.bind("<Configure>", self._rows_resized)
        self.canvas.bind("<Configure>", self._canvas_resized)
        # Custom ttk styles are per theme and pixel sizes follow the text size.
        self.canvas._companion_theme_refresh = self._restyle
        self.empty = tk.Label(self.rows_frame, bg=colors.PANEL, fg=colors.MUTED, anchor="w", justify="left",
                              padx=8, pady=8, wraplength=scaled_px(360, self.root))
        self.more = tk.Label(self.rows_frame, bg=colors.PANEL, fg=colors.MUTED, anchor="w", justify="left",
                             padx=8, pady=6, wraplength=scaled_px(360, self.root))
        for widget in (self.canvas, self.rows_frame, self.empty, self.more):
            self._bind_wheel(widget)
        details_box = self.frame(middle)
        details_box.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.details = self.text(details_box, "")

        self.copy_button = ttk.Button(self.actions, text="Copy addon list", command=self.copy_list,
                                      state="disabled")
        self.copy_button.pack(side="left")
        self.draft_button = ttk.Button(self.actions, text="Put list in chat draft", command=self.put_in_draft,
                                       state="disabled")
        self.draft_button.pack(side="left", padx=(6, 0))

        # The player's own ways to close ask first when changes are staged; `close()` itself
        # (used when the companion quits) drops them without asking and never writes.
        self.root.protocol("WM_DELETE_WINDOW", self.request_close)
        self.root.bind("<Escape>", lambda _event: self.request_close())
        self.chrome.close_button.configure(command=self.request_close)
        for child in self.actions.winfo_children():
            if child.winfo_class() == "TButton" and str(child.cget("text")) == "Close":
                child.configure(command=self.request_close)

        self._restyle()
        self.set_filter(query, show=False)
        self._refresh_controls()
        self.refresh()
        self.show()

    # -- background work -------------------------------------------------------------------------

    def _edition(self):
        try:
            return str(self.window.engine.narrative.data["edition"])
        except Exception:
            profile = getattr(getattr(self.window, "view", None), "profile", None)
            return str((profile or {}).get("flavor") or "_forever_")

    def _status_check(self):
        """The game check a worker calls. It holds no reference to this window or to Tk."""
        if self.status_fn is not None:
            return self.status_fn
        return partial(game_process.game_status, self.flavor)

    def _run_bg(self, work, on_done, on_error=None):
        if self.future is not None or self.closed:
            return False
        self.future = (self.worker.submit(work), on_done, on_error)
        self._refresh_controls()
        self._poll()
        return True

    def _poll(self):
        if self.closed or self.future is None:
            return
        future, on_done, on_error = self.future
        if not future.done():
            self.after = self.root.after(60, self._poll)
            return
        self.future = None
        self.after = None
        try:
            try:
                result = future.result()
            except Exception as error:
                # Only the addon module's own messages are known to be path-free.
                text = str(error) if isinstance(error, addons.AddonsError) and str(error) else LOAD_FAILED
                if on_error is not None:
                    on_error(text)
                else:
                    self.notice.set(text)
            else:
                on_done(result)
        finally:
            # Also after a handler error: the buttons must never stay locked behind a finished job.
            if not self.closed and self.future is None:
                self._refresh_controls()
                if self._again:
                    self._again = False
                    self.refresh()

    def refresh(self, query=None):
        """Scan the install and read the selected character again. `query` replaces the filter."""
        if self.closed:
            return
        if query is not None:
            self.set_filter(query, show=self.inventory is not None)
        if self.future is not None:
            self._again = True  # read once more when the running job ends; nothing is dropped
            return
        flavor = self.flavor = self._edition()
        configured = wtf.load_settings(self.settings_path).get("wow_root")
        roots_fn, status_fn, store_path = self.roots_fn, self._status_check(), self.store_path
        prefer = self.character.key if self.character is not None else ""
        wait = READ_WAIT

        def work():
            install_roots = list(roots_fn(configured))
            inventory = addons.scan(install_roots, flavor)
            people = addons.characters(install_roots, flavor)
            store = addons.load_store(store_path)
            person = pick_character(people, prefer, store.get("last_character", ""))
            state, error = _read(person, wait)
            return inventory, people, safe_status(status_fn), store, person, state, error

        self.notice.set(LOADING)
        self._run_bg(work, self._loaded, self._load_failed)

    def _load_failed(self, text):
        self.notice.set(text)

    def _loaded(self, result):
        inventory, people, status, store, person, state, error = result
        rebuilt = inventory != self.inventory
        self.inventory, self.characters, self.status, self.store = inventory, tuple(people), status, store
        self._labels = character_labels(self.characters)
        self.character, self.state, self.state_error = person, state, error
        self.character_choice.configure(values=self._labels)
        self.character_choice.set(self._labels[self.characters.index(person)] if person is not None else "")
        if rebuilt:
            for row in self.rows.values():
                row.frame.destroy()
            self.rows, self.shown, self.selected = {}, [], None
        self._close_children()
        self._fill_setups()
        self._prune()
        self._show_rows()
        self._announce()

    def _reread(self, person=None, lead=""):
        """Read one character's list and the game status again; `lead` opens the notice."""
        person = person if person is not None else self.character
        status_fn, wait = self._status_check(), READ_WAIT

        def work():
            state, error = _read(person, wait)
            return safe_status(status_fn), state, error

        def done(result):
            self.status, self.state, self.state_error = result
            changed = self.character is None or person is None or person.key != self.character.key
            self.character = person
            if changed and person is not None:
                self._remember_character(person)
                self.character_choice.set(self._labels[self.characters.index(person)])
                self._fill_setups()
            self._prune()
            self._show_rows(keep_scroll=not changed)
            self._announce(lead)

        return self._run_bg(work, done, self._load_failed)

    def _remember_character(self, person):
        if self.store.get("last_character") == person.key:
            return
        store = dict(self.store)
        store["last_character"] = person.key
        try:
            addons.save_store(self.store_path, store)
        except addons.AddonsError:
            return  # only the remembered choice is lost; the window keeps working
        self.store = store

    # -- state ------------------------------------------------------------------------------------

    @property
    def wanted(self):
        """Pending toggles for the selected character: addon folder -> bool. Memory only."""
        if self.character is None:
            return {}
        return self._changes.setdefault(self.character.key, {})

    def _editable(self):
        return (self.status == game_process.CLOSED and self.state is not None
                and self.character is not None and self.review is None)

    def _prune(self):
        """Drop pending toggles that no longer change anything or name an addon that is gone."""
        if self.character is None:
            return
        wanted = self.wanted
        if self.inventory is None:
            wanted.clear()
            return
        for folder in list(wanted):
            after = addons.ENABLED if wanted[folder] else addons.DISABLED
            # Without a readable list the toggles wait: a later read decides which still apply.
            if self.inventory.get(folder) is None or (
                    self.state is not None and addons.state_of(self.state, folder) == after):
                del wanted[folder]

    def _receipt(self):
        """The last apply for the selected character, when the list still holds what it wrote."""
        if self.character is None or self.state is None:
            return None
        key = self.character.key
        receipt = self._session_receipts.get(key) or addons.receipt_for(self.store, key)
        if receipt is None or receipt.written_sha256 != self.state.fingerprint[2]:
            return None
        return receipt

    def _issues(self):
        if self.inventory is None:
            return {}
        return issues_by_folder(self.inventory, self.state, self.wanted)

    # -- notices and controls ---------------------------------------------------------------------

    def _announce(self, lead=""):
        inventory = self.inventory
        if inventory is None:
            return
        self._show_setup_row(not inventory.found)
        parts = [lead] if lead else []
        if not inventory.found:
            parts.append(NO_INSTALL.format(edition=wtf.edition_label(self.flavor)))
        if self.status == game_process.RUNNING:
            parts.append(RUNNING_NOTICE)
        elif self.status != game_process.CLOSED:
            parts.append(UNKNOWN_NOTICE)
        if inventory.found:
            if not self.characters:
                parts.append(NO_CHARACTERS)
            elif self.state is None:
                parts.append(self.state_error or addons.ReadFailed.message)
            elif not lead:
                parts.append(summary_line(inventory, self.state, self.wanted))
        self.notice.set(" ".join(parts))

    def _show_setup_row(self, show):
        shown = bool(self.setup_row.winfo_manager())
        if show and not shown and callable(getattr(self.manager, "show_setup_health", None)):
            self.setup_row.pack(fill="x", padx=10, pady=(0, 4), before=self.character_row)
        elif not show and shown:
            self.setup_row.pack_forget()

    def open_setup(self):
        opener = getattr(self.manager, "show_setup_health", None)
        if callable(opener):
            opener(self.window)

    def _refresh_controls(self):
        if self.closed:
            return
        busy = self.future is not None
        locked = busy or self.review is not None
        editable = self._editable() and not busy
        has_addons = self.inventory is not None and bool(self.inventory.addons)
        pending = len(self.wanted)
        choice = self._setup_choice()

        def put(widget, on):
            widget.configure(state="normal" if on else "disabled")

        put(self.refresh_button, not locked)
        self.character_choice.configure(state="readonly" if self.characters and not locked else "disabled")
        self.setup_choice.configure(state="readonly" if self._choices and not locked else "disabled")
        put(self.review_button, editable and pending)
        put(self.discard_button, pending and not locked)
        put(self.undo_button, editable and self._receipt() is not None)
        put(self.load_button, editable and choice is not None and has_addons)
        put(self.save_set_button, not locked and self.state is not None and has_addons)
        put(self.delete_set_button, not locked and choice is not None and choice[1] == "set")
        put(self.copy_button, has_addons)
        put(self.draft_button, has_addons)
        self.pending_text.set(f"{_count(pending, 'change', 'changes')} pending" if pending
                              else "No changes pending")
        status = STATUS_TEXT.get(self.status, "WoW status unknown")
        parts = [wtf.edition_label(self.flavor), status if self.inventory is not None else "Checking WoW…"]
        if has_addons:
            parts.append(f"showing {len(self.shown)} of {len(self.inventory.addons)}")
        self.context.set(" · ".join(parts))

    # -- the list ---------------------------------------------------------------------------------

    def _bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._wheel, add="+")
        widget.bind("<Button-4>", lambda _event: self._scroll(-1), add="+")
        widget.bind("<Button-5>", lambda _event: self._scroll(1), add="+")

    def _wheel(self, event):
        self._scroll(-1 if event.delta > 0 else 1)
        return "break"

    def _scroll(self, steps):
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(steps * 2, "units")

    def _rows_resized(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _canvas_resized(self, event):
        self.canvas.itemconfigure(self._rows_window, width=event.width)
        # One pass once the resize settles: a style change re-lays every ttk widget.
        if self._wrap_after is not None:
            self.root.after_cancel(self._wrap_after)
        self._wrap_after = self.root.after(RESTYLE_DELAY_MS, self._restyle)

    def _restyle(self):
        """Wrap row titles and badges to the list's width instead of cutting them."""
        self._wrap_after = None
        if self.closed:
            return
        width = max(self.canvas.winfo_width(), scaled_px(260, self.root))
        meta = max(scaled_px(80, self.root), int(width * 0.38))
        title = max(scaled_px(110, self.root), width - meta - scaled_px(52, self.root))
        style = self.ttk.Style(self.root)
        if self._row_theme != style.theme_use():
            self._row_theme = style.theme_use()
            self._row_indicator(style)
        if self._wraps != (title, meta) or str(style.lookup(ROW_STYLE, "wraplength")) != str(title):
            self._wraps = (title, meta)
            style.configure(ROW_STYLE, wraplength=title)
            for row in self.rows.values():
                row.meta.configure(wraplength=meta)
        for label in (self.empty, self.more):
            label.configure(wraplength=max(scaled_px(120, self.root), width - scaled_px(24, self.root)))
        self.canvas.configure(yscrollincrement=scaled_px(20, self.root))

    def _row_indicator(self, style):
        """Give list rows a check box that keeps its dash for a not-set addon in a view-only list.

        The theme's own check box draws every view-only box as empty or ticked, so a not-set
        addon would look disabled there. It reuses the theme's drawings, which follow the
        palette and text size. On any failure the rows keep the theme's check box.
        """
        try:
            base = style.layout("TCheckbutton")
            if THEME_CHECK not in str(base):
                return
            images = theme._indicator_images(self.root)
            try:
                style.element_create(
                    ROW_CHECK, "image", images[("check", "off")],
                    ("alternate", images[("check", "mixed")]),
                    ("disabled", "selected", images[("check", "disabled_on")]),
                    ("disabled", images[("check", "disabled")]),
                    ("active", "selected", images[("check", "hover_on")]),
                    ("selected", images[("check", "on")]),
                    ("active", images[("check", "hover")]), sticky="")
            except self.tk.TclError:
                pass  # an earlier Addons window already made it for this theme
            style.layout(ROW_STYLE, _swap_element(base, THEME_CHECK, ROW_CHECK))
        except Exception:
            return

    def _make_row(self, addon):
        colors = palette(self.root)
        frame = self.tk.Frame(self.rows_frame, bg=colors.PANEL)
        mark = self.tk.Frame(frame, bg=colors.PANEL, width=scaled_px(3, self.root))
        mark.grid(row=0, column=0, sticky="ns", padx=(0, 3))
        var = self.tk.StringVar(master=self.root, value=addons.UNLISTED)
        check = self.ttk.Checkbutton(frame, text=addon.title, style=ROW_STYLE, variable=var,
                                     onvalue=addons.ENABLED, offvalue=addons.DISABLED,
                                     command=lambda: self._toggled(addon.folder))
        check.grid(row=0, column=1, sticky="w")
        meta = self.tk.Label(frame, bg=colors.PANEL, fg=colors.MUTED, anchor="e", justify="right",
                             font=ui_font(9, root=self.root), wraplength=(self._wraps or (0, 120))[1])
        meta.grid(row=0, column=2, sticky="e", padx=(6, 4))
        frame.columnconfigure(1, weight=1)
        # A click anywhere on the row shows its details, also when the box is view only.
        for widget in (frame, mark, check, meta):
            widget.bind("<Button-1>", lambda _event: self.select(addon.folder), add="+")
            self._bind_wheel(widget)
        check.bind("<FocusIn>", lambda _event: self._row_focused(addon.folder), add="+")
        row = self.rows[addon.folder.casefold()] = _Row(addon, frame, mark, var, check, meta)
        return row

    def _row_focused(self, folder):
        """Keyboard focus reached a row: scroll it into view and show its details."""
        row = self.row(folder)
        if self.closed or row is None or row not in self.shown:
            return
        self._see(row)
        self.select(folder)

    def _see(self, row):
        """Scroll the list just far enough to show one row; a row already in view stays put."""
        total, room = self.rows_frame.winfo_height(), self.canvas.winfo_height()
        top = row.frame.winfo_y()
        bottom = top + row.frame.winfo_height()
        first = self.canvas.canvasy(0)
        if total > room > 1:
            if top < first:
                self.canvas.yview_moveto(top / total)
            elif bottom > first + room:
                # One scroll step more, because the canvas rounds down to whole steps.
                self.canvas.yview_moveto((bottom - room + scaled_px(20, self.root)) / total)

    def row(self, folder):
        """The row for an addon folder (case ignored), or None when it has not been shown."""
        return self.rows.get(str(folder).casefold())

    def _paint_row(self, row, issues, pending, editable):
        colors = palette(self.root)
        addon, key = row.addon, row.addon.folder.casefold()
        current = _current(self.state, addon.folder, pending)
        if row.box != (current, editable):
            row.box = (current, editable)
            row.var.set(current)
            # ttk clears "alternate" whenever the variable is written, so it is set again here.
            row.check.state(["alternate", "!selected"] if current == addons.UNLISTED else ["!alternate"])
            row.check.state(["!disabled"] if editable else ["disabled"])
        row.badges = row_badges(addon, current, issues.get(key, ()), self.inventory,
                                pending=key in pending, listed=self.state is not None)
        version = addon.toc.version if addon.toc is not None else ""
        label = (" · ".join(part for part in (version, *row.badges) if part),
                 colors.SECONDARY if issues.get(key) or key in pending else colors.MUTED)
        if row.label != label:
            row.label = label
            row.meta.configure(text=label[0], fg=label[1])
        marked = colors.ACCENT if self.selected is not None and self.selected.casefold() == key else colors.PANEL
        if row.marked != marked:
            row.marked = marked
            row.mark.configure(bg=marked)

    def _repaint(self):
        """Redraw the rows on screen, the details pane and the buttons from the current state."""
        if self.closed or self.inventory is None:
            return
        issues, pending, editable = self._issues(), _pending(self.wanted), self._editable()
        for row in self.shown:
            self._paint_row(row, issues, pending, editable)
        self._show_details(issues)
        self._refresh_controls()

    def _show_rows(self, *, keep_scroll=False):
        """Lay out the rows for the filter text and view, at most ROWS_MAX of them."""
        if self.closed or self.inventory is None:
            return
        issues = self._issues()
        view = self.view_choice.get() if self.view_choice.get() in VIEWS else VIEW_ALL
        matched = matching_addons(self.inventory, self.state, self.wanted, query=self._query, view=view,
                                  issues=issues)
        rows = [self.rows.get(addon.folder.casefold()) or self._make_row(addon) for addon in matched[:ROWS_MAX]]
        self.empty.pack_forget()
        self.more.pack_forget()
        if rows != self.shown:      # the same rows in the same order stay where they are
            for row in self.shown:
                row.frame.pack_forget()
            for row in rows:
                row.frame.pack(fill="x")
            self.shown = rows
        if not matched:
            self.empty.configure(text="No addons match the filter and view." if self.inventory.addons
                                 else "No addons are installed for this edition.")
            self.empty.pack(fill="x")
        if len(matched) > ROWS_MAX:
            self.more.configure(text=f"Showing the first {ROWS_MAX} of {len(matched)} addons. "
                                     "Use the filter to narrow the list.")
            self.more.pack(fill="x")
        if self.selected is not None and all(
                row.addon.folder.casefold() != self.selected.casefold() for row in self.shown):
            self.selected = None
        if not keep_scroll:
            self.canvas.yview_moveto(0)
        self._repaint()

    def select(self, folder):
        """Show one addon in the details pane."""
        row = self.row(folder)
        if row is None or row not in self.shown or self.selected == row.addon.folder:
            return
        self.selected = row.addon.folder
        self._repaint()

    def _show_details(self, issues=None):
        if self.inventory is None:
            return
        issues = self._issues() if issues is None else issues
        addon = self.inventory.get(self.selected) if self.selected is not None else None
        if addon is None:
            body = summary_text(self.inventory, self.state, self.wanted, issues)
        else:
            body = detail_text(addon, self.inventory, self.state, self.wanted,
                               issues.get(addon.folder.casefold(), ()))
        if self.details.get("1.0", "end-1c") != body:
            replace_text(self.details, body)

    def _toggled(self, folder):
        row = self.row(folder)
        if row is None:
            return
        row.box = None      # the click itself changed the box, so it is drawn again either way
        if self.future is not None or not self._editable():
            # Put the box back: nothing is staged while a read runs or the list is view only.
            if self.future is not None:
                self.notice.set(BUSY)
            self._repaint()
            return
        self.stage(row.addon.folder, row.var.get() == addons.ENABLED)

    def stage(self, folder, enable):
        """Stage one addon as enabled or disabled for the selected character. Nothing is written.

        Returns False when the list is view only, a read is running, or the addon is unknown.
        """
        addon = self.inventory.get(folder) if self.inventory is not None else None
        if addon is None or self.future is not None or not self._editable():
            return False
        after = addons.ENABLED if enable else addons.DISABLED
        wanted = self.wanted
        for other in [name for name in wanted if name.casefold() == addon.folder.casefold()]:
            del wanted[other]
        if addons.state_of(self.state, addon.folder) != after:
            wanted[addon.folder] = bool(enable)
        row = self.row(addon.folder)
        if row in self.shown:
            # A box changed by voice or from code may be scrolled out of view: show what changed.
            self.selected = addon.folder
            self._see(row)
        self._repaint()
        return True

    # -- filter and view --------------------------------------------------------------------------

    def filter_text(self):
        return " ".join(self.filter.get("1.0", "end-1c").split())

    def set_filter(self, query, *, show=True):
        """Replace the filter text; the list follows at once unless a read is about to redraw it."""
        text = " ".join(str(query or "").split())
        self.filter.delete("1.0", "end")
        self.filter.insert("1.0", text)
        self.filter.edit_modified(False)
        self._cancel_filter()
        self._query = text
        if show:
            self._show_rows()

    def _cancel_filter(self):
        pending, self._filter_after = self._filter_after, None
        if pending is not None:
            try:
                self.root.after_cancel(pending)
            except Exception:
                pass

    def _filter_enter(self, _event=None):
        self._apply_filter()
        return "break"

    def _filter_changed(self, _event=None):
        """Typed or dictated text changed: filter once it rests, or at once on Enter."""
        if self.closed:
            return
        if self.filter.edit_modified():
            self.filter.edit_modified(False)
        self._cancel_filter()
        if self.filter_text() != self._query:
            self._filter_after = self.root.after(FILTER_DELAY_MS, self._apply_filter)

    def _apply_filter(self):
        self._cancel_filter()
        if self.closed:
            return
        text = self.filter_text()
        if text != self._query:
            self._query = text
            self._show_rows()

    def _view_changed(self):
        self._show_rows()

    # -- characters -------------------------------------------------------------------------------

    def _character_chosen(self, _event=None):
        index = self.character_choice.current()
        person = self.characters[index] if 0 <= index < len(self.characters) else None
        current = self.character
        if person is None or (current is not None and person.key == current.key):
            return
        self.notice.set(LOADING)
        if not self._reread(person):
            self.character_choice.set(self._labels[self.characters.index(current)] if current is not None else "")
            self.notice.set(BUSY)

    # -- sets and copies --------------------------------------------------------------------------

    def _fill_setups(self, select=None):
        previous = select if select is not None else self.setup_choice.get()
        self._choices = setup_choices(self.store, self.characters, self._labels, self.character)
        labels = [row[0] for row in self._choices]
        self.setup_choice.configure(values=labels)
        self.setup_choice.set(previous if previous in labels else "")

    def _setup_choice(self):
        index = self.setup_choice.current()
        return self._choices[index] if 0 <= index < len(self._choices) else None

    def load_setup(self):
        """Stage a saved set or another character's choices. Review and Apply still decide."""
        choice = self._setup_choice()
        if choice is None or self.future is not None or not self._editable():
            return
        label, kind, value = choice
        if kind == "set":
            self._stage_set(self.store.get("sets", {}).get(value, {}), f"Loaded {label}")
            return
        wait = READ_WAIT
        self.notice.set(LOADING)
        self._run_bg(lambda: addons.read_state(value, wait=wait),
                     lambda other: self._stage_set(addons.set_from_state(self.inventory, other),
                                                   "Copied the other character's setup"),
                     lambda _text: self.notice.set(COPY_FAILED))

    def _stage_set(self, entries, lead):
        if not self._editable():
            return
        toggles, absent = addons.wanted_for_set(entries, self.inventory, self.state)
        wanted = self.wanted
        wanted.clear()
        wanted.update(toggles)
        text = (f"{lead}: {_count(len(toggles), 'change', 'changes')} pending. Review to apply." if toggles
                else f"{lead}: this character already matches it.")
        if absent:
            text += f" {_count(len(absent), 'addon in the set is', 'addons in the set are')} not installed."
        self._repaint()
        self.notice.set(text)

    def save_as_set(self):
        if self.state is None or self.inventory is None or self.future is not None:
            return
        if self.set_prompt is not None and not self.set_prompt.closed:
            self.set_prompt.close()
        self.set_prompt = SaveSetDialog(self)

    def save_set(self, name):
        """Save the selected character's choices, with pending changes, as a named set.

        Returns "" when saved, else the reason as fixed text.
        """
        if self.future is not None:
            return BUSY
        if self.state is None or self.inventory is None:
            return addons.NoStateFile.message
        entries = addons.set_from_state(self.inventory, self.state, self.wanted)
        try:
            name = addons.clean_set_name(name)
            store = addons.save_set(self.store, name, entries)
            addons.save_store(self.store_path, store)
        except addons.AddonsError as error:
            return str(error)
        self.store = store
        self._fill_setups(select=name)
        self._refresh_controls()
        self.notice.set(f"Saved the set “{name}” with {_count(len(entries), 'addon', 'addons')}.")
        return ""

    def delete_set(self):
        """Ask before deleting the selected saved set. Addons and characters are not changed."""
        choice = self._setup_choice()
        if choice is None or choice[1] != "set" or self.future is not None:
            return
        name = choice[2]
        self._ask("Delete addon set", f"Delete the saved set “{name}”? Addons and characters are not changed.",
                  "Delete set", lambda: self._delete_confirmed(name))

    def _ask(self, title, text, confirm_label, on_confirm, cancel_label=None):
        """Open the dialog's own confirmation over it, replacing any earlier one."""
        self._close_confirm()
        from .active_window import ThemedConfirmDialog
        # The confirmation belongs to this dialog, so it opens over it and tracks itself here.
        host = self._confirm_host = SimpleNamespace(view=_child_view(self), _confirm_dialog=None)
        confirm = self.confirm = host._confirm_dialog = ThemedConfirmDialog(
            host, title, text, confirm_label=confirm_label, on_confirm=on_confirm)
        if cancel_label:
            for child in confirm.actions.winfo_children():
                if child is not confirm.confirm_button and str(child.cget("text")) == "Cancel":
                    child.configure(text=cancel_label)
        return confirm

    def _delete_confirmed(self, name):
        self.confirm, self._discard_asked = None, False
        if self.closed:
            return
        if self.future is not None:
            self.notice.set(BUSY)
            return
        try:
            store = addons.delete_set(self.store, name)
            addons.save_store(self.store_path, store)
        except addons.AddonsError as error:
            self.notice.set(str(error))
            return
        self.store = store
        self._fill_setups()
        self._refresh_controls()
        self.notice.set(f"Deleted the set “{name}”.")

    def _close_confirm(self):
        confirm, self.confirm = self.confirm, None
        self._discard_asked = False
        if confirm is not None and not confirm.closed:
            confirm.close()

    # -- review, apply and undo -------------------------------------------------------------------

    def discard_changes(self):
        count = len(self.wanted)
        if not count or self.review is not None:
            return
        self.wanted.clear()
        self._repaint()
        self.notice.set(f"Discarded {_count(count, 'pending change', 'pending changes')}. Nothing was written.")

    def review_changes(self):
        """Check the game and the list once more, then open the review. Nothing is written here."""
        if self.future is not None or not self._editable() or not self.wanted:
            return
        person, status_fn, wait = self.character, self._status_check(), READ_WAIT
        before = self.state.fingerprint[2]

        def work():
            state, error = _read(person, wait)
            return safe_status(status_fn), state, error

        def done(result):
            self.status, self.state, self.state_error = result
            self._prune()
            if self.status != game_process.CLOSED or self.state is None:
                self._show_rows(keep_scroll=True)
                self._announce()
                return
            if self.state.fingerprint[2] != before:
                self._show_rows(keep_scroll=True)
                self.notice.set(CHANGED_ON_DISK)
                return
            if not self.wanted:
                self._repaint()
                self.notice.set(NO_CHANGES)
                return
            self.review = AddonReviewDialog(self, person, self.state, dict(self.wanted), self.inventory)
            self._repaint()

        self.notice.set(CHECKING)
        self._run_bg(work, done, self._load_failed)

    def _review_closed(self, review):
        if self.review is review:
            self.review = None
            if not self.closed:
                self._repaint()

    def apply_plan(self, plan):
        """Run one reviewed plan through `addons.apply`, once. Returns False when it did not start."""
        person = self.character
        if self.future is not None or person is None or self.closed:
            return False
        status_fn, backup_root, store_path, store, wait = (
            self._status_check(), self.backup_root, self.store_path, self.store, READ_WAIT)

        def work():
            unconfirmed = ""
            try:
                receipt = addons.apply(person, plan, status_fn=status_fn, backup_root=backup_root)
            except addons.WriteFailed as failure:
                # The file was replaced but could not be read back: keep the undo record anyway.
                if failure.receipt is None:
                    raise
                receipt, unconfirmed = failure.receipt, str(failure)
            saved, kept = True, store
            try:
                kept = addons.remember_receipt(store, receipt)
                addons.save_store(store_path, kept)
            except addons.AddonsError:
                saved = False
            state, error = _read(person, wait)
            return receipt, kept, saved, state, error, unconfirmed

        def done(result):
            receipt, kept, saved, state, error, unconfirmed = result
            self.store = kept
            self._session_receipts[person.key] = receipt
            self._changes.pop(person.key, None)
            self.status = game_process.CLOSED
            lead = unconfirmed or applied_text(receipt.changed)
            self._finish_write(person, state, error, lead + ("" if saved else " " + RECEIPT_UNSAVED))

        def failed(text):
            self._close_review()
            self._reread(person, lead=text)

        return self._run_bg(work, done, failed)

    def _finish_write(self, person, state, error, lead):
        self._close_review()
        if self.character is not None and self.character.key == person.key:
            self.state, self.state_error = state, error
        self._prune()
        self._show_rows(keep_scroll=True)
        self._announce(lead)

    def _close_review(self):
        review = self.review
        if review is not None and not review.closed:
            review.close()
        self.review = None

    def undo_last(self):
        """Put back the bytes saved by the last apply for this character, once."""
        person, receipt = self.character, self._receipt()
        if self.future is not None or receipt is None or not self._editable():
            return
        status_fn, backup_root, store_path, store, wait = (
            self._status_check(), self.backup_root, self.store_path, self.store, READ_WAIT)

        def work():
            addons.undo(person, receipt, status_fn=status_fn, backup_root=backup_root)
            kept = addons.forget_receipt(store, person.key)
            try:
                addons.save_store(store_path, kept)
            except addons.AddonsError:
                pass  # the stale record cannot match the restored list, so Undo stays off anyway
            state, error = _read(person, wait)
            return kept, state, error

        def done(result):
            kept, state, error = result
            self.store = kept
            self._session_receipts.pop(person.key, None)
            self._finish_write(person, state, error, UNDO_DONE)

        self.notice.set("Restoring the addon list…")
        self._run_bg(work, done, lambda text: self._reread(person, lead=text))

    # -- report -----------------------------------------------------------------------------------

    def copy_list(self):
        if self.inventory is None:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(addons.report_text(self.inventory, self.state))
            self.notice.set("Copied the addon list to the clipboard.")
        except self.tk.TclError:
            self.notice.set("Could not copy the addon list.")

    def put_in_draft(self):
        """Put the addon list in the chat draft for the player to edit. It is never sent from here."""
        if self.inventory is None:
            return
        try:
            editor = self.window.editor
            current = editor.get("1.0", "end-1c")
            room = DRAFT_MAX - len(current) - 1
            if room < 200:
                self.notice.set("The draft is too long to add the addon list. Nothing was changed.")
                return
            text = addons.report_text(self.inventory, self.state, max_chars=room)
            if current.strip():
                editor.insert("end", ("" if current.endswith("\n") else "\n") + text)
            else:
                editor.delete("1.0", "end")
                editor.insert("1.0", text)
            editor.see("end")
            # The same follow-up as a typed or dictated draft change: fit the box, note the change.
            for owner, name in ((self.window, "_resize_editor"), (getattr(self.window, "view", None), "on_change")):
                hook = getattr(owner, name, None)
                if callable(hook):
                    hook()
        except (self.tk.TclError, AttributeError):
            self.notice.set("The draft is not available. Copy the addon list instead.")
            return
        self.notice.set("Put the addon list in your draft. Nothing was sent; edit it and send when ready.")

    # -- closing ----------------------------------------------------------------------------------

    def _close_children(self):
        self._close_review()
        self._close_confirm()
        prompt, self.set_prompt = self.set_prompt, None
        if prompt is not None and not prompt.closed:
            prompt.close()

    def staged_count(self):
        """Pending changes across every character this window has staged changes for."""
        return sum(len(wanted) for wanted in self._changes.values())

    def request_close(self):
        """Close from the Close button, Escape or the window's close box.

        With staged changes it asks first, in the dialog's own confirmation; Keep editing
        leaves everything as it was. Nothing is written either way.
        """
        if self.closed:
            return
        count = self.staged_count()
        if not count:
            self.close()
            return
        if self.confirm is not None and not self.confirm.closed and self._discard_asked:
            return
        self._ask("Discard changes", f"Discard {_count(count, 'staged change', 'staged changes')}? "
                  "Nothing has been written.", "Discard", self._discard_and_close, cancel_label="Keep editing")
        self._discard_asked = True

    def _discard_and_close(self):
        self.confirm = None
        if self.closed:
            return
        self._changes.clear()
        self.close()

    def close(self):
        if self.closed:
            return
        self._close_children()
        self.closed = True
        for name in ("after", "_wrap_after", "_filter_after"):
            pending = getattr(self, name)
            if pending is not None:
                try:
                    self.root.after_cancel(pending)
                except Exception:
                    pass
                setattr(self, name, None)
        # A write already running finishes on the worker and still records its undo entry.
        self.worker.shutdown(wait=False)
        self.future = None
        if getattr(self.manager, "_addons_dialog", None) is self:
            self.manager._addons_dialog = None
        self.root.destroy()


def _read(person, wait):
    """(StateFile or None, reason) for one character; the reason is fixed text."""
    if person is None:
        return None, ""
    try:
        return addons.read_state(person, wait=wait), ""
    except addons.AddonsError as error:
        return None, str(error)


class AddonReviewDialog(JournalDialog):
    """The planned changes for one character, with the single Apply changes button.

    `plan` is what Apply would write; `include` is the 'Enable required addons too' box.
    """

    def __init__(self, owner, character, state, wanted, inventory):
        self.owner = owner
        self.character, self.state, self.wanted, self.inventory = character, state, dict(wanted), inventory
        self.closed = False
        self.applying = False
        self.plan = None
        super().__init__(_child_view(owner), "Review addon changes", size=(520, 540), minimum=(400, 420))
        self.include = self.tk.BooleanVar(master=self.root, value=True)
        self.include_check = self.ttk.Checkbutton(self.surface, text="Enable required addons too",
                                                  variable=self.include, command=self.replan)
        self.include_check.pack(anchor="w", padx=10, pady=(0, 4))
        box = self.frame(self.surface)
        box.pack(fill="both", expand=True, padx=10)
        self.summary = self.text(box, "")
        self.apply_button = self.ttk.Button(self.actions, text="Apply changes", style="Primary.TButton",
                                            command=self.apply, state="disabled")
        self.apply_button.pack(side="left")
        _rename_close(self)
        self.replan()
        self.show()

    def replan(self):
        """Plan again for the current 'Enable required addons too' choice. Nothing is read or written."""
        if self.closed or self.applying:
            return
        try:
            self.plan = addons.plan(self.character, self.state, self.wanted, inventory=self.inventory,
                                    include_deps=bool(self.include.get()))
        except addons.AddonsError as error:
            self.plan = None
            replace_text(self.summary, "")
            self.notice.set(str(error))
            self.apply_button.configure(state="disabled")
            return
        replace_text(self.summary, review_text(self.plan, self.inventory))
        count = len(self.plan.changes)
        self.apply_button.configure(state="normal" if count else "disabled")
        self.notice.set(f"{_count(count, 'change', 'changes')} for the selected character. {REVIEW_HINT}"
                        if count else NO_CHANGES)

    def apply(self):
        """One press, one write attempt. The result is reported in the Addons window."""
        if self.closed or self.applying or self.plan is None or not self.plan.changes:
            return
        self.applying = True
        self.apply_button.configure(state="disabled")
        self.include_check.state(["disabled"])
        self.notice.set("Applying…")
        if not self.owner.apply_plan(self.plan):
            self.applying = False
            self.apply_button.configure(state="normal")
            self.include_check.state(["!disabled"])
            self.notice.set(BUSY)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.owner._review_closed(self)
        if self.root.winfo_exists():
            self.root.destroy()


class SaveSetDialog(JournalDialog):
    """Ask for a set name. `name` is the field (also `editors['name']`); Save set stores the set."""

    def __init__(self, owner):
        self.owner = owner
        self.closed = False
        self._replace = None
        super().__init__(_child_view(owner), "Save addon set", size=(430, 250), minimum=(340, 220))
        self.notice.set(SET_PROMPT)
        row = self.frame(self.surface)
        row.pack(fill="x", padx=10, pady=(2, 0))
        self.label(row, "Set name").pack(side="left")
        self.name = _one_line_field(self, row)
        self.name.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.name.bind("<Return>", self._enter)
        self.name.bind("<KP_Enter>", self._enter)
        self.name.bind("<Tab>", _tab_onward(self.name))
        self.editors = {"name": self.name}
        self.save_button = self.ttk.Button(self.actions, text="Save set", style="Primary.TButton",
                                           command=self.save)
        self.save_button.pack(side="left")
        _rename_close(self)
        self.show()
        self.name.focus_set()

    def _enter(self, _event=None):
        self.save()
        return "break"

    def save(self):
        if self.closed:
            return
        try:
            name = addons.clean_set_name(self.name.get("1.0", "end-1c"))
        except addons.AddonsError as error:
            self.notice.set(str(error))
            return
        existing = next((other for other in addons.set_names(self.owner.store)
                         if other.casefold() == name.casefold()), None)
        if existing is not None and self._replace != name.casefold():
            self._replace = name.casefold()
            self.notice.set(f"A set named “{existing}” already exists. Press Save set again to replace it.")
            return
        problem = self.owner.save_set(name)
        if problem:
            self.notice.set(problem)
            return
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.owner.set_prompt is self:
            self.owner.set_prompt = None
        if self.root.winfo_exists():
            self.root.destroy()
