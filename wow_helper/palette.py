"""Quick actions: type to filter the Settings menu's live entries, local chat commands and copy-only commands."""

import importlib
import inspect
import re
import unicodedata

from .journal_ui import JournalDialog, style_journal_tree
from .theme import scaled_px

PALETTE_LABEL = "Quick actions…  Ctrl+K"
PALETTE_MAX = 200
NOTICE = "Type to filter. Enter runs the highlighted action."
NO_MATCH = "No action matches. Clear the text to see every action."
NO_ROWS = "No actions are available right now."
PAGE = 8

_OWN_ENTRY = "quick actions"
_SLASH = re.compile(r"(?<![\w/])/[a-z]+", re.IGNORECASE)
_DASH = re.compile(r"\s+[—–-]\s+")


def folded(text):
    return unicodedata.normalize("NFKC", str(text)).casefold()


def _matches(rows, query):
    words = folded(query).split()
    return [row for row in rows if all(word in row["search"] for word in words)]


def filter_rows(rows, query):
    """Rows whose search text holds every word of the query, at most PALETTE_MAX of them."""
    return _matches(rows, query)[:PALETTE_MAX]


def _entry_state(menu, index, kind):
    """'on' or 'off' for a check or radio entry, read from its variable; '' when unknown."""
    try:
        current = str(menu.getvar(str(menu.entrycget(index, "variable"))))
        wanted = str(menu.entrycget(index, "onvalue" if kind == "checkbutton" else "value"))
    except Exception:
        return ""
    return "on" if current == wanted else "off"


def _invoke(menu, index, label):
    """Run the entry that carried this label when the rows were built.

    The menu is rebuilt when the mode changes, so the index is checked against the label
    first. An entry that has gone or is disabled is left alone. Returns True when it ran.
    """
    from tkinter import TclError
    try:
        end = menu.index("end")
        if end is None:
            return False
        order = ([index] if index <= end else []) + [i for i in range(end + 1) if i != index]
        for position in order:
            if menu.type(position) in ("separator", "tearoff"):
                continue
            if str(menu.entrycget(position, "label")) != label:
                continue
            if str(menu.entrycget(position, "state")) == "disabled":
                return False
            menu.invoke(position)
            return True
    except TclError:
        pass  # the menu was destroyed with its window
    return False


def menu_rows(menu, prefix=""):
    """One row per live, enabled entry of a Tk menu; cascades open out as 'Parent › Leaf'.

    Each row is a dict of label, search and invoke. Separators, disabled entries and the
    palette's own entry are left out, so whatever the menu hides or disables is not offered.
    """
    rows = []
    try:
        end = menu.index("end")
    except Exception:
        return rows
    if end is None:
        return rows
    for index in range(end + 1):
        try:
            kind = str(menu.type(index))
            if kind in ("separator", "tearoff"):
                continue
            if str(menu.entrycget(index, "state")) == "disabled":
                continue
            label = str(menu.entrycget(index, "label"))
            if kind == "cascade":
                child = str(menu.entrycget(index, "menu"))
                if child:
                    rows += menu_rows(menu.nametowidget(child), prefix + label + " › ")
                continue
        except Exception:
            continue
        if not label.strip() or folded(label).startswith(_OWN_ENTRY):
            continue
        row = {"label": prefix + label, "search": folded(prefix + label), "kind": "menu",
               "invoke": lambda menu=menu, index=index, label=label: _invoke(menu, index, label)}
        if kind in ("checkbutton", "radiobutton"):
            row["state"] = _entry_state(menu, index, kind)
        rows.append(row)
    return rows


def add_aliases(rows, catalog):
    """Let a menu row also be found by the spoken aliases its Settings catalog entry lists."""
    aliases = {}
    for entry in catalog:
        if entry.get("label") and entry.get("voice_aliases"):
            aliases[entry["label"]] = " ".join(str(alias) for alias in entry["voice_aliases"])
    for row in rows:
        if row.get("kind") == "menu":
            for part in row["label"].split(" › "):
                if part in aliases:
                    row["search"] += " " + folded(aliases[part])
    return rows


def command_rows(lines, send):
    """Rows for local chat commands, read from /help lines such as '- `/quests` — what it does'.

    The first slash word of a line is the command; the row sends just that word through `send`.
    """
    rows, seen = [], set()
    for line in lines:
        text = str(line).replace("`", "").strip().lstrip("-*• ").strip()
        found = _SLASH.search(text)
        if not found:
            continue
        command = found.group(0).casefold()
        if command in seen:
            continue
        seen.add(command)
        parts = _DASH.split(text, maxsplit=1)
        detail = parts[1].strip() if len(parts) == 2 else ""
        label = f"{command} — {detail}" if detail else command
        rows.append({"label": label, "search": folded(text), "kind": "command",
                     "invoke": lambda command=command: send(command)})
    return rows


def extra_rows(window):
    """Local chat commands (sent as a chat message) and command-library entries (copied only)."""
    rows = []
    try:
        lines = importlib.import_module(__package__ + ".local_commands").help_lines()
    except (ImportError, AttributeError):
        lines = []
    from .snap_stage import ORIGIN_QUICK_ACTION
    try:
        sig = inspect.signature(window.send_text)
        takes_origin = any(
            p.kind is inspect.Parameter.VAR_KEYWORD or p.name == "origin"
            for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        takes_origin = False
    sender = (lambda cmd: window.send_text(cmd, origin=ORIGIN_QUICK_ACTION)) if takes_origin else window.send_text
    rows += command_rows(lines, sender)
    from .command_library import find_commands
    for entry in find_commands():
        first = entry.command.splitlines()[0] if entry.command.strip() else ""
        if not first:
            continue
        label = f"Copy: {first}"
        rows.append({
            "label": label, "detail": entry.title, "kind": "copy",
            # The label is in the search text so typing what the row shows finds it.
            "search": folded(" ".join((label, entry.command, entry.title, entry.description, entry.category))),
            "invoke": lambda command=entry.command: window._copy_text(command),
        })
    return rows


def window_rows(window):
    """Everything the palette offers for one Active window, menu entries first."""
    rows = menu_rows(window.options_menu)
    # Search the section names, but keep the palette's flat, familiar command names.
    for row in rows:
        section, _, leaf = row["label"].partition(" › ")
        if leaf and section in getattr(window, "_settings_groups", {}):
            row["label"] = leaf
    catalog = getattr(window, "_settings_catalog", None)
    if callable(catalog):
        add_aliases(rows, catalog())
    return rows + extra_rows(window)


def row_text(row):
    """The line shown for a row: its label, any detail, and the state of a toggle."""
    text = row["label"]
    if row.get("detail"):
        text += " · " + row["detail"]
    if row.get("state"):
        text += f"  ({row['state']})"
    return text


class PaletteDialog(JournalDialog):
    """Type to filter, Up/Down to choose, Enter to run. The dialog closes before the action runs."""

    def __init__(self, manager, window, *, rows_fn=None):
        self.manager, self.window = manager, window
        self.parent = window.root
        self.closed = False
        self.rows_fn = rows_fn or (lambda: window_rows(window))
        self.rows, self.shown = [], []
        view = window.view or getattr(window.display, "views", {}).get(getattr(window.display, "active", None))
        if view is None:
            from types import SimpleNamespace
            from .appearance import DEFAULTS
            view = SimpleNamespace(tk=manager.tk, root=window.root, appearance=dict(DEFAULTS))
        super().__init__(view, "Quick actions", size=(480, 440), minimum=(440, 480))
        self.notice.set(NOTICE)

        box =self.frame(self.surface, padding=6)
        box.pack(fill="both", expand=True, padx=4)
        self.query = self.tk.StringVar(master=self.root)
        self.entry = self.ttk.Entry(box, textvariable=self.query)
        self.entry.pack(fill="x")
        listing = self.frame(box)
        listing.pack(fill="both", expand=True, pady=(6, 0))
        self.tree = self.ttk.Treeview(listing, columns=("action",), show="", height=6, selectmode="browse",
                                      style="Journal.Treeview", takefocus=0)
        style_journal_tree(self.tree)
        self.tree.column("action", width=scaled_px(380), minwidth=scaled_px(200), stretch=True)
        scroll = self.ttk.Scrollbar(listing, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.run_button = self.ttk.Button(self.actions, text="Run", style="Primary.TButton",
                                          command=self.run_selected, state="disabled")
        self.run_button.pack(side="left")

        for key, step in (("<Down>", 1), ("<Up>", -1), ("<Next>", PAGE), ("<Prior>", -PAGE)):
            self.entry.bind(key, lambda _event, step=step: self.move(step))
        for widget in (self.entry, self.tree):
            widget.bind("<Return>", self.run_selected)
            widget.bind("<KP_Enter>", self.run_selected)
            # Pressing the shortcut again puts the palette away; the entry's own Ctrl+K edit is skipped.
            widget.bind("<Control-k>", self._dismiss)
        self.root.bind("<Control-k>", self._dismiss)
        self.tree.bind("<Double-1>", self._double_click)
        # A click picks a row; typing still goes to the entry.
        self.tree.bind("<ButtonRelease-1>", lambda _event: self.entry.focus_set(), add="+")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._sync_run_button(), add="+")
        self.query.trace_add("write", lambda *_: self._filter())

        self.refresh()
        self.show()
        self.entry.focus_set()

    def refresh(self, query=""):
        """Read the menu again and show the rows for `query` (every row when it is empty)."""
        if self.closed:
            return
        try:
            self.rows = list(self.rows_fn())
        except self.tk.TclError:
            self.rows = []
        self.query.set(str(query or ""))  # the write trace filters and redraws

    def _filter(self):
        if self.closed:
            return
        found = _matches(self.rows, self.query.get())
        self.shown = found[:PALETTE_MAX]
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(self.shown):
            self.tree.insert("", "end", iid=str(index), values=(row_text(row),))
        if self.shown:
            self._select(0)
        if not self.rows:
            self.notice.set(NO_ROWS)
        elif not self.shown:
            self.notice.set(NO_MATCH)
        elif len(found) > PALETTE_MAX:
            self.notice.set(f"{NOTICE} Showing the first {PALETTE_MAX} of {len(found)}; type more to narrow them.")
        else:
            self.notice.set(NOTICE)
        self._sync_run_button()

    def _sync_run_button(self):
        self.run_button.configure(state="normal" if self.current() is not None else "disabled")

    def _select(self, index):
        iid = str(index)
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.tree.see(iid)

    def current_index(self):
        selection = self.tree.selection()
        if not selection:
            return None
        index = int(selection[0])
        return index if 0 <= index < len(self.shown) else None

    def current(self):
        index = self.current_index()
        return None if index is None else self.shown[index]

    def move(self, step):
        if self.shown:
            index = self.current_index()
            target = 0 if index is None else min(len(self.shown) - 1, max(0, index + step))
            self._select(target)
        return "break"

    def _double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return "break"
        self.tree.selection_set(iid)
        return self.run_selected()

    def run_selected(self, _event=None):
        """Close the palette, then run the highlighted row once Tk is idle."""
        row = self.current()
        if row is None:
            return "break"
        parent = self.parent
        self.close()
        try:
            parent.after_idle(row["invoke"])
        except self.tk.TclError:
            pass  # the main window has gone; there is nothing left to act on
        return "break"

    def _dismiss(self, _event=None):
        self.close()
        return "break"

    def close(self):
        if self.closed:
            return
        self.closed = True
        if getattr(self.manager, "_palette_dialog", None) is self:
            self.manager._palette_dialog = None
        self.root.destroy()
