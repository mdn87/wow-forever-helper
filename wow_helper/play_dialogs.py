"""Play mode Action dialogs: Screen adviser and Journal & bookmarks sheet (all explicit review + Send)."""

from copy import deepcopy
from datetime import datetime
import uuid

from .activities import FLAVORS, packet_overview, packet_preview, profile_settings
from .chat import ChatError
from .journal_ui import JournalDialog, OpenJournalDialog, note_summary, review_notebook
from .task_window import replace_text
from .theme import palette, scaled_px


class ScreenAdviserDialog(JournalDialog):
    """Capture, open, paste, mark up, and review a screenshot before explicitly sending to Play Ask."""

    def __init__(self, view, *, capture_fn=None):
        self.capture_fn = capture_fn
        self.image_name = view.image_name
        self._source_image = None
        self._preview_photo = None
        self.packet = None
        self.reviewed_state = None
        self.request_id = None
        self.session_key = None
        self.attempted = False
        self.closed = False
        super().__init__(view, "Screen adviser", size=(640, 680), minimum=(460, 480))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.notice.set(
            "Capture, paste, or open a WoW screenshot locally. Nothing is sent until you prepare a review and press Send."
        )

        # Controls bar
        bar = self.frame(self.surface, padding=6)
        bar.pack(fill="x", padx=4)
        self.capture_button = self.ttk.Button(bar, text="Capture WoW", command=self.capture)
        self.capture_button.pack(side="left", padx=(0, 4))
        self.open_button = self.ttk.Button(bar, text="Open image…", command=self.open_image)
        self.open_button.pack(side="left", padx=(0, 4))
        self.paste_button = self.ttk.Button(bar, text="Paste", command=self.paste_image)
        self.paste_button.pack(side="left", padx=(0, 4))
        self.edit_button = self.ttk.Button(bar, text="Edit image…", command=self.edit_image, state="disabled")
        self.edit_button.pack(side="left", padx=(0, 4))
        self.bookmark_button = self.ttk.Button(bar, text="Bookmark…", command=self.bookmark)
        self.bookmark_button.pack(side="right")

        # Tabs: Image & question | Review
        self.book = self.ttk.Notebook(self.surface)
        self.book.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.input_tab = self.frame(self.book, padding=8)
        self.review_tab = self.frame(self.book, padding=8)
        self.book.add(self.input_tab, text="Image & question")
        self.book.add(self.review_tab, text="Review")

        colors = palette(self.root)
        self.image_label = self.tk.Label(
            self.input_tab,
            text="No image selected yet.\nUse Capture WoW, Open image…, or Paste.",
            bg=colors.EDITOR, fg=colors.MUTED, anchor="center", justify="center",
            wraplength=scaled_px(460), height=10,
        )
        self.image_label.pack(fill="both", expand=True, pady=(0, 6))

        self.label(self.input_tab, "Question about this screen").pack(anchor="w")
        self.question_box = self.text(self.input_tab, "What should I notice or do here?", editable=True)
        self.question_box.configure(height=4)
        self.question_box.edit_modified(False)
        self.question_box.bind("<<Modified>>", self._question_modified)

        self.review_book, self.overview, self.preview = review_notebook(
            self.tk, self.ttk, self.review_tab, self.view.appearance,
            "Select an image and press Prepare review to inspect what will be sent.",
            "Select an image and press Prepare review to inspect the full verbatim payload.",
        )

        # Footer action buttons (Close is already packed right by JournalDialog)
        self.prepare_button = self.ttk.Button(self.actions, text="Prepare review", command=self.prepare)
        self.prepare_button.pack(side="left")
        self.send_button = self.ttk.Button(
            self.actions, text="Send", style="Primary.TButton", command=self.send, state="disabled",
        )
        self.send_button.pack(side="left", padx=(6, 0))

        if self.image_name:
            self.apply_image(self.image_name)
        self.show()

    def _question_modified(self, _event=None):
        if self.question_box.edit_modified():
            self.question_box.edit_modified(False)
            self._invalidate_review()

    def _current_state(self):
        return (self.image_name, self.question_box.get("1.0", "end-1c").strip())

    def _invalidate_review(self):
        if self.packet is not None and self._current_state() != self.reviewed_state:
            self.packet = None
            self.attempted = False
            self.send_button.configure(state="disabled")
            msg = "Image or question changed. Press Prepare review before sending."
            replace_text(self.overview, msg)
            replace_text(self.preview, msg)
            self.notice.set(msg)

    def apply_image(self, name):
        from PIL import Image, ImageTk
        from .screen_capture import saved_image

        self.image_name = name
        self.view.image_name = name
        self._source_image = None
        self._invalidate_review()
        if not name:
            self.edit_button.configure(state="disabled")
            self.image_label.configure(image="", text="No image selected yet.\nUse Capture WoW, Open image…, or Paste.")
            return
        try:
            path = saved_image(self.view.activity.storage, name)
            with Image.open(path) as image:
                if image.width * image.height > 40_000_000:
                    raise ChatError("Saved image exceeds the preview size limit.")
                self._source_image = image.copy()
            thumb = self._source_image.copy()
            thumb.thumbnail((520, 260))
            self._preview_photo = ImageTk.PhotoImage(thumb, master=self.root)
            self.image_label.configure(image=self._preview_photo, text="")
            self.edit_button.configure(state="normal")
            self.notice.set("Image ready locally. Edit if needed, then press Prepare review. Nothing has been sent.")
        except (OSError, ChatError, Image.DecompressionBombError) as error:
            self.image_name = None
            self.edit_button.configure(state="disabled")
            self.image_label.configure(image="", text="The image could not be previewed. Capture or open it again.")
            self.notice.set(str(error) if isinstance(error, ChatError) else "The image could not be previewed.")

    def _on_image_job(self, result, error):
        if self.closed:
            return
        if error:
            self.notice.set(error)
            return
        self.apply_image(result)

    def capture(self):
        from .screen_capture import capture_game
        fn = self.capture_fn or capture_game
        flavor = self.view.profile["flavor"]
        if self.view._submit("activity", lambda: fn(self.view.activity.storage, flavor), on_result=self._on_image_job):
            self.view.record_usage("screen", "capture")
            self.notice.set("Capturing the selected edition's WoW window locally…")

    def open_image(self):
        from tkinter import filedialog
        from .screen_capture import import_image
        path = filedialog.askopenfilename(
            parent=self.root, title="Choose an image to discuss",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp")],
        )
        if path:
            self.view._submit(
                "activity", lambda: import_image(self.view.activity.storage, path),
                on_result=self._on_image_job,
            )

    def paste_image(self):
        from .screen_capture import paste_image
        self.view._submit(
            "activity", lambda: paste_image(self.view.activity.storage),
            on_result=self._on_image_job,
        )

    def edit_image(self):
        if not self.image_name:
            self.notice.set("Capture, paste, or open an image before editing.")
            return
        self.view.image_name = self.image_name
        if self.view._markup_dialog:
            self.view._markup_dialog.root.lift()
            return
        from .image_markup import ImageMarkupDialog
        try:
            self.view._markup_dialog = ImageMarkupDialog(self.view)
        except ChatError as error:
            self.notice.set(str(error))

    def bookmark(self):
        self.view.image_name = self.image_name
        self.view.bookmark_moment()

    def prepare(self):
        self.packet = None
        self.attempted = False
        self.send_button.configure(state="disabled")
        if not self.image_name:
            self.notice.set("Capture, paste, or open an image first.")
            return
        question = self.question_box.get("1.0", "end-1c").strip()
        if not question:
            self.notice.set("Write a short question about the image first.")
            return
        profile = profile_settings("screen", {"flavor": self.view.profile["flavor"], "web_research": True})
        try:
            packet = self.view.activity.prepare("screen", profile, image=self.image_name, task=question)
        except ChatError as error:
            self.notice.set(str(error))
            return
        self.packet = packet
        self.reviewed_state = self._current_state()
        self.request_id = str(uuid.uuid4())
        self.session_key = self.view.selection_key
        can_send = bool(self.session_key or getattr(self.view, "active_provider", None))
        destination = (
            self.view.session_title if self.session_key
            else f"Play Ask ({self.view.active_provider.title()})" if getattr(self.view, "active_provider", None)
            else "No AI provider available"
        )
        replace_text(self.overview, packet_overview(packet, destination=destination))
        replace_text(self.preview, "DESTINATION\n" + destination + "\n\n" + packet_preview(packet))
        self.review_book.select(0)
        self.book.select(self.review_tab)
        self.send_button.configure(state="normal" if can_send else "disabled")
        self.notice.set(
            "Review the Overview or Full payload, then press Send. Nothing has been sent yet."
            if can_send else "No AI provider detected. Install Codex or Claude Code to send."
        )

    def send(self):
        if self.attempted or self.packet is None or self._current_state() != self.reviewed_state:
            self.notice.set("Prepare a fresh review before sending.")
            return
        if self.session_key is not None and self.view.selection_key != self.session_key:
            self.notice.set("The conversation changed. Prepare a fresh review first.")
            return
        if self.view.send_prepared(self.packet, self.session_key, self.request_id):
            self.attempted = True
            self.send_button.configure(state="disabled")
            self.notice.set("Screen question sent once to Play Ask. Check the main window for the reply.")
        else:
            self.notice.set(self.view.activity_notice.get() or "Could not send right now. Try again.")

    def close(self):
        if self.closed:
            return
        self.closed = True
        if getattr(self.view, "_screen_dialog", None) is self:
            self.view._screen_dialog = None
        self._preview_photo = None
        self._source_image = None
        if self.root.winfo_exists():
            self.root.destroy()


class JournalSheetDialog(JournalDialog):
    """Play mode Journal & bookmarks dialog: notes, switch/new journal, bookmarks, goals, and reviewed summary."""

    def __init__(self, view):
        self.closed = False
        self.packet = None
        self.request_id = None
        self.session_key = None
        self.attempted = False
        super().__init__(view, "Journal & bookmarks", size=(640, 680), minimum=(460, 480))
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        # Top journal management strip
        top = self.frame(self.surface, padding=6)
        top.pack(fill="x", padx=4)
        self.label(top, "Journal:").pack(side="left", padx=(0, 4))
        self.journal_name = self.tk.StringVar(master=self.root, value="My journal")
        self.name_entry = self.ttk.Entry(top, textvariable=self.journal_name, width=22)
        self.name_entry.pack(side="left", fill="x", expand=True)
        self.ttk.Button(top, text="Rename", style="Agent.TButton", command=self.rename).pack(side="left", padx=(4, 2))
        self.ttk.Button(top, text="Open…", style="Agent.TButton", command=self.open_journal).pack(side="left", padx=2)
        self.ttk.Button(top, text="New", style="Agent.TButton", command=self.new_journal).pack(side="left", padx=2)
        self.ttk.Button(top, text="Bookmark…", style="Agent.TButton", command=view.bookmark_moment).pack(side="left", padx=2)
        self.ttk.Button(top, text="Goals & resume…", style="Agent.TButton", command=view.resume_session).pack(side="left", padx=(2, 0))

        # Notebook: Notes | Review summary
        self.book = self.ttk.Notebook(self.surface)
        self.book.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self.notes_tab = self.frame(self.book, padding=6)
        self.review_tab = self.frame(self.book, padding=6)
        self.book.add(self.notes_tab, text="Notes")
        self.book.add(self.review_tab, text="Summary review")

        # Saved entries display
        self.entries_text = self.text(self.notes_tab, "")
        self.entries_text.configure(height=12)

        # Quick note composer
        composer_hdr = self.frame(self.notes_tab)
        composer_hdr.pack(fill="x", pady=(6, 2))
        self.label(composer_hdr, "Add a local note").pack(side="left")
        self.copy_reply_button = self.ttk.Button(
            composer_hdr, text="Copy last reply", style="Agent.TButton", command=self.copy_last_reply,
        )
        self.copy_reply_button.pack(side="right")
        self.note_box = self.text(self.notes_tab, "", editable=True)
        self.note_box.configure(height=4)

        # Summary review tab (Overview + Full payload)
        self.review_book, self.overview, self.preview = review_notebook(
            self.tk, self.ttk, self.review_tab, self.view.appearance,
            "Press Summarize in Ask… to prepare a reviewed summary of this journal.",
            "Press Summarize in Ask… to inspect the exact journal text before sending.",
        )

        # Footer action buttons
        self.add_note_button = self.ttk.Button(self.actions, text="Add note", style="Primary.TButton", command=self.add_note)
        self.add_note_button.pack(side="left")
        self.summarize_button = self.ttk.Button(self.actions, text="Summarize in Ask…", command=self.prepare_summary)
        self.summarize_button.pack(side="left", padx=(6, 0))
        self.send_summary_button = self.ttk.Button(
            self.actions, text="Send summary", style="Primary.TButton", command=self.send_summary, state="disabled",
        )
        self.send_summary_button.pack(side="left", padx=(6, 0))

        self.reload()
        self.show()

    def reload(self):
        try:
            data = self.view.activity.journal(self.view.journal_id)
        except ChatError as error:
            self.notice.set(str(error))
            return
        self.journal_name.set(data["name"])

        def _fmt(raw):
            try:
                return datetime.fromisoformat(raw).astimezone().strftime("%b %d, %H:%M")
            except (ValueError, TypeError):
                return "Saved note"

        rendered = "\n\n".join(
            _fmt(e["at"]) + "\n" + (note_summary(e) if e.get("goal") or e.get("bookmark") else e["text"])
            for e in data["entries"]
        ) or "Add your first note below. Notes stay private and local on this machine."
        replace_text(self.entries_text, rendered)
        self.entries_text.see("end")
        self.notice.set(f"{len(data['entries'])} notes · Saved locally · Summarize in Ask prepares a request for review.")

    def add_note(self):
        body = self.note_box.get("1.0", "end-1c").strip()
        if not body:
            self.notice.set("Write a note before saving.")
            return
        name = self.journal_name.get().strip()[:80] or "My journal"
        try:
            self.view.activity.add_note(self.view.journal_id, name, body, str(uuid.uuid4()))
        except ChatError as error:
            self.notice.set(str(error))
            return
        self.note_box.delete("1.0", "end")
        self.reload()
        self.view.on_change()

    def copy_last_reply(self):
        reply = self.view._active_reply() if hasattr(self.view, "_active_reply") else None
        if reply is None or not getattr(reply, "text", "").strip():
            self.notice.set("No assistant reply in Play Ask to copy yet.")
            return
        existing = self.note_box.get("1.0", "end-1c").strip()
        prefix = "\n\n" if existing else ""
        self.note_box.insert("end", prefix + reply.text.strip())
        self.notice.set("Copied the latest reply into your local note draft. Nothing was sent.")

    def rename(self):
        name = self.journal_name.get().strip()[:80]
        if not name:
            self.notice.set("Enter a journal name first.")
            return
        try:
            self.view.activity.rename_journal(self.view.journal_id, name)
        except ChatError as error:
            self.notice.set(str(error))
            return
        self.reload()
        self.view.on_change()

    def open_journal(self):
        if self.view._open_journal_dialog:
            self.view._open_journal_dialog.root.lift()
            return

        def _opened(jid):
            self.view.journal_id = jid
            self.reload()
            self.view.on_change()

        self.view._open_journal_dialog = OpenJournalDialog(self.view, _opened)

    def new_journal(self):
        if self.note_box.get("1.0", "end-1c").strip():
            self.notice.set("Save or clear your unsaved note before starting a new journal.")
            return
        self.view.journal_id = str(uuid.uuid4())
        self.journal_name.set("My journal")
        self.reload()
        self.view.on_change()

    def prepare_summary(self):
        self.packet = None
        self.attempted = False
        self.send_summary_button.configure(state="disabled")
        profile = profile_settings("journal", {"flavor": self.view.profile["flavor"], "web_research": False})
        try:
            packet = self.view.activity.prepare(
                "journal", profile, journal_id=self.view.journal_id,
                task="Summarize my recent journal notes and suggest 2-3 clear next steps for my next WoW session.",
            )
        except ChatError as error:
            self.notice.set(str(error))
            return
        self.packet = packet
        self.request_id = str(uuid.uuid4())
        self.session_key = self.view.selection_key
        can_send = bool(self.session_key or getattr(self.view, "active_provider", None))
        destination = (
            self.view.session_title if self.session_key
            else f"Play Ask ({self.view.active_provider.title()})" if getattr(self.view, "active_provider", None)
            else "No AI provider available"
        )
        replace_text(self.overview, packet_overview(packet, destination=destination))
        replace_text(self.preview, "DESTINATION\n" + destination + "\n\n" + packet_preview(packet))
        self.review_book.select(0)
        self.book.select(self.review_tab)
        self.send_summary_button.configure(state="normal" if can_send else "disabled")
        self.notice.set(
            "Review the journal summary request, then press Send summary. Nothing has been sent yet."
            if can_send else "No AI provider detected. Install Codex or Claude Code to send."
        )

    def send_summary(self):
        if self.attempted or self.packet is None:
            self.notice.set("Press Summarize in Ask… to prepare a review first.")
            return
        if self.session_key is not None and self.view.selection_key != self.session_key:
            self.notice.set("The conversation changed. Prepare a fresh summary review first.")
            return
        if self.view.send_prepared(self.packet, self.session_key, self.request_id):
            self.attempted = True
            self.send_summary_button.configure(state="disabled")
            self.notice.set("Summary request sent once to Play Ask. Check the main window for the reply.")
        else:
            self.notice.set(self.view.activity_notice.get() or "Could not send right now. Try again.")

    def close(self):
        if self.closed:
            return
        self.closed = True
        if getattr(self.view, "_journal_sheet", None) is self:
            self.view._journal_sheet = None
        if self.root.winfo_exists():
            self.root.destroy()
