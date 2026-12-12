"""Settings dialog for submitting tester feedback with live sanitized behavioral-tracking preview."""

from __future__ import annotations

from datetime import datetime
import json
import queue
import threading

from .chat import ChatError
from .feedback import (
    FEATURE_AREA_LABELS,
    FEATURE_AREAS,
    FEEDBACK_CATEGORIES,
    FEEDBACK_CATEGORY_LABELS,
    format_markdown_report,
    infer_category,
    infer_feature_area,
    sanitize_feedback_text,
    summarize_behavioral_context,
)
from .theme import attach_tooltip, palette, scaled_px, ui_font
from .window_frame import setup_dialog

_STATUS_LABELS = {
    "sent": "Sent",
    "local_only": "Local only",
    "failed": "Failed",
}


class TesterFeedbackDialog:
    """Native-framed dialog for sending tester feedback and reviewing/copying recent submissions."""

    def __init__(self, manager, window, *, category="other", feature_area="auto", draft="", tab="send"):
        from tkinter import ttk

        self.manager = manager
        self.window = window
        self.parent = window.root
        self.engine = window.engine
        self.closed = False
        self._busy = False
        self._worker_results: queue.Queue = queue.Queue()
        self._poll_after = None
        self._preview_after = None
        self._turns_user_override = False
        self._history_items: list[dict] = []
        self._selected_local_id: str | None = None

        tk = manager.tk
        self.tk = tk
        self.ttk = ttk
        self.root = tk.Toplevel(manager.root)
        self.root.withdraw()
        self.chrome = setup_dialog(
            self.root, self.parent,
            title="Send Tester Feedback",
            close=self.close,
            minimum=(560, 580),
            size=(740, 740),
        )
        colors = palette(self.root)
        body = self._body = tk.Frame(self.chrome.content, bg=colors.PANEL, padx=12, pady=10)
        body.pack(fill="both", expand=True)

        # Header + delivery status banner
        tk.Label(
            body, text="Tester Feedback & Bug Report",
            bg=colors.PANEL, fg=colors.TEXT, font=ui_font(14, "bold"), anchor="w",
        ).pack(fill="x")

        self.delivery_var = tk.StringVar(master=self.root, value="")
        self.delivery_label = tk.Label(
            body, textvariable=self.delivery_var,
            bg=colors.PANEL, fg=colors.ACCENT, font=ui_font(9, "bold"),
            anchor="w", justify="left", wraplength=scaled_px(680),
        )
        self.delivery_label.pack(fill="x", pady=(4, 2))

        self.tip_label = tk.Label(
            body,
            text=(
                "Tip: You can also type /feedback <note>, /bug <note>, or ask in plain language in chat "
                "(e.g. \"send feedback that scouts didn't clear when I changed zones\")."
            ),
            bg=colors.PANEL, fg=colors.MUTED, font=ui_font(9),
            anchor="w", justify="left", wraplength=scaled_px(680),
        )
        self.tip_label.pack(fill="x", pady=(0, 6))

        # Footer notice + close button packed bottom-first so always visible
        footer = tk.Frame(body, bg=colors.PANEL)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.notice_var = tk.StringVar(master=self.root, value="")
        self.notice_label = tk.Label(
            footer, textvariable=self.notice_var, bg=colors.PANEL, fg=colors.MUTED,
            font=ui_font(9), anchor="w", justify="left", wraplength=scaled_px(600),
        )
        self.notice_label.pack(side="left", fill="x", expand=True)
        ttk.Button(footer, text="Close", command=self.close).pack(side="right", padx=(8, 0))

        # Notebook (Send Feedback | Recent Submissions)
        self.notebook = ttk.Notebook(body)
        self.notebook.pack(fill="both", expand=True)

        # -- Tab 1: Send Feedback -----------------------------------------------------------------
        self.send_tab = tk.Frame(self.notebook, bg=colors.PANEL, padx=8, pady=8)
        self.notebook.add(self.send_tab, text="Send Feedback")

        # Bottom action row inside Send tab
        send_actions = tk.Frame(self.send_tab, bg=colors.PANEL)
        send_actions.pack(side="bottom", fill="x", pady=(8, 0))
        self.send_btn = ttk.Button(
            send_actions, text="Send Feedback", style="Primary.TButton", command=self.submit_now,
        )
        self.send_btn.pack(side="left", padx=(0, 6))
        self.copy_draft_btn = ttk.Button(
            send_actions, text="Copy Clean Report", style="Agent.TButton", command=self.copy_current_report,
        )
        self.copy_draft_btn.pack(side="left", padx=(0, 6))
        attach_tooltip(
            self.copy_draft_btn,
            "Copy a clean, path-free Markdown report to your clipboard to paste into Discord or DM",
        )
        self.refresh_preview_btn = ttk.Button(
            send_actions, text="Refresh preview", style="Agent.TButton", command=self.refresh_preview,
        )
        self.refresh_preview_btn.pack(side="right")

        # Category & Feature area pickers
        pickers = tk.Frame(self.send_tab, bg=colors.PANEL)
        pickers.pack(fill="x", pady=(0, 6))

        self._cat_label_to_key = {FEEDBACK_CATEGORY_LABELS[k]: k for k in FEEDBACK_CATEGORIES}
        self._cat_key_to_label = dict(FEEDBACK_CATEGORY_LABELS)
        self._area_order = ("auto",) + FEATURE_AREAS
        self._area_label_to_key = {FEATURE_AREA_LABELS[k]: k for k in self._area_order}
        self._area_key_to_label = {k: FEATURE_AREA_LABELS[k] for k in self._area_order}

        tk.Label(pickers, text="Category:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9, "bold")).pack(
            side="left", padx=(0, 4),
        )
        init_cat = category if category in FEEDBACK_CATEGORIES else "other"
        self.category_var = tk.StringVar(master=self.root, value=self._cat_key_to_label[init_cat])
        self.category_combo = ttk.Combobox(
            pickers,
            textvariable=self.category_var,
            values=[self._cat_key_to_label[k] for k in FEEDBACK_CATEGORIES],
            state="readonly",
            width=18,
        )
        self.category_combo.pack(side="left", padx=(0, 12))

        tk.Label(pickers, text="Feature area:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9, "bold")).pack(
            side="left", padx=(0, 4),
        )
        init_area = feature_area if feature_area in self._area_order else "auto"
        self.area_var = tk.StringVar(master=self.root, value=self._area_key_to_label[init_area])
        self.area_combo = ttk.Combobox(
            pickers,
            textvariable=self.area_var,
            values=[self._area_key_to_label[k] for k in self._area_order],
            state="readonly",
            width=24,
        )
        self.area_combo.pack(side="left")

        # Note input
        tk.Label(
            self.send_tab,
            text="What happened or what would you improve? (Please avoid real character/realm names or passwords):",
            bg=colors.PANEL, fg=colors.MUTED, font=ui_font(9), anchor="w",
        ).pack(fill="x", pady=(0, 3))

        note_holder = tk.Frame(self.send_tab, bg=colors.PANEL)
        note_holder.pack(fill="x", pady=(0, 6))
        self.message_text = tk.Text(
            note_holder, height=5, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, bg=colors.EDITOR, fg=colors.TEXT,
            insertbackground=colors.TEXT, font=ui_font(10), padx=8, pady=6, undo=True,
        )
        msg_scroll = ttk.Scrollbar(note_holder, command=self.message_text.yview)
        self.message_text.configure(yscrollcommand=msg_scroll.set)
        msg_scroll.pack(side="right", fill="y")
        self.message_text.pack(side="left", fill="both", expand=True)

        # Behavioral tracking toggles
        self.include_behavioral_var = tk.BooleanVar(master=self.root, value=True)
        self.include_behavioral_check = ttk.Checkbutton(
            self.send_tab,
            text="Attach sanitized behavioral tracking for this feature (your character, realm and account names, paths and screenshots removed)",
            variable=self.include_behavioral_var,
            command=self.refresh_preview,
        )
        self.include_behavioral_check.pack(anchor="w", pady=(0, 2))

        self.include_turns_var = tk.BooleanVar(
            master=self.root,
            value=(init_cat == "wrong_info" or init_area == "chat"),
        )
        self.include_turns_check = ttk.Checkbutton(
            self.send_tab,
            text="Include last 2 chat turns (scrubbed for paths, keys, emails, and BattleTags)",
            variable=self.include_turns_var,
            command=self._on_turns_toggled,
        )
        self.include_turns_check.pack(anchor="w", pady=(0, 6))

        # Live sanitized behavioral preview
        self.preview_header_var = tk.StringVar(master=self.root, value="Sanitized behavioral data preview:")
        self.preview_header = tk.Label(
            self.send_tab, textvariable=self.preview_header_var,
            bg=colors.PANEL, fg=colors.MUTED, font=ui_font(8, "bold"),
            anchor="w", justify="left", wraplength=scaled_px(660),
        )
        self.preview_header.pack(fill="x", pady=(0, 3))

        preview_holder = tk.Frame(self.send_tab, bg=colors.PANEL)
        preview_holder.pack(fill="both", expand=True)
        self.preview_text = tk.Text(
            preview_holder, height=8, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, bg=colors.EDITOR, fg=colors.MUTED,
            font=ui_font(9), padx=8, pady=6, state="disabled",
        )
        prev_scroll = ttk.Scrollbar(preview_holder, command=self.preview_text.yview)
        self.preview_text.configure(yscrollcommand=prev_scroll.set)
        prev_scroll.pack(side="right", fill="y")
        self.preview_text.pack(side="left", fill="both", expand=True)

        # -- Tab 2: Recent Submissions ------------------------------------------------------------
        self.history_tab = tk.Frame(self.notebook, bg=colors.PANEL, padx=8, pady=8)
        self.notebook.add(self.history_tab, text="Recent Submissions")

        hist_actions = tk.Frame(self.history_tab, bg=colors.PANEL)
        hist_actions.pack(side="bottom", fill="x", pady=(8, 0))
        self.copy_history_btn = ttk.Button(
            hist_actions, text="Copy Clean Report", style="Primary.TButton", command=self.copy_selected_history,
        )
        self.copy_history_btn.pack(side="left", padx=(0, 6))
        self.retry_history_btn = ttk.Button(
            hist_actions, text="Retry Send", style="Agent.TButton", command=self.retry_selected_history,
        )
        self.retry_history_btn.pack(side="left", padx=(0, 6))
        self.refresh_history_btn = ttk.Button(
            hist_actions, text="Refresh", style="Agent.TButton", command=self.refresh_history,
        )
        self.refresh_history_btn.pack(side="right")

        tree_holder = tk.Frame(self.history_tab, bg=colors.PANEL)
        tree_holder.pack(fill="x", pady=(0, 6))
        self.history_tree = ttk.Treeview(
            tree_holder,
            columns=("time", "status", "area", "summary"),
            show="headings",
            height=6,
            selectmode="browse",
        )
        self.history_tree.heading("time", text="Time")
        self.history_tree.heading("status", text="Status")
        self.history_tree.heading("area", text="Area")
        self.history_tree.heading("summary", text="Summary")
        self.history_tree.column("time", width=scaled_px(115), stretch=False)
        self.history_tree.column("status", width=scaled_px(80), stretch=False)
        self.history_tree.column("area", width=scaled_px(125), stretch=False)
        self.history_tree.column("summary", width=scaled_px(320), stretch=True)
        ht_scroll = ttk.Scrollbar(tree_holder, command=self.history_tree.yview)
        self.history_tree.configure(yscrollcommand=ht_scroll.set)
        ht_scroll.pack(side="right", fill="y")
        self.history_tree.pack(side="left", fill="both", expand=True)
        self.history_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_selected_history())

        detail_holder = tk.Frame(self.history_tab, bg=colors.PANEL)
        detail_holder.pack(fill="both", expand=True)
        self.history_detail = tk.Text(
            detail_holder, height=10, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, bg=colors.EDITOR, fg=colors.TEXT,
            font=ui_font(9), padx=8, pady=6, state="disabled",
        )
        hd_scroll = ttk.Scrollbar(detail_holder, command=self.history_detail.yview)
        self.history_detail.configure(yscrollcommand=hd_scroll.set)
        hd_scroll.pack(side="right", fill="y")
        self.history_detail.pack(side="left", fill="both", expand=True)

        # Bindings
        body.bind("<Configure>", self._on_resize, add="+")
        self.category_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_picker_changed())
        self.area_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_picker_changed())
        self.message_text.bind("<KeyRelease>", lambda _e: self._schedule_preview())

        if draft:
            self.message_text.insert("1.0", str(draft))

        self.refresh_delivery_banner()
        self.refresh_preview()
        self.refresh_history()
        self.select_tab(tab)
        self.root.deiconify()

    def _on_resize(self, event):
        if self.closed or not self.root.winfo_exists():
            return
        wrap = max(240, event.width - 40)
        self.delivery_label.configure(wraplength=wrap)
        self.tip_label.configure(wraplength=wrap)
        self.preview_header.configure(wraplength=wrap)
        self.notice_label.configure(wraplength=max(180, wrap - 90))

    def prefill(self, *, category=None, feature_area=None, draft=None, tab="send"):
        if self.closed or not self.root.winfo_exists():
            return
        if category in self._cat_key_to_label:
            self.category_var.set(self._cat_key_to_label[category])
        if feature_area in self._area_key_to_label:
            self.area_var.set(self._area_key_to_label[feature_area])
        if draft is not None and str(draft).strip():
            self.message_text.delete("1.0", "end")
            self.message_text.insert("1.0", str(draft).strip())
        self.refresh_delivery_banner()
        self.refresh_preview()
        self.select_tab(tab)

    def select_tab(self, tab="send"):
        if self.closed or not self.root.winfo_exists():
            return
        if tab == "history":
            self.notebook.select(self.history_tab)
        else:
            self.notebook.select(self.send_tab)
            self.message_text.focus_set()

    def _selected_category_key(self) -> str:
        return self._cat_label_to_key.get(self.category_var.get(), "other")

    def _selected_area_key(self) -> str:
        return self._area_label_to_key.get(self.area_var.get(), "auto")

    def _on_turns_toggled(self):
        self._turns_user_override = True
        self.refresh_preview()

    def _on_picker_changed(self):
        if not self._turns_user_override:
            cat = self._selected_category_key()
            area = self._selected_area_key()
            self.include_turns_var.set(cat == "wrong_info" or area == "chat")
        self.refresh_preview()

    def _schedule_preview(self):
        if self.closed or not self.root.winfo_exists():
            return
        if self._preview_after is not None:
            try:
                self.root.after_cancel(self._preview_after)
            except Exception:
                pass
        self._preview_after = self.root.after(200, self._run_scheduled_preview)

    def _run_scheduled_preview(self):
        self._preview_after = None
        self.refresh_preview()

    def refresh_delivery_banner(self):
        if self.closed or not self.root.winfo_exists():
            return
        ready, _ = self.engine.feedback_gateway_status()
        if ready:
            self.delivery_var.set(
                "Connected to Tester Gateway — sends directly to the host (0 AI credit used) and saves a local copy."
            )
            self.send_btn.configure(text="Send Feedback")
        else:
            self.delivery_var.set(
                "No Tester Gateway connected — saves locally and lets you copy a clean, path-free report to share."
            )
            self.send_btn.configure(text="Save Locally")

    def _current_preview_payload(self) -> dict:
        if not self.include_behavioral_var.get():
            return {}
        msg = self.message_text.get("1.0", "end-1c").strip()
        return self.engine.preview_feedback_behavioral(
            message=msg,
            feature_area=self._selected_area_key(),
            category=self._selected_category_key(),
            include_recent_turns=bool(self.include_turns_var.get()),
            turn_count=2,
        )

    def refresh_preview(self):
        if self.closed or not self.root.winfo_exists():
            return
        self.include_turns_check.configure(
            state="normal" if self.include_behavioral_var.get() else "disabled"
        )
        if not self.include_behavioral_var.get():
            self.preview_header_var.set("Attached behavioral tracking: disabled (note only)")
            preview_body = "{}\n"
        else:
            behavioral = self._current_preview_payload()
            area = str(behavioral.get("feature_area") or "general")
            area_label = FEATURE_AREA_LABELS.get(area, area)
            summary = summarize_behavioral_context(behavioral)
            self.preview_header_var.set(f"Sanitized behavioral preview ({area_label}): {summary}")
            preview_body = json.dumps(behavioral, indent=2, ensure_ascii=False)
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", preview_body)
        self.preview_text.configure(state="disabled")

    def _set_busy(self, busy: bool):
        self._busy = bool(busy)
        state = "disabled" if busy else "normal"
        self.send_btn.configure(state=state)
        self.retry_history_btn.configure(state=state)

    def _start_worker(self, fn):
        self._set_busy(True)

        def run():
            try:
                res = fn()
                self._worker_results.put(("ok", res))
            except Exception as err:
                self._worker_results.put(("error", str(err)))

        threading.Thread(target=run, daemon=True, name="feedback-ui-worker").start()
        if self._poll_after is None and not self.closed and self.root.winfo_exists():
            self._poll_after = self.root.after(60, self._poll_worker)

    def _poll_worker(self):
        self._poll_after = None
        if self.closed or not self.root.winfo_exists():
            return
        handled = False
        while True:
            try:
                kind, payload = self._worker_results.get_nowait()
            except queue.Empty:
                break
            handled = True
            self._set_busy(False)
            if kind == "ok":
                action, saved = payload
                if action == "submit":
                    # The box stays editable while sending: clear it only if it still holds what was sent.
                    current = self.message_text.get("1.0", "end-1c").strip()
                    if current == getattr(self, "_submitted_text", None):
                        self.message_text.delete("1.0", "end")
                        self._turns_user_override = False
                    self.refresh_preview()
                self.refresh_history(select_id=saved.get("local_id"))
                status = saved.get("delivery_status")
                ref = saved.get("remote_id") or saved.get("local_id")
                if status == "sent":
                    self.notice_var.set(f"Feedback sent to host (ref {ref}, 0 AI credit used).")
                elif status == "failed":
                    err = saved.get("delivery_error") or "upload failed"
                    self.notice_var.set(
                        f"Saved locally ({ref}), but gateway upload failed ({err}). Use Recent Submissions to retry or copy."
                    )
                else:
                    self.notice_var.set(
                        f"Saved locally ({ref}). Click Copy Clean Report in Recent Submissions to share."
                    )
            else:
                self.notice_var.set(sanitize_feedback_text(payload, max_len=240) or "Feedback action failed.")
        if not handled and self._busy:
            self._poll_after = self.root.after(60, self._poll_worker)

    def submit_now(self):
        if self._busy:
            return
        raw_msg = self.message_text.get("1.0", "end-1c").strip()
        self._submitted_text = raw_msg
        if not raw_msg:
            self.notice_var.set("Write a short feedback note before sending.")
            self.message_text.focus_set()
            return
        cat = self._selected_category_key()
        area = self._selected_area_key()
        inc_beh = bool(self.include_behavioral_var.get())
        inc_turns = bool(self.include_turns_var.get()) if inc_beh else False
        self.notice_var.set("Sending feedback…")

        def work():
            saved = self.engine.submit_feedback(
                raw_msg,
                category=cat,
                feature_area=area,
                source="dialog",
                include_behavioral=inc_beh,
                include_recent_turns=inc_turns,
                turn_count=2,
            )
            return ("submit", saved)

        self._start_worker(work)

    def copy_current_report(self):
        raw_msg = self.message_text.get("1.0", "end-1c").strip()
        if not raw_msg:
            self.notice_var.set("Write a short feedback note before copying a report.")
            self.message_text.focus_set()
            return
        area = infer_feature_area(raw_msg, requested=self._selected_area_key())
        cat = infer_category(raw_msg, requested=self._selected_category_key())
        behavioral = self._current_preview_payload()
        env = behavioral.get("environment") if isinstance(behavioral.get("environment"), dict) else {}
        draft_record = {
            "local_id": "draft",
            "created_at": self.engine.clock(),
            "category": cat,
            "feature_area": area,
            "app_version": env.get("app_version") or "",
            "ui_mode": env.get("ui_mode") or "",
            "edition": env.get("edition") or "",
            "message": raw_msg,
            "behavioral": behavioral,
        }
        report = format_markdown_report(draft_record)
        self._copy_to_clipboard(report)
        self.notice_var.set("Copied clean, path-free Markdown feedback report to clipboard.")

    def _copy_to_clipboard(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def refresh_history(self, *, select_id: str | None = None):
        if self.closed or not self.root.winfo_exists():
            return
        self.refresh_delivery_banner()
        self._history_items = self.engine.feedback_store().list(limit=60)
        for iid in self.history_tree.get_children():
            self.history_tree.delete(iid)
        for item in self._history_items:
            lid = str(item.get("local_id") or "")
            created = item.get("created_at")
            stamp = (
                datetime.fromtimestamp(float(created)).strftime("%m-%d %H:%M")
                if isinstance(created, (int, float))
                else ""
            )
            st = _STATUS_LABELS.get(item.get("delivery_status"), str(item.get("delivery_status") or ""))
            area = FEATURE_AREA_LABELS.get(item.get("feature_area"), str(item.get("feature_area") or ""))
            summary = str(item.get("message") or "").replace("\n", " ")[:90]
            self.history_tree.insert("", "end", iid=lid, values=(stamp, st, area, summary))

        target = select_id or self._selected_local_id
        if target and self.history_tree.exists(target):
            self.history_tree.selection_set(target)
            self.history_tree.see(target)
        elif self._history_items:
            first_id = str(self._history_items[0].get("local_id") or "")
            if first_id and self.history_tree.exists(first_id):
                self.history_tree.selection_set(first_id)
        self._show_selected_history()

    def _selected_history_record(self) -> dict | None:
        sel = self.history_tree.selection()
        if not sel:
            return None
        lid = sel[0]
        self._selected_local_id = lid
        for item in self._history_items:
            if item.get("local_id") == lid:
                return item
        return None

    def _show_selected_history(self):
        rec = self._selected_history_record()
        self.history_detail.configure(state="normal")
        self.history_detail.delete("1.0", "end")
        if rec is None:
            self.history_detail.insert("1.0", "No tester feedback submitted yet.")
            self.copy_history_btn.configure(state="disabled")
            self.retry_history_btn.configure(state="disabled")
        else:
            report = format_markdown_report(rec)
            status_line = f"Delivery: {_STATUS_LABELS.get(rec.get('delivery_status'), rec.get('delivery_status'))}"
            if rec.get("remote_id"):
                status_line += f" (ref {rec['remote_id']})"
            if rec.get("delivery_error"):
                status_line += f" — {rec['delivery_error']}"
            self.history_detail.insert("1.0", status_line + "\n\n" + report)
            self.copy_history_btn.configure(state="normal")
            ready, _ = self.engine.feedback_gateway_status()
            can_retry = (not self._busy) and ready and rec.get("delivery_status") != "sent"
            self.retry_history_btn.configure(state="normal" if can_retry else "disabled")
        self.history_detail.configure(state="disabled")

    def copy_selected_history(self):
        rec = self._selected_history_record()
        if rec is None:
            self.notice_var.set("Select a submission to copy.")
            return
        self._copy_to_clipboard(format_markdown_report(rec))
        ref = rec.get("remote_id") or rec.get("local_id")
        self.notice_var.set(f"Copied clean Markdown report for {ref} to clipboard.")

    def retry_selected_history(self):
        if self._busy:
            return
        rec = self._selected_history_record()
        if rec is None:
            self.notice_var.set("Select a submission to retry.")
            return
        lid = rec["local_id"]
        self.notice_var.set(f"Retrying upload for {lid}…")

        def work():
            updated = self.engine.retry_feedback(lid)
            return ("retry", updated)

        self._start_worker(work)

    def close(self):
        if self.closed:
            return
        self.closed = True
        for attr in ("_poll_after", "_preview_after"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        if getattr(self.manager, "_feedback_dialog", None) is self:
            self.manager._feedback_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()
