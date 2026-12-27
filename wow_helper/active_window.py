"""Single-window Active Agentic Companion UI: one live Claude Sonnet chat with 30s visual observer & nearby scouts."""

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import queue
import time
import uuid
import webbrowser

from . import composer_state, reply_status, starters, wtf
from .active_engine import ActiveCompanionEngine, CLI_LOOKUP_MODELS, apply_privacy_masks
from .api_client import AI_LEVELS, AI_LEVEL_DESCRIPTIONS, AI_LEVEL_LABELS, ai_level_spec
from .active_state import (
    ACTIVE_CONFIG_PATH,
    ACTIVE_DEFAULT_BOUNDS,
    ACTIVE_MINIMUM,
    ACTIVE_ROOT,
    ADVANCED_MODE_REFUSAL,
    BEGINNER_SCOUT_SOFT_CAP,
    COACH_MILESTONES,
    MAX_PRIVACY_MASKS,
    PRESETS,
    SCOUTS_DEFAULT_SIZE,
    SCOUTS_MINIMUM,
    SIMPLE_MODE_REFUSAL,
    SIMPLE_THINKING_LABELS,
    SIMPLE_THINKING_LEVELS,
    WAYPOINT_MODE_LABELS,
    _zone_matches,
    difficulty_color,
    discovery_difficulty,
    discovery_proximity,
    format_waypoint_command,
    load_active_config,
    session_review,
)
from .activities import FLAVORS, ActivityService
from .appearance import (
    DEFAULTS as APPEARANCE_DEFAULTS,
    AppearanceDialog,
    append_turn,
    appearance_font,
    appearance_settings,
    insert_markdown,
    resolved_appearance,
    style_text,
)
from .chat import CHAT_STATE, ChatError, ChatService, Message, read_json, write_json
from .flow_row import FlowRow
from .handsfree import HandsFree
from .interface import InterfaceDialog, WindowOpacity, interface_settings
from .journal import JournalService
from .journal_ui import JournalDialog, style_journal_tree
from .markdown_text import extract_commands, valid_http_url
from .palette import PALETTE_LABEL
from .play_panel import PlayPanel
from .reply_register import fold_toggle_label, split_reply_fold
from .snap_stage import (
    ORIGIN_ANSWER60,
    ORIGIN_CARD_ANSWER,
    ORIGIN_COMPOSER,
    ORIGIN_HANDSFREE,
    ORIGIN_LOCAL,
    ORIGIN_QUICK_ACTION,
    ORIGIN_RETRY,
    ORIGIN_STARTER,
    origin_allows_pixels,
)
from .theme import (
    BusyBar,
    apply_text_size,
    apply_theme,
    attach_tooltip,
    display_scale,
    is_modern,
    menu as themed_menu,
    palette,
    pixel_icon,
    set_tooltips_enabled,
    settings_icon,
    ui_font,
    scaled_px,
)
from .window_access import WindowAccess, restart_existing, signal_existing, start_legacy, start_restart
from .window_frame import WindowFrame
from .window_state import LayoutLock, declare_dpi_awareness, display_workareas, scale_bounds, window_bounds

ACTIVE_LAYOUT_LOCK = ACTIVE_ROOT / "active.lock"
RESTART_LABEL = "Restart companion (load updates)"
LEGACY_GATE_PHRASE = "DEV ONLY"
# Quick actions shortcut; the capital form is what Tk reports with Caps Lock on.
PALETTE_KEYS = ("<Control-k>", "<Control-K>")
# Simple chat starts a new session at every launch, so its unsent draft is kept under one fixed key.
SIMPLE_DRAFT_KEY = "_simple"
# Seconds another status message (a copy result, say) stays readable before the waiting time returns.
BUSY_STATUS_HOLD = 3.0
REJECTED_KEPT = "Still replying. Your message is kept in the box."
REJECTED_DROPPED = "Still replying. That message was not sent."
RETRY_WAIT = "Still replying. Retry when this reply has finished."
COPY_FAILED = "Could not copy. Select the text and press Ctrl+C."
LINK_FAILED = "Could not open the link."

CATEGORY_LABELS = {
    "rares": "Nearby Rare",
    "class_loot": "Class / Role Loot",
    "prep_keep": "Keep / Prep",
    "quest_synergy": "Quest Hook",
    "dungeon_prep": "Dungeon Prep",
    "professions": "Profession",
    "local_nearby": "Right Here",
}


class PrivacyMaskDialog(JournalDialog):
    """Draw normalized dark privacy masks (e.g., over WoW chat/whispers) applied before saving/sending 30s frames."""

    def __init__(self, window):
        self.window = window
        self.engine = window.engine
        self.masks = deepcopy(self.engine.config.get("privacy_masks", []))
        self.preview_img = None
        self.photo = None
        self.drag_start = None
        self.display_rect = (0, 0, 1, 1)
        self.closed = False
        super().__init__(window.view, "Privacy mask regions", size=(640, 520), minimum=(460, 380))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.notice.set(
            "Draw over chat, whispers or names. Check the boxes against your layout. Saving an empty list "
            "restores the bottom-left chat mask. Saved masks also cover the local preview."
        )
        bar = self.frame(self.surface, padding=6)
        bar.pack(fill="x", padx=4)
        self.ttk.Button(bar, text="Capture WoW preview", command=self.capture_preview).pack(side="left", padx=(0, 4))
        self.ttk.Button(bar, text="Undo last", command=self.undo).pack(side="left", padx=(0, 4))
        self.ttk.Button(bar, text="Clear all masks", command=self.clear_all).pack(side="left")

        colors = palette(self.root)
        self.canvas = self.tk.Canvas(
            self.surface, bg=colors.EDITOR, highlightthickness=1, highlightbackground=colors.EDGE, cursor="crosshair",
        )
        self.canvas.pack(fill="both", expand=True, padx=8, pady=6)
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self._begin)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._end)

        self.ttk.Button(self.actions, text="Save masks", style="Primary.TButton", command=self.save).pack(side="left")
        self.show(allow_activate=False)
        self.redraw()

    def capture_preview(self):
        try:
            self.preview_img = self.engine.capture_fn(self.engine.narrative.data["edition"])
            self.notice.set("Local preview includes your saved masks. Draw any extra boxes, then click Save masks.")
            self.redraw()
        except ChatError as error:
            self.notice.set(f"{error} You can still draw masks on the grid proportional to your WoW window.")

    def _canvas_box(self):
        cw = max(100, self.canvas.winfo_width() - 16)
        ch = max(80, self.canvas.winfo_height() - 16)
        if self.preview_img is not None:
            scale = min(cw / self.preview_img.width, ch / self.preview_img.height, 1.0)
            w = max(1, round(self.preview_img.width * scale))
            h = max(1, round(self.preview_img.height * scale))
        else:
            # Standard 16:9 guide rectangle when WoW is not running.
            scale = min(cw / 16.0, ch / 9.0)
            w, h = max(1, round(16 * scale)), max(1, round(9 * scale))
        x0 = (self.canvas.winfo_width() - w) // 2
        y0 = (self.canvas.winfo_height() - h) // 2
        return x0, y0, w, h

    def redraw(self):
        if self.closed or not self.canvas.winfo_exists():
            return
        from PIL import ImageTk
        x0, y0, w, h = self._canvas_box()
        self.display_rect = (x0, y0, w, h)
        self.canvas.delete("all")
        colors = palette(self.root)
        if self.preview_img is not None:
            shown = apply_privacy_masks(self.preview_img, self.masks).resize((w, h))
            self.photo = ImageTk.PhotoImage(shown, master=self.root)
            self.canvas.create_image(x0, y0, image=self.photo, anchor="nw")
        else:
            self.canvas.create_rectangle(x0, y0, x0 + w, y0 + h, outline=colors.EDGE, fill=colors.PANEL, width=2)
            self.canvas.create_text(
                x0 + w // 2, y0 + h // 2,
                text="WoW window proportions (16:9)\nDrag over bottom-left to mask chat frame",
                fill=colors.MUTED, justify="center", font=ui_font(9),
            )
        for box in self.masks:
            bx1 = x0 + round(box[0] * w)
            by1 = y0 + round(box[1] * h)
            bx2 = x0 + round(box[2] * w)
            by2 = y0 + round(box[3] * h)
            self.canvas.create_rectangle(bx1, by1, bx2, by2, fill="#101010", outline=colors.ACCENT, width=2)

    def _norm_point(self, x, y):
        x0, y0, w, h = self.display_rect
        return max(0.0, min(1.0, (x - x0) / max(1, w))), max(0.0, min(1.0, (y - y0) / max(1, h)))

    def _begin(self, event):
        self.drag_start = (event.x, event.y)

    def _drag(self, event):
        if not self.drag_start:
            return
        self.canvas.delete("draft")
        self.canvas.create_rectangle(
            self.drag_start[0], self.drag_start[1], event.x, event.y,
            outline=palette(self.root).ACCENT, width=2, dash=(4, 2), tags="draft",
        )

    def _end(self, event):
        if not self.drag_start:
            return
        sx, sy = self.drag_start
        self.drag_start = None
        self.canvas.delete("draft")
        nx1, ny1 = self._norm_point(sx, sy)
        nx2, ny2 = self._norm_point(event.x, event.y)
        box = [round(min(nx1, nx2), 4), round(min(ny1, ny2), 4), round(max(nx1, nx2), 4), round(max(ny1, ny2), 4)]
        if box[2] - box[0] >= 0.02 and box[3] - box[1] >= 0.02:
            if len(self.masks) >= MAX_PRIVACY_MASKS:
                self.notice.set(f"{MAX_PRIVACY_MASKS} masks are already set. Undo one before adding another.")
                self.redraw()
                return
            self.masks.append(box)
            self.redraw()

    def undo(self):
        if self.masks:
            self.masks.pop()
            self.redraw()

    def clear_all(self):
        self.masks = []
        self.notice.set("Draw replacement masks or save now to restore the default bottom-left chat mask.")
        self.redraw()

    def save(self):
        self.engine.set_privacy_masks(self.masks)
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.window._mask_dialog is self:
            self.window._mask_dialog = None
        self.photo = None
        if self.root.winfo_exists():
            self.root.destroy()


class SessionSwitchDialog(JournalDialog):
    """Browse, resume, or start a fresh named Active Companion play session."""

    def __init__(self, window):
        self.window = window
        self.engine = window.engine
        self.closed = False
        super().__init__(window.view, "Switch or start Play session", size=(660, 420), minimum=(460, 320))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.notice.set("Pick a previous named session to resume, or start a fresh named session with Kickoff.")

        holder = self.frame(self.surface, padding=8)
        holder.pack(fill="both", expand=True)
        self.tree = self.ttk.Treeview(
            holder, columns=("last_seen", "edition", "frames", "updated"), show="tree headings",
            selectmode="browse", style="Journal.Treeview",
        )
        style_journal_tree(self.tree)
        self.tree.heading("#0", text="Session")
        self.tree.heading("last_seen", text="Last seen")
        self.tree.heading("edition", text="Edition")
        self.tree.heading("frames", text="Frames")
        self.tree.heading("updated", text="Last active")
        self.tree.column("#0", width=210, minwidth=120, stretch=True)
        self.tree.column("last_seen", width=165, minwidth=110, stretch=True)
        self.tree.column("edition", width=105, minwidth=80, stretch=False)
        self.tree.column("frames", width=60, minwidth=45, anchor="e", stretch=False)
        self.tree.column("updated", width=100, minwidth=80, stretch=False)
        scroll = self.ttk.Scrollbar(holder, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.resume_selected())

        new_bar = self.frame(self.surface, padding=8)
        new_bar.pack(fill="x")
        self.label(new_bar, "New session name (optional):").pack(side="left", padx=(0, 4))
        self.new_name = self.tk.StringVar(master=self.root, value="")
        self.ttk.Entry(new_bar, textvariable=self.new_name).pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.ttk.Button(new_bar, text="Start new session", command=self.start_new).pack(side="right")

        self.ttk.Button(self.actions, text="Switch to selected", style="Primary.TButton",
                        command=self.resume_selected).pack(side="left")
        self.reload()
        self.show()

    def reload(self):
        self.tree.delete(*self.tree.get_children())
        for row in self.engine.store.list_sessions():
            try:
                ts = datetime.fromtimestamp(row["updated_at"]).strftime("%b %d %H:%M") if row["updated_at"] else "—"
            except (OSError, ValueError):
                ts = "—"
            self.tree.insert(
                "", "end", iid=row["id"], text=row["name"],
                values=(row.get("last_seen", "—"), wtf.edition_label(row["edition"]), str(row["frame_count"]), ts),
            )
        cur = self.engine.meta["id"] if self.engine.meta else None
        if cur and self.tree.exists(cur):
            self.tree.selection_set(cur)

    def resume_selected(self):
        sel = self.tree.selection()
        if not sel:
            self.notice.set("Select a session first.")
            return
        self.engine.switch_session(sel[0], announce=True)
        self.close()

    def start_new(self):
        name = self.new_name.get().strip() or None
        self.engine.start_new_session(name=name, kickoff=True, user_initiated=True)
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.window._sessions_dialog is self:
            self.window._sessions_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()


class SessionReviewDialog(JournalDialog):
    """Display path-free calibration metrics so the player can dial Go Crazy -> Balanced cleanly."""

    def __init__(self, window):
        self.window = window
        self.closed = False
        super().__init__(window.view, "Session calibration review", size=(560, 440), minimum=(420, 320))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.notice.set("Path-free calibration summary from local session traces. Use this to tighten presets.")
        review = session_review(window.engine.session_root)
        lines = [
            f"Sessions reviewed: {review['sessions_reviewed']}",
            f"30s observer ticks: {review['observer_ticks']}  (skipped unchanged: {review['frames_skipped_unchanged']})",
            f"Vision analyses: {review['vision_calls']}  (errors: {review['vision_errors']})",
            f"Clarifying questions asked: {review['clarifying_questions']}",
            f"Subagents dispatched: {review['subagents_dispatched']}  (fuse blocked: {review['subagents_fuse_blocked']})",
            f"Nearby discoveries surfaced: {review['discoveries_surfaced']}",
            "",
            "ENGAGEMENT BY CATEGORY",
        ]
        if review["by_category"]:
            for cat, stats in sorted(review["by_category"].items()):
                lines.append(
                    f"  • {CATEGORY_LABELS.get(cat, cat)}: dispatched {stats['dispatched']}, "
                    f"surfaced {stats['surfaced']}, engaged {stats['engaged']}, dismissed {stats['dismissed']}"
                )
        else:
            lines.append("  No scout subagent runs recorded yet.")
        api_u = review.get("api_usage") or {}
        if api_u.get("turns"):
            lines += [
                "",
                "API USAGE & ESTIMATED COST",
                f"  Turns: {api_u['turns']} · Input tokens: {api_u['input_tokens']:,} "
                f"(cached: {api_u['cached_tokens']:,}) · Output: {api_u['output_tokens']:,} · "
                f"Est. cost: ${api_u['est_usd']:.4f}",
            ]
            for tier_name, tstats in sorted((api_u.get("by_tier") or {}).items()):
                lines.append(
                    f"  • {tier_name}: {tstats['turns']} turn(s), "
                    f"in {tstats['input_tokens']:,}, out {tstats['output_tokens']:,}, ~${tstats['est_usd']:.4f}"
                )
        self.box = self.text(self.surface, "\n".join(lines))
        self.show(allow_activate=False)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.window._review_dialog is self:
            self.window._review_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()


class ThemedConfirmDialog(JournalDialog):
    """Dark-themed, non-activating confirmation popup that never takes keyboard focus from the game."""

    def __init__(self, window, title, message, *, confirm_label="Confirm", on_confirm=None):
        self.window = window
        self._on_confirm = on_confirm
        self.closed = False
        super().__init__(window.view, title, size=(420, 210), minimum=(340, 170))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.notice.set(message)
        self.confirm_button = self.ttk.Button(
            self.actions, text=confirm_label, style="Primary.TButton", command=self.confirm,
        )
        self.confirm_button.pack(side="left")
        # Rename default Close button to Cancel for clarity.
        for child in self.actions.winfo_children():
            if child is not self.confirm_button and getattr(child, "cget", None):
                try:
                    if child.cget("text") == "Close":
                        child.configure(text="Cancel")
                except Exception:
                    pass
        self.show(allow_activate=False)

    def confirm(self):
        cb = self._on_confirm
        self.close()
        if cb is not None:
            cb()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.window._confirm_dialog is self:
            self.window._confirm_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()


class LegacyWorkspaceGateDialog(JournalDialog):
    """Hard developer-only gate guarding the legacy multi-window workspace (`chat --legacy`)."""

    def __init__(self, window):
        self.window = window
        self.closed = False
        super().__init__(window.view, "Developer Only — Legacy Workspace", size=(520, 390), minimum=(420, 340))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda _e: self.close())

        colors = palette(self.root)
        self.notice.set(
            "STOP — READ BEFORE CONTINUING: This pathway is strictly for the developer, not testers."
        )

        # Distinct high-contrast warning banner.
        banner = self.tk.Frame(
            self.surface, bg=colors.TITLE, padx=12, pady=10,
            highlightthickness=2, highlightbackground=colors.ACCENT,
        )
        banner.pack(fill="x", padx=8, pady=(0, 8))
        self.warning_title = self.tk.Label(
            banner,
            text="⚠ DEVELOPER ONLY — NOT FOR TESTERS",
            bg=colors.TITLE, fg=colors.ACCENT,
            font=ui_font(11, "bold", root=self.root), anchor="w", justify="left",
        )
        self.warning_title.pack(fill="x")
        self.warning_body = self.tk.Label(
            banner,
            text=(
                "The legacy multi-window workspace (chat --legacy) is an internal developer "
                "environment for debugging and older workflows.\n\n"
                "• Testers: DO NOT USE THIS. Click Cancel and stay in the Active Companion.\n"
                "• Legacy mode does not use Beginner Mode guardrails, the 30-second observer, "
                "or the Sponsored Tester API key pathway.\n"
                "• Launching it closes this Active Companion window and starts chat --legacy."
            ),
            bg=colors.TITLE, fg=colors.TEXT,
            font=ui_font(9, root=self.root), anchor="w", justify="left", wraplength=scaled_px(460, self.root),
        )
        self.warning_body.pack(fill="x", pady=(6, 0))
        banner.bind("<Configure>", lambda e: self.warning_body.configure(
            wraplength=max(scaled_px(240, self.root), e.width - 28)), add="+")

        # Hard two-step developer unlock controls.
        gate_box = self.frame(self.surface, padding=8)
        gate_box.pack(fill="x", padx=4)
        self.ack_var = self.tk.BooleanVar(master=self.root, value=False)
        self.phrase_var = self.tk.StringVar(master=self.root, value="")
        self.ack_check = self.ttk.Checkbutton(
            gate_box,
            text="I am the developer (not a tester) and understand this leaves the tester build.",
            variable=self.ack_var,
            command=self._sync_unlock,
        )
        self.ack_check.pack(anchor="w", pady=(0, 8))

        phrase_row = self.frame(gate_box)
        phrase_row.pack(fill="x")
        self.label(phrase_row, f"Type {LEGACY_GATE_PHRASE} to unlock:").pack(side="left")
        self.phrase_entry = self.ttk.Entry(phrase_row, textvariable=self.phrase_var, width=18)
        self.phrase_entry.pack(side="left", padx=(8, 0))
        self.phrase_var.trace_add("write", lambda *_a: self._sync_unlock())

        self.launch_button = self.ttk.Button(
            self.actions,
            text="Launch Legacy Workspace (Developer Only)",
            style="Primary.TButton",
            command=self.confirm,
            state="disabled",
        )
        self.launch_button.pack(side="left")
        for child in self.actions.winfo_children():
            if child is not self.launch_button and getattr(child, "cget", None):
                try:
                    if child.cget("text") == "Close":
                        child.configure(text="Cancel")
                except Exception:
                    pass
        self.show(allow_activate=False)

    def is_unlocked(self):
        return bool(self.ack_var.get()) and self.phrase_var.get().strip().upper() == LEGACY_GATE_PHRASE

    def _sync_unlock(self):
        self.launch_button.configure(state="normal" if self.is_unlocked() else "disabled")

    def confirm(self):
        if not self.is_unlocked():
            self._sync_unlock()
            return
        self.close()
        self.window.manager.launch_legacy_workspace()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.window._legacy_gate_dialog is self:
            self.window._legacy_gate_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()


class ActiveCompanionView:
    """Adapter exposing the standard chat-view contract so Voice, HandsFree, Gear, and Setup dialogs plug in cleanly."""

    active_companion = True
    play_mode = False

    def __init__(self, window):
        self.window = window
        self.tk = window.tk
        self.root = window.chat_host
        self.editor = window.editor
        self.transcript = window.transcript
        self.status = window.status
        self.send_button = window.send_button
        self.closed = False
        self.activity = window.manager.activity_factory()
        self.appearance = appearance_settings(window.manager.config_appearance)
        self.profile = {"flavor": window.engine.narrative.data["edition"]}
        self.journal_id = window.engine.meta["id"]
        self.service = ChatService(state=window.engine.journal_storage)
        self.worker = window.engine._main_pool
        self.selected = None
        self.selection_revision = 0
        self.history_cache = {}
        self.quest_chats = {}
        self.book = None
        self._gear_dialog = None
        self._appearance_dialog = None
        self._journal_dialog = None
        self.on_change = window.manager.schedule_save

    @property
    def selection_key(self):
        return self.selected.key if self.selected else None

    def set_appearance(self, settings):
        self.appearance = appearance_settings(settings)
        self.window.manager.config_appearance = dict(self.appearance)
        self.window._apply_appearance()
        self.window._render_discoveries()
        if self.window._clarify_question:
            self.window._show_clarifying_card(self.window._clarify_question)
        self.window.manager.schedule_save()

    def show_appearance(self):
        if self._appearance_dialog is not None:
            self._appearance_dialog.root.lift()
            return
        self._appearance_dialog = AppearanceDialog(self)

    def replace_draft(self, text):
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self.window._resize_editor()

    def send_message(self, text, *, request_id=None, on_delivery=None, clear_draft=False, **_kwargs):
        ok = self.window.send_text(text, clear_draft=clear_draft, origin=ORIGIN_HANDSFREE, typed_question="")
        if on_delivery is not None:
            on_delivery("started" if ok else None, None if ok else "Companion is busy.")
        return ok

    def send_handsfree(self, text, *, request_id=None, on_delivery=None):
        ok = self.window.send_text(text, clear_draft=False, origin=ORIGIN_HANDSFREE, typed_question="")
        if on_delivery is not None:
            on_delivery("started" if ok else None, None if ok else "Companion is busy.")
        return ok

    def show_live_gear(self):
        from .gear_ui import GearDialog
        if self._gear_dialog is not None and not self._gear_dialog.closed:
            self._gear_dialog.root.lift()
            return
        if self.selected is None:
            try:
                sess = self.service.create(
                    self.window.engine.config["provider"],
                    title=self.window.engine.meta["name"],
                    creation_id=str(uuid.uuid4()),
                )
                self.selected = sess
                self.selection_revision += 1
            except ChatError:
                pass
        self._gear_dialog = GearDialog(self)

    def close(self):
        self.closed = True
        if self._gear_dialog is not None:
            self._gear_dialog.close()
        if self._appearance_dialog is not None:
            self._appearance_dialog.close()


class ScoutsWindow:
    """Optional detached top-level companion window for Scouts so Chat and Scouts never feel cramped."""

    def __init__(self, owner):
        from tkinter import ttk

        self.owner = owner
        self.manager = owner.manager
        self.engine = owner.engine
        self.tk = owner.tk
        self.kind = "active_scouts"
        self.closed = False
        self.visible = False
        self.caption = "WoW Companion · Scouts"

        self.bounds = self._initial_bounds()
        self.root = self.tk.Toplevel(self.manager.root)
        self.root._companion_manager = self.manager
        self.root.withdraw()
        colors = palette(self.root)
        self.root.configure(bg=colors.BACKGROUND)
        self.root.minsize(*SCOUTS_MINIMUM)
        set_tooltips_enabled(self.root, self.engine.show_tooltips)
        self.root.attributes("-topmost", owner.topmost.get())
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.root.bind("<Configure>", self._configure, add="+")
        self._place()

        self.chrome = WindowFrame(
            self.root, title=self.caption, close=self.hide, minimum=SCOUTS_MINIMUM,
        )
        self.root.title(self.caption)
        surface = self.chrome.content

        self.body = self.tk.Frame(surface, bg=colors.PANEL)
        self.body.pack(fill="both", expand=True)

        # Header bar: Scouts summary | Dock | Clear | Copy pins | Collapse all
        self.header = self.tk.Frame(self.body, bg=colors.BACKGROUND, padx=8, pady=5)
        self.header.pack(fill="x")
        self.header_var = self.tk.StringVar(master=self.root, value="Scouts (0)")
        self.header_label = self.tk.Label(
            self.header, textvariable=self.header_var, bg=colors.BACKGROUND, fg=colors.ACCENT,
            font=ui_font(10, "bold"), anchor="w",
        )
        self.header_label.pack(side="left", fill="x", expand=True)

        self.dock_btn = ttk.Button(
            self.header, text="", image=pixel_icon(self.root, "dock"), style="Window.TButton",
            command=lambda: self.owner.set_scouts_detached(False),
        )
        self.dock_btn._companion_icon_name = "dock"
        self.dock_btn.pack(side="right", padx=(3, 0))
        attach_tooltip(self.dock_btn, "Dock Scouts back into the main chat window")

        self.scout_now_btn = ttk.Button(
            self.header, text="Scout", style="Agent.TButton",
            command=self.owner.scout_nearby_now,
        )
        self.scout_now_btn.pack(side="right", padx=(3, 0))
        attach_tooltip(self.scout_now_btn, "Run nearby zone scouts right now")

        self.clear_unpinned_btn = ttk.Button(
            self.header, text="", image=pixel_icon(self.root, "trash"), style="Window.TButton",
            command=self.owner.clear_unpinned_discoveries,
        )
        self.clear_unpinned_btn._companion_icon_name = "trash"
        attach_tooltip(self.clear_unpinned_btn, "Clear unpinned scouts (keeps ★ starred)")

        self.copy_pinned_pins_btn = ttk.Button(
            self.header, text="", image=pixel_icon(self.root, "pin"), style="Window.TButton",
            command=self.owner.copy_pinned_waypoints,
        )
        self.copy_pinned_pins_btn._companion_icon_name = "pin"
        attach_tooltip(self.copy_pinned_pins_btn, lambda: f"Copy starred {self.owner._waypoint_slash()} map pins")

        self.collapse_all_btn = ttk.Button(
            self.header, text="", image=pixel_icon(self.root, "collapse"), style="Window.TButton",
            command=self.owner.collapse_all_discoveries,
        )
        self.collapse_all_btn._companion_icon_name = "collapse"
        attach_tooltip(self.collapse_all_btn, "Collapse all expanded scout cards")

        # Bottom WoW difficulty color legend + level filter toggle
        self.footer_bar = self.tk.Frame(
            self.body, bg=colors.BACKGROUND, padx=8, pady=4,
            highlightthickness=1, highlightbackground=colors.EDGE,
        )
        self.footer_bar.pack(side="bottom", fill="x")
        self._legend_frame = self.tk.Frame(self.footer_bar, bg=colors.BACKGROUND)
        self._legend_frame.pack(side="left", fill="x", expand=True)
        self._legend_labels = []
        self._build_legend()
        self.filter_btn = ttk.Button(
            self.footer_bar, text="Hide red", style="Agent.TButton",
            command=lambda: self.owner.set_scouts_hide_red(not self.engine.scouts_hide_red),
        )
        self.filter_btn.pack(side="right", padx=(4, 0))
        attach_tooltip(self.filter_btn, "Toggle hiding out-of-range (red) scouts (+5 levels above you)")

        # Full-height scrollable card area (no 260px cap!)
        self.scroll_host = self.tk.Frame(self.body, bg=colors.PANEL, padx=6, pady=4)
        self.scroll_host.pack(fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(self.scroll_host, orient="vertical")
        self.canvas = self.tk.Canvas(
            self.scroll_host, bg=colors.PANEL, bd=0, highlightthickness=0,
            yscrollcommand=self.scrollbar.set,
        )
        self.scrollbar.configure(command=self.canvas.yview)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = self.tk.Frame(self.canvas, bg=colors.PANEL)
        self.window_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", self._on_canvas_configure, add="+")
        self.inner.bind("<Configure>", lambda _e: self.sync_scrollregion(), add="+")
        self.canvas.bind("<MouseWheel>", self._on_mousewheel, add="+")
        self.inner.bind("<MouseWheel>", self._on_mousewheel, add="+")

        self.body._companion_theme_refresh = self.refresh_theme
        self.chrome.apply_native()
        self.opacity = WindowOpacity(self.root, lambda: self.manager.display_settings)

    @property
    def minimum(self):
        return SCOUTS_MINIMUM

    def _initial_bounds(self):
        scale = display_scale(self.manager.root)
        saved = self.engine.config.get("scouts_bounds")
        if isinstance(saved, dict):
            return window_bounds(scale_bounds(saved, scale), self.manager.areas, SCOUTS_MINIMUM)
        wb = self.owner.capture_bounds()
        w = max(SCOUTS_MINIMUM[0], int(round(SCOUTS_DEFAULT_SIZE[0] * scale)))
        h = max(SCOUTS_MINIMUM[1], min(wb["height"], int(round(SCOUTS_DEFAULT_SIZE[1] * scale))))
        gap = max(8, int(round(10 * scale)))
        cx = wb["x"] + wb["width"] // 2
        cy = wb["y"] + wb["height"] // 2
        area = next(
            (a for a in self.manager.areas if a[0] <= cx < a[2] and a[1] <= cy < a[3]),
            self.manager.areas[0],
        )
        right_x = wb["x"] + wb["width"] + gap
        if right_x + w <= area[2]:
            x = right_x
        else:
            x = wb["x"] - w - gap
        return window_bounds({"x": x, "y": wb["y"], "width": w, "height": h}, self.manager.areas, SCOUTS_MINIMUM)

    def _build_legend(self):
        for lbl in self._legend_labels:
            lbl.destroy()
        self._legend_labels = []
        colors = palette(self.root)
        modern = is_modern(self.root)
        self._legend_frame.configure(bg=colors.BACKGROUND)
        for tier, label in (("green", "Easy"), ("yellow", "On-lvl"), ("orange", "Tough"), ("red", "Hard")):
            fg = difficulty_color(tier, modern=modern) or colors.MUTED
            lbl = self.tk.Label(
                self._legend_frame, text=f"● {label}", bg=colors.BACKGROUND, fg=fg,
                font=ui_font(8), padx=3,
            )
            lbl.pack(side="left")
            self._legend_labels.append(lbl)

    def _on_canvas_configure(self, event):
        if self.closed:
            return
        width = max(1, event.width)
        self.canvas.itemconfigure(self.window_id, width=width)
        self.owner._reflow_discovery_cards(width)
        self.sync_scrollregion()

    def _on_mousewheel(self, event):
        if self.closed or not self.owner._discovery_widgets:
            return
        if self.inner.winfo_reqheight() <= max(1, self.canvas.winfo_height()):
            return
        delta = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(delta, "units")
        return "break"

    def sync_scrollregion(self):
        if self.closed or not self.canvas.winfo_exists():
            return
        content_h = max(1, self.inner.winfo_reqheight())
        view_h = max(1, self.canvas.winfo_height())
        scroll_w = max(1, self.canvas.winfo_width(), self.inner.winfo_reqwidth())
        self.canvas.configure(scrollregion=(0, 0, scroll_w, content_h))
        if content_h > view_h:
            if not self.scrollbar.winfo_manager():
                self.scrollbar.pack(side="right", fill="y", before=self.canvas)
        elif self.scrollbar.winfo_manager():
            self.scrollbar.pack_forget()

    def _place(self):
        b = self.bounds
        geom = f"{b['width']}x{b['height']}+{b['x']}+{b['y']}"
        if hasattr(self, "chrome"):
            self.chrome.place(geom)
        else:
            self.root.geometry(geom)

    def _configure(self, event):
        if event.widget is not self.root or self.closed:
            return
        if self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.capture_bounds()
            self.manager.schedule_save()

    def capture_bounds(self):
        if not self.closed and self.root.winfo_exists() and self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.bounds = {
                "width": self.root.winfo_width(), "height": self.root.winfo_height(),
                "x": self.root.winfo_x(), "y": self.root.winfo_y(),
            }
        return dict(self.bounds)

    def set_topmost(self, val):
        if not self.closed and self.root.winfo_exists():
            self.root.attributes("-topmost", bool(val))

    def show(self):
        if self.closed:
            return
        self.manager.areas = display_workareas(self.manager.root)
        self.bounds = window_bounds(self.capture_bounds(), self.manager.areas, SCOUTS_MINIMUM)
        self.root.deiconify()
        self._place()
        self.root.lift()
        self.opacity.apply()
        self.visible = True
        self.owner._sync_scouts_toolbar()
        self.owner._render_discoveries(preserve_scroll=True)

    def hide(self):
        if self.closed:
            return
        self.capture_bounds()
        self.root.withdraw()
        self.visible = False
        self.owner._sync_scouts_toolbar()
        self.manager.schedule_save()

    def refresh_theme(self):
        if self.closed or not self.root.winfo_exists():
            return
        colors = palette(self.root)
        fonts = self.owner._card_fonts()
        self.root.configure(bg=colors.BACKGROUND)
        self.body.configure(bg=colors.PANEL)
        self.header.configure(bg=colors.BACKGROUND)
        self.header_label.configure(bg=colors.BACKGROUND, fg=colors.ACCENT, font=fonts["header"])
        self.footer_bar.configure(bg=colors.BACKGROUND, highlightbackground=colors.EDGE)
        self.scroll_host.configure(bg=colors.PANEL)
        self.canvas.configure(bg=colors.PANEL)
        self.inner.configure(bg=colors.PANEL)
        for btn in (self.dock_btn, self.clear_unpinned_btn, self.copy_pinned_pins_btn, self.collapse_all_btn):
            if hasattr(btn, "_companion_icon_name"):
                btn.configure(image=pixel_icon(self.root, btn._companion_icon_name))
        self._build_legend()
        if self.owner.engine.scouts_detached:
            self.owner._render_discoveries(preserve_scroll=True)

    def close(self):
        if self.closed:
            return
        self.capture_bounds()
        self.closed = True
        self.visible = False
        self.opacity.close()
        if self.root.winfo_exists():
            self.root.destroy()


class ActiveCompanionWindow:
    """Single compact always-on-top chat window wired directly to the ActiveCompanionEngine."""

    def __init__(self, manager, engine, *, run_kickoff=True):
        from tkinter import ttk

        self.manager = manager
        self.engine = engine
        self.tk = manager.tk
        self.id = engine.meta["id"]
        self.kind = "active_companion"
        self.display = None
        self.display_area = None
        self.card = None
        self.closed = False
        self._mask_dialog = None
        self._sessions_dialog = None
        self._review_dialog = None
        self._confirm_dialog = None
        self._api_access_dialog = None
        self._legacy_gate_dialog = None
        self._after_id = None
        self._last_visual_tick_at = 0.0
        self._last_snapshot_poll_at = 0.0
        self._last_nearby_check_at = 0.0
        self._last_manual_scout_at = 0.0
        self._last_manual_snap_at = 0.0
        self._discovery_widgets = []
        self._discovery_widget_map = {}
        self._discovery_order = []
        self._discovery_proximity = {}
        self._discovery_difficulty = {}
        self._hidden_red_count = 0
        self._red_total_count = 0
        self._last_proximity_key = None
        self._discovery_body_labels = []
        self._discovery_expanded_title_labels = []
        self._discovery_title_labels = []
        self._expanded_discoveries = set()
        self._scouts_collapsed = False
        self._scouts_force_visible = False
        self._last_active_subagents = 0
        self._scouts_window = None
        self._scouts_was_visible = False
        self._scouts_red_footer = None
        self._scouts_busy_row = None
        self._clarify_widget = None
        self._clarify_question = None
        self._reply_messages = []
        self._reply_voice_flags = []
        self._reply_folds = []
        self._reply_fold_map = {}
        self._reply_fold_counter = 0
        self._latest_reply_fold_id = None
        self._turn_cards = []
        self._turn_card_map = {}
        self._turn_card_counter = 0
        self._active_turn_card = None
        self._cmd_buttons = []
        self._ribbon_expanded = False
        self._held_enter = False
        self._main_busy = False
        self._busy_started = None
        self._busy_base = ""
        self._busy_shown = ""
        self._busy_foreign = None
        self._busy_resume_at = 0.0
        self.unread = reply_status.Unread()
        self._retry_text = ""
        self._failed_turn = None
        self._retry_dest_confirm_pending = False
        self._refused_sends = []
        self._draft_revision = 0
        self._last_editor_text = ""
        self._mask_notice_shown = False
        self._pending_image_unsupported = None
        self._snap_capturing = False
        self._live_voice_dialog = None
        self._last_voice_poll_at = 0.0
        self._history = composer_state.History([])
        self._history_shown = None
        self._draft_saved = (None, "")
        self._draft_after = None
        self.starter_bar = None
        self._starters_shown = []
        self._ai_setup_dismissed = False
        self._coach_step_id = None
        self._transcript_stick_bottom = True
        self._transcript_auto_scrolling = False
        self._transcript_preserving_scroll = False
        self._scroll_bottom_after_id = None
        self._scroll_bottom_retries = 0
        self._scroll_bottom_settled_yview = None
        self._transcript_last_top_index = "1.0"

        # Saved bounds are in 100%-display pixels; a scaled display places them at its own scale.
        self.bounds = window_bounds(
            scale_bounds(engine.config.get("bounds") or ACTIVE_DEFAULT_BOUNDS, display_scale(manager.root)),
            manager.areas, ACTIVE_MINIMUM,
        )
        self.caption = f"WoW Companion · {engine.meta['name']}"

        tk = manager.tk
        self.root = tk.Toplevel(manager.root)
        self.root._companion_manager = manager
        self.root.withdraw()
        colors = palette(self.root)
        self.root.configure(bg=colors.BACKGROUND)
        self.root.minsize(*ACTIVE_MINIMUM)
        self.topmost = tk.BooleanVar(master=self.root, value=engine.config.get("topmost", True))
        self.simple_mode_var = tk.BooleanVar(master=self.root, value=engine.simple_mode)
        self.simple_thinking_var = tk.StringVar(master=self.root, value=engine.simple_thinking)
        self.ai_level_var = tk.StringVar(master=self.root, value=engine.current_ai_level())
        self.advanced_mode_var = tk.BooleanVar(master=self.root, value=engine.advanced_mode)
        self.show_tooltips_var = tk.BooleanVar(master=self.root, value=engine.show_tooltips)
        self.preset_var = tk.StringVar(master=self.root, value=engine.config.get("preset", "balanced"))
        self.edition_var = tk.StringVar(master=self.root, value=wtf.edition_label(engine.narrative.data["edition"]))
        self.waypoint_mode_var = tk.StringVar(master=self.root, value=engine.config.get("waypoint_mode", "wpin"))
        self.combat_log_var = tk.BooleanVar(master=self.root, value=engine.config.get("combat_log_enabled", False))
        self.scouts_detached_var = tk.BooleanVar(master=self.root, value=engine.scouts_detached)
        self.scouts_hide_red_var = tk.BooleanVar(master=self.root, value=engine.scouts_hide_red)
        self.snap_on_send_var = tk.BooleanVar(master=self.root, value=engine.snap_on_send)
        set_tooltips_enabled(self.root, engine.show_tooltips)
        self.root.attributes("-topmost", self.topmost.get())
        self.root.protocol("WM_DELETE_WINDOW", lambda: manager.close_window(self))
        self.root.bind("<Configure>", self._configure, add="+")
        self.root.bind("<Control-f>", lambda _e: self.show_find(), add="+")
        self.root.bind("<Alt-m>", lambda _e: (self.toggle_last_reply_detail(), "break")[1], add="+")
        for sequence in PALETTE_KEYS:
            self.root.bind(sequence, self._on_palette_shortcut, add="+")
        # Looking at the window is what clears the unread cue; the cue itself never asks for focus.
        self.root.bind("<FocusIn>", self._on_focus_in, add="+")
        self._place()

        self.chrome = WindowFrame(
            self.root, title=self.caption, close=lambda: manager.close_window(self), minimum=ACTIVE_MINIMUM,
        )
        self.root.title(self.caption)
        surface = self.chrome.content

        # Top control bar: Observer status pill | Start/Pause | [Mask in Advanced] | Settings ⚙
        bar = self.toolbar = tk.Frame(surface, bg=colors.BACKGROUND, padx=8, pady=5)
        bar.pack(fill="x")
        self.observer_status_var = tk.StringVar(master=self.root, value="⏸ Paused · Ready to watch")
        self.observer_status_label = tk.Label(
            bar, textvariable=self.observer_status_var, bg=colors.BACKGROUND, fg=colors.ACCENT,
            font=ui_font(8, "bold"), anchor="w",
        )
        self.observer_status_label.pack(side="left", fill="x", expand=True)
        attach_tooltip(
            self.observer_status_label,
            lambda: (
                "Watching your WoW window periodically for zone and quest updates."
                if self.engine.armed
                else "Observer is paused. Click Start Observing to track your zone and nearby finds."
            ),
        )

        self.options_button = ttk.Menubutton(
            bar, text="Settings", image=settings_icon(self.root), style="Settings.TMenubutton",
        )
        self.options_button.pack(side="right", padx=(4, 0))
        attach_tooltip(self.options_button, "Open Settings (WoW setup, AI access, mode, appearance)")

        # Simple Chat top bar (shown ONLY in Simple chat mode: Quick / Medium / Thinking + New chat)
        self.simple_bar = tk.Frame(bar, bg=colors.BACKGROUND)
        self._thinking_buttons = {}
        _thinking_tips = {
            "quick": "Fast, short answers (lightweight model, no web search)",
            "medium": "Balanced everyday WoW answers with web search",
            "thinking": "Deeper reasoning for builds, mechanics, and tradeoffs",
        }
        for level in SIMPLE_THINKING_LEVELS:
            btn = ttk.Button(
                self.simple_bar,
                text=SIMPLE_THINKING_LABELS[level],
                style="Primary.TButton" if level == engine.simple_thinking else "Agent.TButton",
                command=lambda lvl=level: self.set_simple_thinking(lvl),
            )
            btn.pack(side="left", padx=(0, 4))
            attach_tooltip(btn, _thinking_tips[level])
            self._thinking_buttons[level] = btn
        self.simple_new_chat_button = ttk.Button(
            self.simple_bar, text="New chat", style="Agent.TButton", command=self.start_fresh_simple_chat,
        )
        self.simple_new_chat_button.pack(side="left", padx=(6, 0))
        attach_tooltip(self.simple_new_chat_button, "Start a brand new clean chat session")
        self.simple_commands_button = ttk.Button(
            self.simple_bar, text="Commands", style="Agent.TButton",
            command=lambda: self.manager.show_command_library(self),
        )
        self.simple_commands_button.pack(side="left", padx=(4, 0))
        attach_tooltip(self.simple_commands_button, "Open WoW /console & slash command library")

        self.mask_button = ttk.Button(bar, text="Mask", style="Agent.TButton", command=self.show_privacy_masks)
        attach_tooltip(self.mask_button, "Draw dark privacy masks over chat or whispers before saving frames")
        self.observe_button = ttk.Button(
            bar, text="Start Observing", style="Primary.TButton", command=self.toggle_observing,
        )
        self.observe_button.pack(side="right", padx=(4, 0))
        attach_tooltip(
            self.observe_button,
            lambda: (
                "Pause automatic visual tracking and nearby scouting"
                if self.engine.armed
                else "Start watching WoW periodically to surface nearby finds"
            ),
        )

        # Quick-Action Bar: FlowRow keeps buttons whole even at minimum width & 150% text
        self.action_bar = tk.Frame(surface, bg=colors.BACKGROUND, padx=8, pady=2)
        self.action_bar.pack(fill="x")
        self._action_flow = self.action_bar._companion_flow = FlowRow(self.action_bar, gap=4, line_gap=3)
        self.next_button = ttk.Button(
            self.action_bar, text="What next?", style="Primary.TButton", command=lambda: self.play.toggle("next"),
        )
        self.prep_button = ttk.Button(
            self.action_bar, text="Dungeon prep", style="Agent.TButton", command=lambda: self.play.toggle("dungeon"),
        )
        self._action_flow.add(self.next_button)
        self._action_flow.add(self.prep_button)
        attach_tooltip(self.next_button, "Pick one relaxed quest from your saved log. Opens locally.")
        attach_tooltip(self.prep_button, "Pick a dungeon or boss and your role before asking for a short briefing.")
        self.scouts_toggle_button = ttk.Button(
            self.action_bar, text="Scouts", style="Agent.TButton", command=self.toggle_scouts_panel,
        )
        self._action_flow.add(self.scouts_toggle_button)
        attach_tooltip(
            self.scouts_toggle_button,
            lambda: (
                "Show or hide the separate Scouts window"
                if self.engine.scouts_detached
                else "Show or hide Scouts (use the Pop out button inside Scouts for a separate window)"
            ),
        )
        self.scout_now_button = ttk.Button(
            self.action_bar, text="Scout", style="Agent.TButton", command=self.scout_nearby_now,
        )
        self._action_flow.add(self.scout_now_button, visible=engine.advanced_mode)
        attach_tooltip(self.scout_now_button, "Run nearby zone scouts right now")
        self.commands_button = ttk.Button(
            self.action_bar, text="Commands", style="Agent.TButton",
            command=lambda: self.manager.show_command_library(self),
        )
        self._action_flow.add(self.commands_button)
        attach_tooltip(self.commands_button, "Open the WoW /console & slash command library")
        self.sync_button = ttk.Button(
            self.action_bar, text="Sync", style="Agent.TButton", command=self.refresh_snapshot_now,
        )
        self._action_flow.add(self.sync_button)
        attach_tooltip(self.sync_button, "Refresh your local WoW SavedVariables snapshot now")
        self.gear_button = ttk.Button(
            self.action_bar, text="Gear", style="Agent.TButton", command=lambda: self.view.show_live_gear(),
        )
        self._action_flow.add(self.gear_button)
        attach_tooltip(self.gear_button, "Live gear compare (Ctrl+Alt+F9)")

        # Dynamic mode-aware Settings menu (child submenus created once and reused across rebuilds)
        self.options_menu = themed_menu(self.options_button)
        self._settings_groups = {
            name: themed_menu(self.options_menu)
            for name in ("Game & setup", "Voice & gear", "Scouts & privacy", "Appearance", "Modes & help")
        }
        self.options_button.configure(menu=self.options_menu)
        self.preset_menu = themed_menu(self.options_menu)
        for key, info in PRESETS.items():
            self.preset_menu.add_radiobutton(
                label=info["label"], variable=self.preset_var, value=key,
                command=lambda k=key: self.set_preset(k),
            )
        self.edition_menu = themed_menu(self.options_menu)
        for label, flavor in FLAVORS.items():
            self.edition_menu.add_radiobutton(
                label=label, variable=self.edition_var, value=label,
                command=lambda f=flavor: self.set_edition(f),
            )
        self.ai_level_menu_settings = themed_menu(self.options_menu)
        for lvl in AI_LEVELS:
            self.ai_level_menu_settings.add_radiobutton(
                label=f"{AI_LEVEL_LABELS[lvl]} AI", variable=self.ai_level_var, value=lvl,
                command=lambda k=lvl: self.set_ai_level(k),
            )
        self.waypoint_menu = themed_menu(self.options_menu)
        for mode_key, mode_label in WAYPOINT_MODE_LABELS.items():
            self.waypoint_menu.add_radiobutton(
                label=mode_label, variable=self.waypoint_mode_var, value=mode_key,
                command=lambda m=mode_key: self.set_waypoint_mode(m),
            )
        self._rebuild_options_menu(refresh=False)

        # Active mode badges & notice strip
        self.mode_bar = tk.Frame(surface, bg=colors.BACKGROUND, padx=8, pady=2)
        self._mode_badges = []
        self.notice = tk.StringVar(master=self.root, value="")
        self._system_notice = ""
        self._user_notice = ""
        self.notice_label = tk.Label(
            surface, textvariable=self.notice, bg=colors.BACKGROUND, fg=colors.MUTED,
            anchor="w", justify="left", padx=8, pady=2, wraplength=scaled_px(420), font=ui_font(8),
        )

        self.body = tk.Frame(surface, bg=colors.PANEL)
        self.body.pack(fill="both", expand=True)
        self.play = PlayPanel(self)

        # 1-line collapsible Context Ribbon (merged NarrativeState)
        self.ribbon_frame = tk.Frame(
            self.body, bg=colors.PANEL, padx=8, pady=4,
            highlightthickness=1, highlightbackground=colors.EDGE,
        )
        self.ribbon_frame.pack(fill="x", padx=6, pady=(4, 2))
        self.ribbon_var = tk.StringVar(master=self.root, value=engine.narrative.context_ribbon_text())
        self.ribbon_label = tk.Label(
            self.ribbon_frame, textvariable=self.ribbon_var, bg=colors.PANEL, fg=colors.TEXT,
            font=ui_font(8), anchor="w", justify="left", wraplength=scaled_px(540), cursor="hand2",
        )
        self.ribbon_label.pack(fill="x")
        self.ribbon_label.bind("<Button-1>", lambda _e: self.toggle_ribbon_detail())
        attach_tooltip(self.ribbon_label, "Click to expand or hide live activity details")
        self.ribbon_detail_var = tk.StringVar(master=self.root, value="")
        self.ribbon_detail_label = tk.Label(
            self.ribbon_frame, textvariable=self.ribbon_detail_var, bg=colors.PANEL, fg=colors.MUTED,
            font=ui_font(8), anchor="w", justify="left", wraplength=scaled_px(540),
        )

        # Inline Smart Focus Coach strip (hidden when tooltips are off, in Advanced mode, or once done)
        self._coach_step_id = None
        self._coach_frame = tk.Frame(
            self.body, bg=colors.TITLE, padx=8, pady=5,
            highlightthickness=1, highlightbackground=colors.ACCENT,
        )
        self._coach_title_var = tk.StringVar(master=self.root, value="")
        self._coach_title_label = tk.Label(
            self._coach_frame, textvariable=self._coach_title_var, bg=colors.TITLE, fg=colors.ACCENT,
            font=ui_font(8, "bold"), anchor="w", justify="left", wraplength=scaled_px(340),
        )
        self._coach_title_label.pack(fill="x")
        self._coach_body_var = tk.StringVar(master=self.root, value="")
        self._coach_body_label = tk.Label(
            self._coach_frame, textvariable=self._coach_body_var, bg=colors.TITLE, fg=colors.TEXT,
            font=ui_font(8), anchor="w", justify="left", wraplength=scaled_px(340),
        )
        self._coach_body_label.pack(fill="x", pady=(1, 4))
        self._coach_btn_row = tk.Frame(self._coach_frame, bg=colors.TITLE)
        self._coach_btn_row.pack(fill="x")
        self._coach_action_btn = ttk.Button(
            self._coach_btn_row, text="Continue", style="Primary.TButton", command=self._run_coach_action,
        )
        self._coach_action_btn.pack(side="left", padx=(0, 4))
        self._coach_skip_btn = ttk.Button(
            self._coach_btn_row, text="Skip", style="Agent.TButton", command=self._skip_coach_step,
        )
        self._coach_skip_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self._coach_skip_btn, "Skip this Smart Focus step")
        self._coach_hide_btn = ttk.Button(
            self._coach_btn_row, text="Hide tips", style="Agent.TButton",
            command=lambda: self.set_tooltips_enabled(False),
        )
        self._coach_hide_btn.pack(side="right")
        attach_tooltip(self._coach_hide_btn, "Turn off hover tooltips and guided tips (re-enable in Settings)")

        # Proactive Clarifying Question + collapsible, height-capped, scrollable Scout drawer
        self.cards_frame = tk.Frame(self.body, bg=colors.PANEL, padx=6)
        self.clarify_host = tk.Frame(self.cards_frame, bg=colors.PANEL)
        self._scouts_section = tk.Frame(
            self.cards_frame, bg=colors.PANEL, highlightthickness=1, highlightbackground=colors.EDGE,
        )
        self._cards_header = tk.Frame(self._scouts_section, bg=colors.PANEL, padx=6, pady=3)
        self._cards_header.pack(fill="x")
        self._cards_header_var = tk.StringVar(master=self.root, value="▾ Scouts (0)")
        self._cards_header_label = tk.Label(
            self._cards_header, textvariable=self._cards_header_var, bg=colors.PANEL, fg=colors.ACCENT,
            font=ui_font(10, "bold"), anchor="w", cursor="hand2",
        )
        self._cards_header_label.pack(side="left", fill="x", expand=True)
        self._cards_header_label.bind("<Button-1>", lambda _e: self.toggle_scouts_drawer())
        self._cards_header.bind("<Button-1>", lambda _e: self.toggle_scouts_drawer())
        attach_tooltip(self._cards_header_label, "Click to collapse or expand Scouts (closest finds highlight first)")
        self._popout_scouts_btn = ttk.Button(
            self._cards_header, text="", image=pixel_icon(self.root, "popout"), style="Window.TButton",
            command=lambda: self.set_scouts_detached(True),
        )
        self._popout_scouts_btn._companion_icon_name = "popout"
        self._popout_scouts_btn.pack(side="right", padx=(3, 0))
        attach_tooltip(self._popout_scouts_btn, "Open Scouts in a separate window")
        self._clear_unpinned_btn = ttk.Button(
            self._cards_header, text="", image=pixel_icon(self.root, "trash"), style="Window.TButton",
            command=self.clear_unpinned_discoveries,
        )
        self._clear_unpinned_btn._companion_icon_name = "trash"
        attach_tooltip(self._clear_unpinned_btn, "Clear unpinned scouts (keeps ★ starred)")
        self._copy_pinned_pins_btn = ttk.Button(
            self._cards_header, text="", image=pixel_icon(self.root, "pin"), style="Window.TButton",
            command=self.copy_pinned_waypoints,
        )
        self._copy_pinned_pins_btn._companion_icon_name = "pin"
        attach_tooltip(self._copy_pinned_pins_btn, lambda: f"Copy starred {self._waypoint_slash()} map pins")
        self._collapse_all_btn = ttk.Button(
            self._cards_header, text="", image=pixel_icon(self.root, "collapse"), style="Window.TButton",
            command=self.collapse_all_discoveries,
        )
        self._collapse_all_btn._companion_icon_name = "collapse"
        attach_tooltip(self._collapse_all_btn, "Collapse all expanded scout cards")
        self._cards_scroll_host = tk.Frame(self._scouts_section, bg=colors.PANEL, padx=4)
        self._cards_scroll_host.pack(fill="x", pady=(0, 4))
        self._cards_scrollbar = ttk.Scrollbar(self._cards_scroll_host, orient="vertical")
        self._cards_canvas = tk.Canvas(
            self._cards_scroll_host, bg=colors.PANEL, bd=0, highlightthickness=0, height=1,
            yscrollcommand=self._cards_scrollbar.set,
        )
        self._cards_scrollbar.configure(command=self._cards_canvas.yview)
        self._cards_canvas.pack(side="left", fill="both", expand=True)
        self._cards_inner = tk.Frame(self._cards_canvas, bg=colors.PANEL)
        self._cards_window_id = self._cards_canvas.create_window((0, 0), window=self._cards_inner, anchor="nw")
        self._cards_canvas.bind("<Configure>", self._on_cards_canvas_configure, add="+")
        self._cards_inner.bind("<Configure>", lambda _e: self._sync_cards_viewport_height(), add="+")
        self._cards_canvas.bind("<MouseWheel>", self._on_cards_mousewheel, add="+")
        self._cards_inner.bind("<MouseWheel>", self._on_cards_mousewheel, add="+")
        self.body.bind("<Configure>", lambda _e: self._sync_cards_viewport_height(), add="+")

        # Main Chat host
        self.chat_host = tk.Frame(self.body, bg=colors.PANEL, padx=6, pady=2)
        self.chat_host.pack(fill="both", expand=True)

        # Inline Ctrl+F find bar (hidden by default)
        self._find_bar = tk.Frame(self.chat_host, bg=colors.PANEL)
        self.find_query = tk.StringVar(master=self.root)
        self.find_entry = ttk.Entry(self._find_bar, textvariable=self.find_query, width=22)
        self.find_entry.pack(side="left", fill="x", expand=True)
        self.find_query.trace_add("write", lambda *_: self._update_find())
        self.find_entry.bind("<Escape>", lambda _e: self.hide_find())
        ttk.Button(self._find_bar, text="×", style="Window.TButton", command=self.hide_find).pack(side="right", padx=(4, 0))

        # Status footer & composer packed side="bottom" first so Send is ALWAYS visible at minimum window size!
        self._status_bar = tk.Frame(self.chat_host, bg=colors.PANEL)
        self._status_bar.pack(side="bottom", fill="x", pady=(0, 2))
        self.ai_level_menu = themed_menu(self._status_bar)
        self.ai_level_button = ttk.Menubutton(
            self._status_bar, text="AI: Balanced ▾", style="Settings.TMenubutton", menu=self.ai_level_menu,
        )
        self.ai_level_button.pack(side="right", padx=(6, 0))
        attach_tooltip(self.ai_level_button, self._ai_level_tooltip)
        self.status = tk.StringVar(master=self.root, value=self._ready_status_text())
        self.status_label = tk.Label(
            self._status_bar, textvariable=self.status, bg=colors.PANEL, fg=colors.MUTED,
            font=ui_font(8), anchor="w", justify="left", wraplength=scaled_px(360),
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        self._status_bar.bind("<Configure>", self._on_status_bar_configure, add="+")
        self._sync_ai_level_ui()

        comp = self._composer = tk.Frame(self.chat_host, bg=colors.PANEL, pady=4)
        comp.pack(side="bottom", fill="x")
        self.editor = tk.Text(
            comp, height=3, width=1, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, padx=6, pady=4, undo=True,
        )
        self.editor.pack(side="left", fill="both", expand=True)
        self.editor.bind("<Return>", self._on_enter)
        self.editor.bind("<KeyRelease-Return>", self._on_release_enter)
        self.editor.bind("<Shift-Return>", lambda _e: None)
        self.editor.bind("<KeyRelease>", lambda _e: self._resize_editor())
        # Up and Down recall earlier questions only from an empty box (see _on_history_up); with a
        # modifier held they keep their usual meaning (extend the selection, jump a paragraph).
        self.editor.bind("<Up>", self._on_history_up)
        self.editor.bind("<Down>", self._on_history_down)
        self.editor.bind("<Escape>", self._on_history_escape)
        for modifier in ("Shift", "Control", "Alt"):
            for key in ("Up", "Down"):
                self.editor.bind(f"<{modifier}-{key}>", lambda _e: None)

        btn_col = tk.Frame(comp, bg=colors.PANEL)
        btn_col.pack(side="right", anchor="s", padx=(6, 0))
        self.send_button = ttk.Button(btn_col, text="Send ↵", style="Primary.TButton", command=self.send_composer)
        self.send_button.pack(side="top", fill="x")
        attach_tooltip(self.send_button, "Send your question (Enter sends, Shift+Enter adds a new line)")
        self.snap_button = ttk.Button(btn_col, text="Snap", style="Agent.TButton", command=self.snap_once)
        self.snap_button.pack(side="top", fill="x", pady=(3, 0))
        attach_tooltip(
            self.snap_button,
            "Capture one privacy-masked WoW screenshot locally for your next question (nothing is sent yet)",
        )

        # Compact Snap-on-send & staged-screenshot strip directly above the composer
        self.snap_strip = tk.Frame(self.chat_host, bg=colors.PANEL, padx=0, pady=1)
        self.snap_strip.pack(side="bottom", fill="x", after=self._composer)
        self._snap_controls_row = tk.Frame(self.snap_strip, bg=colors.PANEL)
        self._snap_controls_row.pack(fill="x")
        self._snap_controls_flow = self._snap_controls_row._companion_flow = FlowRow(
            self._snap_controls_row, gap=4, line_gap=2,
        )
        self.snap_on_send_check = ttk.Checkbutton(
            self._snap_controls_row,
            text="Snap on send",
            variable=self.snap_on_send_var,
            command=self.toggle_snap_on_send,
        )
        self._snap_controls_flow.add(self.snap_on_send_check)
        attach_tooltip(
            self.snap_on_send_check,
            "Automatically capture one fresh privacy-masked WoW screenshot when sending a typed chat question",
        )
        self.snap_chip_label = tk.Label(
            self._snap_controls_row,
            text="HUD snap ready",
            bg=colors.TITLE,
            fg=colors.ACCENT,
            font=ui_font(8, "bold"),
            padx=5,
            pady=1,
        )
        self._snap_controls_flow.add(self.snap_chip_label, visible=False)
        self.quick_take_button = ttk.Button(
            self._snap_controls_row,
            text="Quick take",
            style="Agent.TButton",
            command=self.run_quick_take,
        )
        self._snap_controls_flow.add(self.quick_take_button, visible=False)
        attach_tooltip(
            self.quick_take_button,
            lambda: f"Quick take → {self.engine.destination_snapshot().vision_label} (updates HUD summary only; no scouts)",
        )
        self.snap_clear_button = ttk.Button(
            self._snap_controls_row,
            text="×",
            style="Window.TButton",
            command=self.clear_staged_snap,
        )
        self._snap_controls_flow.add(self.snap_clear_button, visible=False)
        attach_tooltip(self.snap_clear_button, "Discard the staged screenshot")

        self.snap_dest_var = tk.StringVar(master=self.root, value="")
        self.snap_dest_label = tk.Label(
            self.snap_strip,
            textvariable=self.snap_dest_var,
            bg=colors.PANEL,
            fg=colors.MUTED,
            font=ui_font(8),
            anchor="w",
            justify="left",
            wraplength=scaled_px(380),
        )
        attach_tooltip(self.snap_dest_label, lambda: self.engine.lookup_preview(self.editor.get("1.0", "end-1c")))
        self.voice_dest_var = tk.StringVar(master=self.root, value="")
        self.voice_dest_label = tk.Label(
            self.snap_strip,
            textvariable=self.voice_dest_var,
            bg=colors.PANEL,
            fg=colors.MUTED,
            font=ui_font(8),
            anchor="w",
            justify="left",
            wraplength=scaled_px(380),
        )

        # Inline Live Voice strip (shown above snap_strip ONLY while listening or transcript non-empty)
        self.live_voice_strip = tk.Frame(
            self.chat_host, bg=colors.TITLE, padx=6, pady=2,
            highlightthickness=1, highlightbackground=colors.EDGE,
        )
        self.voice_strip_status_var = tk.StringVar(master=self.root, value="Mic ○ · Discord ○")
        self.voice_device_var = self.voice_strip_status_var
        self.voice_strip_status_label = tk.Label(
            self.live_voice_strip,
            textvariable=self.voice_strip_status_var,
            bg=colors.TITLE,
            fg=colors.ACCENT,
            font=ui_font(8, "bold"),
            anchor="w",
            justify="left",
            wraplength=scaled_px(360),
        )
        self.voice_device_label = self.voice_strip_status_label
        self.voice_strip_status_label.pack(fill="x", pady=(0, 1))
        self._voice_controls_row = tk.Frame(self.live_voice_strip, bg=colors.TITLE)
        self._voice_controls_row.pack(fill="x")
        self._voice_strip_flow = self._voice_controls_row._companion_flow = FlowRow(
            self._voice_controls_row, gap=4, line_gap=2,
        )
        self.voice_answer60_btn = ttk.Button(
            self._voice_controls_row, text="Answer 60s", style="Primary.TButton", command=self.answer_last_60s,
        )
        self._voice_strip_flow.add(self.voice_answer60_btn)
        attach_tooltip(
            self.voice_answer60_btn,
            "Answer what was discussed in the last 60 seconds (requires Share voice with chat)",
        )
        self.voice_pause_btn = ttk.Button(
            self._voice_controls_row, text="Pause", style="Agent.TButton", command=self.toggle_voice_pause,
        )
        self._voice_strip_flow.add(self.voice_pause_btn)
        self.voice_clear_btn = ttk.Button(
            self._voice_controls_row, text="Clear", style="Agent.TButton", command=self.clear_live_voice,
        )
        self._voice_strip_flow.add(self.voice_clear_btn)
        self.voice_view_btn = ttk.Button(
            self._voice_controls_row, text="View…", style="Agent.TButton", command=self.show_live_voice,
        )
        self._voice_strip_flow.add(self.voice_view_btn)

        # Non-blocking inline bar when the current model/route cannot receive images
        self.image_unsupported_bar = tk.Frame(
            self.chat_host, bg=colors.TITLE, padx=6, pady=4,
            highlightthickness=1, highlightbackground=colors.ACCENT,
        )
        self._image_unsupported_var = tk.StringVar(master=self.root, value="")
        self._image_unsupported_label = tk.Label(
            self.image_unsupported_bar,
            textvariable=self._image_unsupported_var,
            bg=colors.TITLE,
            fg=colors.TEXT,
            font=ui_font(8),
            anchor="w",
            justify="left",
            wraplength=scaled_px(380),
        )
        self._image_unsupported_label.pack(fill="x", pady=(0, 3))
        self._image_unsupported_btn_row = tk.Frame(self.image_unsupported_bar, bg=colors.TITLE)
        self._image_unsupported_btn_row.pack(fill="x")
        self._image_unsupported_flow = self._image_unsupported_btn_row._companion_flow = FlowRow(
            self._image_unsupported_btn_row, gap=4, line_gap=2,
        )
        self.send_without_snap_button = ttk.Button(
            self._image_unsupported_btn_row,
            text="Send without screenshot",
            style="Primary.TButton",
            command=self._confirm_send_without_screenshot,
        )
        self._image_unsupported_flow.add(self.send_without_snap_button)
        self.fresh_thread_snap_button = ttk.Button(
            self._image_unsupported_btn_row,
            text="Start fresh thread with screenshot",
            style="Agent.TButton",
            command=self._confirm_send_fresh_thread,
        )
        self._image_unsupported_flow.add(self.fresh_thread_snap_button, visible=False)
        self.cancel_unsupported_button = ttk.Button(
            self._image_unsupported_btn_row,
            text="Cancel",
            style="Agent.TButton",
            command=self._hide_image_unsupported,
        )
        self._image_unsupported_flow.add(self.cancel_unsupported_button)

        # Shown above the snap strip only after a reply failed. Each click is one explicit resend.
        self.retry_bar = tk.Frame(self.chat_host, bg=colors.PANEL)
        self._retry_confirm_var = tk.StringVar(master=self.root, value="")
        self._retry_confirm_label = tk.Label(
            self.retry_bar,
            textvariable=self._retry_confirm_var,
            bg=colors.PANEL,
            fg=colors.ACCENT,
            font=ui_font(8),
            anchor="w",
            justify="left",
            wraplength=scaled_px(380),
        )
        self._retry_btn_row = tk.Frame(self.retry_bar, bg=colors.PANEL)
        self._retry_btn_row.pack(fill="x")
        self._retry_flow = self._retry_btn_row._companion_flow = FlowRow(self._retry_btn_row, gap=4, line_gap=2)
        self.retry_button = ttk.Button(
            self._retry_btn_row, text="Retry", style="Agent.TButton", command=self.retry_failed_turn,
        )
        self._retry_flow.add(self.retry_button)
        attach_tooltip(self.retry_button, "Ask the same question again (each click sends it once)")
        self.retry_confirm_button = ttk.Button(
            self._retry_btn_row,
            text="Send to new destination",
            style="Primary.TButton",
            command=lambda: self.retry_failed_turn(confirmed_destination=True),
        )
        self._retry_flow.add(self.retry_confirm_button, visible=False)
        self.edit_question_button = ttk.Button(
            self._retry_btn_row, text="Edit question", style="Agent.TButton", command=self.edit_failed_turn,
        )
        self._retry_flow.add(self.edit_question_button)
        attach_tooltip(self.edit_question_button, "Put the question back in the box so you can change it")

        self.busy_bar = BusyBar(self.chat_host, side="bottom", fill="x", pady=(2, 0))

        # Quick reply actions bar (Copy / Save note / More / 1-click /cmd copy)
        self.reply_bar = tk.Frame(self.chat_host, bg=colors.PANEL)
        self.copy_reply_btn = ttk.Button(self.reply_bar, text="Copy reply", style="Agent.TButton", command=self.copy_last_reply)
        self.copy_reply_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self.copy_reply_btn, "Copy the latest companion reply to your clipboard")
        self.save_note_btn = ttk.Button(self.reply_bar, text="Save note", style="Agent.TButton", command=self.save_last_reply_note)
        self.save_note_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self.save_note_btn, "Save the latest reply to your local session journal")
        self.more_reply_btn = ttk.Button(self.reply_bar, text="More", style="Agent.TButton", command=self.toggle_last_reply_detail)
        attach_tooltip(self.more_reply_btn, "Show or hide extra detail from the latest reply without another AI call (Alt+M)")
        self.collapse_turns_btn = ttk.Button(self.reply_bar, text="Collapse older", style="Agent.TButton", command=self.toggle_older_turns)
        attach_tooltip(self.collapse_turns_btn, "Collapse older chat turns down to 1-line headers (click any question to expand)")

        # Transcript Text widget (height=1, width=1 so it yields smoothly to bottom controls at min height)
        tframe = self._transcript_frame = tk.Frame(self.chat_host, bg=colors.PANEL)
        tframe.pack(fill="both", expand=True)
        self.transcript = tk.Text(
            tframe, height=1, width=1, wrap="word", state="disabled", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, padx=8, pady=6, exportselection=True, cursor="xterm",
            takefocus=True,
        )
        self.transcript._default_cursor = "xterm"
        self._wire_selectable_text(self.transcript)
        self.transcript.bind("<Return>", self._on_transcript_activate_fold, add="+")
        self.transcript.bind("<space>", self._on_transcript_activate_fold, add="+")
        self.transcript.bind("<Configure>", self._on_transcript_configure, add="+")
        self.transcript.bind("<MouseWheel>", self._on_transcript_mousewheel, add="+")
        self.transcript.bind("<Button-4>", self._on_transcript_wheel_up, add="+")
        self.transcript.bind("<Button-5>", self._on_transcript_wheel_down, add="+")
        self.transcript.bind("<KeyPress>", self._on_transcript_keypress, add="+")
        tscroll = self._transcript_scrollbar = ttk.Scrollbar(tframe, command=self._on_transcript_scrollbar)
        self.transcript.configure(yscrollcommand=self._on_transcript_yscroll)
        tscroll.pack(side="right", fill="y")
        self.transcript.pack(side="left", fill="both", expand=True)

        # Ctrl+K opens Quick actions. Bound on the text fields themselves and stopped there,
        # so the Text class binding (delete to the end of the line) never edits the draft.
        for widget in (self.editor, self.transcript, self.find_entry):
            for sequence in PALETTE_KEYS:
                widget.bind(sequence, self._on_palette_shortcut)

        self.view = ActiveCompanionView(self)
        self._apply_appearance()
        self.body._companion_theme_refresh = self._refresh_theme
        self._sync_mode_ui(rebuild_menu=False)
        self._render_session_history()
        self._draft_saved = (self._draft_key(), "")
        self._restore_draft()
        self._render_discoveries()
        self._render_coach()
        self._sync_observer_chrome()

        self.root.deiconify()
        self.chrome.apply_native()
        self.opacity = WindowOpacity(self.root, lambda: manager.display_settings)
        self.refresh_menu()
        if self.engine.scouts_detached and not self.engine.simple_mode:
            self._ensure_scouts_window(show=True)

        if run_kickoff and not self.engine.simple_mode and not self.engine.meta.get("transcript"):
            self.engine.run_kickoff()
            self._sync_starters()
        self._schedule_tick()

    @property
    def minimum(self):
        return ACTIVE_MINIMUM

    @property
    def hide_menu_index(self):
        end = self.options_menu.index("end")
        if end is not None:
            for idx in range(end + 1):
                if self.options_menu.type(idx) == "command":
                    if str(self.options_menu.entrycget(idx, "label")).startswith("Hide helper"):
                        return idx
        raise self.tk.TclError("Hide helper menu item not found")

    @property
    def restart_menu_index(self):
        return self.options_menu.index(RESTART_LABEL)

    def _ready_status_text(self):
        summary = self.engine.api_status_summary()
        if self.engine.simple_mode:
            lvl = SIMPLE_THINKING_LABELS.get(self.engine.simple_thinking, "Medium")
            return f"Ready · Simple chat · {lvl} · {summary}"
        if self.engine.advanced_mode:
            return f"Ready · {summary} · Enter sends · Shift+Enter newline"
        return f"Ready · {summary} · Ask anything"

    def _on_status_bar_configure(self, event=None):
        if self.closed or not self._status_bar.winfo_exists():
            return
        total = event.width if event is not None else self._status_bar.winfo_width()
        btn_w = self.ai_level_button.winfo_reqwidth() + 12
        self.status_label.configure(wraplength=max(100, total - btn_w))

    def _ai_level_tooltip(self):
        dest = self.engine.destination_snapshot()
        cur = self.engine.current_ai_level()
        label = AI_LEVEL_LABELS.get(cur, "Custom")
        eff = str(self.engine.config.get("main_effort") or "medium")
        research = f"\nResearch: {dest.researcher_label}" if dest.researcher_label else ""
        return (
            f"AI level: {label} · {dest.label} ({eff} effort){research}\n"
            "Click to switch Fast / Balanced / Smart or choose a custom model."
        )

    def _sync_ai_level_ui(self):
        if self.closed or not hasattr(self, "ai_level_button"):
            return
        cur = self.engine.current_ai_level()
        self.ai_level_var.set(cur)
        label = AI_LEVEL_LABELS.get(cur, "Custom")
        self.ai_level_button.configure(text=f"AI: {label} ▾")
        self.ai_level_menu.delete(0, "end")
        mode = self.engine.access_mode
        prov = str(self.engine.config.get("provider") or "claude")
        api_cfg = self.engine.api_config
        for lvl in AI_LEVELS:
            spec = ai_level_spec(lvl, access_mode=mode, provider=prov, api_config=api_cfg)
            m_name = spec["main_model"] if mode in ("sponsored", "byok") else (spec["model"] or "CLI default")
            self.ai_level_menu.add_radiobutton(
                label=f"{AI_LEVEL_LABELS[lvl]}  ({m_name} · {spec['main_effort']})",
                variable=self.ai_level_var,
                value=lvl,
                command=lambda k=lvl: self.set_ai_level(k),
            )
        self.ai_level_menu.add_separator()
        self.ai_level_menu.add_command(
            label="Choose model / AI access…",
            command=self.show_api_access,
        )

    def set_ai_level(self, level):
        key, _spec = self.engine.set_ai_level(level)
        self._sync_ai_level_ui()
        self._sync_observer_chrome()
        self._sync_snap_strip()
        if not self._main_busy:
            self.status.set(f"AI level: {AI_LEVEL_LABELS[key]} · {self.engine.api_status_summary()}")
        return key

    def _settings_catalog(self):
        """Single-source Settings menu specification driving both Tk options_menu and voice gating."""
        return [
            # Section 1: Game & Setup
            {"kind": "command", "label": "WoW setup & addon health…",
             "command": lambda: self.manager.show_setup_health(self), "advanced_only": False},
            {"kind": "command", "label": "AI access & API key…",
             "command": self.show_api_access, "advanced_only": False, "simple_visible": True,
             "voice_aliases": ("ai model", "change model", "model", "model settings", "switch model", "better model", "ai level", "api key")},
            {"kind": "command", "label": "Addons…",
             "command": lambda: self.manager.show_addons(self), "advanced_only": False, "simple_visible": True},
            {"kind": "cascade", "label": "AI level", "menu": self.ai_level_menu_settings,
             "advanced_only": False, "simple_visible": True,
             "voice_aliases": ("ai level", "ai quality", "model level", "fast ai", "balanced ai", "smart ai")},
            {"kind": "command", "label": "Command library…",
             "command": lambda: self.manager.show_command_library(self), "advanced_only": False, "simple_visible": True},
            {"kind": "command", "label": "Saved notes…",
             "command": lambda: self.manager.show_notes(self), "advanced_only": False, "simple_visible": True},
            # The aliases only help the quick actions search; voice opens this entry by its label.
            {"kind": "command", "label": "Dungeon journal…",
             "command": lambda: self.manager.show_dungeon_journal(self), "advanced_only": False, "simple_visible": True,
             "voice_aliases": ("dungeons", "raids", "bosses", "adventure guide")},
            {"kind": "command", "label": "Instructions & Memory…",
             "command": lambda: self.manager.show_agent_memory(self), "advanced_only": False, "simple_visible": True,
             "voice_aliases": ("instructions", "memory", "instructions and memory", "memory library", "agent instructions")},
            {"kind": "command", "label": PALETTE_LABEL,
             "command": lambda: self.manager.show_palette(self), "advanced_only": False, "simple_visible": True},
            {"kind": "cascade", "label": "Game edition", "menu": self.edition_menu,
             "advanced_only": False, "simple_visible": True},
            {"kind": "command", "label": "New chat",
             "command": self.start_fresh_simple_chat, "advanced_only": False,
             "simple_visible": True, "simple_only": True},
            {"kind": "command", "label": "Refresh WoW snapshot now",
             "command": self.refresh_snapshot_now, "advanced_only": False},
            {"kind": "separator", "next_group": "Voice & gear"},
            # Section 2: Voice & Live Tools (kept reachable in Beginner Mode per Decision #4)
            {"kind": "command", "label": "Live gear compare…  Ctrl+Alt+F9",
             "command": lambda: self.view.show_live_gear(), "advanced_only": False},
            {"kind": "command", "label": "Voice input…  Keypad -",
             "command": lambda: self.manager.show_voice_input(self), "advanced_only": False},
            {"kind": "command", "label": "Live voice (Mic + Discord)…",
             "command": self.show_live_voice, "advanced_only": False, "simple_visible": True,
             "voice_aliases": ("live voice", "voice transcript", "discord voice")},
            {"kind": "command", "label": "Hands-free voice (Lugos Voice)…",
             "command": lambda: self.manager.show_handsfree_voice(self), "advanced_only": False},
            {"kind": "checkbutton", "label": "Allow post-fight combat log tool",
             "variable": self.combat_log_var, "command": self.toggle_combat_log, "advanced_only": True,
             "voice_aliases": ("combat log", "combat log tool", "post fight combat log", "allow combat log")},
            {"kind": "separator", "next_group": "Scouts & privacy"},
            # Section 3: Scouting & Sessions
            {"kind": "command", "label": "Start / Pause 30s observer",
             "command": self.toggle_observing, "advanced_only": False},
            {"kind": "checkbutton", "label": "Separate Scouts window",
             "variable": self.scouts_detached_var, "command": self.toggle_scouts_detached, "advanced_only": False},
            {"kind": "checkbutton", "label": "Hide out-of-range (red) scouts",
             "variable": self.scouts_hide_red_var, "command": self.toggle_scouts_hide_red, "advanced_only": False},
            {"kind": "cascade", "label": "Research mode", "menu": self.preset_menu, "advanced_only": True,
             "voice_aliases": tuple(info["label"] for info in PRESETS.values()) + ("research mode", "research presets")},
            {"kind": "command", "label": "Scout nearby now",
             "command": self.scout_nearby_now, "advanced_only": True,
             "voice_aliases": ("scout nearby", "scout nearby now")},
            {"kind": "cascade", "label": "Map pins", "menu": self.waypoint_menu, "advanced_only": True,
             "voice_aliases": tuple(WAYPOINT_MODE_LABELS.values()) + ("map pins", "tomtom", "wpin", "way")},
            {"kind": "command", "label": "Privacy mask regions…",
             "command": self.show_privacy_masks, "advanced_only": False, "simple_visible": True,
             "voice_aliases": ("privacy mask", "privacy masks", "privacy mask regions", "mask regions")},
            {"kind": "command", "label": "Switch / resume session…",
             "command": self.show_sessions, "advanced_only": True,
             "voice_aliases": ("switch session", "resume session", "switch resume session", "sessions")},
            {"kind": "command", "label": "New Play session",
             "command": lambda: self.engine.start_new_session(kickoff=True, user_initiated=True), "advanced_only": True,
             "voice_aliases": ("new play session", "new session")},
            {"kind": "command", "label": "Session calibration review…",
             "command": self.show_session_review, "advanced_only": True,
             "voice_aliases": ("session calibration review", "calibration review", "session review")},
            {"kind": "separator", "next_group": "Appearance"},
            # Section 4: Appearance & Guidance
            {"kind": "checkbutton", "label": "Show tooltips & tips",
             "variable": self.show_tooltips_var, "command": self.toggle_tooltips, "advanced_only": False},
            {"kind": "command", "label": "Interface & text size…",
             "command": lambda: self.manager.show_interface(self), "advanced_only": False, "simple_visible": True},
            {"kind": "command", "label": "Chat appearance…",
             "command": lambda: self.view.show_appearance(), "advanced_only": False, "simple_visible": True},
            {"kind": "checkbutton", "label": "Keep above other windows",
             "variable": self.topmost, "command": self.set_topmost, "advanced_only": False, "simple_visible": True},
            {"kind": "separator", "next_group": "Modes & help"},
            # Section 5: Mode & App
            {"kind": "checkbutton", "label": "Simple chat mode",
             "variable": self.simple_mode_var, "command": self.toggle_simple_mode,
             "advanced_only": False, "simple_visible": True},
            {"kind": "checkbutton", "label": "Advanced mode",
             "variable": self.advanced_mode_var, "command": self.toggle_advanced_mode,
             "advanced_only": False, "simple_visible": True},
            {"kind": "command", "label": "Legacy workspace (Developer only)…",
             "command": self.show_legacy_gate, "advanced_only": True,
             "voice_aliases": (
                 "legacy workspace", "legacy mode", "legacy dev mode",
                 "developer legacy workspace", "open legacy workspace",
             )},
            {"kind": "command", "label": "Send feedback…",
             "command": lambda: self.manager.show_feedback(self),
             "advanced_only": False, "simple_visible": True,
             "voice_aliases": (
                 "feedback", "send feedback", "give feedback",
                 "tester feedback", "report bug", "report a bug",
             )},
            {"kind": "command", "label": "Check for updates…",
             "command": lambda: self.manager.show_updates(self), "advanced_only": False, "simple_visible": True,
             # The aliases only help the quick actions search.
             "voice_aliases": ("update", "new version", "upgrade")},
            {"kind": "command", "label": "Hide helper", "top_level": True,
             "command": self.manager.hide_all, "state": "disabled", "advanced_only": False, "simple_visible": True},
            {"kind": "command", "label": RESTART_LABEL, "top_level": True,
             "command": self.manager.restart, "state": "disabled", "advanced_only": False, "simple_visible": True},
            {"kind": "command", "label": "Quit companion (stops shortcut)", "top_level": True,
             "command": self.manager.close, "advanced_only": False, "simple_visible": True},
        ]

    def advanced_only_voice_targets(self):
        """Return (label, kind) rows for every Advanced-only menu entry, cascade leaf, and hidden button."""
        rows = []
        for entry in self._settings_catalog():
            if not entry.get("advanced_only"):
                continue
            kind = entry["kind"]
            rows.append((entry["label"], kind))
            for alias in entry.get("voice_aliases") or ():
                rows.append((alias, kind))
        return rows

    def advanced_only_button_targets(self):
        """Return hidden toolbar/composer button labels that require Advanced mode."""
        return [("Mask", "button")]

    def _rebuild_options_menu(self, *, refresh=True):
        simple = self.engine.simple_mode
        adv = self.engine.advanced_mode
        self.options_menu.delete(0, "end")
        for submenu in self._settings_groups.values():
            submenu.delete(0, "end")
        grouped = not (simple or adv)
        catalog = self._settings_catalog()
        section = self._settings_groups["Game & setup"]
        if grouped:
            quick = next(entry for entry in catalog if entry.get("label") == PALETTE_LABEL)
            self.options_menu.add_command(label=PALETTE_LABEL, command=quick["command"])
            self.options_menu.add_separator()
            for name, submenu in self._settings_groups.items():
                self.options_menu.add_cascade(label=name, menu=submenu)
            self.options_menu.add_separator()
        prev_sep = True
        for entry in catalog:
            if entry["kind"] == "separator":
                if grouped:
                    section = self._settings_groups.get(entry.get("next_group"), section)
                elif not prev_sep:
                    self.options_menu.add_separator()
                    prev_sep = True
                continue
            if simple:
                if not entry.get("simple_visible"):
                    continue
            else:
                if entry.get("simple_only"):
                    continue
                if entry.get("advanced_only") and not adv:
                    continue
            prev_sep = False
            kind = entry["kind"]
            menu = self.options_menu
            if grouped:
                if entry["label"] == PALETTE_LABEL:
                    continue
                if not entry.get("top_level"):
                    menu = section
            if kind == "command":
                kwargs = {"label": entry["label"], "command": entry["command"]}
                if "state" in entry:
                    kwargs["state"] = entry["state"]
                menu.add_command(**kwargs)
            elif kind == "cascade":
                menu.add_cascade(label=entry["label"], menu=entry["menu"])
            elif kind == "checkbutton":
                menu.add_checkbutton(
                    label=entry["label"], variable=entry["variable"], command=entry["command"],
                )
        if refresh:
            self.refresh_menu()

    def _sync_thinking_buttons(self):
        current = self.engine.simple_thinking
        self.simple_thinking_var.set(current)
        for level, btn in self._thinking_buttons.items():
            btn.configure(style="Primary.TButton" if level == current else "Agent.TButton")

    def _sync_mode_ui(self, *, rebuild_menu=True):
        simple = self.engine.simple_mode
        adv = self.engine.advanced_mode
        if simple or adv:
            self.play.close(reset=True)
        for button in (self.next_button, self.prep_button):
            self._action_flow.show(button, not (simple or adv))
        for button in (self.commands_button, self.gear_button):
            self._action_flow.show(button, adv and not simple)
        self.simple_mode_var.set(simple)
        self.advanced_mode_var.set(adv)
        self.show_tooltips_var.set(self.engine.show_tooltips)
        set_tooltips_enabled(self.root, self.engine.show_tooltips)

        if simple:
            for widget in (
                self.observer_status_label, self.observe_button,
                self.action_bar, self.mask_button,
                self.ribbon_frame, self._coach_frame, self.cards_frame,
            ):
                if widget.winfo_manager():
                    widget.pack_forget()
            self._action_flow.show(self.scout_now_button, False)
            self._action_flow.show(self.scouts_toggle_button, False)
            if self._scouts_window is not None and not self._scouts_window.closed and self._scouts_window.visible:
                self._scouts_window.hide()
            if not self.simple_bar.winfo_manager():
                self.simple_bar.pack(side="left", fill="x", expand=True, before=self.options_button)
            self._sync_thinking_buttons()
            self.caption = "WoW Companion · Simple Chat"
            self._apply_caption()
        else:
            if self.simple_bar.winfo_manager():
                self.simple_bar.pack_forget()
            if not self.observer_status_label.winfo_manager():
                self.observer_status_label.pack(side="left", fill="x", expand=True, before=self.options_button)
            if not self.observe_button.winfo_manager():
                self.observe_button.pack(side="right", padx=(4, 0))
            if not self.action_bar.winfo_manager():
                self.action_bar.pack(fill="x", before=self.body)
            self._action_flow.show(self.scouts_toggle_button, True)
            self._action_flow.show(self.scout_now_button, adv)
            if not self.ribbon_frame.winfo_manager():
                self.ribbon_frame.pack(fill="x", padx=6, pady=(4, 2), before=self.chat_host)
            if adv:
                if not self.mask_button.winfo_manager():
                    self.mask_button.pack(side="right", padx=(4, 0), before=self.observe_button)
            else:
                if self.mask_button.winfo_manager():
                    self.mask_button.pack_forget()
            self._sync_scouts_toolbar()
            if self.engine.scouts_detached and hasattr(self, "opacity"):
                self._ensure_scouts_window(show=True)
            self.caption = f"WoW Companion · {self.engine.meta['name']}"
            self._apply_caption()

        if not self.snap_button.winfo_manager():
            self.snap_button.pack(side="top", fill="x", pady=(3, 0))
        self._sync_snap_strip()

        if rebuild_menu:
            self._rebuild_options_menu(refresh=True)
        self._sync_ai_level_ui()
        if not self._main_busy:
            self.status.set(self._ready_status_text())
        hf_dialog = getattr(self.manager, "_handsfree_dialog", None)
        if hf_dialog is not None and not getattr(hf_dialog, "closed", True) and hasattr(hf_dialog, "refresh_help"):
            hf_dialog.refresh_help()

    def set_simple_mode(self, enabled):
        enabled = self.engine.set_simple_mode(enabled)
        self._sync_mode_ui(rebuild_menu=True)
        self._sync_observer_chrome()
        self._render_session_history()
        self._render_discoveries(preserve_scroll=True)
        self._render_coach()
        return enabled

    def toggle_simple_mode(self):
        return self.set_simple_mode(self.simple_mode_var.get())

    def set_simple_thinking(self, level):
        lvl = self.engine.set_simple_thinking(level)
        self._sync_thinking_buttons()
        if not self._main_busy:
            self.status.set(self._ready_status_text())
        return lvl

    def start_fresh_simple_chat(self):
        self.engine.start_fresh_simple_session()
        self._render_session_history()
        self.status.set(f"Started a fresh chat · {SIMPLE_THINKING_LABELS.get(self.engine.simple_thinking, 'Medium')}")
        self.editor.focus_set()

    def set_advanced_mode(self, enabled):
        enabled = self.engine.set_advanced_mode(enabled)
        self._sync_mode_ui(rebuild_menu=True)
        self._sync_observer_chrome()
        self._render_discoveries(preserve_scroll=True)
        self._render_coach()
        return enabled

    def toggle_advanced_mode(self):
        return self.set_advanced_mode(self.advanced_mode_var.get())

    def set_tooltips_enabled(self, enabled):
        enabled = self.engine.set_show_tooltips(enabled)
        self.show_tooltips_var.set(enabled)
        set_tooltips_enabled(self.root, enabled)
        if self._scouts_window is not None and not self._scouts_window.closed:
            set_tooltips_enabled(self._scouts_window.root, enabled)
        self._render_coach()
        return enabled

    def toggle_tooltips(self):
        return self.set_tooltips_enabled(self.show_tooltips_var.get())

    def set_observing(self, armed):
        self.engine.set_armed(armed)
        if self.engine.armed:
            self._last_visual_tick_at = 0.0  # Run first observation soon after arming!
        self._sync_observer_chrome()
        self._render_coach()
        return self.engine.armed

    # -- Inline Smart Focus Coach (4 auto-completing Beginner milestones) --------------------------

    def _current_coach_step(self):
        if not self._ai_setup_dismissed and self.engine.needs_ai_setup():
            return {
                "id": "connect_ai",
                "title": "Connect AI access to get started",
                "body": (
                    "Paste your tester invite token (wfh1:…) or BYOK API key — no AI subscription needed. "
                    "You can also switch to a local Claude, Codex, or Agy CLI."
                ),
                "action_label": "Connect AI access…",
            }
        if self.engine.simple_mode or self.engine.advanced_mode or not self.engine.show_tooltips:
            return None
        done = set(self.engine.config.get("coach_completed") or ())
        snap_ok = bool(self.engine.narrative.data["snapshot"].get("available"))
        if "connect_wow" not in done and not snap_ok:
            return {
                "id": "connect_wow",
                "title": "Connect WoW for local quest suggestions",
                "body": (
                    "Install the companion addon, then type /reload in WoW to save your current quests."
                ),
                "action_label": "Open WoW setup",
            }
        return None

    def coach_tip_text(self):
        step = self._current_coach_step()
        if step is not None and step["id"] == "connect_ai":
            return f"{step['title']}. {step['body']}"
        if not self.engine.show_tooltips:
            return "Tooltips and guided tips are currently off. Say 'turn on tooltips' or enable them in Settings."
        if self.engine.advanced_mode:
            return "Smart Focus onboarding tips are shown in Beginner mode. Say 'switch to beginner mode' to view them."
        if step is None:
            return "Smart Focus is ready. Use What next for one relaxed quest or Dungeon prep for your role."
        return f"{step['title']}. {step['body']}"

    def _render_coach(self):
        if self.closed or not self.root.winfo_exists():
            return
        step = None if self.play.mode else self._current_coach_step()
        if step is None:
            self._coach_step_id = None
            if self._coach_frame.winfo_manager():
                self._coach_frame.pack_forget()
                self._sync_cards_viewport_height()
            return
        self._coach_step_id = step["id"]
        self._coach_title_var.set(step["title"])
        self._coach_body_var.set(step["body"])
        self._coach_action_btn.configure(text=step["action_label"])
        if step["id"] == "connect_ai":
            self._coach_skip_btn.configure(text="Later")
            if self._coach_hide_btn.winfo_manager():
                self._coach_hide_btn.pack_forget()
        else:
            self._coach_skip_btn.configure(text="Skip")
            if not self._coach_hide_btn.winfo_manager():
                self._coach_hide_btn.pack(side="right")
        colors = palette(self.root)
        self._coach_frame.configure(bg=colors.TITLE, highlightbackground=colors.ACCENT)
        self._coach_title_label.configure(bg=colors.TITLE, fg=colors.ACCENT)
        self._coach_body_label.configure(bg=colors.TITLE, fg=colors.TEXT)
        self._coach_btn_row.configure(bg=colors.TITLE)
        if not self._coach_frame.winfo_manager():
            target = self.cards_frame if self.cards_frame.winfo_manager() else self.chat_host
            self._coach_frame.pack(fill="x", padx=6, pady=(2, 2), before=target)
            self._sync_cards_viewport_height()

    def _run_coach_action(self):
        step_id = self._coach_step_id
        if step_id == "connect_ai":
            self.show_api_access()
        elif step_id == "connect_wow":
            self.manager.show_setup_health(self)

    def _skip_coach_step(self):
        if self._coach_step_id == "connect_ai":
            self._ai_setup_dismissed = True
            self._render_coach()
            return
        if self._coach_step_id:
            self.engine.mark_coach_milestone(self._coach_step_id)
            self._render_coach()

    def _card_fonts(self):
        app = resolved_appearance(self.view.appearance, self.root)
        family, size = appearance_font(app, self.root)
        return {
            "family": family,
            "size": size,
            "header": (family, max(8, size - 1), "bold"),
            "title": (family, size, "bold"),
            "body": (family, size),
        }

    def _apply_appearance(self):
        style_text(self.transcript, self.view.appearance)
        style_text(self.editor, self.view.appearance, composer=True)
        colors = palette(self.root)
        modern = is_modern(self.root)
        fonts = self._card_fonts()
        family, size = fonts["family"], fonts["size"]
        card_body_bg = "#151c29" if modern else "#18130e"
        # Regular weight reads better than italic at small sizes; the gold already marks these lines.
        self.transcript.tag_configure("kickoff", foreground=colors.ACCENT, font=(family, max(8, size - 1)))
        self.transcript.tag_configure("system", foreground=colors.MUTED, font=(family, max(8, size - 2)))
        self.transcript.tag_configure("companion_note", foreground=colors.ACCENT, font=(family, max(8, size - 1)))
        self.transcript.tag_configure("turn_gap", font=(family, 4), spacing1=5, spacing3=2)
        self.transcript.tag_configure(
            "turn_hdr", background=colors.TITLE, lmargin1=6, lmargin2=20, rmargin=6, spacing1=5, spacing3=5,
        )
        self.transcript.tag_configure("turn_hdr_chevron", foreground=colors.ACCENT, font=(family, size, "bold"))
        self.transcript.tag_configure(
            "turn_body", background=card_body_bg, lmargin1=10, lmargin2=10, rmargin=8, spacing1=2, spacing3=4,
        )
        self.transcript.tag_configure(
            "turn_note", background=colors.EDITOR, lmargin1=8, lmargin2=8, rmargin=8, spacing1=4, spacing3=4,
        )
        for bg_tag in ("turn_body", "turn_hdr", "turn_note"):
            self.transcript.tag_lower(bg_tag)
        self._cards_header_label.configure(font=fonts["header"])
        if self._scouts_window is not None and not self._scouts_window.closed:
            self._scouts_window.header_label.configure(font=fonts["header"])

    def _refresh_theme(self):
        if self.closed or not self.root.winfo_exists():
            return
        colors = palette(self.root)
        self.simple_bar.configure(bg=colors.BACKGROUND)
        self.action_bar.configure(bg=colors.BACKGROUND)
        self.ribbon_frame.configure(highlightbackground=colors.EDGE)
        self._coach_frame.configure(bg=colors.TITLE, highlightbackground=colors.ACCENT)
        self._coach_title_label.configure(bg=colors.TITLE, fg=colors.ACCENT)
        self._coach_body_label.configure(bg=colors.TITLE, fg=colors.TEXT)
        self._coach_btn_row.configure(bg=colors.TITLE)
        self.play.restyle()
        self._scouts_section.configure(bg=colors.PANEL, highlightbackground=colors.EDGE)
        self._cards_header.configure(bg=colors.PANEL)
        self._cards_header_label.configure(bg=colors.PANEL, fg=colors.ACCENT)
        for btn in (self._popout_scouts_btn, self._clear_unpinned_btn, self._copy_pinned_pins_btn, self._collapse_all_btn):
            if hasattr(btn, "_companion_icon_name"):
                btn.configure(image=pixel_icon(self.root, btn._companion_icon_name))
        self._cards_scroll_host.configure(bg=colors.PANEL)
        self._cards_canvas.configure(bg=colors.PANEL)
        self._cards_inner.configure(bg=colors.PANEL)
        self.clarify_host.configure(bg=colors.PANEL)
        self.snap_strip.configure(bg=colors.PANEL)
        self._snap_controls_row.configure(bg=colors.PANEL)
        self.snap_chip_label.configure(bg=colors.TITLE, fg=colors.ACCENT)
        self.snap_dest_label.configure(bg=colors.PANEL, fg=colors.MUTED)
        self.voice_dest_label.configure(bg=colors.PANEL, fg=colors.MUTED)
        self.live_voice_strip.configure(bg=colors.TITLE, highlightbackground=colors.EDGE)
        self._voice_controls_row.configure(bg=colors.TITLE)
        self.voice_strip_status_label.configure(bg=colors.TITLE, fg=colors.ACCENT)
        self.image_unsupported_bar.configure(bg=colors.TITLE, highlightbackground=colors.ACCENT)
        self._image_unsupported_label.configure(bg=colors.TITLE, fg=colors.TEXT)
        self._image_unsupported_btn_row.configure(bg=colors.TITLE)
        self.retry_bar.configure(bg=colors.PANEL)
        self._retry_btn_row.configure(bg=colors.PANEL)
        self._retry_confirm_label.configure(bg=colors.PANEL, fg=colors.ACCENT)
        self._status_bar.configure(bg=colors.PANEL)
        self.status_label.configure(bg=colors.PANEL, fg=colors.MUTED)
        self.transcript.configure(highlightbackground=colors.EDGE)
        self.editor.configure(highlightbackground=colors.EDGE)
        self._apply_appearance()
        if self._scouts_window is not None and not self._scouts_window.closed:
            self._scouts_window.refresh_theme()
        self._render_discoveries()
        self._render_coach()
        if self._clarify_question:
            self._show_clarifying_card(self._clarify_question)

    def refresh_menu(self):
        self.options_menu.entryconfigure(
            self.hide_menu_index,
            state="normal" if self.manager.can_reopen else "disabled",
            label=(f"Hide helper ({self.manager.access.shortcut} reopens)"
                   if self.manager.can_reopen else "Hide helper (shortcut unavailable)"),
        )
        self.options_menu.entryconfigure(
            self.restart_menu_index,
            state="normal" if self.manager.can_restart else "disabled",
        )

    def refresh_mode_badges(self):
        from tkinter import ttk
        if self.closed:
            return
        for b in self._mode_badges:
            b.destroy()
        self._mode_badges = []
        items = []
        if self.manager.handsfree.connected and self.manager.handsfree.window is self:
            items.append(("● Hands-free", lambda: self.manager.show_handsfree_voice(self)))
        voice = self.manager._voice_dialog
        if voice is not None and voice.window is self and voice.dictation is not None:
            items.append(("● Mic (Keypad -)", lambda: self.manager.show_voice_input(self)))
        gear = getattr(self.view, "_gear_dialog", None)
        if gear is not None and not gear.closed and gear.key is not None and gear.key.available:
            items.append(("● Live gear (Ctrl+Alt+F9)", self.view.show_live_gear))
        for label, cmd in items:
            btn = ttk.Button(self.mode_bar, text=label, style="Agent.TButton", command=cmd)
            btn.pack(side="left", padx=(0, 4))
            self._mode_badges.append(btn)
        if items:
            if not self.mode_bar.winfo_manager():
                self.mode_bar.pack(before=self.body, fill="x")
        elif self.mode_bar.winfo_manager():
            self.mode_bar.pack_forget()

    def set_notice(self, message, *, system=False):
        if system:
            self._system_notice = message or ""
        else:
            self._user_notice = message or ""
        shown = self._system_notice or self._user_notice
        self.notice.set(shown)
        if shown:
            self.notice_label.pack(side="bottom", fill="x", before=self.body)
        elif self.notice_label.winfo_manager():
            self.notice_label.pack_forget()

    def _sync_observer_chrome(self):
        adv = self.engine.advanced_mode
        preset = self.engine.preset()
        scouts = self.engine.active_subagents
        scout_txt = f" · {scouts} scout{'s' if scouts != 1 else ''}" if scouts else ""
        if self.engine.armed:
            if self.engine.wow_status == "waiting_for_wow":
                pill = (
                    f"◌ WoW waiting ({preset['capture_interval_sec']}s){scout_txt}"
                    if adv else f"◌ Waiting for WoW…{scout_txt}"
                )
            else:
                pill = (
                    f"● Observing ({preset['capture_interval_sec']}s){scout_txt}"
                    if adv else f"● Watching WoW{scout_txt}"
                )
            self.observe_button.configure(text="⏸ Pause")
        else:
            pill = f"⏸ Paused · {preset['label']}{scout_txt}" if adv else f"⏸ Paused · Ready to watch{scout_txt}"
            self.observe_button.configure(text="Start Observing")
        self.observer_status_var.set(pill)
        masks = len(self.engine.config.get("privacy_masks", []))
        self.mask_button.configure(text=f"Mask ({masks})" if masks else "Mask")
        self.advanced_mode_var.set(adv)
        self.show_tooltips_var.set(self.engine.show_tooltips)
        self.preset_var.set(self.engine.config["preset"])
        self.edition_var.set(wtf.edition_label(self.engine.narrative.data["edition"]))
        self.waypoint_mode_var.set(self.engine.config.get("waypoint_mode", "wpin"))
        self.ribbon_var.set(self.engine.narrative.context_ribbon_text())
        act = self.engine.narrative.data["activity"]
        subzone = (self.engine.narrative.data["character"].get("subzone") or "").strip()
        zone = (self.engine.narrative.data["character"].get("zone") or "").strip()
        sub_txt = f"Subzone: {subzone} · " if subzone and subzone.casefold() != zone.casefold() else ""
        if adv:
            self.ribbon_detail_var.set(
                f"{sub_txt}Activity ({act.get('confidence', 'low')}): {act.get('summary', '')} · "
                f"Route: {self.engine.api_status_summary()} · "
                f"Frames saved: {self.engine.meta.get('frame_count', 0)}"
            )
        else:
            self.ribbon_detail_var.set(f"{sub_txt}Activity: {act.get('summary', '')}")

    def toggle_ribbon_detail(self):
        self._ribbon_expanded = not self._ribbon_expanded
        if self._ribbon_expanded:
            self.ribbon_detail_label.pack(fill="x", pady=(2, 0))
        else:
            self.ribbon_detail_label.pack_forget()

    def toggle_observing(self):
        self.set_observing(not self.engine.armed)

    def set_preset(self, key):
        self.engine.set_preset(key)
        self._sync_observer_chrome()

    def set_edition(self, flavor):
        self.engine.set_edition(flavor)
        self.view.profile["flavor"] = flavor
        self._sync_observer_chrome()
        self._render_coach()

    def set_waypoint_mode(self, mode):
        self.engine.set_waypoint_mode(mode)
        self.waypoint_mode_var.set(mode)
        self._render_discoveries(preserve_scroll=True)
        self.status.set(f"Map pins set to {WAYPOINT_MODE_LABELS.get(mode, mode)}.")

    def toggle_combat_log(self):
        self.engine.config["combat_log_enabled"] = self.combat_log_var.get()
        self.engine._save_config()

    def set_topmost(self):
        self.root.update_idletasks()
        val = self.topmost.get()
        self.root.attributes("-topmost", val)
        if self._scouts_window is not None and not self._scouts_window.closed:
            self._scouts_window.set_topmost(val)
        self.engine.config["topmost"] = val
        self.engine._save_config()

    def refresh_snapshot_now(self):
        ok, _ = self.engine.refresh_snapshot(trigger_scout=True)
        self.status.set("Refreshed local WoW snapshot." if ok else "No WoW snapshot found yet — /reload in game first.")
        self._sync_observer_chrome()

    def scout_nearby_now(self):
        now = self.engine.clock()
        if self._last_manual_scout_at > 0.0 and 0.0 <= (now - self._last_manual_scout_at) < 15.0:
            self.set_notice("Wait a few seconds before running another manual nearby lookup.")
            return
        self._last_manual_scout_at = now
        count = self.engine.poll_nearby(reason="manual", force=True)
        self.status.set(
            f"Dispatched {count} nearby scout(s) for {self.engine.narrative.data['character'].get('zone') or 'your zone'}."
            if count else "No nearby scouts dispatched (set a zone via snapshot/vision or check preset/fuse)."
        )
        self._sync_observer_chrome()

    def set_snap_on_send(self, enabled):
        val = self.engine.set_snap_on_send(bool(enabled))
        self.snap_on_send_var.set(val)
        if val:
            self._remind_about_masks()
        self._sync_snap_strip()
        return val

    def _remind_about_masks(self):
        if not self._mask_notice_shown:
            self._mask_notice_shown = True
            self.set_notice("Check Privacy mask regions in Settings. Chat and names outside your boxes remain visible.")

    def toggle_snap_on_send(self):
        return self.set_snap_on_send(self.snap_on_send_var.get())

    def snap_once(self):
        now = self.engine.clock()
        if self._last_manual_snap_at > 0.0 and 0.0 <= (now - self._last_manual_snap_at) < 1.5:
            self.set_notice("Wait a moment before taking another snap.")
            return False
        self._last_manual_snap_at = now
        self._hide_image_unsupported()
        self._snap_capturing = True
        self._sync_snap_strip(capturing=True)
        ok = self.engine.stage_snap_async()
        if ok:
            self.status.set("Staging one privacy-masked WoW screenshot locally (not sent yet)…")
        else:
            self._snap_capturing = False
            self._sync_snap_strip(capturing=False)
        return ok

    def clear_staged_snap(self):
        self._snap_capturing = False
        self._hide_image_unsupported()
        self.engine.clear_staged_snap()
        self._sync_snap_strip(capturing=False)
        if not self._main_busy:
            self.status.set(self._ready_status_text())

    def run_quick_take(self):
        if self.engine.simple_mode:
            return False
        ok = self.engine.run_quick_take()
        if ok:
            dest = self.engine.destination_snapshot()
            self.status.set(f"Running Quick take → {dest.vision_label}…")
        return ok

    def _sync_snap_strip(self, *, capturing=None):
        if self.closed or not self.root.winfo_exists():
            return
        if capturing is not None:
            self._snap_capturing = bool(capturing)
        self.snap_on_send_var.set(self.engine.snap_on_send)
        info = self.engine.staged_snap_info()
        dest = self.engine.destination_snapshot()
        simple = self.engine.simple_mode

        if self._snap_capturing and info is None:
            self.snap_chip_label.configure(text="Snapping HUD…")
            self._snap_controls_flow.show(self.snap_chip_label, True)
            self._snap_controls_flow.show(self.quick_take_button, False)
            self._snap_controls_flow.show(self.snap_clear_button, True)
        elif info is not None:
            self.snap_chip_label.configure(text="HUD snap ready (fresh on send)" if info["stale_age"] else "HUD snap ready")
            self._snap_controls_flow.show(self.snap_chip_label, True)
            short_vision = dest.vision_label if len(dest.vision_label) <= 30 else (dest.vision_label[:29] + "…")
            self.quick_take_button.configure(text=f"Quick take → {short_vision}")
            self._snap_controls_flow.show(self.quick_take_button, not simple)
            self._snap_controls_flow.show(self.snap_clear_button, True)
        else:
            self._snap_controls_flow.show(self.snap_chip_label, False)
            self._snap_controls_flow.show(self.quick_take_button, False)
            self._snap_controls_flow.show(self.snap_clear_button, False)

        will_attach = (info is not None) or self.engine.snap_on_send
        voice_share = self.engine.share_voice_chat
        if will_attach or voice_share:
            if will_attach and voice_share:
                prefix = "Screen + Voice"
            elif will_attach:
                prefix = "Screen"
            else:
                prefix = "Voice"
            fresh_note = (
                " (fresh screenshot)"
                if will_attach and ((info is not None and info["stale_age"]) or (info is None and self.engine.snap_on_send))
                else ""
            )
            line = f"{prefix} -> {dest.label}{fresh_note}"
            if dest.researcher_label:
                q_scope = "typed question only" if voice_share else "text only, with game context"
                line += f" · Web via {dest.researcher_label} ({q_scope})"
            elif will_attach and not voice_share and dest.provider in ("codex", "claude") and not (
                simple and self.engine.simple_thinking == "quick"
            ):
                line += f" · Web via {CLI_LOOKUP_MODELS[dest.provider]} (text only, with game context)"
            elif will_attach and simple and self.engine.simple_thinking == "quick":
                line += " · Quick skips web search"
            elif will_attach and not voice_share:
                line += " · No web lookup on this route"
            self.snap_dest_var.set(line)
            if not self.snap_dest_label.winfo_manager():
                self.snap_dest_label.pack(fill="x", pady=(1, 0))
            self.voice_dest_var.set(f"Voice -> {dest.label}" if voice_share else "")
            if self.voice_dest_label.winfo_manager():
                self.voice_dest_label.pack_forget()
        else:
            self.snap_dest_var.set("")
            self.voice_dest_var.set("")
            if self.snap_dest_label.winfo_manager():
                self.snap_dest_label.pack_forget()
            if self.voice_dest_label.winfo_manager():
                self.voice_dest_label.pack_forget()
        self._snap_controls_flow.layout()
        self._sync_voice_strip()

    def _sync_voice_strip(self):
        if self.closed or not self.root.winfo_exists():
            return
        st = self.engine.voice_status_summary()
        dest = self.engine.destination_snapshot()
        will_attach = (self.engine.staged_snap_info() is not None) or self.engine.snap_on_send
        if st["share_voice_chat"] and not will_attach:
            vline = f"Voice -> {dest.label}"
            if dest.researcher_label:
                vline += f" · + web search via {dest.researcher_label}, typed question only"
            self.snap_dest_var.set(vline)
            self.voice_dest_var.set(vline)
            if not self.snap_dest_label.winfo_manager():
                self.snap_dest_label.pack(fill="x", pady=(1, 0))
        elif st["share_voice_chat"] and will_attach:
            # Combined onto snap_dest_label ("Screen + Voice -> ...") so bottom chrome stays compact.
            self.voice_dest_var.set(f"Voice -> {dest.label}")
            if "Voice" not in self.snap_dest_var.get():
                self._sync_snap_strip()
                return
        elif not st["share_voice_chat"] and not will_attach:
            self.snap_dest_var.set("")
            self.voice_dest_var.set("")
            if self.snap_dest_label.winfo_manager():
                self.snap_dest_label.pack_forget()
        elif not st["share_voice_chat"] and will_attach and "Voice" in self.snap_dest_var.get():
            self._sync_snap_strip()
            return

        show_strip = bool(st["listening"] or st["transcript_count"] > 0)
        if show_strip:
            mic_lbl = str(st["mic_label"] or "Default mic")
            attach_tooltip(self.voice_strip_status_label, f"Mic: {mic_lbl} · Source: {st['source_label']}")
            self.voice_answer60_btn.configure(state="normal" if st["share_voice_chat"] else "disabled")
            self.voice_pause_btn.configure(
                text="Resume" if st["paused"] else "Pause",
                state="normal" if st["listening"] else "disabled",
            )
            self._refresh_voice_strip_levels(st)
            if not self.live_voice_strip.winfo_manager():
                self.live_voice_strip.pack(side="bottom", fill="x", after=self.snap_strip, pady=(1, 0))
            self._voice_strip_flow.layout()
        else:
            if self.live_voice_strip.winfo_manager():
                self.live_voice_strip.pack_forget()

    def _refresh_voice_strip_levels(self, status=None):
        if self.closed or not self.root.winfo_exists():
            return
        st = status if isinstance(status, dict) else self.engine.voice_status_summary()
        levels = st.get("levels") or {}
        mic_lbl = str(st.get("mic_label") or "Default mic")
        short_mic = mic_lbl if len(mic_lbl) <= 26 else (mic_lbl[:25] + "…")
        if not st["listening"]:
            n = int(st.get("transcript_count") or 0)
            self.voice_strip_status_var.set(f"Voice ({n} line{'s' if n != 1 else ''}) · {short_mic}")
        elif st["paused"]:
            self.voice_strip_status_var.set(f"Voice paused · {short_mic}")
        elif st.get("last_error"):
            err_short = str(st["last_error"])[:42]
            self.voice_strip_status_var.set(f"Voice issue: {err_short}")
        else:
            mic_dot = "●" if float(levels.get("mic") or 0.0) >= 0.008 else "○"
            n = int(st.get("transcript_count") or 0)
            count_part = f" · {n} line{'s' if n != 1 else ''}" if n > 0 else ""
            mode = st.get("source_mode")
            d_status = st.get("discord_status")
            if mode == "mic_only":
                self.voice_strip_status_var.set(f"Mic {mic_dot}{count_part} · {short_mic}")
            elif mode == "discord_only":
                if d_status == "waiting_for_discord":
                    self.voice_strip_status_var.set(f"Waiting for Discord{count_part} · Mic off")
                else:
                    p_dot = "●" if float(levels.get("partner") or 0.0) >= 0.008 else "○"
                    self.voice_strip_status_var.set(f"Discord {p_dot}{count_part} · Mic off")
            elif d_status == "waiting_for_discord":
                self.voice_strip_status_var.set(f"Mic {mic_dot} · Waiting for Discord{count_part} · {short_mic}")
            else:
                p_dot = "●" if float(levels.get("partner") or 0.0) >= 0.008 else "○"
                label = "Audio" if mode == "endpoint" else "Discord"
                self.voice_strip_status_var.set(f"Mic {mic_dot} · {label} {p_dot}{count_part} · {short_mic}")

    def show_live_voice(self):
        from .voice_transcript_ui import LiveVoiceDialog
        dlg = self._live_voice_dialog
        if dlg is not None and dlg.root.winfo_exists():
            dlg.refresh_devices()
            dlg.refresh()
            dlg.refresh_transcript()
            dlg.root.deiconify()
            dlg.root.lift()
            return dlg
        self._live_voice_dialog = LiveVoiceDialog(self)
        return self._live_voice_dialog

    def answer_last_60s(self):
        typed = self.editor.get("1.0", "end-1c").strip()
        rev = self._sync_draft_revision() if typed else None
        self._hide_image_unsupported()
        self._clear_clarifying_card()
        self._clear_starters()
        ok = self.engine.submit_answer_60s(typed, draft_revision=rev)
        if ok:
            self._transcript_stick_bottom = True
            self._schedule_scroll_bottom(reset_retries=True)
            if rev is not None and getattr(self.engine, "_last_consumed_draft_rev", None) == rev:
                self._consume_draft_if_matching(rev)
        return ok

    def toggle_voice_pause(self):
        if not self.engine.local_listening:
            return False
        paused = not self.engine.local_listening_paused
        self.engine.pause_local_listening(paused)
        self._sync_voice_strip()
        return paused

    def clear_live_voice(self):
        self.engine.clear_voice_transcript()
        self._sync_voice_strip()
        return True

    def _show_image_unsupported(self, payload):
        self._pending_image_unsupported = dict(payload or {})
        msg = str(self._pending_image_unsupported.get("message") or "This model can't see images — send without screenshot?")
        self._image_unsupported_var.set(msg)
        self._image_unsupported_flow.show(
            self.fresh_thread_snap_button,
            bool(self._pending_image_unsupported.get("can_fresh_thread")),
        )
        if not self.image_unsupported_bar.winfo_manager():
            self.image_unsupported_bar.pack(side="bottom", fill="x", after=self.snap_strip, pady=(2, 0))
        self._image_unsupported_flow.layout()

    def _hide_image_unsupported(self):
        self._pending_image_unsupported = None
        if self.image_unsupported_bar.winfo_manager():
            self.image_unsupported_bar.pack_forget()

    def _confirm_send_without_screenshot(self):
        pending = self._pending_image_unsupported
        if not pending:
            return False
        self._hide_image_unsupported()
        if pending.get("origin") == ORIGIN_RETRY:
            self._hide_retry()
        return self.send_text(
            pending.get("text", ""),
            clear_draft=(pending.get("draft_revision") is not None),
            origin=pending.get("origin"),
            draft_revision=pending.get("draft_revision"),
            force_text_only=True,
            answer_60s=bool(pending.get("answer_60s")),
            typed_question=pending.get("typed_question", ""),
        )

    def _confirm_send_fresh_thread(self):
        pending = self._pending_image_unsupported
        if not pending:
            return False
        self._hide_image_unsupported()
        if pending.get("origin") == ORIGIN_RETRY:
            self._hide_retry()
        return self.send_text(
            pending.get("text", ""),
            clear_draft=(pending.get("draft_revision") is not None),
            origin=pending.get("origin"),
            draft_revision=pending.get("draft_revision"),
            force_fresh_thread=True,
            capture_fresh_for_retry=bool(pending.get("capture_fresh_for_retry")),
            answer_60s=bool(pending.get("answer_60s")),
            typed_question=pending.get("typed_question", ""),
        )

    def show_privacy_masks(self):
        if self._mask_dialog is not None and not self._mask_dialog.closed:
            self._mask_dialog.root.lift()
            return
        self._mask_dialog = PrivacyMaskDialog(self)

    def show_sessions(self):
        if self._sessions_dialog is not None and not self._sessions_dialog.closed:
            self._sessions_dialog.reload()
            self._sessions_dialog.root.lift()
            return
        self._sessions_dialog = SessionSwitchDialog(self)

    def show_session_review(self):
        if self._review_dialog is not None and not self._review_dialog.closed:
            self._review_dialog.root.lift()
            return
        self._review_dialog = SessionReviewDialog(self)

    def show_api_access(self):
        from .api_access_ui import AIAccessDialog
        if self._api_access_dialog is not None and not self._api_access_dialog.closed:
            self._api_access_dialog.root.lift()
            return
        self._api_access_dialog = AIAccessDialog(self)

    def show_legacy_gate(self):
        if self._legacy_gate_dialog is not None and not self._legacy_gate_dialog.closed:
            self._legacy_gate_dialog.root.lift()
            return
        self._legacy_gate_dialog = LegacyWorkspaceGateDialog(self)

    # -- Transcript & Discovery cards rendering ---------------------------------------------------

    def _open_link(self, url):
        safe = valid_http_url(url)
        if safe:
            try:
                opened = webbrowser.open(safe)
            except (OSError, webbrowser.Error):
                opened = False
            if opened is False:
                self.status.set(LINK_FAILED)

    def _copy_text(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status.set("Copied to clipboard.")
        except Exception:
            self.status.set(COPY_FAILED)

    # -- Waiting time & passive unread cue (text only: nothing here shows, raises or focuses a window)

    def _apply_caption(self):
        shown = self.unread.caption(self.caption)
        self.root.title(shown)
        self.chrome.caption.set(shown)

    def _reply_in_view(self):
        """True when a reply arriving now would be seen: window shown, focused, transcript at the bottom."""
        try:
            if self.root.state() != "normal":
                return False
            focused = self.root.focus_displayof() is not None
        except KeyError:
            focused = True  # focus sits in a Tk popup that tkinter has no object for
        except Exception:
            return False
        return focused and self._transcript_stick_bottom

    def replies_seen(self, *, notice=False):
        """Clear the unread cue; with `notice`, say how many replies arrived unseen. Returns that count."""
        count = self.unread.clear()
        if count:
            self._apply_caption()
            if notice:
                self.set_notice(reply_status.hidden_notice(count))
        return count

    def _on_focus_in(self, _event=None):
        if not self.closed and self.unread.count:
            self.replies_seen()

    def _refresh_busy_status(self):
        """Show the time waited so far in the status line while a reply is pending."""
        if not self._main_busy or self._busy_started is None:
            return
        now = self.engine.clock()
        shown = self.status.get()
        if shown != self._busy_shown:
            if shown != self._busy_foreign:
                self._busy_foreign, self._busy_resume_at = shown, now + BUSY_STATUS_HOLD
            if now < self._busy_resume_at:
                return
        self._busy_foreign = None
        self._busy_shown = reply_status.busy_text(self._busy_base, self._busy_started, now)
        if shown != self._busy_shown:
            self.status.set(self._busy_shown)

    def _clear_turn_cards(self):
        """Release all turn-card marks and elision tags cleanly without touching saved transcripts."""
        if not self.closed and self.transcript.winfo_exists():
            for rec in self._turn_cards:
                for tag in (rec["toggle_tag"], rec["body_tag"]):
                    try:
                        self.transcript.tag_delete(tag)
                    except Exception:
                        pass
            try:
                stale = [m for m in self.transcript.mark_names() if m.startswith("turn-chev-")]
                if stale:
                    self.transcript.mark_unset(*stale)
            except Exception:
                pass
        self._turn_cards.clear()
        self._turn_card_map.clear()
        self._active_turn_card = None

    def _bind_turn_header(self, tag, turn_id):
        default_cursor = getattr(self.transcript, "_default_cursor", "xterm")
        self.transcript.tag_bind(tag, "<Button-1>", lambda _e, tid=turn_id: (self.toggle_turn_card(tid), "break")[1])
        self.transcript.tag_bind(tag, "<Enter>", lambda _e: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind(tag, "<Leave>", lambda _e: self.transcript.configure(cursor=default_cursor))

    def _sync_collapse_turns_button(self):
        cards_with_body = [c for c in self._turn_cards if c["has_body"]]
        if len(cards_with_body) < 2:
            if self.collapse_turns_btn.winfo_manager():
                self.collapse_turns_btn.pack_forget()
            return
        older = cards_with_body[:-1]
        any_older_open = any(not c["collapsed"] for c in older)
        self.collapse_turns_btn.configure(text="Collapse older" if any_older_open else "Expand all")
        if not self.collapse_turns_btn.winfo_manager():
            self.collapse_turns_btn.pack(side="right", padx=(4, 0))
        if not self.reply_bar.winfo_manager():
            self.reply_bar.pack(side="bottom", before=self._transcript_frame, fill="x", pady=(2, 0))

    def toggle_turn_card(self, turn_id, *, force_expanded=None):
        """Collapse or expand a Q&A turn card in-place via Tk elision (zero AI calls, no focus/scroll jump)."""
        rec = self._turn_card_map.get(turn_id)
        if rec is None or not rec["has_body"] or self.closed or not self.transcript.winfo_exists():
            return None
        new_collapsed = (not force_expanded) if force_expanded is not None else (not rec["collapsed"])
        if new_collapsed == rec["collapsed"]:
            return new_collapsed
        y_top = self.transcript.yview()[0]
        self._cancel_scroll_bottom()
        self._transcript_preserving_scroll = True
        try:
            rec["collapsed"] = new_collapsed
            self.transcript.tag_configure(rec["body_tag"], elide=new_collapsed)
            cmark = rec["chevron_mark"]
            if cmark in set(self.transcript.mark_names()):
                pos = self.transcript.index(cmark)
                self.transcript.configure(state="normal")
                self.transcript.delete(pos, f"{pos}+1c")
                self.transcript.insert(pos, "▸" if new_collapsed else "▾", ("turn_hdr", "turn_hdr_chevron", rec["toggle_tag"]))
                self.transcript.configure(state="disabled")
            self.transcript.yview_moveto(y_top)
        finally:
            self._transcript_preserving_scroll = False
            self._sync_stick_bottom_from_viewport()
        self._sync_collapse_turns_button()
        return new_collapsed

    def toggle_older_turns(self):
        cards_with_body = [c for c in self._turn_cards if c["has_body"]]
        if len(cards_with_body) < 2:
            return
        older = cards_with_body[:-1]
        any_older_open = any(not c["collapsed"] for c in older)
        for rec in older:
            self.toggle_turn_card(rec["id"], force_expanded=(not any_older_open))
        if not any_older_open and cards_with_body[-1]["collapsed"]:
            self.toggle_turn_card(cards_with_body[-1]["id"], force_expanded=True)

    def _clear_reply_folds(self):
        """Release all fold marks, tag bindings, detail links, and state without touching saved transcripts."""
        if not self.closed and self.transcript.winfo_exists():
            link_map = getattr(self.transcript, "_md_links", None)
            for rec in self._reply_folds:
                if isinstance(link_map, dict):
                    for ltag in rec["detail_link_tags"]:
                        link_map.pop(ltag, None)
                        try:
                            self.transcript.tag_delete(ltag)
                        except Exception:
                            pass
                try:
                    self.transcript.tag_delete(rec["toggle_tag"])
                except Exception:
                    pass
            try:
                stale_marks = [m for m in self.transcript.mark_names() if m.startswith("reply-fold-")]
                if stale_marks:
                    self.transcript.mark_unset(*stale_marks)
            except Exception:
                pass
        self._reply_folds.clear()
        self._reply_fold_map.clear()
        self._latest_reply_fold_id = None

    def _bind_fold_toggle(self, tag, fold_id):
        default_cursor = getattr(self.transcript, "_default_cursor", "xterm")
        self.transcript.tag_bind(tag, "<Button-1>", lambda _e, fid=fold_id: (self.toggle_reply_detail(fid), "break")[1])
        self.transcript.tag_bind(tag, "<Enter>", lambda _e: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind(tag, "<Leave>", lambda _e: self.transcript.configure(cursor=default_cursor))

    def _attach_reply_fold(self, fold, *, reply_index, turn_start, turn_body_tag=None):
        self._reply_fold_counter += 1
        fold_id = f"fold-{self._reply_fold_counter}"
        turn_mark = f"reply-fold-turn-{fold_id}"
        start_mark = f"reply-fold-start-{fold_id}"
        end_mark = f"reply-fold-end-{fold_id}"
        toggle_tag = f"reply-fold-toggle-{fold_id}"
        label = fold_toggle_label(fold, expanded=False)

        extra_card = ("turn_body", turn_body_tag) if turn_body_tag else ("turn_body",)
        self.transcript.mark_set(turn_mark, turn_start)
        self.transcript.mark_gravity(turn_mark, "left")
        self.transcript.mark_set(start_mark, "end-1c")
        self.transcript.mark_gravity(start_mark, "left")
        self.transcript.insert("end", "\n", ("body", "assistant", *extra_card))
        self.transcript.insert("end", label, ("body", "assistant", "md_more", toggle_tag, *extra_card))
        self.transcript.mark_set(end_mark, "end-1c")
        self.transcript.mark_gravity(end_mark, "left")
        self._bind_fold_toggle(toggle_tag, fold_id)

        rec = {
            "id": fold_id,
            "reply_index": reply_index,
            "fold": fold,
            "expanded": False,
            "turn_mark": turn_mark,
            "start_mark": start_mark,
            "end_mark": end_mark,
            "toggle_tag": toggle_tag,
            "turn_body_tag": turn_body_tag,
            "detail_link_tags": [],
        }
        self._reply_folds.append(rec)
        self._reply_fold_map[fold_id] = rec
        return rec

    def _fold_id_at_index(self, index="insert"):
        if self.closed or not self.transcript.winfo_exists():
            return None
        try:
            tags = self.transcript.tag_names(index)
        except Exception:
            tags = ()
        for tag in tags:
            if tag.startswith("reply-fold-toggle-"):
                fid = tag[len("reply-fold-toggle-"):]
                if fid in self._reply_fold_map:
                    return fid
        names = set(self.transcript.mark_names())
        for rec in self._reply_folds:
            tmark, emark = rec["turn_mark"], rec["end_mark"]
            if tmark in names and emark in names:
                try:
                    if self.transcript.compare(index, ">=", tmark) and self.transcript.compare(index, "<=", emark):
                        return rec["id"]
                except Exception:
                    continue
        return None

    def _on_transcript_activate_fold(self, _event=None):
        fid = self._fold_id_at_index("insert")
        if fid is not None:
            self.toggle_reply_detail(fid)
            return "break"
        return None

    def toggle_reply_detail(self, fold_id, *, refresh_find=True):
        """Expand or collapse an assistant reply's extra detail in-place with zero model calls.

        Never steals focus and never jumps the transcript scroll to the end.
        """
        rec = self._reply_fold_map.get(fold_id)
        if rec is None or self.closed or not self.transcript.winfo_exists():
            return None
        start_mark = rec["start_mark"]
        end_mark = rec["end_mark"]
        marks = set(self.transcript.mark_names())
        if start_mark not in marks or end_mark not in marks:
            return None

        y_top = self.transcript.yview()[0]
        new_expanded = not rec["expanded"]

        link_map = getattr(self.transcript, "_md_links", None)
        if isinstance(link_map, dict):
            for ltag in rec["detail_link_tags"]:
                link_map.pop(ltag, None)
                try:
                    self.transcript.tag_delete(ltag)
                except Exception:
                    pass
        rec["detail_link_tags"] = []

        self._cancel_scroll_bottom()
        self._transcript_preserving_scroll = True
        try:
            self.transcript.configure(state="normal")
            self.transcript.delete(start_mark, end_mark)
            self.transcript.mark_gravity(end_mark, "right")
            extra_card = ("turn_body", rec["turn_body_tag"]) if rec.get("turn_body_tag") else ("turn_body",)
            if new_expanded:
                self.transcript.insert(end_mark, "\n", ("body", "assistant", *extra_card))
                rec["detail_link_tags"] = insert_markdown(
                    self.transcript,
                    rec["fold"].detail,
                    "assistant",
                    index=end_mark,
                    on_link=self._open_link,
                )
                self.transcript.insert(end_mark, "\n", ("body", "assistant", *extra_card))
                self.transcript.insert(
                    end_mark,
                    fold_toggle_label(rec["fold"], expanded=True),
                    ("body", "assistant", "md_more", rec["toggle_tag"], *extra_card),
                )
            else:
                self.transcript.insert(end_mark, "\n", ("body", "assistant", *extra_card))
                self.transcript.insert(
                    end_mark,
                    fold_toggle_label(rec["fold"], expanded=False),
                    ("body", "assistant", "md_more", rec["toggle_tag"], *extra_card),
                )
            self.transcript.tag_add("turn_body", start_mark, end_mark)
            if rec.get("turn_body_tag"):
                self.transcript.tag_add(rec["turn_body_tag"], start_mark, end_mark)
            self.transcript.mark_gravity(end_mark, "left")
            self.transcript.configure(state="disabled")
            rec["expanded"] = new_expanded

            if fold_id == self._latest_reply_fold_id:
                self.more_reply_btn.configure(text="Less" if new_expanded else "More")
            if refresh_find and self._find_bar.winfo_manager():
                self._update_find()
            self.transcript.yview_moveto(y_top)
        finally:
            self._transcript_preserving_scroll = False
            self._sync_stick_bottom_from_viewport()
        return new_expanded

    def toggle_last_reply_detail(self):
        if self._latest_reply_fold_id:
            return self.toggle_reply_detail(self._latest_reply_fold_id)
        return None

    # -- Sticky-to-bottom transcript scrolling ----------------------------------------------------

    def _is_transcript_at_bottom(self, tolerance=0.02):
        if self.closed or not self.transcript.winfo_exists():
            return True
        try:
            _first, last = self.transcript.yview()
            return float(last) >= (1.0 - tolerance)
        except Exception:
            return True

    def _cancel_scroll_bottom(self):
        if self._scroll_bottom_after_id is not None:
            try:
                self.root.after_cancel(self._scroll_bottom_after_id)
            except Exception:
                pass
            self._scroll_bottom_after_id = None

    def _sync_transcript_layout(self):
        try:
            self.transcript.tk.call(self.transcript._w, "sync")
        except Exception:
            pass

    def _sync_stick_bottom_from_viewport(self):
        if self.closed or not self.transcript.winfo_exists():
            return
        self._transcript_stick_bottom = self._is_transcript_at_bottom()
        try:
            self._transcript_last_top_index = str(self.transcript.index("@0,0"))
        except Exception:
            pass

    def _apply_scroll_bottom_now(self):
        if self.closed or not self.transcript.winfo_exists():
            return
        self._transcript_auto_scrolling = True
        try:
            self._sync_transcript_layout()
            self.transcript.see("end")
            self.transcript.yview_moveto(1.0)
            try:
                self._scroll_bottom_settled_yview = tuple(float(v) for v in self.transcript.yview())
            except Exception:
                self._scroll_bottom_settled_yview = None
            try:
                self._transcript_last_top_index = str(self.transcript.index("@0,0"))
            except Exception:
                pass
        finally:
            self._transcript_auto_scrolling = False

    def _schedule_scroll_bottom(self, *, reset_retries=False):
        if reset_retries:
            self._scroll_bottom_retries = 0
            self._scroll_bottom_settled_yview = None
        if self.closed or not self.transcript.winfo_exists() or not self._transcript_stick_bottom:
            return
        if self._scroll_bottom_after_id is None:
            self._scroll_bottom_after_id = self.root.after_idle(self._flush_scroll_bottom)

    def _flush_scroll_bottom(self):
        self._scroll_bottom_after_id = None
        if self.closed or not self.transcript.winfo_exists() or not self._transcript_stick_bottom:
            return
        self._apply_scroll_bottom_now()

    def _scroll_transcript_to_bottom(self, *, force=False):
        if force:
            self._transcript_stick_bottom = True
        if not self._transcript_stick_bottom:
            return
        self._scroll_bottom_retries = 0
        self._scroll_bottom_settled_yview = None
        self._apply_scroll_bottom_now()
        self._schedule_scroll_bottom(reset_retries=False)

    def _on_transcript_scrollbar(self, *args):
        self._cancel_scroll_bottom()
        self.transcript.yview(*args)
        self._sync_stick_bottom_from_viewport()

    def _on_transcript_mousewheel(self, event):
        delta = getattr(event, "delta", 0) or 0
        if delta > 0:
            self._transcript_stick_bottom = False
            self._cancel_scroll_bottom()
        elif delta < 0:
            self.root.after_idle(self._sync_stick_bottom_from_viewport)

    def _on_transcript_wheel_up(self, _event):
        self._transcript_stick_bottom = False
        self._cancel_scroll_bottom()

    def _on_transcript_wheel_down(self, _event):
        self.root.after_idle(self._sync_stick_bottom_from_viewport)

    def _on_transcript_keypress(self, event):
        key = getattr(event, "keysym", "")
        if key in ("Up", "Prior", "Home"):
            self._transcript_stick_bottom = False
            self._cancel_scroll_bottom()
        elif key in ("Down", "Next", "End"):
            self.root.after_idle(self._sync_stick_bottom_from_viewport)

    def _on_transcript_configure(self, _event=None):
        if self._transcript_stick_bottom and not self._transcript_preserving_scroll:
            self._schedule_scroll_bottom(reset_retries=True)

    def _on_transcript_yscroll(self, first, last):
        self._transcript_scrollbar.set(first, last)
        if self.closed or not self.transcript.winfo_exists():
            return
        try:
            f_val, l_val = float(first), float(last)
        except (TypeError, ValueError):
            return
        if self._transcript_auto_scrolling or self._transcript_preserving_scroll:
            try:
                self._transcript_last_top_index = str(self.transcript.index("@0,0"))
            except Exception:
                pass
            return
        try:
            cur_top = str(self.transcript.index("@0,0"))
        except Exception:
            cur_top = self._transcript_last_top_index
        moved_up = False
        try:
            moved_up = bool(self.transcript.compare(cur_top, "<", self._transcript_last_top_index))
        except Exception:
            moved_up = False
        self._transcript_last_top_index = cur_top
        if l_val >= 0.995:
            self._transcript_stick_bottom = True
            if self.unread.count and self._reply_in_view():
                self.replies_seen()  # scrolled back down to the reply while looking at the window
            return
        if moved_up:
            self._transcript_stick_bottom = False
            self._cancel_scroll_bottom()
            return
        if self._transcript_stick_bottom and self.transcript.winfo_height() > 20:
            cur_pair = (f_val, l_val)
            if cur_pair != self._scroll_bottom_settled_yview and self._scroll_bottom_retries < 4:
                self._scroll_bottom_retries += 1
                self._schedule_scroll_bottom(reset_retries=False)

    def _append_chat_line(self, role, text, *, scroll=True, voice_derived=False):
        should_stick = (role == "user") or self._transcript_stick_bottom or self._is_transcript_at_bottom()
        prev_auto = self._transcript_auto_scrolling
        self._transcript_auto_scrolling = True
        try:
            self.transcript.configure(state="normal")
            if role == "user":
                self._turn_card_counter += 1
                tid = f"turn-{self._turn_card_counter}"
                toggle_tag = f"turn-toggle-{tid}"
                body_tag = f"turn-body-{tid}"
                chevron_mark = f"turn-chev-{tid}"
                if self.transcript.index("end-1c") != "1.0":
                    self.transcript.insert("end", "\n\n", ("turn_gap",))
                self.transcript.mark_set(chevron_mark, "end-1c")
                self.transcript.mark_gravity(chevron_mark, "left")
                hdr_start = self.transcript.index("end-1c")
                self.transcript.insert("end", "▾ ", ("turn_hdr", "turn_hdr_chevron", toggle_tag))
                insert_markdown(self.transcript, text, "user", index="end", on_link=self._open_link)
                hdr_end = self.transcript.index("end-1c")
                self.transcript.tag_add("turn_hdr", hdr_start, hdr_end)
                self.transcript.tag_add(toggle_tag, hdr_start, hdr_end)
                self.transcript.tag_configure(body_tag, elide=False)
                self._bind_turn_header(toggle_tag, tid)
                rec = {
                    "id": tid,
                    "toggle_tag": toggle_tag,
                    "body_tag": body_tag,
                    "chevron_mark": chevron_mark,
                    "collapsed": False,
                    "has_body": False,
                    "question": text,
                }
                self._turn_cards.append(rec)
                self._turn_card_map[tid] = rec
                self._active_turn_card = rec
            elif role == "assistant":
                parent_turn = self._active_turn_card if (self._active_turn_card and not self._active_turn_card["has_body"]) else None
                body_tag = parent_turn["body_tag"] if parent_turn else None
                body_range_start = self.transcript.index("end-1c")
                if self.transcript.index("end-1c") != "1.0":
                    self.transcript.insert("end", "\n", ("turn_body", body_tag) if body_tag else ("turn_body",))
                body_start = self.transcript.index("end-1c")
                fold = split_reply_fold(text)
                if fold is not None and fold.has_detail:
                    insert_markdown(self.transcript, fold.lead, "assistant", index="end", on_link=self._open_link)
                    rec = self._attach_reply_fold(
                        fold, reply_index=len(self._reply_messages), turn_start=body_start, turn_body_tag=body_tag,
                    )
                    self._latest_reply_fold_id = rec["id"]
                else:
                    insert_markdown(self.transcript, text, "assistant", index="end", on_link=self._open_link)
                    self._latest_reply_fold_id = None
                body_end = self.transcript.index("end-1c")
                self.transcript.tag_add("turn_body", body_range_start, body_end)
                if body_tag:
                    self.transcript.tag_add(body_tag, body_range_start, body_end)
                if parent_turn is not None:
                    parent_turn["has_body"] = True
                    self._active_turn_card = None
                self._reply_messages.append(text)
                self._reply_voice_flags.append(bool(voice_derived))
                self.view.history_cache[self.view.selection_key] = [
                    Message(str(i), "assistant", m, 0.0)
                    for i, m in enumerate(self._reply_messages)
                ]
                self._refresh_reply_bar(text, voice_derived=bool(voice_derived))
                self._sync_collapse_turns_button()
            else:
                labels = {
                    "kickoff": "KICKOFF",
                    "companion_note": "COMPANION NOTE",
                    "question": "QUICK CHECK",
                    "system": "SESSION",
                }
                tag = role if role in ("kickoff", "system", "companion_note") else "kickoff"
                parent_turn = (
                    self._active_turn_card
                    if role == "system" and self._active_turn_card and not self._active_turn_card["has_body"]
                    else None
                )
                if parent_turn is not None:
                    btag = parent_turn["body_tag"]
                    start = self.transcript.index("end-1c")
                    self.transcript.insert("end", f"\n{text}", (tag, "turn_note", btag))
                    self.transcript.tag_add(btag, start, "end-1c")
                    parent_turn["has_body"] = True
                    self._active_turn_card = None
                    self._sync_collapse_turns_button()
                else:
                    if self.transcript.index("end-1c") != "1.0":
                        self.transcript.insert("end", "\n\n", ("turn_gap",))
                    self.transcript.insert("end", f"[{labels.get(role, role.upper())}]\n{text}", (tag, "turn_note"))
            self.transcript.configure(state="disabled")
        finally:
            self._transcript_auto_scrolling = prev_auto
        if scroll:
            if should_stick:
                self._scroll_transcript_to_bottom(force=(role == "user"))
            else:
                self._sync_stick_bottom_from_viewport()

    def _render_session_history(self):
        self._clear_reply_folds()
        self._clear_turn_cards()
        self._cancel_scroll_bottom()
        self._transcript_stick_bottom = True
        self._transcript_last_top_index = "1.0"
        self._transcript_auto_scrolling = True
        try:
            self.transcript.configure(state="normal")
            self.transcript.delete("1.0", "end")
            self.transcript._md_links = {}
            self.transcript.configure(state="disabled")
            self._reply_messages.clear()
            self._reply_voice_flags.clear()
            for entry in self.engine.meta.get("transcript", []):
                self._append_chat_line(
                    entry.get("role", "system"),
                    entry.get("text", ""),
                    scroll=False,
                    voice_derived=bool(entry.get("voice_derived", False)),
                )
        finally:
            self._transcript_auto_scrolling = False
        if not self._reply_messages:
            for btn in self._cmd_buttons:
                btn.destroy()
            self._cmd_buttons = []
            if self.more_reply_btn.winfo_manager():
                self.more_reply_btn.pack_forget()
            if self.collapse_turns_btn.winfo_manager():
                self.collapse_turns_btn.pack_forget()
            if self.reply_bar.winfo_manager():
                self.reply_bar.pack_forget()
        self._sync_collapse_turns_button()
        self._scroll_transcript_to_bottom(force=True)
        self.caption = f"WoW Companion · {self.engine.meta['name']}"
        self.unread.clear()
        self._apply_caption()
        self.id = self.engine.meta["id"]
        self.view.journal_id = self.id
        self._sync_starters()

    def _refresh_reply_bar(self, reply_text, *, voice_derived=False):
        from tkinter import ttk
        for btn in self._cmd_buttons:
            btn.destroy()
        self._cmd_buttons = []
        self.save_note_btn.configure(state="disabled" if voice_derived else "normal")
        latest_rec = self._reply_fold_map.get(self._latest_reply_fold_id) if self._latest_reply_fold_id else None
        if latest_rec is not None:
            self.more_reply_btn.configure(text="Less" if latest_rec["expanded"] else "More")
            if not self.more_reply_btn.winfo_manager():
                self.more_reply_btn.pack(side="left", padx=(0, 4))
        elif self.more_reply_btn.winfo_manager():
            self.more_reply_btn.pack_forget()
        for cmd in extract_commands(reply_text)[:2]:
            label = cmd.splitlines()[0][:24]
            btn = ttk.Button(
                self.reply_bar, text=f"Copy: {label}", style="Agent.TButton",
                command=lambda c=cmd: self._copy_text(c),
            )
            btn.pack(side="left", padx=(0, 4))
            self._cmd_buttons.append(btn)
        if not self.reply_bar.winfo_manager():
            self.reply_bar.pack(side="bottom", before=self._transcript_frame, fill="x", pady=(2, 0))

    def _latest_reply_is_voice_derived(self):
        if not self._reply_messages:
            return False
        if len(self._reply_voice_flags) == len(self._reply_messages):
            return bool(self._reply_voice_flags[-1])
        return False

    def copy_last_reply(self):
        if self._reply_messages:
            self._copy_text(self._reply_messages[-1])

    def save_last_reply_note(self):
        if not self._reply_messages:
            return False
        if self._latest_reply_is_voice_derived():
            self.status.set("Replies that used voice aren't saved.")
            return False
        body = self._reply_messages[-1]
        try:
            JournalService(self.engine.journal_storage).add(
                self.view.journal_id, self.engine.meta["name"][:80],
                body[:8000], str(uuid.uuid4()),
            )
            self.engine.store.append_trace(self.engine.meta["id"], "saved_note")
            self.status.set("Saved reply. Read it in ⚙ → Saved notes…" if self.engine.simple_mode or self.engine.advanced_mode
                            else "Saved reply. Read it in ⚙ → Game & setup → Saved notes…")
            return True
        except ChatError as error:
            self.status.set(str(error))
            return False

    def _proximity_key(self):
        char = self.engine.narrative.data["character"]
        c = char.get("coords")
        xy = (c.get("x"), c.get("y")) if isinstance(c, dict) and c.get("x") is not None else None
        return (char.get("zone"), xy, char.get("level"))

    def _ordered_discoveries(self):
        active = self.engine.all_active_discoveries() if hasattr(self.engine, "all_active_discoveries") else (
            self.engine.discoveries.active() if self.engine.discoveries else []
        )
        char = self.engine.narrative.data["character"]
        cur_zone, cur_coords, cur_level = char.get("zone"), char.get("coords"), char.get("level")
        prox_map = {item["id"]: discovery_proximity(item, cur_zone, cur_coords) for item in active}
        diff_map = {item["id"]: discovery_difficulty(item, cur_level) for item in active}
        self._discovery_proximity = prox_map
        self._discovery_difficulty = diff_map
        self._last_proximity_key = self._proximity_key()

        def _tier_bucket(item):
            tier = (diff_map.get(item["id"]) or {}).get("tier", "unknown")
            if tier == "red":
                return 2
            if tier == "gray":
                return 1
            return 0

        def _diff_rank(item):
            return (diff_map.get(item["id"]) or {}).get("sort_rank", 3)

        pinned = [item for item in active if item.get("pinned")]
        unpinned = [item for item in active if not item.get("pinned")]

        pinned_nearby = [item for item in pinned if (prox_map.get(item["id"]) or {}).get("nearby")]
        pinned_nearby.sort(key=lambda item: (prox_map[item["id"]]["distance"], -float(item.get("created_at") or 0.0)))
        pinned_far = [item for item in pinned if not (prox_map.get(item["id"]) or {}).get("nearby")]
        pinned_far.sort(key=lambda item: float(item.get("pinned_at") or item.get("created_at") or 0.0), reverse=True)

        # Uncapped simultaneous Smart Focus highlights: attainable closest coordinate distance wins priority.
        nearby = [item for item in unpinned if (prox_map.get(item["id"]) or {}).get("nearby")]
        nearby.sort(
            key=lambda item: (_tier_bucket(item), prox_map[item["id"]]["distance"], _diff_rank(item), -float(item.get("created_at") or 0.0))
        )

        far = [item for item in unpinned if not (prox_map.get(item["id"]) or {}).get("nearby")]
        far_same_coords = [item for item in far if prox_map.get(item["id"]) is not None]
        far_same_coords.sort(
            key=lambda item: (_tier_bucket(item), prox_map[item["id"]]["distance"], _diff_rank(item), -float(item.get("created_at") or 0.0))
        )
        far_same_nocoords = [
            item for item in reversed(far)
            if prox_map.get(item["id"]) is None and _zone_matches(item.get("zone"), cur_zone)
        ]
        far_same_nocoords.sort(key=lambda item: (_diff_rank(item), -float(item.get("created_at") or 0.0)))
        far_other = [
            item for item in reversed(far)
            if prox_map.get(item["id"]) is None and not _zone_matches(item.get("zone"), cur_zone)
        ]
        far_other.sort(key=lambda item: (_diff_rank(item), -float(item.get("created_at") or 0.0)))
        return pinned_nearby + pinned_far + nearby + far_same_coords + far_same_nocoords + far_other

    def _visible_discoveries(self, ordered=None):
        """Return (visible_items, hidden_cap_count).

        Applies WoW out-of-range (red) level filtering when enabled (always keeping starred ★ and
        expanded cards), then applies the Beginner 10-card soft cap non-destructively.
        """
        items = self._ordered_discoveries() if ordered is None else ordered
        red_total = sum(
            1 for item in items
            if (self._discovery_difficulty.get(item["id"]) or {}).get("out_of_range")
        )
        self._red_total_count = red_total
        if self.engine.scouts_hide_red:
            eligible = []
            hidden_red = 0
            for item in items:
                is_red = bool((self._discovery_difficulty.get(item["id"]) or {}).get("out_of_range"))
                if is_red and not item.get("pinned") and item["id"] not in self._expanded_discoveries:
                    hidden_red += 1
                    continue
                eligible.append(item)
            self._hidden_red_count = hidden_red
        else:
            eligible = items
            self._hidden_red_count = 0

        if self.engine.advanced_mode:
            return eligible, 0
        protected = {
            item["id"]
            for item in eligible
            if item.get("pinned")
            or (self._discovery_proximity.get(item["id"]) or {}).get("nearby")
            or item["id"] in self._expanded_discoveries
        }
        chosen = set(protected)
        if len(chosen) < BEGINNER_SCOUT_SOFT_CAP:
            for item in eligible:
                if item["id"] not in chosen:
                    chosen.add(item["id"])
                    if len(chosen) >= BEGINNER_SCOUT_SOFT_CAP:
                        break
        visible = [item for item in eligible if item["id"] in chosen]
        return visible, max(0, len(eligible) - len(visible))

    def _ensure_scouts_window(self, *, show=True):
        if self._scouts_window is None or self._scouts_window.closed:
            self._scouts_window = ScoutsWindow(self)
        if show and not self.engine.simple_mode:
            self._scouts_window.show()
        return self._scouts_window

    def _scouts_host(self):
        """Return the active Scouts rendering surface (detached ScoutsWindow or inline drawer)."""
        if self.engine.scouts_detached and self._scouts_window is not None and not self._scouts_window.closed:
            sw = self._scouts_window
            return {
                "detached": True,
                "root": sw.root,
                "canvas": sw.canvas,
                "inner": sw.inner,
                "scrollbar": sw.scrollbar,
                "window_id": sw.window_id,
                "header_var": sw.header_var,
                "header_label": sw.header_label,
                "clear_btn": sw.clear_unpinned_btn,
                "pin_btn": sw.copy_pinned_pins_btn,
                "collapse_btn": sw.collapse_all_btn,
                "dock_btn": sw.dock_btn,
                "filter_btn": sw.filter_btn,
                "bounds": sw.bounds,
            }
        return {
            "detached": False,
            "root": self.root,
            "canvas": self._cards_canvas,
            "inner": self._cards_inner,
            "scrollbar": self._cards_scrollbar,
            "window_id": self._cards_window_id,
            "header_var": self._cards_header_var,
            "header_label": self._cards_header_label,
            "clear_btn": self._clear_unpinned_btn,
            "pin_btn": self._copy_pinned_pins_btn,
            "collapse_btn": self._collapse_all_btn,
            "dock_btn": None,
            "filter_btn": None,
            "bounds": self.bounds,
        }

    def _sync_scouts_toolbar(self, ordered=None):
        if self.closed or not self.root.winfo_exists():
            return
        if self.engine.simple_mode:
            if self.scouts_toggle_button.winfo_manager():
                self.scouts_toggle_button.pack_forget()
            return
        items = self._ordered_discoveries() if ordered is None else ordered
        total = len(items)
        shown = max(0, total - self._hidden_red_count)
        nearby = sum(1 for item in items if (self._discovery_proximity.get(item["id"]) or {}).get("nearby"))
        running = self.engine.active_subagents
        if nearby:
            label = f"Scouts ({shown}·{nearby}!)"
        elif running > 0 and shown == 0:
            label = "Scouts (…)"
        elif shown:
            label = f"Scouts ({shown})"
        elif total:
            label = f"Scouts ({total})"
        else:
            label = "Scouts"
        if self.engine.scouts_detached:
            scouts_open = bool(self._scouts_window is not None and not self._scouts_window.closed and self._scouts_window.visible)
        else:
            scouts_open = bool(self._scouts_section.winfo_manager() and not self._scouts_collapsed)
        self.scouts_toggle_button.configure(
            text=label,
            style="Primary.TButton" if (nearby and not scouts_open) else "Agent.TButton",
        )
        self._action_flow.show(self.scouts_toggle_button, True)

    def toggle_scouts_panel(self):
        """Show or hide Scouts directly from the main interface without opening Settings."""
        if self.engine.simple_mode:
            return False
        if self.engine.scouts_detached:
            return self.toggle_scouts_window()
        visible_now = bool(self._scouts_section.winfo_manager() and not self._scouts_collapsed)
        if visible_now:
            self._scouts_collapsed = True
            self._scouts_force_visible = False
            self._render_discoveries(preserve_scroll=True)
            return False
        self._scouts_force_visible = True
        self._scouts_collapsed = False
        self._render_discoveries(preserve_scroll=True)
        return True

    def set_scouts_detached(self, detached):
        detached = self.engine.set_scouts_detached(detached)
        self.scouts_detached_var.set(detached)
        if detached:
            if not self.engine.simple_mode:
                self._ensure_scouts_window(show=True)
            else:
                self._sync_scouts_toolbar()
        else:
            if self._scouts_window is not None and not self._scouts_window.closed:
                self._scouts_window.close()
                self._scouts_window = None
            self._scouts_collapsed = False
            self._sync_scouts_toolbar()
        self._render_discoveries(preserve_scroll=False)
        self.manager.schedule_save()
        return detached

    def toggle_scouts_detached(self):
        return self.set_scouts_detached(self.scouts_detached_var.get())

    def toggle_scouts_window(self):
        if self.engine.simple_mode:
            return False
        if not self.engine.scouts_detached:
            self.set_scouts_detached(True)
            return True
        if self._scouts_window is None or self._scouts_window.closed or not self._scouts_window.visible:
            self._ensure_scouts_window(show=True)
            return True
        self._scouts_window.hide()
        return False

    def set_scouts_hide_red(self, hide_red):
        hide_red = self.engine.set_scouts_hide_red(hide_red)
        self.scouts_hide_red_var.set(hide_red)
        self._render_discoveries(preserve_scroll=True)
        return hide_red

    def toggle_scouts_hide_red(self):
        return self.set_scouts_hide_red(self.scouts_hide_red_var.get())

    def _reflow_discovery_cards(self, width):
        title_wrap = max(120, int(width) - 108)
        for box in self._discovery_body_labels:
            if box.winfo_exists():
                self._fit_text_height(box)
        for lbl in self._discovery_title_labels:
            if lbl.winfo_exists():
                lbl.configure(wraplength=title_wrap)

    def _max_cards_viewport_height(self):
        body_h = self.body.winfo_height()
        if body_h <= 1:
            body_h = max(320, self.bounds.get("height", ACTIVE_DEFAULT_BOUNDS["height"]) - 90)
        return max(96, min(260, int(body_h * 0.34)))

    def _wire_selectable_text(self, widget):
        """Allow mouse drag-selection, Ctrl+C copy, and right-click Copy on read-only Text widgets."""
        def copy_selection(_event=None):
            try:
                selected = widget.get("sel.first", "sel.last")
            except Exception:
                return None
            if selected:
                self._copy_text(selected)
                return "break"
            return None

        def show_context_menu(event):
            popup = themed_menu(widget)
            try:
                selected = widget.get("sel.first", "sel.last")
            except Exception:
                selected = ""
            popup.add_command(
                label="Copy",
                state="normal" if selected else "disabled",
                command=lambda s=selected: self._copy_text(s) if s else None,
            )
            full_text = widget.get("1.0", "end-1c").strip()
            popup.add_command(
                label="Copy all",
                state="normal" if full_text else "disabled",
                command=lambda t=full_text: self._copy_text(t) if t else None,
            )
            try:
                popup.tk_popup(event.x_root, event.y_root)
            finally:
                try:
                    popup.grab_release()
                except Exception:
                    pass
            return "break"

        widget.bind("<Button-1>", lambda _e: widget.focus_set(), add="+")
        widget.bind("<Control-c>", copy_selection, add="+")
        widget.bind("<Control-C>", copy_selection, add="+")
        widget.bind("<Button-3>", show_context_menu, add="+")

    def _fit_text_height(self, widget):
        if self.closed or not widget.winfo_exists():
            return
        try:
            res = widget.count("1.0", "end", "displaylines")
            lines = int(res[0]) if isinstance(res, (tuple, list)) and res else int(res or 1)
        except Exception:
            lines = max(1, widget.get("1.0", "end-1c").count("\n") + 1)
        lines = max(1, min(lines, 18))
        if int(widget.cget("height")) != lines:
            widget.configure(height=lines)

    def _make_selectable_text(self, parent, text, *, font, fg, bg, scroll_cards=False):
        colors = palette(self.root)
        box = self.tk.Text(
            parent, height=1, width=1, wrap="word", bd=0, highlightthickness=0, relief="flat",
            bg=bg, fg=fg, font=font, padx=0, pady=0, cursor="xterm", exportselection=True,
            selectbackground=colors.SELECT, selectforeground=colors.TEXT,
            inactiveselectbackground=colors.SELECT,
        )
        box.insert("1.0", text)
        box.configure(state="disabled")
        self._wire_selectable_text(box)
        if scroll_cards:
            self._bind_cards_wheel(box)
        box.bind("<Configure>", lambda _e, w=box: (self._fit_text_height(w), self._sync_cards_viewport_height() if scroll_cards else None), add="+")
        return box

    def _on_cards_canvas_configure(self, event):
        if self.closed:
            return
        width = max(1, event.width)
        self._cards_canvas.itemconfigure(self._cards_window_id, width=width)
        if not self.engine.scouts_detached:
            self._reflow_discovery_cards(width)
        self._sync_cards_viewport_height()

    def _on_cards_mousewheel(self, event):
        if self.closed or not self._discovery_widgets:
            return
        host = self._scouts_host()
        if host["detached"]:
            if host["inner"].winfo_reqheight() <= max(1, host["canvas"].winfo_height()):
                return
            delta = -1 if event.delta > 0 else 1
            host["canvas"].yview_scroll(delta, "units")
            return "break"
        if self._scouts_collapsed:
            return
        if self._cards_inner.winfo_reqheight() <= self._max_cards_viewport_height():
            return
        delta = -1 if event.delta > 0 else 1
        self._cards_canvas.yview_scroll(delta, "units")
        return "break"

    def _bind_cards_wheel(self, widget):
        widget.bind("<MouseWheel>", self._on_cards_mousewheel, add="+")

    def _sync_cards_viewport_height(self):
        if self.closed:
            return
        host = self._scouts_host()
        if host["detached"]:
            if self._scouts_window is not None and not self._scouts_window.closed:
                self._scouts_window.sync_scrollregion()
            return
        if not self._cards_canvas.winfo_exists():
            return
        has_content = bool(
            self._discovery_widgets
            or self._hidden_red_count > 0
            or self._scouts_force_visible
            or self.engine.active_subagents > 0
        )
        if self._scouts_collapsed or not has_content:
            return
        content_h = max(1, self._cards_inner.winfo_reqheight())
        max_h = self._max_cards_viewport_height()
        target_h = min(content_h, max_h)
        if int(self._cards_canvas.cget("height")) != target_h:
            self._cards_canvas.configure(height=target_h)
        scroll_w = max(1, self._cards_canvas.winfo_width(), self._cards_inner.winfo_reqwidth())
        self._cards_canvas.configure(scrollregion=(0, 0, scroll_w, content_h))
        if content_h > max_h:
            if not self._cards_scrollbar.winfo_manager():
                self._cards_scrollbar.pack(side="right", fill="y", before=self._cards_canvas)
        elif self._cards_scrollbar.winfo_manager():
            self._cards_scrollbar.pack_forget()

    def toggle_scouts_drawer(self):
        self._scouts_collapsed = not self._scouts_collapsed
        self._update_scouts_header()
        if self._scouts_collapsed:
            if self._cards_scroll_host.winfo_manager():
                self._cards_scroll_host.pack_forget()
        else:
            if not self._cards_scroll_host.winfo_manager():
                self._cards_scroll_host.pack(fill="x", pady=(0, 4))
            self._cards_inner.update_idletasks()
            self._sync_cards_viewport_height()

    def toggle_discovery_card(self, discovery_id):
        if discovery_id in self._expanded_discoveries:
            self._expanded_discoveries.discard(discovery_id)
        else:
            self._expanded_discoveries.add(discovery_id)
            self.engine.mark_coach_milestone("use_smart_focus")
            self._render_coach()
        self._render_discoveries(preserve_scroll=True, anchor_card_id=discovery_id)

    def collapse_all_discoveries(self):
        if not self._expanded_discoveries:
            return
        self._expanded_discoveries.clear()
        self._render_discoveries(preserve_scroll=True)

    def toggle_discovery_pin(self, discovery_id):
        self.engine.engage_discovery(discovery_id, "toggle_pin")

    def clear_unpinned_discoveries(self, *, confirm_fn=None):
        items = self._ordered_discoveries()
        _, hidden_count = self._visible_discoveries(items)
        unpinned_count = sum(1 for item in items if not item.get("pinned"))
        if unpinned_count <= 0:
            self.status.set("All scout cards are starred — unstar a card to clear it.")
            return 0
        pinned_count = len(items) - unpinned_count
        hidden_note = (
            f" (includes {hidden_count} hidden older find{'s' if hidden_count != 1 else ''})"
            if hidden_count else ""
        )
        keep_note = (
            f"{pinned_count} pinned (★) card{'s' if pinned_count != 1 else ''} will stay.\n"
            if pinned_count else ""
        )
        prompt = (
            f"Clear {unpinned_count} unpinned scout card{'s' if unpinned_count != 1 else ''}{hidden_note}?\n\n"
            f"{keep_note}Cleared finds are marked dismissed so they won't return."
        )

        def execute_clear():
            cleared = self.engine.clear_unpinned_discoveries()
            self._render_discoveries(preserve_scroll=False)
            self.status.set(
                f"Cleared {cleared} unpinned scout card{'s' if cleared != 1 else ''}"
                + (f" ({pinned_count} pinned kept)." if pinned_count else ".")
            )
            return cleared

        if confirm_fn is not None:
            if not confirm_fn("Clear unpinned scouts", prompt):
                return 0
            return execute_clear()

        if self._confirm_dialog is not None and not self._confirm_dialog.closed:
            self._confirm_dialog.close()
        self._confirm_dialog = ThemedConfirmDialog(
            self,
            "Clear unpinned scouts",
            prompt,
            confirm_label="Clear unpinned",
            on_confirm=execute_clear,
        )
        return 0

    def _waypoint_slash(self):
        return "/way" if self.engine.config.get("waypoint_mode") == "tomtom" else "/wpin"

    def copy_discovery_waypoint(self, item):
        mode = self.engine.config.get("waypoint_mode", "wpin")
        cur_zone = self.engine.narrative.data["character"].get("zone")
        cmd = format_waypoint_command(item, mode=mode, current_zone=cur_zone)
        if not cmd:
            self.status.set("This scout card has no verified map coordinates.")
            return None
        self.engine.engage_discovery(item["id"], "copied_pin")
        self._copy_text(cmd)
        self.status.set(f"Copied {self._waypoint_slash()} — paste into WoW chat to pin on map.")
        return cmd

    def copy_pinned_waypoints(self):
        mode = self.engine.config.get("waypoint_mode", "wpin")
        cur_zone = self.engine.narrative.data["character"].get("zone")
        pinned_mappable = [
            item for item in self._ordered_discoveries()
            if item.get("pinned") and item.get("coords")
        ]
        cmd = format_waypoint_command(pinned_mappable, mode=mode, current_zone=cur_zone)
        if not cmd:
            self.status.set("No pinned scout cards have verified map coordinates yet.")
            return None
        for item in pinned_mappable:
            self.engine.engage_discovery(item["id"], "copied_pin")
        self._copy_text(cmd)
        n = len(pinned_mappable)
        self.status.set(f"Copied {n} pinned {self._waypoint_slash()} marker{'s' if n != 1 else ''} — paste into WoW chat.")
        return cmd

    def _update_scouts_header(self, ordered=None, *, visible_count=None, hidden_count=0):
        items = self._ordered_discoveries() if ordered is None else ordered
        total = len(items)
        shown = total if visible_count is None else visible_count
        pinned = sum(1 for item in items if item.get("pinned"))
        nearby = sum(1 for item in items if (self._discovery_proximity.get(item["id"]) or {}).get("nearby"))
        pinned_mappable = sum(1 for item in items if item.get("pinned") and item.get("coords"))
        unpinned = total - pinned
        host = self._scouts_host()
        arrow = "" if host["detached"] else ("▸ " if self._scouts_collapsed else "▾ ")
        bits = [f"{shown} of {total}" if hidden_count > 0 else (f"{shown}/{total}" if self._hidden_red_count > 0 else str(total))]
        if nearby:
            bits.append(f"{nearby} nearby")
        if pinned:
            bits.append(f"{pinned} pinned")
        if self._hidden_red_count > 0:
            bits.append(f"{self._hidden_red_count} red hidden")
        header_text = f"{arrow}Scouts ({' · '.join(bits)})"
        self._cards_header_var.set(header_text if not host["detached"] else f"▾ Scouts ({' · '.join(bits)})")
        if host["detached"]:
            host["header_var"].set(header_text)
            if self._scouts_window is not None and not self._scouts_window.closed:
                cap = f"WoW Companion · Scouts ({shown})" if total else "WoW Companion · Scouts"
                self._scouts_window.caption = cap
                self._scouts_window.root.title(cap)
                self._scouts_window.chrome.caption.set(cap)
            if host["filter_btn"] is not None:
                if self.engine.scouts_hide_red:
                    btn_txt = f"Show red ({self._hidden_red_count})" if self._hidden_red_count else "In range"
                else:
                    btn_txt = f"Hide red ({self._red_total_count})" if self._red_total_count else "All levels"
                host["filter_btn"].configure(text=btn_txt)
        clear_btn = host["clear_btn"]
        pin_btn = host["pin_btn"]
        collapse_btn = host["collapse_btn"]
        if unpinned > 0:
            if not clear_btn.winfo_manager():
                clear_btn.pack(side="right")
        elif clear_btn.winfo_manager():
            clear_btn.pack_forget()
        if pinned_mappable > 0:
            if not pin_btn.winfo_manager():
                pin_btn.pack(side="right", padx=(0, 3))
        elif pin_btn.winfo_manager():
            pin_btn.pack_forget()
        if self._expanded_discoveries and (host["detached"] or not self._scouts_collapsed) and total:
            if not collapse_btn.winfo_manager():
                collapse_btn.pack(side="right", padx=(0, 3))
        elif collapse_btn.winfo_manager():
            collapse_btn.pack_forget()
        self._sync_scouts_toolbar(items)

    def _capture_cards_scroll_anchor(self, ordered, *, anchor_card_id=None):
        host = self._scouts_host()
        if (not host["detached"] and self._scouts_collapsed) or not self._discovery_widget_map:
            return None, 0.0
        active_ids = {item["id"] for item in ordered}
        scroll_h = max(1, host["inner"].winfo_reqheight())
        view_h = max(1, host["canvas"].winfo_height())
        top_px = host["canvas"].yview()[0] * scroll_h

        if anchor_card_id and anchor_card_id in active_ids and anchor_card_id in self._discovery_widget_map:
            w = self._discovery_widget_map[anchor_card_id]
            if w.winfo_exists():
                return anchor_card_id, w.winfo_y() - top_px

        for did in self._discovery_order:
            if did in self._expanded_discoveries and did in active_ids and did in self._discovery_widget_map:
                w = self._discovery_widget_map[did]
                if w.winfo_exists():
                    wy, wh = w.winfo_y(), max(1, w.winfo_height())
                    if wy + wh > top_px and wy < top_px + view_h:
                        return did, wy - top_px

        if top_px > 2.0:
            for did in self._discovery_order:
                if did in active_ids and did in self._discovery_widget_map:
                    w = self._discovery_widget_map[did]
                    if w.winfo_exists():
                        wy, wh = w.winfo_y(), max(1, w.winfo_height())
                        if wy + wh > top_px:
                            return did, wy - top_px
        return None, 0.0

    def _render_discoveries(self, *, preserve_scroll=True, anchor_card_id=None):
        from tkinter import ttk
        ordered = self._ordered_discoveries()
        active_ids = {item["id"] for item in ordered}
        # Intersect against full active IDs (not capped visible IDs) so mid-read cards never vanish.
        self._expanded_discoveries.intersection_update(active_ids)
        visible, hidden_count = self._visible_discoveries(ordered)
        host = self._scouts_host()
        detached = host["detached"]
        inner = host["inner"]
        canvas = host["canvas"]
        host_root = host["root"]

        anchor_id, anchor_offset = (
            self._capture_cards_scroll_anchor(visible, anchor_card_id=anchor_card_id)
            if preserve_scroll else (None, 0.0)
        )

        for w in self._discovery_widgets:
            if w.winfo_exists():
                w.destroy()
        for attr in ("_scouts_footer", "_scouts_red_footer", "_scouts_empty_label", "_scouts_busy_row"):
            old_w = getattr(self, attr, None)
            if old_w is not None:
                if old_w.winfo_exists():
                    old_w.destroy()
                setattr(self, attr, None)
        self._discovery_widgets = []
        self._discovery_widget_map = {}
        self._discovery_order = []
        self._discovery_body_labels = []
        self._discovery_expanded_title_labels = []
        self._discovery_title_labels = []

        colors = palette(host_root)
        modern = is_modern(host_root)
        fonts = self._card_fonts()
        host["header_label"].configure(
            font=fonts["header"],
            bg=colors.BACKGROUND if detached else colors.PANEL,
            fg=colors.ACCENT,
        )
        canvas_w = canvas.winfo_width()
        if canvas_w <= 1:
            canvas_w = max(220, host["bounds"].get("width", ACTIVE_DEFAULT_BOUNDS["width"]) - 36)
        title_wrap = max(120, canvas_w - 108)

        nearby_ids = [
            item["id"] for item in visible
            if (self._discovery_proximity.get(item["id"]) or {}).get("nearby")
        ]
        closest_nearby_id = None
        if nearby_ids:
            closest_nearby_id = min(
                nearby_ids,
                key=lambda did: self._discovery_proximity[did]["distance"],
            )

        if self.engine.active_subagents > 0:
            zone_now = (self.engine.narrative.data["character"].get("zone") or "").strip()
            zone_label = zone_now if zone_now else "your zone"
            n_run = self.engine.active_subagents
            busy = self._scouts_busy_row = self.tk.Frame(
                inner, bg=colors.TITLE, padx=6, pady=3,
                highlightthickness=1, highlightbackground=colors.ACCENT,
            )
            busy.pack(fill="x", pady=(0, 3))
            self._bind_cards_wheel(busy)
            blbl = self.tk.Label(
                busy,
                text=f"◌ Scouting {zone_label}… ({n_run} active)",
                bg=colors.TITLE, fg=colors.ACCENT, font=ui_font(8, "bold"), anchor="w",
            )
            blbl.pack(side="left", fill="x", expand=True)
            self._bind_cards_wheel(blbl)

        for item in visible:
            did = item["id"]
            is_pinned = bool(item.get("pinned"))
            is_expanded = did in self._expanded_discoveries
            prox = self._discovery_proximity.get(did)
            is_nearby = bool(prox and prox.get("nearby"))
            diff = self._discovery_difficulty.get(did) or {
                "level": item.get("target_level"), "tier": "unknown", "badge": "", "tooltip": "",
            }
            diff_hex = difficulty_color(diff.get("tier"), modern=modern)
            if is_nearby:
                card_bg = colors.TITLE
                border_color = colors.ACCENT
                title_fg = diff_hex or colors.ACCENT
            elif is_pinned:
                card_bg = colors.PANEL
                border_color = colors.SECONDARY
                title_fg = diff_hex or colors.TEXT
            elif is_expanded:
                card_bg = colors.PANEL
                border_color = diff_hex or colors.ACCENT
                title_fg = diff_hex or colors.ACCENT
            else:
                card_bg = colors.PANEL
                border_color = colors.EDGE
                title_fg = diff_hex or colors.TEXT

            card = self.tk.Frame(
                inner, bg=card_bg,
                highlightthickness=1, highlightbackground=border_color,
            )
            card.pack(fill="x", pady=(0, 3))
            self._bind_cards_wheel(card)

            # Left WoW quest-difficulty color strip for instant peripheral-vision scanning.
            if diff_hex:
                accent_bar = self.tk.Frame(card, bg=diff_hex, width=3)
                accent_bar.pack(side="left", fill="y")
                self._bind_cards_wheel(accent_bar)

            content = self.tk.Frame(card, bg=card_bg, padx=6, pady=3)
            content.pack(side="left", fill="both", expand=True)
            self._bind_cards_wheel(content)

            cat_label = CATEGORY_LABELS.get(item["category"], item["category"].title())
            # 2-column grid keeps title text in col 0 strictly clear of right-side action buttons in col 1.
            hdr = self.tk.Frame(content, bg=card_bg)
            hdr.pack(fill="x")
            hdr.columnconfigure(0, weight=1, minsize=0)
            hdr.columnconfigure(1, weight=0)
            self._bind_cards_wheel(hdr)

            actions = self.tk.Frame(hdr, bg=card_bg)
            actions.grid(row=0, column=1, sticky="ne", padx=(4, 0))
            self._bind_cards_wheel(actions)

            dismiss_btn = ttk.Button(
                actions, text="×", style="Window.TButton", width=2,
                command=lambda cid=did: self.engine.engage_discovery(cid, "dismissed"),
            )
            dismiss_btn.pack(side="right")
            attach_tooltip(dismiss_btn, "Dismiss card")
            self._bind_cards_wheel(dismiss_btn)

            pin_btn = ttk.Button(
                actions, text="★" if is_pinned else "☆", style="Window.TButton", width=2,
                command=lambda cid=did: self.toggle_discovery_pin(cid),
            )
            pin_btn.pack(side="right", padx=(0, 2))
            attach_tooltip(pin_btn, "Unstar card" if is_pinned else "Star card to top (★)")
            self._bind_cards_wheel(pin_btn)

            chevron = "▾" if is_expanded else "▸"
            coords = item.get("coords")
            if isinstance(coords, dict):
                quick_pin_btn = ttk.Button(
                    actions, text="", image=pixel_icon(host_root, "pin"), style="Window.TButton",
                    command=lambda it=item: self.copy_discovery_waypoint(it),
                )
                quick_pin_btn._companion_icon_name = "pin"
                quick_pin_btn.pack(side="right", padx=(0, 2))
                attach_tooltip(
                    quick_pin_btn,
                    lambda c=coords: f"Copy {self._waypoint_slash()} map marker ({c['x']:.1f}, {c['y']:.1f})",
                )
                self._bind_cards_wheel(quick_pin_btn)
            coord_tag = ""
            if isinstance(coords, dict):
                if prox and not is_nearby:
                    coord_tag = f" ({coords['x']:.1f}, {coords['y']:.1f} · {prox['badge']})"
                else:
                    coord_tag = f" ({coords['x']:.1f}, {coords['y']:.1f})"
            if is_nearby:
                badge = prox["badge"]
                if len(nearby_ids) >= 2 and did == closest_nearby_id and badge.startswith("NEARBY · "):
                    badge = "NEARBY #1 · " + badge[len("NEARBY · "):]
                nearby_prefix = f"[{badge}] "
            else:
                nearby_prefix = ""
            lvl_prefix = f"[{diff['badge']}] " if diff.get("badge") else ""
            voice_prefix = "[From voice] " if item.get("origin") == "voice" else ""
            title_lbl = self.tk.Label(
                hdr,
                text=f"{chevron} {voice_prefix}{nearby_prefix}{lvl_prefix}{cat_label}: {item['title']}{coord_tag}",
                bg=card_bg,
                fg=title_fg,
                font=fonts["title"],
                anchor="w",
                justify="left",
                wraplength=title_wrap,
                cursor="hand2",
            )
            title_lbl.grid(row=0, column=0, sticky="ew")
            title_lbl.bind("<Button-1>", lambda _e, cid=did: self.toggle_discovery_card(cid))
            self._bind_cards_wheel(title_lbl)
            if diff.get("tooltip"):
                attach_tooltip(title_lbl, f"{diff['tooltip']} · Click to expand or collapse")
            self._discovery_title_labels.append(title_lbl)
            if is_expanded:
                self._discovery_expanded_title_labels.append(title_lbl)

            if is_expanded:
                body_text = item["why_for_you"]
                loc_bits = []
                if diff.get("tooltip"):
                    loc_bits.append(diff["tooltip"])
                if item.get("location_hint"):
                    loc_bits.append(item["location_hint"])
                if isinstance(coords, dict):
                    coord_str = f"{coords['x']:.1f}, {coords['y']:.1f}"
                    if prox:
                        coord_str += f" ({prox['delta']})"
                    loc_bits.append(coord_str)
                if loc_bits:
                    body_text += f" ({' · '.join(loc_bits)})"
                body_box = self._make_selectable_text(
                    content, body_text, font=fonts["body"], fg=colors.TEXT, bg=card_bg, scroll_cards=True,
                )
                body_box.pack(fill="x", pady=(3, 4))
                self._discovery_body_labels.append(body_box)

                btns = self.tk.Frame(content, bg=card_bg)
                btns.pack(fill="x")
                self._bind_cards_wheel(btns)
                if isinstance(coords, dict):
                    pin_cmd_btn = ttk.Button(
                        btns, text=f"Copy {self._waypoint_slash()}", style="Agent.TButton",
                        command=lambda it=item: self.copy_discovery_waypoint(it),
                    )
                    pin_cmd_btn.pack(side="left", padx=(0, 4))
                    self._bind_cards_wheel(pin_cmd_btn)
                is_voice_card = item.get("origin") == "voice"
                can_expand_voice = (not is_voice_card) or self.engine.share_voice_chat
                more_btn = ttk.Button(
                    btns, text="Tell me more", style="Agent.TButton",
                    state="normal" if can_expand_voice else "disabled",
                    command=lambda cid=did: self.engine.engage_discovery(cid, "tell_me_more"),
                )
                more_btn.pack(side="left", padx=(0, 4))
                if is_voice_card and not can_expand_voice:
                    attach_tooltip(more_btn, "Turn on Share voice with chat in Live voice… to expand voice cards")
                self._bind_cards_wheel(more_btn)
                if item.get("sources"):
                    url = item["sources"][0]
                    link_btn = ttk.Button(
                        btns, text="Wowhead ↗", style="Agent.TButton",
                        command=lambda cid=did, u=url: (self.engine.engage_discovery(cid, "opened_link"), self._open_link(u)),
                    )
                    link_btn.pack(side="left", padx=(0, 4))
                    self._bind_cards_wheel(link_btn)
                pin_text_btn = ttk.Button(
                    btns, text="Unstar" if is_pinned else "Star to top", style="Agent.TButton",
                    command=lambda cid=did: self.toggle_discovery_pin(cid),
                )
                pin_text_btn.pack(side="left", padx=(0, 4))
                self._bind_cards_wheel(pin_text_btn)

            self._discovery_widgets.append(card)
            self._discovery_widget_map[did] = card
            self._discovery_order.append(did)

        # Out-of-range (red) level filter banner (in-place 1-click Show all / Hide red)
        if self._hidden_red_count > 0 or (not self.engine.scouts_hide_red and self._red_total_count > 0):
            rfooter = self._scouts_red_footer = self.tk.Frame(inner, bg=colors.PANEL, padx=4, pady=2)
            rfooter.pack(fill="x", pady=(2, 0))
            self._bind_cards_wheel(rfooter)
            if self._hidden_red_count > 0:
                n = self._hidden_red_count
                rmsg = f"{n} too-high (red) find{'s' if n != 1 else ''} hidden (+5 lvls above you)"
                rbtn_lbl, next_hide = "Show all", False
            else:
                n = self._red_total_count
                rmsg = f"Showing {n} out-of-range (red) find{'s' if n != 1 else ''}"
                rbtn_lbl, next_hide = "Hide red", True
            rlbl = self.tk.Label(
                rfooter, text=rmsg, bg=colors.PANEL, fg=difficulty_color("red", modern=modern) or colors.MUTED,
                font=ui_font(8), anchor="w", justify="left",
            )
            rlbl.pack(side="left", fill="x", expand=True)
            self._bind_cards_wheel(rlbl)
            rbtn = ttk.Button(
                rfooter, text=rbtn_lbl, style="Agent.TButton",
                command=lambda nh=next_hide: self.set_scouts_hide_red(nh),
            )
            rbtn.pack(side="right")
            self._bind_cards_wheel(rbtn)

        if not self.engine.advanced_mode and (hidden_count > 0 or self.engine.beginner_scout_cap_reached()):
            footer = self._scouts_footer = self.tk.Frame(inner, bg=colors.PANEL, padx=4, pady=2)
            footer.pack(fill="x", pady=(2, 0))
            self._bind_cards_wheel(footer)
            if hidden_count > 0:
                msg = f"{hidden_count} older find{'s' if hidden_count != 1 else ''} hidden (Beginner {BEGINNER_SCOUT_SOFT_CAP}-card view)"
            else:
                msg = f"Auto-scouting paused at {BEGINNER_SCOUT_SOFT_CAP} unpinned finds — dismiss or clear to find more"
            lbl = self.tk.Label(
                footer, text=msg, bg=colors.PANEL, fg=colors.MUTED,
                font=ui_font(8), anchor="w", justify="left",
            )
            lbl.pack(side="left", fill="x", expand=True)
            self._bind_cards_wheel(lbl)
            clr = ttk.Button(footer, text="Clear unpinned", style="Agent.TButton", command=self.clear_unpinned_discoveries)
            clr.pack(side="right")
            self._bind_cards_wheel(clr)

        if (detached or self._scouts_force_visible) and not visible and self._hidden_red_count <= 0:
            empty_row = self._scouts_empty_label = self.tk.Frame(inner, bg=colors.PANEL, padx=6, pady=6)
            empty_row.pack(fill="x")
            self._bind_cards_wheel(empty_row)
            empty_msg = (
                "Scouting in progress — level-appropriate finds will appear here shortly."
                if self.engine.active_subagents > 0
                else "No active scouts for this zone yet. Click Scout now to scan for level-appropriate finds."
            )
            elbl = self.tk.Label(
                empty_row, text=empty_msg, bg=colors.PANEL, fg=colors.MUTED,
                font=ui_font(8), anchor="w", justify="left", wraplength=max(150, canvas_w - 110),
            )
            elbl.pack(side="left", fill="x", expand=True)
            self._bind_cards_wheel(elbl)
            if not detached:
                escout = ttk.Button(empty_row, text="Scout now", style="Agent.TButton", command=self.scout_nearby_now)
                escout.pack(side="right", padx=(4, 0))
                self._bind_cards_wheel(escout)

        self._update_scouts_header(ordered, visible_count=len(visible), hidden_count=hidden_count)
        self._sync_cards_visibility()

        if (
            visible or self._hidden_red_count > 0 or detached or self._scouts_force_visible or self.engine.active_subagents > 0
        ) and (detached or not self._scouts_collapsed):
            live_w = canvas.winfo_width()
            canvas.itemconfigure(host["window_id"], width=live_w if live_w > 1 else canvas_w)
            inner.update_idletasks()
            for box in self._discovery_body_labels:
                self._fit_text_height(box)
            if self._discovery_body_labels:
                inner.update_idletasks()
            self._sync_cards_viewport_height()
            if anchor_id is not None and anchor_id in self._discovery_widget_map:
                new_scroll_h = max(1, inner.winfo_reqheight())
                new_y = self._discovery_widget_map[anchor_id].winfo_y()
                target_top = max(0.0, new_y - anchor_offset)
                canvas.yview_moveto(min(1.0, target_top / new_scroll_h))
            else:
                canvas.yview_moveto(0.0)

    def _show_clarifying_card(self, question):
        from tkinter import ttk
        self._clarify_question = question
        if self._clarify_widget is not None:
            self._clarify_widget.destroy()
            self._clarify_widget = None
        colors = palette(self.root)
        fonts = self._card_fonts()
        wrap = max(180, getattr(self, "_wrap_width", 400) - 16)
        card = self.tk.Frame(
            self.clarify_host, bg=colors.PANEL, padx=8, pady=5,
            highlightthickness=1, highlightbackground=colors.ACCENT,
        )
        card.pack(fill="x", pady=(0, 4))
        q_box = self._make_selectable_text(
            card, "QUICK CHECK · " + question, font=fonts["title"], fg=colors.TEXT, bg=colors.PANEL,
        )
        q_box.pack(fill="x", pady=(0, 4))
        row = self.tk.Frame(card, bg=colors.PANEL)
        row.pack(fill="x")

        def reply_chip(answer):
            self._clear_clarifying_card()
            self.send_text(answer, clear_draft=False, origin=ORIGIN_CARD_ANSWER, typed_question="")

        for label in ("Questing", "Dungeon next", "Town / bags"):
            ttk.Button(row, text=label, style="Agent.TButton", command=lambda a=label: reply_chip(a)).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Dismiss", style="Agent.TButton", command=self._clear_clarifying_card).pack(side="right")
        self._clarify_widget = card
        self._sync_cards_visibility()

    def _clear_clarifying_card(self):
        self._clarify_question = None
        if self._clarify_widget is not None:
            self._clarify_widget.destroy()
            self._clarify_widget = None
        self._sync_cards_visibility()

    def _sync_cards_visibility(self):
        if self.engine.simple_mode:
            if self.cards_frame.winfo_manager():
                self.cards_frame.pack_forget()
            return
        has_clarify = self._clarify_widget is not None
        has_scouts = (not self.engine.scouts_detached) and bool(
            self._discovery_widgets
            or self._hidden_red_count > 0
            or self._scouts_force_visible
            or self.engine.active_subagents > 0
        )
        if has_clarify:
            if not self.clarify_host.winfo_manager():
                if self._scouts_section.winfo_manager():
                    self.clarify_host.pack(fill="x", before=self._scouts_section)
                else:
                    self.clarify_host.pack(fill="x")
        elif self.clarify_host.winfo_manager():
            self.clarify_host.pack_forget()

        if has_scouts:
            if not self._scouts_section.winfo_manager():
                self._scouts_section.pack(fill="x")
            if self._scouts_collapsed:
                if self._cards_scroll_host.winfo_manager():
                    self._cards_scroll_host.pack_forget()
            elif not self._cards_scroll_host.winfo_manager():
                self._cards_scroll_host.pack(fill="x", pady=(0, 4))
        elif self._scouts_section.winfo_manager():
            self._scouts_section.pack_forget()

        if has_clarify or has_scouts:
            if not self.cards_frame.winfo_manager():
                self.cards_frame.pack(fill="x", before=self.chat_host, pady=(2, 2))
        elif self.cards_frame.winfo_manager():
            self.cards_frame.pack_forget()

    # -- Composer & find --------------------------------------------------------------------------

    def _on_enter(self, _event=None):
        if self._held_enter:
            return "break"
        self._held_enter = True
        self.send_composer()
        return "break"

    def _on_release_enter(self, _event=None):
        self._held_enter = False

    def _sync_draft_revision(self):
        cur = self.editor.get("1.0", "end-1c")
        if cur != self._last_editor_text:
            self._last_editor_text = cur
            self._draft_revision += 1
        return self._draft_revision

    def _consume_draft_if_matching(self, expected_revision):
        if expected_revision is None or self.closed or not self.editor.winfo_exists():
            return False
        self._sync_draft_revision()
        if self._draft_revision != expected_revision:
            return False
        self.editor.delete("1.0", "end")
        self.editor.edit_reset()
        self._last_editor_text = ""
        self._draft_revision += 1
        self.save_draft()
        self._resize_editor()
        return True

    def _resize_editor(self):
        self._sync_draft_revision()
        lines = int(self.editor.index("end-1c").split(".")[0])
        new_h = max(3, min(6, lines))
        if str(self.editor.cget("height")) != str(new_h):
            self.editor.configure(height=new_h)
            if self._transcript_stick_bottom:
                self._schedule_scroll_bottom(reset_retries=True)
        self._note_draft()

    def send_composer(self):
        text = self.editor.get("1.0", "end-1c").strip()
        if not text:
            return False
        rev = self._sync_draft_revision()
        return self.send_text(text, clear_draft=True, origin=ORIGIN_COMPOSER, draft_revision=rev, typed_question=text)

    def send_text(
        self,
        text,
        *,
        clear_draft=False,
        origin=None,
        draft_revision=None,
        force_text_only=False,
        force_fresh_thread=False,
        capture_fresh_for_retry=False,
        answer_60s=False,
        voice_card_id=None,
        typed_question=None,
    ):
        raw = str(text or "").strip()
        if not raw and not answer_60s and not voice_card_id:
            return False
        self._hide_image_unsupported()
        self._clear_clarifying_card()
        self._clear_starters()
        sent_rev = None
        if clear_draft:
            sent_rev = draft_revision if draft_revision is not None else self._sync_draft_revision()
        ok = self.engine.submit_turn(
            raw,
            origin=origin,
            draft_revision=sent_rev,
            force_text_only=force_text_only,
            force_fresh_thread=force_fresh_thread,
            capture_fresh_for_retry=capture_fresh_for_retry,
            answer_60s=answer_60s,
            voice_card_id=voice_card_id,
            typed_question=typed_question,
        )
        if ok:
            self._transcript_stick_bottom = True
            self._schedule_scroll_bottom(reset_retries=True)
            self._history.reset()
            self._history_shown = None
            if clear_draft and getattr(self.engine, "_last_consumed_draft_rev", None) == sent_rev:
                self._consume_draft_if_matching(sent_rev)
        else:
            # A refused send leaves the typed text where it is; the message_rejected event that
            # follows finds this entry and knows the text came from the player, not from a card button.
            self._refused_sends = [*self._refused_sends[-7:], raw]
            self._sync_starters()
        return ok

    def _set_editor_text(self, text):
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self.editor.mark_set("insert", "end-1c")
        self.editor.see("insert")
        self._sync_draft_revision()
        self._resize_editor()

    # -- Unsent draft: kept in composer.json so a hide, restart or crash does not lose it -----------

    def _draft_key(self):
        return SIMPLE_DRAFT_KEY if self.engine.simple_mode else self.engine.meta["id"]

    def _draft_path(self):
        return self.manager.session_root / "composer.json"

    def _note_draft(self):
        """Save the unsent text a moment after it, or the session it belongs to, changed.

        Only composer.json is written here; the layout and settings keep their own saves.
        """
        if self.closed:
            return
        if self._draft_after is not None:
            self.root.after_cancel(self._draft_after)
            self._draft_after = None
        if (self._draft_key(), self.editor.get("1.0", "end-1c")) != self._draft_saved:
            self._draft_after = self.root.after(400, self._flush_draft)

    def _flush_draft(self):
        self._draft_after = None
        if not self.save_draft():
            self.set_notice("Could not save your unsent message. It is still in the box.")

    def save_draft(self):
        """Store the unsent text for this session; False when it could not be written."""
        if self.closed or not self.editor.winfo_exists():
            return True
        current = (self._draft_key(), self.editor.get("1.0", "end-1c"))
        if current == self._draft_saved:
            return True
        path, earlier = self._draft_path(), self._draft_saved[0]
        if earlier and earlier != current[0]:
            # The text stayed in the box across a session change, so it belongs to this session now.
            composer_state.save_draft(path, earlier, "")
        if not composer_state.save_draft(path, *current):
            return False
        self._draft_saved = current
        return True

    def _restore_draft(self):
        """Put this session's saved draft back, but only into an empty box. True when it did."""
        if self.editor.get("1.0", "end-1c").strip():
            return False
        key = self._draft_key()
        text = composer_state.load_draft(self._draft_path(), key)
        if not text:
            return False
        self._draft_saved = (key, text)
        self._set_editor_text(text)
        self.editor.edit_reset()
        return True

    # -- Up-arrow recall of earlier questions ----------------------------------------------------

    def _history_active(self):
        """True while the box still shows exactly the entry that recall put there."""
        if not self._history.browsing:
            return False
        if self.editor.get("1.0", "end-1c") != self._history_shown:
            # The player changed the recalled text, so it is their draft now: stop recalling.
            self._history.reset()
            self._history_shown = None
            return False
        return True

    def _caret_at_edge(self, *, last=False):
        """True when the caret is on the first (or last) line as drawn, where Up (or Down) cannot move it."""
        editor = self.editor
        try:
            if last:
                return bool(editor.compare("insert display lineend", "==", "end-1c"))
            return bool(editor.compare("insert display linestart", "==", "1.0"))
        except Exception:
            line = int(editor.index("insert").split(".")[0])
            return line == (int(editor.index("end-1c").split(".")[0]) if last else 1)

    def _show_history(self, text):
        self._history_shown = text if self._history.browsing else None
        self._set_editor_text(text)

    def _on_history_up(self, _event=None):
        browsing = self._history_active()
        current = self.editor.get("1.0", "end-1c")
        # A draft is never replaced: recall starts only from an empty box, and Up moves the caret otherwise.
        if (not browsing and current.strip()) or not self._caret_at_edge():
            return None
        if not browsing:
            self._history = composer_state.History(
                composer_state.user_prompts(self.engine.meta.get("transcript")),
            )
        entry = self._history.prev(current)
        if entry is None:
            return "break" if browsing else None
        self._show_history(entry)
        return "break"

    def _on_history_down(self, _event=None):
        if not self._history_active() or not self._caret_at_edge(last=True):
            return None
        entry = self._history.next()
        if entry is not None:
            self._show_history(entry)
        return "break"

    def _on_history_escape(self, _event=None):
        if not self._history_active():
            return None
        self._show_history(self._history.cancel() or "")
        return "break"

    # -- Failed reply: one explicit Retry per click ----------------------------------------------

    def _show_retry(self, text, *, failed_turn=None):
        text = str(text or "").strip()
        allow_empty = bool(failed_turn is not None and (failed_turn.answer_60s or failed_turn.voice_card_id))
        if not text and not allow_empty:
            return
        self._clear_starters()
        self._retry_text = text
        self._failed_turn = failed_turn
        self._retry_dest_confirm_pending = False
        self._retry_offered_dest = None
        self._retry_offered_session_id = None
        self._retry_confirm_var.set("")
        if self._retry_confirm_label.winfo_manager():
            self._retry_confirm_label.pack_forget()
        self._retry_flow.show(self.retry_confirm_button, False)
        wants_new_snap = bool(
            failed_turn is not None
            and failed_turn.had_image
            and origin_allows_pixels(failed_turn.origin)
        )
        if wants_new_snap:
            btn_text = "Retry with new screenshot"
        elif failed_turn is not None and failed_turn.answer_60s:
            btn_text = "Retry Answer 60s (fresh window)"
        else:
            btn_text = "Retry"
        self.retry_button.configure(text=btn_text)
        if hasattr(self, "edit_question_button"):
            self.edit_question_button.configure(state="normal" if text else "disabled")
        self._retry_flow.show(self.retry_button, True)
        if not self.retry_bar.winfo_manager():
            self.retry_bar.pack(side="bottom", fill="x", after=self.snap_strip, pady=(2, 0))
            if self._transcript_stick_bottom:
                self._schedule_scroll_bottom(reset_retries=True)
        self._retry_flow.layout()

    def _hide_retry(self):
        self._retry_text = ""
        self._failed_turn = None
        self._retry_dest_confirm_pending = False
        self._retry_offered_dest = None
        self._retry_offered_session_id = None
        self._retry_confirm_var.set("")
        if self._retry_confirm_label.winfo_manager():
            self._retry_confirm_label.pack_forget()
        self._retry_flow.show(self.retry_confirm_button, False)
        if self.retry_bar.winfo_manager():
            self.retry_bar.pack_forget()

    def retry_failed_turn(self, *, confirmed_destination=False):
        """Ask the failed question again. Runs only from the player's click, once per click."""
        text = self._retry_text
        failed = self._failed_turn
        if not text and not (failed is not None and (failed.answer_60s or failed.voice_card_id)):
            self._hide_retry()
            return False
        if self._main_busy:
            self.status.set(RETRY_WAIT)
            return False
        if failed is not None:
            cur_dest = self.engine.destination_snapshot()
            cur_sid = self.engine.meta["id"] if self.engine.meta else None
            if confirmed_destination:
                offered_dest = getattr(self, "_retry_offered_dest", None)
                offered_sid = getattr(self, "_retry_offered_session_id", None)
                still_matches_offered = (
                    offered_dest is not None
                    and offered_dest.matches(cur_dest)
                    and offered_sid == cur_sid
                )
            else:
                still_matches_offered = failed.destination.matches(cur_dest) and (failed.session_id == cur_sid)
            if not still_matches_offered:
                self._retry_dest_confirm_pending = True
                self._retry_offered_dest = cur_dest
                self._retry_offered_session_id = cur_sid
                self._retry_confirm_var.set(f"Destination changed to {cur_dest.label} — send?")
                if not self._retry_confirm_label.winfo_manager():
                    self._retry_confirm_label.pack(fill="x", before=self._retry_btn_row, pady=(0, 2))
                self._retry_flow.show(self.retry_button, False)
                self._retry_flow.show(self.retry_confirm_button, True)
                self._retry_flow.layout()
                return False
        capture_fresh = bool(
            failed is not None
            and failed.had_image
            and origin_allows_pixels(failed.origin)
            and not failed.voice_card_id
        )
        retry_typed = failed.typed_question if failed is not None else ""
        self._hide_retry()
        ok = self.send_text(
            text,
            origin=ORIGIN_RETRY,
            capture_fresh_for_retry=capture_fresh,
            answer_60s=bool(failed.answer_60s) if failed is not None else False,
            voice_card_id=failed.voice_card_id if failed is not None else None,
            typed_question=retry_typed,
        )
        if not ok:
            self._show_retry(text, failed_turn=failed)
        return ok

    def edit_failed_turn(self):
        """Put the failed question back in the box, never over text the player has typed."""
        text = self._retry_text
        if not text:
            self._hide_retry()
            return False
        if self.editor.get("1.0", "end-1c").strip():
            self.status.set("The box already has text. Send or clear it, then press Edit question.")
            return False
        self._hide_retry()
        self._set_editor_text(text)
        self.editor.focus_set()
        return True

    # -- Starter prompts for an empty chat (pressed by the player; built from loaded snapshot data)

    def _starter_suggestions(self):
        if self.play.mode:
            return []
        if self.closed or self._main_busy or self.engine.meta.get("transcript"):
            return []
        if getattr(self.engine, "_kickoff_inflight", False):
            return []  # the session's opening message is on its way
        try:
            data = self.engine.narrative.data
            return starters.suggest(
                data, has_snapshot=bool(data["snapshot"]["available"]),
                ai_ready=not self.engine.needs_ai_setup(),
                include_next=self.engine.simple_mode or self.engine.advanced_mode,
            )
        except (KeyError, TypeError, ChatError):
            return []

    def _clear_starters(self):
        bar, self.starter_bar, self._starters_shown = self.starter_bar, None, []
        if bar is not None and bar.winfo_exists():
            bar.destroy()

    def _sync_starters(self):
        """Show the starter chips while the chat is empty, and remove them once it is not."""
        from tkinter import ttk
        wanted = self._starter_suggestions()
        if wanted == self._starters_shown and (self.starter_bar is not None) == bool(wanted):
            return
        self._clear_starters()
        if not wanted:
            return
        bar = self.starter_bar = self.tk.Frame(self.chat_host, bg=palette(self.root).PANEL, padx=0, pady=2)
        flow = bar._companion_flow = FlowRow(bar)
        for starter in wanted:
            button = ttk.Button(
                bar, text=starter.label, style="Agent.TButton",
                command=lambda chosen=starter: self._press_starter(chosen),
            )
            attach_tooltip(button, {
                starters.SETUP: "Open WoW setup & addon health",
                starters.AI: "Open AI access & API key",
            }.get(starter.action, f"Asks: {starter.prompt}"))
            flow.add(button)
        bar.pack(side="bottom", fill="x", after=self.snap_strip)
        self._starters_shown = wanted

    def _press_starter(self, starter):
        if starter.action == starters.SETUP:
            self.manager.show_setup_health(self)
        elif starter.action == starters.AI:
            self.show_api_access()
        elif starter.prompt:
            return self.send_text(starter.prompt, origin=ORIGIN_STARTER, typed_question="")
        return None

    def _on_palette_shortcut(self, _event=None):
        self.manager.show_palette(self)
        return "break"

    def show_find(self):
        if not self._find_bar.winfo_manager():
            self._find_bar.pack(before=self._transcript_frame, fill="x", pady=(0, 3))
        self.find_entry.focus_set()

    def hide_find(self):
        self.transcript.tag_remove("find_match", "1.0", "end")
        if self._find_bar.winfo_manager():
            self._find_bar.pack_forget()
        self.editor.focus_set()

    def _update_find(self):
        self.transcript.tag_remove("find_match", "1.0", "end")
        needle = self.find_query.get()
        if not needle:
            return
        needle_cf = needle.casefold()
        # Expand any collapsed reply whose hidden detail matches so hits are never invisible;
        # expanded replies stay open after the query is cleared.
        for rec in self._reply_folds:
            if not rec["expanded"] and needle_cf in rec["fold"].detail.casefold():
                self.toggle_reply_detail(rec["id"], refresh_find=False)
        pos = "1.0"
        while True:
            found = self.transcript.search(needle, pos, stopindex="end", nocase=True, elide=True)
            if not found:
                break
            for tag in self.transcript.tag_names(found):
                if tag.startswith("turn-body-"):
                    tid = tag[len("turn-body-"):]
                    trec = self._turn_card_map.get(tid)
                    if trec and trec["collapsed"]:
                        self.toggle_turn_card(tid, force_expanded=True)
            end = f"{found}+{len(needle)}c"
            self.transcript.tag_add("find_match", found, end)
            pos = end

    # -- Tk event pump & polling timers -----------------------------------------------------------

    def _schedule_tick(self):
        if not self.closed and self.root.winfo_exists():
            self._after_id = self.root.after(250, self._tick)

    def _tick(self):
        self._after_id = None
        if self.closed:
            return
        while True:
            try:
                evt = self.engine.events.get_nowait()
            except queue.Empty:
                break
            self._handle_engine_event(evt)
        self._refresh_busy_status()
        if self.engine.snap_stage.current() is not None:
            self._sync_snap_strip()
        if self.engine.local_listening:
            self._refresh_voice_strip_levels()

        now = self.engine.clock()
        preset = self.engine.preset()
        if (self.engine.local_listening or self.engine.auto_voice_scouts) and (now - self._last_voice_poll_at) >= 2.0:
            self._last_voice_poll_at = now
            self.engine.poll_voice_health()
        if self.engine.armed and preset["capture_interval_sec"] > 0:
            if (now - self._last_visual_tick_at) >= preset["capture_interval_sec"]:
                self._last_visual_tick_at = now
                self.engine.trigger_visual_tick()
        if self.engine.armed and preset["nearby_poll_interval_sec"] > 0:
            if (now - self._last_nearby_check_at) >= preset["nearby_poll_interval_sec"]:
                self._last_nearby_check_at = now
                self.engine.poll_nearby(reason="timer")
        if (now - self._last_snapshot_poll_at) >= 3.0:
            self._last_snapshot_poll_at = now
            self.engine.poll_snapshot_if_changed()
            self.play.refresh()
            self.engine.poll_workspace_if_changed()

        self._schedule_tick()

    def _handle_engine_event(self, evt):
        kind = evt.get("kind")
        if kind == "message":
            role = evt.get("role", "assistant")
            # Decided before the line is added: was the player placed to see a reply arrive?
            unseen = role in ("assistant", "companion_note") and not self._reply_in_view()
            self._append_chat_line(role, evt.get("text", ""), voice_derived=bool(evt.get("voice_derived", False)))
            if unseen:
                # A passive cue in the companion's own caption text. It never shows or focuses a window.
                self.unread.mark()
                self._apply_caption()
            if role == "assistant":
                self.set_notice("")
                self._hide_retry()
            self._sync_starters()
            self._render_coach()
        elif kind == "message_rejected":
            # The engine recorded and showed nothing for a refused line, so the transcript stays as drawn.
            rejected = str(evt.get("text") or "").strip()
            current = self.editor.get("1.0", "end-1c").strip()
            from_player = rejected in self._refused_sends
            if from_player:
                self._refused_sends.remove(rejected)
            if rejected and current != rejected and rejected == self._retry_text:
                self.status.set(RETRY_WAIT)  # still offered by the Retry bar
            else:
                if rejected and from_player and not current:
                    # Nothing typed is in the way, so the player's unsent words go back in the box.
                    self._set_editor_text(rejected)
                    current = rejected
                self.status.set(REJECTED_KEPT if current == rejected else REJECTED_DROPPED)
        elif kind == "turn_failed":
            self._show_retry(evt.get("text", ""), failed_turn=evt.get("failed_turn"))
        elif kind == "stage_snap":
            self.snap_once()
        elif kind == "snap_stage_changed":
            self._sync_snap_strip(capturing=bool(evt.get("capturing")))
            if evt.get("just_staged"):
                if not self._main_busy:
                    self.status.set("HUD snap staged locally — ask your question or click Quick take.")
                self._remind_about_masks()
        elif kind == "snap_settings_changed":
            self.snap_on_send_var.set(bool(evt.get("snap_on_send")))
            self._sync_snap_strip()
        elif kind == "draft_consumed":
            self._consume_draft_if_matching(evt.get("draft_revision"))
        elif kind == "image_unsupported":
            self._show_image_unsupported(evt)
        elif kind == "clarifying_question":
            self._append_chat_line("question", evt.get("text", ""))
            self._show_clarifying_card(evt.get("text", ""))
        elif kind == "narrative_updated":
            self._sync_observer_chrome()
            if self._proximity_key() != self._last_proximity_key and self.engine.discoveries and self.engine.discoveries.active():
                self._render_discoveries(preserve_scroll=True)
            self._sync_starters()
            self._render_coach()
        elif kind in ("observer_state", "preset_changed", "masks_updated"):
            self._sync_observer_chrome()
            cur_sub = self.engine.active_subagents
            if cur_sub != self._last_active_subagents:
                self._last_active_subagents = cur_sub
                self._render_discoveries(preserve_scroll=True)
            else:
                self._sync_scouts_toolbar()
            self._render_coach()
        elif kind == "mode_changed":
            self._sync_mode_ui(rebuild_menu=True)
            self._sync_observer_chrome()
            self._render_discoveries(preserve_scroll=True)
            self._render_coach()
        elif kind == "simple_thinking_changed":
            self._sync_thinking_buttons()
            self._sync_snap_strip()
            if not self._main_busy:
                self.status.set(self._ready_status_text())
        elif kind == "tooltips_changed":
            self.show_tooltips_var.set(self.engine.show_tooltips)
            set_tooltips_enabled(self.root, self.engine.show_tooltips)
            self._render_coach()
        elif kind == "coach_updated":
            self._render_coach()
        elif kind == "waypoint_mode_changed":
            self._sync_observer_chrome()
            self._render_discoveries(preserve_scroll=True)
        elif kind == "scouts_layout_changed":
            self.scouts_detached_var.set(self.engine.scouts_detached)
            self._sync_scouts_toolbar()
            self._render_discoveries(preserve_scroll=True)
        elif kind == "scouts_filter_changed":
            self.scouts_hide_red_var.set(self.engine.scouts_hide_red)
            self._render_discoveries(preserve_scroll=True)
        elif kind == "open_command_library":
            self.manager.show_command_library(self, query=evt.get("query", ""))
        elif kind == "open_agent_memory":
            self.manager.show_agent_memory(
                self, tab=evt.get("tab", "instructions"), query=evt.get("query", ""),
            )
        elif kind == "open_addons":
            self.manager.show_addons(self, query=evt.get("query", ""))
        elif kind == "open_notes":
            self.manager.show_notes(self, query=evt.get("query", ""))
        elif kind == "open_dungeon_journal":
            self.manager.show_dungeon_journal(self, query=evt.get("query", ""))
        elif kind == "open_updates":
            self.manager.show_updates(self)
        elif kind == "open_api_access":
            self.show_api_access()
        elif kind == "open_live_voice":
            self.show_live_voice()
        elif kind in ("voice_state_changed", "voice_transcript_updated"):
            self._sync_voice_strip()
            dlg = self._live_voice_dialog
            if dlg is not None and dlg.root.winfo_exists():
                if kind == "voice_state_changed":
                    dlg.refresh()
                dlg.refresh_transcript()
        elif kind == "copy_last_reply":
            self.copy_last_reply()
        elif kind == "open_feedback":
            self.manager.show_feedback(
                self,
                category=evt.get("category", "other"),
                feature_area=evt.get("feature_area", "auto"),
                draft=evt.get("draft", ""),
            )
        elif kind == "feedback_submitted":
            dlg = getattr(self.manager, "_feedback_dialog", None)
            if dlg is not None and not dlg.closed and dlg.root.winfo_exists():
                rec = evt.get("record") or {}
                dlg.refresh_history(select_id=rec.get("local_id"))
        elif kind == "workspace_changed":
            dlg = getattr(self.manager, "_agent_memory_dialog", None)
            if dlg is not None and not dlg.closed and dlg.root.winfo_exists():
                dlg.refresh_all(force_reload_instructions=False)
        elif kind in ("discoveries_added", "discoveries_updated"):
            self._render_discoveries()
            self._render_coach()
        elif kind == "session_changed":
            self.play.close(reset=True)
            self._expanded_discoveries.clear()
            self._clear_clarifying_card()
            self._hide_retry()
            self._hide_image_unsupported()
            self._history.reset()
            self._history_shown = None
            self._render_session_history()
            # Typed text stays in the box and moves to this session; an empty box gets this session's draft.
            if not self._restore_draft():
                self._note_draft()
            self._render_discoveries(preserve_scroll=False)
            self._sync_observer_chrome()
            self._sync_snap_strip(capturing=False)
            self._render_coach()
        elif kind in ("access_changed", "api_usage_updated"):
            if kind == "access_changed" and not self.engine.needs_ai_setup():
                self._ai_setup_dismissed = False
            self._sync_ai_level_ui()
            self._sync_observer_chrome()
            self._sync_snap_strip()
            self._sync_starters()
            self._render_coach()
            if not self._main_busy:
                self.status.set(self._ready_status_text())
            if self._api_access_dialog is not None and not self._api_access_dialog.closed:
                self._api_access_dialog._refresh_views()
            fb_dlg = getattr(self.manager, "_feedback_dialog", None)
            if fb_dlg is not None and not fb_dlg.closed and fb_dlg.root.winfo_exists():
                fb_dlg.refresh_delivery_banner()
                fb_dlg.refresh_history()
        elif kind == "main_busy":
            busy = bool(evt.get("busy"))
            self._main_busy = busy
            self.busy_bar.set(busy)
            self.send_button.configure(state="disabled" if busy else "normal")
            if busy:
                started = evt.get("at")
                usable = isinstance(started, (int, float)) and not isinstance(started, bool)
                self._busy_started = started if usable else self.engine.clock()
                self._busy_base = (
                    f"{self.engine.api_status_summary()} is replying…"
                    if self.engine.advanced_mode else "Companion is replying…"
                )
                self._busy_foreign = None
                self._busy_shown = reply_status.busy_text(self._busy_base, self._busy_started, self.engine.clock())
                self.status.set(self._busy_shown)
            else:
                self._busy_started = None
                self.status.set(self._ready_status_text())
            self._sync_starters()
            if self._transcript_stick_bottom:
                self._schedule_scroll_bottom(reset_retries=True)
        elif kind == "notice":
            self.set_notice(evt.get("text", ""))

    # -- Geometry & disposal ----------------------------------------------------------------------

    def _place(self):
        b = self.bounds
        geom = f"{b['width']}x{b['height']}+{b['x']}+{b['y']}"
        if hasattr(self, "chrome"):
            self.chrome.place(geom)
        else:
            self.root.geometry(geom)

    def _configure(self, event):
        if event.widget is not self.root or self.closed:
            return
        wrap = max(180, event.width - 40)
        inner_wrap = max(160, event.width - 60)
        if getattr(self, "_wrap_width", None) != wrap:
            self._wrap_width = wrap
            self.ribbon_label.configure(wraplength=inner_wrap)
            self.ribbon_detail_label.configure(wraplength=inner_wrap)
            self._coach_title_label.configure(wraplength=inner_wrap)
            self._coach_body_label.configure(wraplength=inner_wrap)
            self._on_status_bar_configure()
            self.notice_label.configure(wraplength=wrap)
            self.snap_dest_label.configure(wraplength=wrap)
            self.voice_dest_label.configure(wraplength=wrap)
            self.voice_device_label.configure(wraplength=inner_wrap)
            self.voice_strip_status_label.configure(wraplength=max(140, inner_wrap - 16))
            self._image_unsupported_label.configure(wraplength=inner_wrap)
            self._retry_confirm_label.configure(wraplength=wrap)
            self.observer_status_label.configure(wraplength=max(100, wrap - 180))
        if self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.capture_bounds()
            self.manager.schedule_save()

    def capture_bounds(self):
        if self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.bounds = {
                "width": self.root.winfo_width(), "height": self.root.winfo_height(),
                "x": self.root.winfo_x(), "y": self.root.winfo_y(),
            }
        return dict(self.bounds)

    def dispose(self):
        if self.closed:
            return
        self._cancel_scroll_bottom()
        self._clear_reply_folds()
        self._clear_turn_cards()
        self.closed = True
        if self._draft_after is not None:
            try:
                self.root.after_cancel(self._draft_after)
            except Exception:
                pass
            self._draft_after = None
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        for dlg in (
            self._scouts_window,
            self._mask_dialog, self._sessions_dialog, self._review_dialog,
            self._confirm_dialog, self._api_access_dialog, self._legacy_gate_dialog,
            self._live_voice_dialog,
        ):
            if dlg is not None and not getattr(dlg, "closed", False):
                dlg.close()
        self.manager.handsfree.window_closed(self)
        self.opacity.close()
        self.view.close()
        if self.root.winfo_exists():
            self.root.destroy()


class ActiveCompanionManager:
    """Single-window manager hosting ActiveCompanionWindow with full Voice, Setup, Theme, and Hotkey support."""

    def __init__(self, root, *, session_root=ACTIVE_ROOT, config_path=ACTIVE_CONFIG_PATH,
                 settings_path=None, journal_storage=CHAT_STATE,
                 credential_path=None, api_transport=None,
                 runner=None, capture_fn=None, roots_fn=None, clock=time.time,
                 handsfree_factory=None, legacy_launcher=None, force_simple=False,
                 force_byos=None, run_kickoff=True, lock_path=None, updates=None):
        import tkinter as tk
        from .updates_ui import StartupUpdateCheck, UpdateService
        self.tk = tk
        self.root = root
        self.session_root = Path(session_root)
        self.config_path = Path(config_path)
        self.settings_path = Path(settings_path) if settings_path else self.config_path.with_name("companion.json")
        self.journal_storage = Path(journal_storage)
        self.lock = LayoutLock(lock_path or (self.session_root / "active.lock"))
        self.closed = False
        # Set only after an update installer has started: launch_active then ends the process.
        self.exit_after_close = False
        self.access = None
        self._restart_process = None
        self._legacy_launcher = legacy_launcher or start_legacy
        self._access_after = None
        self._save_after = None
        self._voice_dialog = None
        self._handsfree_dialog = None
        self._interface_dialog = None
        self._setup_health_dialog = None
        self._command_library_dialog = None
        self._agent_memory_dialog = None
        self._feedback_dialog = None
        self._addons_dialog = None
        self._notes_dialog = None
        self._dungeon_journal_dialog = None
        self._palette_dialog = None
        self._updates_dialog = None
        self._interface_preview = None
        # Update steps (tests pass fakes); the startup check is passive and runs at most once.
        self.updates = updates or UpdateService()
        self._startup_updates = StartupUpdateCheck(self)

        ui_prefs = read_json(self.session_root / "ui-prefs.json")
        self.interface = interface_settings(ui_prefs.get("interface") if isinstance(ui_prefs, dict) else None)
        self.config_appearance = appearance_settings(ui_prefs.get("appearance") if isinstance(ui_prefs, dict) else APPEARANCE_DEFAULTS)
        apply_theme(self.root, self.interface["theme"])
        apply_text_size(self.root, self.interface.get("text_size"))
        self.areas = display_workareas(self.root)

        self.engine = ActiveCompanionEngine(
            session_root=self.session_root,
            config_path=self.config_path,
            settings_path=self.settings_path,
            journal_storage=self.journal_storage,
            credential_path=credential_path,
            api_transport=api_transport,
            runner=runner,
            capture_fn=capture_fn,
            roots_fn=roots_fn,
            clock=clock,
        )
        if force_simple and not self.engine.simple_mode:
            self.engine.set_simple_mode(True, fresh_session=True)
        if force_byos:
            provider = None if force_byos == "auto" else force_byos
            if self.engine.access_mode != "byos" or (provider and self.engine.config.get("provider") != provider):
                self.engine.set_access_settings(access_mode="byos", provider=provider)
        self.handsfree = handsfree_factory(self) if handsfree_factory else HandsFree(self)
        self.window = ActiveCompanionWindow(self, self.engine, run_kickoff=run_kickoff)
        self.windows = [self.window]
        if isinstance(ui_prefs, dict) and isinstance(ui_prefs.get("handsfree"), dict):
            self.handsfree.restore(ui_prefs["handsfree"])
        self.refresh_mode_badges()
        self._startup_updates.schedule()

    def activity_factory(self):
        return ActivityService(self.journal_storage, settings=self.settings_path)

    @property
    def display_settings(self):
        return self._interface_preview or self.interface

    @property
    def can_reopen(self):
        return bool(not self.closed and self.access and self.access.available)

    @property
    def can_restart(self):
        return bool(not self.closed and self.access and self.access.restart_handle and self._restart_process is None)

    def preview_interface(self, settings):
        self._interface_preview = interface_settings(settings) if settings is not None else None
        apply_theme(self.root, self.display_settings["theme"])
        apply_text_size(self.root, interface_settings(self.display_settings)["text_size"])
        if not self.window.closed:
            self.window.opacity.apply()
            sw = self.window._scouts_window
            if sw is not None and not sw.closed:
                sw.opacity.apply()

    def show_interface(self, window):
        if self._interface_dialog is None:
            self._interface_dialog = InterfaceDialog(self, window.root)
        else:
            self._interface_dialog.root.deiconify()
            self._interface_dialog.root.lift()

    def show_setup_health(self, window):
        from .setup_health_ui import SetupHealthDialog
        if self._setup_health_dialog is None:
            self._setup_health_dialog = SetupHealthDialog(self, window, settings_path=self.settings_path)
        else:
            self._setup_health_dialog.refresh()
            self._setup_health_dialog.root.deiconify()
            self._setup_health_dialog.root.lift()

    def show_command_library(self, window, *, query=""):
        from .command_library_ui import CommandLibraryDialog
        if self._command_library_dialog is None or not self._command_library_dialog.root.winfo_exists():
            self._command_library_dialog = CommandLibraryDialog(self, window)
        else:
            self._command_library_dialog.root.deiconify()
            self._command_library_dialog.root.lift()
        q = str(query or "").strip()
        if q:
            self._command_library_dialog.query.set(q)
        return self._command_library_dialog

    def show_agent_memory(self, window, *, tab="instructions", query=""):
        from .agent_memory_ui import AgentMemoryDialog
        if (
            self._agent_memory_dialog is None
            or self._agent_memory_dialog.closed
            or not self._agent_memory_dialog.root.winfo_exists()
        ):
            self._agent_memory_dialog = AgentMemoryDialog(self, window, tab=tab, query=query)
        else:
            self._agent_memory_dialog.refresh_all(force_reload_instructions=False)
            self._agent_memory_dialog.select_tab(tab, query=query)
            self._agent_memory_dialog.root.deiconify()
            self._agent_memory_dialog.root.lift()
        return self._agent_memory_dialog

    def show_feedback(self, window, *, category="other", feature_area="auto", draft="", tab="send"):
        from .feedback_ui import TesterFeedbackDialog
        if (
            self._feedback_dialog is None
            or self._feedback_dialog.closed
            or not self._feedback_dialog.root.winfo_exists()
        ):
            self._feedback_dialog = TesterFeedbackDialog(
                self, window, category=category, feature_area=feature_area, draft=draft, tab=tab,
            )
        else:
            self._feedback_dialog.prefill(
                category=category, feature_area=feature_area, draft=draft, tab=tab,
            )
            self._feedback_dialog.refresh_history()
            self._feedback_dialog.root.deiconify()
            self._feedback_dialog.root.lift()
        return self._feedback_dialog

    def show_addons(self, window, *, query=""):
        from .addons_ui import AddonsDialog
        query = str(query or "").strip()
        dialog = self._addons_dialog
        if dialog is None or dialog.closed or not dialog.root.winfo_exists():
            dialog = self._addons_dialog = AddonsDialog(
                self, window, settings_path=self.settings_path, query=query,
            )
        else:
            # An empty query keeps the filter the player already typed.
            dialog.refresh(query=query or None)
            dialog.root.deiconify()
            dialog.root.lift()
        return dialog

    def show_notes(self, window, *, query=""):
        from .notes_ui import NotesDialog
        query = str(query or "").strip()
        dialog = self._notes_dialog
        if dialog is None or dialog.closed or not dialog.root.winfo_exists():
            dialog = self._notes_dialog = NotesDialog(self, window, query=query)
        else:
            dialog.refresh(query=query or None)
            dialog.root.deiconify()
            dialog.root.lift()
        return dialog

    def show_dungeon_journal(self, window, *, query=""):
        from .dungeon_journal_ui import DungeonJournalDialog
        query = str(query or "").strip()
        dialog = self._dungeon_journal_dialog
        if dialog is None or dialog.closed or not dialog.root.winfo_exists():
            dialog = self._dungeon_journal_dialog = DungeonJournalDialog(self, window, query=query)
        else:
            # An empty query keeps the filter and the selection the player already has.
            dialog.refresh(query=query or None)
            dialog.root.deiconify()
            dialog.root.lift()
        return dialog

    def show_palette(self, window):
        from .palette import PaletteDialog
        dialog = self._palette_dialog
        if dialog is None or dialog.closed or not dialog.root.winfo_exists():
            dialog = self._palette_dialog = PaletteDialog(self, window)
        else:
            dialog.refresh()
            dialog.root.deiconify()
            dialog.root.lift()
            dialog.entry.focus_set()
        return dialog

    def show_updates(self, window):
        from .updates_ui import UpdatesDialog
        dialog = self._updates_dialog
        if dialog is None or dialog.closed or not dialog.root.winfo_exists():
            dialog = self._updates_dialog = UpdatesDialog(self, window)
        else:
            dialog.root.deiconify()
            dialog.root.lift()
        return dialog

    def _shared_voice_dictation(self):
        from .speech_service import SpeechService
        from .voice_input import Dictation, MicHub
        if self.engine.mic_hub is None:
            self.engine.mic_hub = MicHub(device=self.engine.voice_mic_device)
            self.engine._owns_mic_hub = True
        if self.engine.speech_service is None:
            self.engine.speech_service = SpeechService()
            self.engine._owns_speech_service = True
        return Dictation(mic_hub=self.engine.mic_hub, speech_service=self.engine.speech_service)

    def show_voice_input(self, window):
        from .voice_ui import VoiceDialog
        if self._voice_dialog:
            self._voice_dialog.root.lift()
        else:
            self._voice_dialog = VoiceDialog(self, window, dictation_factory=self._shared_voice_dictation)

    def show_handsfree_voice(self, window):
        from .voice_ui import HandsFreeDialog
        if self._handsfree_dialog:
            self._handsfree_dialog.root.lift()
        else:
            self._handsfree_dialog = HandsFreeDialog(self, window)

    def refresh_mode_badges(self):
        if not self.closed and not self.window.closed:
            self.window.refresh_mode_badges()

    def enable_reopening(self, access):
        self.access = access
        self.window.refresh_menu()
        self._check_reopen()

    def _check_reopen(self):
        if self.closed:
            return
        if self._access_after is not None:
            self.root.after_cancel(self._access_after)
            self._access_after = None
        if self.access.restart_requested():
            self.show_all()
            self.close()
            if self.closed:
                return
        if self.access.requested():
            self.show_all()
        self._access_after = self.root.after(100, self._check_reopen)

    def show_all(self):
        self.reveal(self.window)
        sw = self.window._scouts_window
        if self.window._scouts_was_visible and sw is not None and not sw.closed and not self.engine.simple_mode:
            sw.show()
            self.window._scouts_was_visible = False

    def hide_all(self):
        if not self.can_reopen or not self.save_layout():
            return
        sw = self.window._scouts_window
        if sw is not None and not sw.closed and sw.visible:
            self.window._scouts_was_visible = True
            sw.root.withdraw()
            sw.visible = False
        self.window.root.withdraw()

    def reveal(self, window):
        if self.closed or window.closed:
            return
        # The player asked for the window, so replies that arrived unseen now count as seen.
        window.replies_seen(notice=window.root.state() != "normal")
        self.areas = display_workareas(self.root)
        window.root.deiconify()
        window.bounds = window_bounds(window.capture_bounds(), self.areas, window.minimum)
        window._place()
        window.root.lift()

    def restart(self):
        if not self.can_restart or not self.save_layout():
            return
        try:
            self._restart_process = start_restart(self.access.hotkey)
        except OSError:
            self.window.set_notice("Could not start the restart command.")
            return
        self.window.refresh_menu()

    def launch_legacy_workspace(self):
        """Developer-only handoff: save Active Companion state, release hotkey, spawn `chat --legacy`, and close."""
        if self.closed or not self.save_layout():
            return False
        hotkey = self.access.hotkey if self.access is not None else "H"
        if self.access is not None:
            self.access.close()
            self.access = None
        try:
            self._legacy_launcher(hotkey)
        except OSError:
            self.window.set_notice("Could not launch the legacy workspace (chat --legacy).", system=True)
            return False
        self.close()
        return True

    def close_window(self, window):
        if self.closed:
            return
        if self.can_reopen:
            self.hide_all()
        else:
            self.close()

    def schedule_save(self):
        if self.closed:
            return
        if self._save_after is not None:
            self.root.after_cancel(self._save_after)
        self._save_after = self.root.after(400, self.save_layout)

    def save_layout(self):
        if self.closed:
            return True
        if self._save_after is not None:
            self.root.after_cancel(self._save_after)
            self._save_after = None
        try:
            scale_inv = 1 / display_scale(self.root)
            self.engine.config["bounds"] = scale_bounds(self.window.capture_bounds(), scale_inv)
            sw = self.window._scouts_window
            if sw is not None and not sw.closed:
                self.engine.config["scouts_bounds"] = scale_bounds(sw.capture_bounds(), scale_inv)
            self.engine.config["topmost"] = self.window.topmost.get()
            self.engine._save_config()
            write_json(self.session_root / "ui-prefs.json", {
                "version": 1,
                "interface": dict(self.interface),
                "appearance": dict(self.config_appearance),
                "handsfree": self.handsfree.settings(),
            })
        except (OSError, ChatError):
            self.window.set_notice("Could not save companion state.", system=True)
            return False
        if not self.window.save_draft():
            self.window.set_notice("Could not save your unsent message. It is still in the box.")
            return False
        return True

    def close(self):
        if self.closed:
            return
        self.save_layout()
        self.closed = True
        for dlg in (
            self._voice_dialog, self._handsfree_dialog, self._setup_health_dialog,
            self._interface_dialog, self._command_library_dialog, self._agent_memory_dialog,
            self._feedback_dialog, self._addons_dialog, self._notes_dialog, self._dungeon_journal_dialog,
            self._palette_dialog, self._updates_dialog,
        ):
            if dlg is not None:
                try:
                    dlg.close()
                except Exception:
                    pass
        self._startup_updates.close()
        self.handsfree.close()
        if self._access_after is not None:
            self.root.after_cancel(self._access_after)
            self._access_after = None
        if self.access:
            self.access.close()
        self.window.dispose()
        self.engine.close()
        self.lock.close()
        if self.root.winfo_exists():
            self.root.destroy()


def launch_active(*, hotkey="H", restart=False, simple=False, byos=None):
    """Default entrypoint for `python -m wow_helper chat`: opens the single-window Active Companion."""
    if restart:
        restart_existing(ACTIVE_LAYOUT_LOCK)
    elif byos:
        cur_cfg = load_active_config(ACTIVE_CONFIG_PATH)
        cur_mode = cur_cfg.get("access_mode", "byos")
        cur_provider = cur_cfg.get("provider", "claude")
        already_matches = (cur_mode == "byos") and (byos == "auto" or cur_provider == byos)
        if already_matches:
            if signal_existing(ACTIVE_LAYOUT_LOCK):
                return
        else:
            restart_existing(ACTIVE_LAYOUT_LOCK)
    elif signal_existing(ACTIVE_LAYOUT_LOCK):
        return
    # Before Tk's first window: on a 125% or larger display, draw sharp text instead of a
    # stretched 100% picture. Fonts and pixel sizes follow Tk's scaling from here on.
    declare_dpi_awareness()
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
    except (ImportError, RuntimeError):
        raise ChatError("Chat needs Python with Tk and a graphical desktop.") from None
    except Exception:
        raise ChatError("The companion window could not open on this desktop.") from None
    manager = access = None
    try:
        manager = ActiveCompanionManager(root, force_simple=simple, force_byos=byos)
        access = WindowAccess(ACTIVE_LAYOUT_LOCK, hotkey=hotkey)
        manager.enable_reopening(access)
        root.mainloop()
    except ChatError:
        if root.winfo_exists():
            root.destroy()
        if manager is None and signal_existing(ACTIVE_LAYOUT_LOCK):
            return
        raise
    except Exception:
        if root.winfo_exists():
            root.destroy()
        raise ChatError("The companion window could not run on this desktop.") from None
    finally:
        if access:
            access.close()
        if manager is not None and manager.exit_after_close:
            exit_for_update()


def exit_for_update(exit_fn=None):
    """End this process right after the update installer has started and the companion has closed.

    Everything the app keeps was saved by the normal close, but a worker thread may still be waiting
    on a model reply or the network, and Python would keep the process (and its files under the
    install folder) alive until it returns, so the installer could not replace them.
    """
    import logging
    import os
    import sys
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    (exit_fn or os._exit)(0)
