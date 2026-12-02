"""Ask a chosen conversation about the last fight, with an optional reviewed combat-log digest."""

import queue
import threading

from .activities import FLAVORS
from .build_tutor import bounded, discussion_packet
from .chat import ChatError
from .imports import import_record
from .flow_row import FlowRow
from .notebook_ui import DiscussionNotebook
from .theme import scaled_px

DIGEST_LIMIT = 24_000


def prepare_fight_question(form):
    edition = form.get("edition")
    if edition not in FLAVORS:
        raise ChatError("Choose a supported game edition.")
    question = bounded(form.get("question"), "Question", 4000, True)
    digest = bounded(form.get("digest", ""), "Combat log digest", DIGEST_LIMIT)
    gaps = ["Player-written question; nothing was observed in game for this request."]
    if digest:
        gaps = [form.get("digest_status") or "Digest status unknown.",
                "Digest of the end of the local combat log, reviewed and possibly edited before sending.",
                "Aggregate damage cannot establish an exact cause of death."]
    else:
        gaps.append("No combat log digest was included.")
    data = import_record("combat log digest" if digest else "question only", "Unknown", edition,
                         {"question": question, "digest": digest or None},
                         coverage="Last encounter in the read part of the combat log." if digest else "None.",
                         warnings=gaps)
    from .reply_register import COMPANION_REPLY_REGISTER
    packet = discussion_packet("Ask about the last fight", edition, question, data,
        "Answer the player's question about their last fight using only the supplied digest and question. "
        "Separate what the digest shows from your interpretation, and say when it cannot answer the question. "
        "Players appear as aliases; do not guess real identities. Do not claim an exact cause of death from "
        "aggregate damage. Suggest at most three concrete changes for the next attempt and what to check in the "
        "next digest. Use edition-specific sources for mechanics and link sources actually read. Never send game "
        "input, start a capture, or ask for the raw log. " + COMPANION_REPLY_REGISTER)
    packet["reports"]["fight"] = packet["reports"].pop("build")
    return packet


class FightQuestion(DiscussionNotebook):
    kind, title = "fight", "Ask about the last fight"
    prepare_form = staticmethod(prepare_fight_question)
    minimum = (440, 540)

    def make_fields(self):
        edition = next(key for key, value in FLAVORS.items() if value == self.view.profile["flavor"])
        self.field("edition", "Game edition", edition, list(FLAVORS))
        # Packed before the question so a short window shrinks the question box, not these controls.
        tail = self.frame(self.inputs)
        tail.pack(side="bottom", fill="x")
        self.fields["names"] = self.tk.StringVar(master=self.root, value=self.initial.get("names", "0"))
        self.fields["names"].trace_add("write", lambda *_: self.changed())
        self.ttk.Checkbutton(tail, text="Include player names in the digest (otherwise Player 1, 2…)",
                             variable=self.fields["names"], onvalue="1", offvalue="0").pack(anchor="w", pady=(6, 0))
        # Kept only while this dialog is open; never written to drafts or Journal.
        self.own_name = self.tk.StringVar(master=self.root)
        self.label(tail, "Your character name, to label you as You (optional, not saved)").pack(anchor="w", pady=(5, 0))
        self.ttk.Entry(tail, textvariable=self.own_name).pack(fill="x")
        self.fields["digest_status"] = self.tk.StringVar(master=self.root, value=self.initial.get("digest_status", ""))
        bar = self.frame(tail)
        bar.pack(fill="x", pady=(8, 0))
        row = FlowRow(bar)
        self.read_button = row.add(self.ttk.Button(bar, text="Read combat log", command=self.read_log))
        row.add(self.ttk.Button(bar, text="Remove digest", command=self.remove_digest))
        self.switch_coach_button = row.add(self.ttk.Button(bar, text="Manual notes & screenshot…",
                                                           command=self.open_manual_coaching))
        self.log_status = self.label(tail, "Uses the local /combatlog digest for a quick fight question. "
                                     "Reading starts only when you press Read combat log. "
                                     "For manual attempt comparisons or screenshots, use Manual notes & screenshot.")
        self.log_status.configure(wraplength=scaled_px(390), justify="left", anchor="w")
        self.log_status.pack(fill="x", pady=(4, 0))
        tail.bind("<Configure>", lambda e: self.log_status.configure(wraplength=max(200, e.width - 8)), add="+")
        self.editor("question", "Question", "What should the agent look into? For example: why did we wipe "
                    "so fast on that pull?", parent=self.inputs)
        self.editors["question"].configure(height=5)
        # Created after the controls below it; keep the keyboard order question first.
        self.editors["question"].master.lower(tail)
        self.editor("digest", "Digest", "What will be sent from the combat log. Edit or remove anything before "
                    "preparing the review.")
        self._results = queue.Queue()

    def open_manual_coaching(self):
        self.changed()
        self.view.show_combat_coaching()

    def changed(self):
        super().changed()
        self.view.notebook_drafts.get(self.kind, {}).pop("own_name", None)

    def read_log(self):
        from . import combat_log, wtf
        flavor = FLAVORS.get(self.fields["edition"].get())
        path = combat_log.find_combat_log(wtf.roots(), flavor) if flavor else None
        if path is None:
            self.notice.set("No combat log was found for that edition. Type /combatlog in game, play the pull, then read again.")
            return
        self.read_button.configure(state="disabled")
        self.notice.set("Reading the end of the combat log…")
        options = {"include_names": self.fields["names"].get() == "1", "own_name": self.own_name.get().strip() or None}

        def work():
            try:
                self._results.put(combat_log.last_encounter_digest(path, **options))
            except ChatError as error:
                self._results.put(error)
            except Exception:  # an unexpected parser failure must still re-enable the dialog
                self._results.put(ChatError("The combat log could not be digested. Remove or edit the digest and try again."))
        threading.Thread(target=work, daemon=True).start()
        self.root.after(100, self._finish_read)

    def _finish_read(self):
        try:
            result = self._results.get_nowait()
        except queue.Empty:
            if self.root.winfo_exists():
                self.root.after(100, self._finish_read)
            return
        self.read_button.configure(state="normal")
        if isinstance(result, ChatError):
            self.notice.set(str(result))
            return
        self.apply_digest(result)

    def apply_digest(self, result):
        from .task_window import replace_text
        text = result.get("text", "")
        replace_text(self.editors["digest"], text)
        self.editors["digest"].configure(state="normal")
        labels = {"ok": "Last encounter read.", "incomplete": "The last encounter has not ended in the log yet.",
                  "no_encounter_markers": "No encounter markers; the last 3 minutes were read.",
                  "unsupported_layout": "This log's damage layout is not recognised; no numbers are included.",
                  "empty": "The combat log has no fight data yet."}
        status = labels.get(result.get("status"), "Digest status unknown.")
        gaps = [g for g in result.get("gaps", []) if isinstance(g, str)]
        self.fields["digest_status"].set(" ".join([status] + gaps)[:2000])
        self.log_status.configure(text=status + " Review the Digest tab, then Prepare review.")
        self.notice.set(status)
        self.changed()

    def remove_digest(self):
        from .task_window import replace_text
        replace_text(self.editors["digest"], "")
        self.editors["digest"].configure(state="normal")
        self.fields["digest_status"].set("")
        self.changed()
