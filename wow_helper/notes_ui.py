"""Saved notes viewer: read the notes kept by Save note, filter them, copy one or put it in the draft."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import unicodedata

from .chat import ChatError
from .composer_state import DRAFT_LIMIT
from .journal import JournalService
from .journal_ui import JournalDialog, style_journal_tree
from .task_window import replace_text
from .theme import palette, scaled_px, ui_font

NOTES_MAX = 300
TITLE_MAX = 90
# The engine keeps at most this much of one message, so a longer draft would be cut on send.
# One number with the saved draft, so a draft put here also survives a restart whole.
DRAFT_MAX = DRAFT_LIMIT
ALL_SESSIONS, THIS_SESSION = "All sessions", "This session"
SCOPES = (ALL_SESSIONS, THIS_SESSION)
EMPTY = "No saved notes yet. Use Save note under a reply."
EMPTY_SESSION = "No saved notes in this session yet. Use Save note under a reply, or choose All sessions."
NO_MATCH = "No saved note matches the filter."
LOADING = "Loading saved notes…"
LOAD_FAILED = "Saved notes could not be read."


class NoteRows(list):
    """Rows from note_rows, with the unreadable-journal count and the match count before the cap."""

    skipped = 0
    total = 0


def folded(text):
    return unicodedata.normalize("NFKC", str(text)).casefold()


def note_title(text):
    """The first non-empty line of a note without its Markdown markers, shortened to one row."""
    first = next((line for line in str(text).splitlines() if line.strip()), "")
    first = " ".join(first.replace("**", "").replace("`", "").split()).lstrip("#>*-• ").strip()
    return first if len(first) <= TITLE_MAX else first[:TITLE_MAX - 1].rstrip() + "…"


def _moment(at):
    try:
        parsed = datetime.fromisoformat(str(at))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _stamp(at):
    parsed = _moment(at)
    try:
        return parsed.timestamp() if parsed is not None else float("-inf")
    except (OverflowError, OSError, ValueError):
        return float("-inf")


def when_text(at):
    """Local date and time of a saved-at stamp; the stored text when it is not a date."""
    parsed = _moment(at)
    try:
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M") if parsed is not None else str(at)[:16]
    except (OverflowError, OSError, ValueError):
        return str(at)[:16]


def read_notes(service, journal_ids=None):
    """Every note in the given journals, newest first, and how many journals could not be read.

    journal_ids None means every journal the service lists. Rows are dicts of journal, name,
    id, at, title and text. A journal with no file yet has no notes and is not an error.
    """
    skipped = 0
    if journal_ids is None:
        listed, skipped = service.list_journals()
        journal_ids = [row[0] for row in listed]
    found = []
    for journal_id in dict.fromkeys(journal_ids):
        try:
            data = service.load(journal_id)
        except (ChatError, OSError):
            skipped += 1
            continue
        name = data.get("name") or "My journal"
        for index, entry in enumerate(data["entries"]):
            found.append((_stamp(entry["at"]), index, {
                "journal": journal_id, "name": name, "id": entry.get("id", ""), "at": entry["at"],
                "title": note_title(entry["text"]), "text": entry["text"],
            }))
    # Notes saved in the same second keep their order in the file, later ones first.
    found.sort(key=lambda item: item[:2], reverse=True)
    return [row for _stamp_value, _index, row in found], skipped


def matching_notes(rows, query):
    """Rows whose text or session name holds the query, compared casefolded with spaces collapsed."""
    needle = " ".join(folded(query).split())
    if not needle:
        return list(rows)
    return [row for row in rows if needle in " ".join(folded(row["text"] + "\n" + row["name"]).split())]


def note_rows(service, journal_ids, query=""):
    """Saved notes newest first, filtered by a casefolded substring and capped at NOTES_MAX.

    The list also carries `skipped` (journals that could not be read) and `total` (matches
    before the cap).
    """
    rows, skipped = read_notes(service, journal_ids)
    found = matching_notes(rows, query)
    result = NoteRows(found[:NOTES_MAX])
    result.skipped, result.total = skipped, len(found)
    return result


def _count(number, one, many):
    return f"{number} {one if number == 1 else many}"


class NotesDialog(JournalDialog):
    """Read-only list of saved notes. Copy and Put in draft are the only actions; nothing is sent."""

    def __init__(self, manager, window, *, query="", service=None):
        self.manager, self.window = manager, window
        self.parent = window.root
        self.closed = False
        self.future = None
        self.after = None
        self._again = False
        self.notes, self.shown, self.skipped = [], [], 0
        self._loaded_scope = None
        self._query = ""
        self.service = service or JournalService(window.engine.journal_storage)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="saved-notes")
        view = window.view or getattr(window.display, "views", {}).get(getattr(window.display, "active", None))
        if view is None:
            from types import SimpleNamespace
            from .appearance import DEFAULTS
            view = SimpleNamespace(tk=manager.tk, root=window.root, appearance=dict(DEFAULTS))
        super().__init__(view, "Saved notes", size=(600, 620), minimum=(440, 480))
        colors = palette(self.root)

        scope_row = self.frame(self.surface)
        scope_row.pack(fill="x", padx=10, pady=(2, 0))
        self.label(scope_row, "Show").pack(side="left")
        self.scope = self.tk.StringVar(master=self.root, value=ALL_SESSIONS)
        self.scope_choice = self.ttk.Combobox(scope_row, textvariable=self.scope, values=SCOPES,
                                              state="readonly", width=14)
        self.scope_choice.pack(side="left", padx=(6, 0))
        self.scope_choice.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        self.refresh_button = self.ttk.Button(scope_row, text="Refresh", command=self.refresh)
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

        # The list and the reading pane share the height evenly, so neither is squeezed out
        # at the minimum size.
        halves = self.frame(self.surface)
        halves.pack(fill="both", expand=True, padx=10, pady=(6, 2))
        halves.columnconfigure(0, weight=1)
        halves.rowconfigure((0, 1), weight=1, uniform="half")
        listing = self.frame(halves)
        listing.grid(row=0, column=0, sticky="nsew")
        self.tree = self.ttk.Treeview(listing, columns=("when", "note"), show="headings", height=5,
                                      selectmode="browse", style="Journal.Treeview")
        style_journal_tree(self.tree)
        self.tree.heading("when", text="Saved", anchor="w")
        self.tree.heading("note", text="Note", anchor="w")
        self.tree.column("when", width=scaled_px(125), minwidth=scaled_px(100), stretch=False)
        self.tree.column("note", width=scaled_px(300), minwidth=scaled_px(140), stretch=True)
        scroll = self.ttk.Scrollbar(listing, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._selected)

        pane = self.frame(halves)
        pane.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.note_text = self.text(pane, "")
        # Both fields are named so voice "read" speaks the selected note, and "set filter to" works.
        self.editors = {"filter": self.filter, "note": self.note_text}

        self.copy_button = self.ttk.Button(self.actions, text="Copy note", command=self.copy_note,
                                           state="disabled")
        self.copy_button.pack(side="left")
        self.draft_button = self.ttk.Button(self.actions, text="Put in draft", command=self.put_in_draft,
                                            state="disabled")
        self.draft_button.pack(side="left", padx=(6, 0))

        self.set_query(query, show=False)
        self.refresh()
        self.show()

    # -- Loading ---------------------------------------------------------------------------------

    def _session_id(self):
        return getattr(self.window.view, "journal_id", None) or self.window.engine.meta["id"]

    def refresh(self, query=None):
        """Read the journals again for the chosen scope; `query` replaces the filter when given."""
        if self.closed:
            return
        if query is not None:
            self.set_query(query, show=False)
        scope = self.scope.get() if self.scope.get() in SCOPES else ALL_SESSIONS
        ids = [self._session_id()] if scope == THIS_SESSION else None
        service = self.service
        self.notice.set(LOADING)

        def done(result):
            self.notes, self.skipped = result
            self._loaded_scope = scope
            self._show()

        if not self._run_bg(lambda: read_notes(service, ids), done):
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
            # Only the journal's own messages are known to be path-free.
            self.notice.set(str(error) if isinstance(error, ChatError) and str(error) else LOAD_FAILED)
            return
        on_done(result)

    # -- Filter and list -------------------------------------------------------------------------

    def query_text(self):
        return " ".join(self.filter.get("1.0", "end-1c").split())

    def set_query(self, query, *, show=True):
        """Replace the filter text. The list follows at once unless a load is about to redraw it."""
        text = " ".join(str(query or "").split())
        self.filter.delete("1.0", "end")
        self.filter.insert("1.0", text)
        self.filter.edit_modified(False)
        self._query = text
        if show and self._loaded_scope is not None:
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
        if self._loaded_scope is not None:
            self._show()

    def current(self):
        selection = self.tree.selection()
        if not selection:
            return None
        index = int(selection[0])
        return self.shown[index] if 0 <= index < len(self.shown) else None

    def _show(self):
        previous = self.current()
        keep = (previous["journal"], previous["id"]) if previous else None
        found = matching_notes(self.notes, self._query)
        self.shown = found[:NOTES_MAX]
        self.tree.delete(*self.tree.get_children())
        chosen = 0
        for index, row in enumerate(self.shown):
            self.tree.insert("", "end", iid=str(index), values=(when_text(row["at"]), row["title"]))
            if keep == (row["journal"], row["id"]):
                chosen = index
        if self.shown:
            self.tree.selection_set(str(chosen))
            self.tree.focus(str(chosen))
            self.tree.see(str(chosen))
        self._selected()

        if not self.notes:
            message = EMPTY_SESSION if self._loaded_scope == THIS_SESSION else EMPTY
        elif not found:
            message = NO_MATCH
        else:
            message = _count(len(found), "saved note", "saved notes") + "."
            if len(found) > NOTES_MAX:
                message += f" Showing the newest {NOTES_MAX}; filter to narrow them."
            message += " Select one to read it."
        if self.skipped:
            message += " " + (f"{self.skipped} journals could not be read and were skipped." if self.skipped != 1
                              else "1 journal could not be read and was skipped.")
        self.notice.set(message)

    def _selected(self, _event=None):
        row = self.current()
        body = f"Saved {when_text(row['at'])} · {row['name']}\n\n{row['text']}" if row else ""
        replace_text(self.note_text, body)
        state = "normal" if row else "disabled"
        self.copy_button.configure(state=state)
        self.draft_button.configure(state=state)

    # -- Actions ---------------------------------------------------------------------------------

    def copy_note(self):
        row = self.current()
        if row is None:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(row["text"])
            self.notice.set("Copied the note to the clipboard.")
        except self.tk.TclError:
            self.notice.set("Could not copy the note. Select its text and copy it manually.")

    def put_in_draft(self):
        """Put the note in the chat draft for the player to edit. It is never sent from here."""
        row = self.current()
        if row is None:
            return
        try:
            editor = self.window.editor
            current = editor.get("1.0", "end-1c")
            if len(current) + len(row["text"]) + 1 > DRAFT_MAX:
                self.notice.set("The draft is too long to add this note. Nothing was changed.")
                return
            if current.strip():
                editor.insert("end", ("" if current.endswith("\n") else "\n") + row["text"])
            else:
                editor.delete("1.0", "end")
                editor.insert("1.0", row["text"])
            editor.see("end")
            # The same follow-up as a typed or dictated draft change: fit the box, note the change.
            for owner, name in ((self.window, "_resize_editor"), (self.window.view, "on_change")):
                hook = getattr(owner, name, None)
                if callable(hook):
                    hook()
        except self.tk.TclError:
            self.notice.set("The draft is not available. Copy the note instead.")
            return
        self.notice.set("Put the note in your draft. Nothing was sent; edit it and press Send when ready.")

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
        if getattr(self.manager, "_notes_dialog", None) is self:
            self.manager._notes_dialog = None
        self.root.destroy()
