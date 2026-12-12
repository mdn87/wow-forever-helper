"""Live voice settings, device selectors, live audio indicators, and RAM-only transcript viewer (§2.9).

Safety & privacy invariants (Gate D2):
- `voice_private = True` on both dialog and root: hands-free `read` always refuses with
  "Voice content stays on screen and isn't read back."
- All three switches (`Local listening`, `Share voice with chat`, `Auto voice scouts`) are
  independent, start OFF on every launch, and show explicit outbound destinations.
- Read-only transcript viewer + Copy to clipboard only (zero file writes).
- Uses FlowRow, dynamic wraplength, and a vertically scrollable Settings canvas so every control
  remains unclipped down to 420x560 across Classic 1.33, Modern 1.67, and 150% interface text.
"""

from __future__ import annotations

from .chat import ChatError
from .flow_row import FlowRow
from .journal_ui import JournalDialog
from .theme import palette, scaled_px, ui_font


def _rms_to_fraction(rms: float) -> float:
    """Map raw 16-bit PCM RMS [0..1] to a responsive visual meter fraction [0..1]."""
    val = max(0.0, float(rms or 0.0))
    if val <= 0.001:
        return 0.0
    # Typical conversational speech RMS sits around 0.01..0.12; boost gently for crisp feedback.
    return min(1.0, (val / 0.12) ** 0.6)


class LiveVoiceDialog(JournalDialog):
    """Consent, device routing, live level indicators, independent switches, and transcript viewer."""

    voice_private = True

    def __init__(self, window):
        self.window = window
        self.engine = window.engine
        self._after_id = None
        self._syncing = False
        self._mic_choices: list[tuple[str, object]] = []
        self._source_choices: list[tuple[str, str, dict | None]] = []
        self._last_transcript_sig = None
        self._wrap_labels: list = []

        super().__init__(
            window.view,
            "Live voice · Local transcript",
            size=(460, 580),
            minimum=(420, 560),
        )
        self.root.voice_private = True
        colors = palette(self.root)
        self.notice.set(
            "Local voice stays in RAM only. Turn on listening, chat sharing, or voice scouts separately below."
        )

        # -- Always-visible live routing & audio level indicator strip ---------------------------
        meter_box = self.tk.Frame(
            self.surface,
            bg=colors.TITLE,
            highlightthickness=1,
            highlightbackground=colors.EDGE,
            padx=8,
            pady=6,
        )
        meter_box.pack(fill="x", padx=8, pady=(0, 6))

        top_meter = self.tk.Frame(meter_box, bg=colors.TITLE)
        top_meter.pack(fill="x")
        self.status_var = self.tk.StringVar(master=self.root, value="Off")
        self.status_badge = self.tk.Label(
            top_meter,
            textvariable=self.status_var,
            bg=colors.TITLE,
            fg=colors.ACCENT,
            font=ui_font(9, "bold", root=self.root),
            anchor="w",
            justify="left",
            wraplength=scaled_px(340, self.root),
        )
        self.status_badge.pack(fill="x")
        top_meter.bind(
            "<Configure>",
            lambda e: self.status_badge.configure(wraplength=max(160, int(e.width) - 8)),
            add="+",
        )

        meters_grid = self.tk.Frame(meter_box, bg=colors.TITLE)
        meters_grid.pack(fill="x", pady=(4, 0))
        meters_grid.columnconfigure(1, weight=1)
        meters_grid.columnconfigure(3, weight=1)

        self.tk.Label(
            meters_grid, text="Mic:", bg=colors.TITLE, fg=colors.MUTED, font=ui_font(8, root=self.root),
        ).grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.mic_meter = self.tk.Canvas(
            meters_grid,
            height=scaled_px(10, self.root),
            width=scaled_px(70, self.root),
            bg=colors.EDITOR,
            highlightthickness=1,
            highlightbackground=colors.EDGE,
        )
        self.mic_meter.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        self._mic_bar = self.mic_meter.create_rectangle(0, 0, 0, 20, fill="#3ec97c", width=0)

        self.tk.Label(
            meters_grid, text="Discord:", bg=colors.TITLE, fg=colors.MUTED, font=ui_font(8, root=self.root),
        ).grid(row=0, column=2, sticky="w", padx=(0, 4))
        self.partner_meter = self.tk.Canvas(
            meters_grid,
            height=scaled_px(10, self.root),
            width=scaled_px(70, self.root),
            bg=colors.EDITOR,
            highlightthickness=1,
            highlightbackground=colors.EDGE,
        )
        self.partner_meter.grid(row=0, column=3, sticky="ew")
        self._partner_bar = self.partner_meter.create_rectangle(0, 0, 0, 20, fill=colors.ACCENT, width=0)

        self.live_preview_var = self.tk.StringVar(
            master=self.root,
            value="Off — turn on Local listening below to test your mic and Discord.",
        )
        self.live_preview_label = self.tk.Label(
            meter_box,
            textvariable=self.live_preview_var,
            bg=colors.TITLE,
            fg=colors.MUTED,
            font=ui_font(8, root=self.root),
            anchor="w",
            justify="left",
            wraplength=scaled_px(340, self.root),
        )
        self.live_preview_label.pack(fill="x", pady=(4, 0))
        meter_box.bind(
            "<Configure>",
            lambda e: self.live_preview_label.configure(wraplength=max(160, int(e.width) - 18)),
            add="+",
        )

        # -- Two-tab Notebook: Settings (scrollable) + Transcript --------------------------------
        self.book = self.ttk.Notebook(self.surface)
        self.book.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        settings_tab = self.frame(self.book, padding=0)
        transcript_tab = self.frame(self.book, padding=6)
        self.book.add(settings_tab, text="Settings")
        self.book.add(transcript_tab, text="Transcript")

        # Vertically scrollable canvas for Settings so 150% text scale never clips any control.
        self._canvas = self.tk.Canvas(
            settings_tab,
            bg=colors.PANEL,
            highlightthickness=0,
            borderwidth=0,
        )
        vscroll = self.ttk.Scrollbar(settings_tab, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=vscroll.set)
        vscroll.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)

        self._settings_body = self.tk.Frame(self._canvas, bg=colors.PANEL, padx=6, pady=6)
        self._canvas_win = self._canvas.create_window((0, 0), window=self._settings_body, anchor="nw")
        self._settings_body.bind(
            "<Configure>",
            lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")),
        )
        self._canvas.bind("<Configure>", self._on_canvas_resize)

        self._build_settings_tab(self._settings_body, colors)
        self._build_transcript_tab(transcript_tab)

        self.refresh_devices()
        self.refresh()
        self.refresh_transcript()
        self._after_id = self.root.after(120, self._poll)
        self.show()

    def _add_wrapped_label(self, parent, *, text="", textvariable=None, fg=None, font=None, pady=(0, 4), padx=0):
        colors = palette(self.root)
        kwargs = {
            "bg": colors.PANEL,
            "fg": fg or colors.MUTED,
            "justify": "left",
            "anchor": "w",
            "wraplength": scaled_px(320, self.root),
        }
        if font is not None:
            kwargs["font"] = font
        if textvariable is not None:
            kwargs["textvariable"] = textvariable
        else:
            kwargs["text"] = text
        lbl = self.tk.Label(parent, **kwargs)
        lbl.pack(fill="x", padx=padx, pady=pady)
        self._wrap_labels.append(lbl)
        return lbl

    def _on_canvas_resize(self, event):
        width = max(180, int(event.width))
        self._canvas.itemconfigure(self._canvas_win, width=width)
        wrap = max(160, width - 28)
        for lbl in self._wrap_labels:
            try:
                if lbl.winfo_exists():
                    lbl.configure(wraplength=wrap)
            except Exception:
                pass

    def _build_settings_tab(self, parent, colors):
        # Frozen-build warning (hidden on source installs)
        self.frozen_var = self.tk.StringVar(master=self.root, value="")
        self.frozen_label = self._add_wrapped_label(
            parent, textvariable=self.frozen_var, fg=colors.ACCENT, font=ui_font(9, "bold", root=self.root),
        )
        self.frozen_label.pack_forget()

        # Consent summary
        self._add_wrapped_label(
            parent,
            text=(
                "Consent & privacy: Discord capture includes all participants and Discord sounds. "
                "When sharing is on, CLI or search providers keep their own logs. Voice replies stay "
                "in RAM only (never saved or read back). Inform call partners before enabling."
            ),
            fg=colors.TEXT,
            font=ui_font(8, root=self.root),
            pady=(0, 8),
        )

        # -- Three Independent Permissions (placed first so no scrolling is needed to arm) -------
        self._add_wrapped_label(
            parent,
            text="Permissions (reset OFF on launch)",
            fg=colors.ACCENT,
            font=ui_font(9, "bold", root=self.root),
            pady=(2, 2),
        )

        self.listen_var = self.tk.BooleanVar(master=self.root, value=False)
        self.listen_check = self.ttk.Checkbutton(
            parent, text="Local listening", variable=self.listen_var, command=self._on_listen_toggle,
        )
        self.listen_check.pack(anchor="w", pady=(2, 0))
        self._add_wrapped_label(
            parent,
            text="RAM-only local Whisper · zero network · works on mic alone even outside a Discord call.",
            fg=colors.MUTED,
            font=ui_font(8, root=self.root),
            padx=18,
            pady=(0, 6),
        )

        self.share_var = self.tk.BooleanVar(master=self.root, value=False)
        self.share_check = self.ttk.Checkbutton(
            parent, text="Share voice with chat", variable=self.share_var, command=self._on_share_toggle,
        )
        self.share_check.pack(anchor="w", pady=(2, 0))
        self.share_dest_var = self.tk.StringVar(master=self.root, value="")
        self._add_wrapped_label(
            parent,
            textvariable=self.share_dest_var,
            fg=colors.MUTED,
            font=ui_font(8, root=self.root),
            padx=18,
            pady=(0, 6),
        )

        self.scouts_var = self.tk.BooleanVar(master=self.root, value=False)
        self.scouts_check = self.ttk.Checkbutton(
            parent, text="Auto voice scouts", variable=self.scouts_var, command=self._on_scouts_toggle,
        )
        self.scouts_check.pack(anchor="w", pady=(2, 0))
        self.scouts_dest_var = self.tk.StringVar(master=self.root, value="")
        self._add_wrapped_label(
            parent,
            textvariable=self.scouts_dest_var,
            fg=colors.MUTED,
            font=ui_font(8, root=self.root),
            padx=18,
            pady=(0, 8),
        )

        # -- Audio Devices & Routing -------------------------------------------------------------
        self._add_wrapped_label(
            parent,
            text="Audio routing & devices",
            fg=colors.ACCENT,
            font=ui_font(9, "bold", root=self.root),
            pady=(2, 2),
        )

        mic_row = self.tk.Frame(parent, bg=colors.PANEL)
        mic_row.pack(fill="x", pady=(2, 2))
        self.tk.Label(
            mic_row, text="Mic:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9, root=self.root),
        ).pack(side="left", padx=(0, 6))
        self.mic_var = self.tk.StringVar(master=self.root, value="System default microphone")
        self.mic_combo = self.ttk.Combobox(
            mic_row, textvariable=self.mic_var, state="readonly", width=12,
        )
        self.mic_combo.pack(side="left", fill="x", expand=True)
        self.mic_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_mic_selected())
        self.refresh_dev_btn = self.ttk.Button(mic_row, text="Refresh", command=self.refresh_devices)
        self.refresh_dev_btn.pack(side="left", padx=(6, 0))

        src_row = self.tk.Frame(parent, bg=colors.PANEL)
        src_row.pack(fill="x", pady=(4, 2))
        self.tk.Label(
            src_row, text="Partner:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9, root=self.root),
        ).pack(side="left", padx=(0, 6))
        self.source_var = self.tk.StringVar(master=self.root, value="")
        self.source_combo = self.ttk.Combobox(
            src_row, textvariable=self.source_var, state="readonly", width=12,
        )
        self.source_combo.pack(side="left", fill="x", expand=True)
        self.source_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_source_selected())

        self.source_disclosure_var = self.tk.StringVar(master=self.root, value="")
        self._add_wrapped_label(
            parent, textvariable=self.source_disclosure_var, fg=colors.MUTED, font=ui_font(8, root=self.root),
            pady=(0, 4),
        )

        self.model_var = self.tk.StringVar(master=self.root, value="Model: base.en (local offline CPU)")
        self._add_wrapped_label(
            parent, textvariable=self.model_var, fg=colors.MUTED, font=ui_font(8, root=self.root),
            pady=(0, 4),
        )

        self.bleed_var = self.tk.BooleanVar(master=self.root, value=self.engine.voice_bleed_guard)
        self.bleed_check = self.ttk.Checkbutton(
            parent, text="Bleed guard", variable=self.bleed_var, command=self._on_bleed_toggle,
        )
        self.bleed_check.pack(anchor="w", pady=(2, 0))
        self._add_wrapped_label(
            parent,
            text="Optional: suppress mic capture during loud Discord audio (for speakers).",
            fg=colors.MUTED,
            font=ui_font(8, root=self.root),
            padx=18,
            pady=(0, 6),
        )

    def _build_transcript_tab(self, parent):
        controls_row = self.tk.Frame(parent, bg=palette(self.root).PANEL)
        controls_row.pack(fill="x", pady=(0, 6))
        controls = controls_row._companion_flow = FlowRow(controls_row, gap=6, line_gap=4)
        self.pause_btn = self.ttk.Button(controls_row, text="Pause", command=self._on_pause_toggle)
        self.clear_btn = self.ttk.Button(controls_row, text="Clear", command=self._on_clear)
        self.copy_btn = self.ttk.Button(controls_row, text="Copy transcript", command=self._on_copy)
        controls.add(self.pause_btn)
        controls.add(self.clear_btn)
        controls.add(self.copy_btn)

        self.transcript_box = self.text(parent, body="No local voice transcript yet.", editable=False)

    # -- Device & Source enumeration -------------------------------------------------------------

    def refresh_devices(self):
        devices = self.engine.list_voice_input_devices()
        mic_choices: list[tuple[str, object]] = []
        has_default_entry = False
        for dev in devices:
            dev_id = dev.get("id") if "id" in dev else dev.get("index")
            raw_lbl = str(dev.get("label") or dev.get("name") or (f"Mic {dev_id}" if dev_id is not None else "System default microphone"))
            if dev_id is None:
                if has_default_entry:
                    continue
                has_default_entry = True
                lbl = raw_lbl
            else:
                lbl = f"{raw_lbl} (default)" if (dev.get("default") and "(default)" not in raw_lbl.lower()) else raw_lbl
            mic_choices.append((lbl, dev_id))
        if not has_default_entry:
            mic_choices.insert(0, ("System default microphone", None))
        self._mic_choices = mic_choices
        self.mic_combo.configure(values=[label for label, _ in mic_choices])

        cur_mic = self.engine.voice_mic_device
        selected_mic_label = mic_choices[0][0]
        for label, val in mic_choices:
            if cur_mic is not None and (val == cur_mic or label == str(cur_mic) or label.removesuffix(" (default)") == str(cur_mic)):
                selected_mic_label = label
                break
        self.mic_var.set(selected_mic_label)

        roots = self.engine.list_discord_roots()
        src_choices: list[tuple[str, str, dict | None]] = []
        for root in roots:
            exe_name = root.get("exe_name", "Discord.exe")
            pid = root.get("pid")
            src_choices.append((f"Mic + {exe_name} (PID {pid})", "process", root))
            src_choices.append((f"{exe_name} only (PID {pid} · no mic)", "discord_only", root))
        if not roots:
            src_choices.append(("Mic + Discord (waiting for Discord)", "process", None))
            src_choices.append(("Discord only (no mic · waiting for Discord)", "discord_only", None))
        src_choices.append(("Mic + Playback loopback (mixed desktop audio)", "endpoint", None))
        src_choices.append(("Mic only (no Discord capture)", "mic_only", None))
        self._source_choices = src_choices
        self.source_combo.configure(values=[row[0] for row in src_choices])

        cur_mode = self.engine.voice_source_mode
        cur_root = getattr(self.engine, "selected_discord_root", None)
        chosen = src_choices[0][0]
        exact_match = None
        mode_match = None
        for label, mode, root in src_choices:
            if mode != cur_mode:
                continue
            if mode_match is None:
                mode_match = label
            if (
                isinstance(cur_root, dict)
                and isinstance(root, dict)
                and root.get("pid") == cur_root.get("pid")
                and str(root.get("image_path") or "").casefold() == str(cur_root.get("image_path") or "").casefold()
            ):
                exact_match = label
                break
        chosen = exact_match or mode_match or chosen
        self.source_var.set(chosen)
        self._update_source_disclosure()

    def _selected_source(self) -> tuple[str, dict | None]:
        cur = self.source_var.get()
        for label, mode, root in self._source_choices:
            if label == cur:
                return mode, root
        return "process", None

    def _selected_mic(self):
        cur = self.mic_var.get()
        for label, val in self._mic_choices:
            if label == cur:
                return val
        return None

    def _update_source_disclosure(self):
        mode, root = self._selected_source()
        if mode == "endpoint":
            self.source_disclosure_var.set(
                "Fallback mode: captures ALL desktop playback audio (game, browser, music, Discord)."
            )
        elif mode == "discord_only":
            if root is not None:
                self.source_disclosure_var.set(
                    f"Captures only {root.get('exe_name', 'Discord.exe')} (PID {root.get('pid')}) — your mic stays off (great for noisy rooms/TV; Keypad - still works)."
                )
            else:
                self.source_disclosure_var.set(
                    "Captures only Discord when running — your mic stays off (great for noisy rooms/TV; Keypad - still works)."
                )
        elif mode == "mic_only":
            self.source_disclosure_var.set(
                "Captures only your chosen microphone (no Discord or partner audio)."
            )
        elif root is not None:
            self.source_disclosure_var.set(
                f"Isolated to {root.get('exe_name', 'Discord.exe')} (PID {root.get('pid')}) — excludes WoW and other apps."
            )
        else:
            self.source_disclosure_var.set(
                "Isolated to Discord when running (excludes WoW and other apps). Start Discord and click Refresh."
            )

    # -- Switch & button handlers ----------------------------------------------------------------

    def _on_mic_selected(self):
        if self._syncing:
            return
        try:
            self.engine.set_voice_mic_device(self._selected_mic())
            self.notice.set(f"Microphone set to {self.mic_var.get()}.")
        except ChatError as err:
            self.notice.set(str(err))

    def _on_source_selected(self):
        self._update_source_disclosure()
        if self._syncing:
            return
        if self.engine.local_listening:
            mode, root = self._selected_source()
            try:
                self.engine.set_local_listening(
                    True,
                    source_mode=mode,
                    discord_root=root,
                    mic_device=self._selected_mic(),
                    preserve_pause=True,
                )
            except ChatError as err:
                self.notice.set(str(err))
            self.refresh()

    def _on_bleed_toggle(self):
        if self._syncing:
            return
        self.engine.set_voice_bleed_guard(self.bleed_var.get())

    def _on_listen_toggle(self):
        if self._syncing:
            return
        want = bool(self.listen_var.get())
        mode, root = self._selected_source()
        try:
            self.engine.set_local_listening(
                want,
                source_mode=mode,
                discord_root=root,
                mic_device=self._selected_mic(),
            )
            self.notice.set("Local live listening active (RAM-only)." if want else "Local listening stopped.")
        except ChatError as err:
            self.notice.set(str(err))
        self.refresh()

    def _on_share_toggle(self):
        if self._syncing:
            return
        want = bool(self.share_var.get())
        try:
            self.engine.set_share_voice_chat(want)
            self.notice.set(
                f"Sharing voice with chat ({self.engine.destination_snapshot().label})."
                if want else "Stopped sharing voice with chat."
            )
        except ChatError as err:
            self.notice.set(str(err))
        self.refresh()

    def _on_scouts_toggle(self):
        if self._syncing:
            return
        want = bool(self.scouts_var.get())
        try:
            self.engine.set_auto_voice_scouts(want)
            self.notice.set(
                "Automatic voice scouts active (web search off)." if want else "Automatic voice scouts turned off."
            )
        except ChatError as err:
            self.notice.set(str(err))
        self.refresh()

    def _on_pause_toggle(self):
        if not self.engine.local_listening:
            return
        paused = not self.engine.local_listening_paused
        self.engine.pause_local_listening(paused)
        self.notice.set("Voice listening paused." if paused else "Voice listening resumed.")
        self.refresh()

    def _on_clear(self):
        self.engine.clear_voice_transcript()
        self.notice.set("Cleared RAM voice transcript and voice scout cards.")
        self.refresh_transcript()
        self.refresh()

    def _on_copy(self):
        entries = self.engine.voice_store.entries()
        text = "\n".join(seg.format_line() for seg in entries).strip()
        if not text:
            self.notice.set("No transcript lines to copy.")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.notice.set(f"Copied {len(entries)} transcript line{'s' if len(entries) != 1 else ''} to clipboard.")
        except Exception:
            self.notice.set("Could not copy transcript to clipboard.")

    # -- Live UI updates -------------------------------------------------------------------------

    def refresh(self):
        if not self.root.winfo_exists():
            return
        status = self.engine.voice_status_summary()
        self._syncing = True
        try:
            self.listen_var.set(bool(status["listening"]))
            self.share_var.set(bool(status["share_voice_chat"]))
            self.scouts_var.set(bool(status["auto_voice_scouts"]))
            self.bleed_var.set(bool(status["bleed_guard"]))
        finally:
            self._syncing = False

        frozen = bool(status["frozen"])
        if frozen:
            self.frozen_var.set("Live voice needs the source install (disabled in standalone installer builds).")
            if not self.frozen_label.winfo_manager():
                self.frozen_label.pack(fill="x", pady=(0, 6), before=self._settings_body.winfo_children()[1])
        else:
            self.frozen_label.pack_forget()

        if status["model_ready"]:
            self.model_var.set("Model: base.en (local offline CPU · ready)")
        else:
            self.model_var.set(
                "Model: base.en not downloaded yet — run `python -m wow_helper.voice_transcription --download-model --model base.en`."
            )

        dest_line = f"Destination: {status['chat_dest_label']}"
        if status.get("researcher_label"):
            dest_line += f" · typed web lookup via {status['researcher_label']}"
        self.share_dest_var.set(dest_line)

        scouts_blocked = frozen or status["simple_mode"] or status["quiet_preset"]
        if status["simple_mode"]:
            self.scouts_dest_var.set("Unavailable in Simple chat mode.")
        elif status["quiet_preset"]:
            self.scouts_dest_var.set("Off in Quiet preset.")
        else:
            self.scouts_dest_var.set(f"Destination: {status['scout_dest_label']} · web search off · RAM-only cards")

        self.listen_check.configure(state="disabled" if frozen else "normal")
        self.share_check.configure(state="disabled" if frozen else "normal")
        self.scouts_check.configure(state="disabled" if scouts_blocked else "normal")
        self.pause_btn.configure(
            text="Resume" if status["paused"] else "Pause",
            state="normal" if status["listening"] else "disabled",
        )
        self.refresh_levels(status)
        if hasattr(self.window, "_sync_voice_strip"):
            self.window._sync_voice_strip()

    def refresh_levels(self, status=None):
        if not self.root.winfo_exists():
            return
        st = status if isinstance(status, dict) else self.engine.voice_status_summary()
        levels = st.get("levels") or {}
        listening = bool(st.get("listening"))
        paused = bool(st.get("paused"))
        d_status = str(st.get("discord_status") or "off")
        mode = str(st.get("source_mode") or "process")
        if not listening:
            badge = "Off"
        elif paused:
            badge = "Paused"
        elif mode == "discord_only" and d_status == "waiting_for_discord":
            badge = "Listening (Discord only · mic off) · Waiting for Discord"
        elif mode == "discord_only":
            badge = f"Listening · {st.get('source_label') or 'Discord only (mic off)'}"
        elif d_status == "waiting_for_discord":
            badge = "Listening (mic) · Waiting for Discord"
        elif d_status == "endpoint":
            badge = "Listening · Mic + Playback loopback"
        elif d_status == "mic_only":
            badge = "Listening · Mic only"
        else:
            badge = f"Listening · {st.get('source_label') or 'Mic + Discord'}"
        self.status_var.set(badge)

        last_err = str(st.get("last_error") or "").strip()
        count = int(st.get("transcript_count") or 0)
        latest = str(st.get("latest_line") or "").strip()
        if last_err:
            self.live_preview_var.set(f"Error: {last_err}")
        elif not listening:
            if count > 0 and latest:
                self.live_preview_var.set(f"Stopped · {count} line{'s' if count != 1 else ''} in RAM · {latest}")
            else:
                self.live_preview_var.set("Off — turn on Local listening below to test your mic and Discord.")
        elif paused:
            self.live_preview_var.set(f"Paused · {count} line{'s' if count != 1 else ''} in RAM.")
        elif count > 0 and latest:
            self.live_preview_var.set(f"Heard {count} line{'s' if count != 1 else ''} · Latest: {latest}")
        elif mode == "discord_only":
            self.live_preview_var.set("Listening to Discord only (mic off) — waiting for Discord audio.")
        else:
            self.live_preview_var.set("Listening — speak into your mic to test (Discord call not required).")

        for canvas, bar_id, rms in (
            (self.mic_meter, self._mic_bar, levels.get("mic", 0.0)),
            (self.partner_meter, self._partner_bar, levels.get("partner", 0.0)),
        ):
            try:
                w = max(20, int(canvas.winfo_width()))
                h = max(8, int(canvas.winfo_height()))
                frac = _rms_to_fraction(rms) if (listening and not paused) else 0.0
                canvas.coords(bar_id, 0, 0, int(round(w * frac)), h)
            except Exception:
                pass

    def refresh_transcript(self):
        if not self.root.winfo_exists():
            return
        entries = self.engine.voice_store.entries()
        sig = (len(entries), entries[-1].seq_id if entries else 0, self.engine.voice_store.voice_generation)
        if sig == self._last_transcript_sig:
            return
        self._last_transcript_sig = sig
        body = "\n".join(seg.format_line() for seg in entries) if entries else "No local voice transcript yet."
        from .task_window import replace_text
        replace_text(self.transcript_box, body)
        try:
            self.transcript_box.see("end")
        except Exception:
            pass

    def _poll(self):
        if not self.root.winfo_exists():
            return
        self._after_id = None
        self.refresh_levels()
        self.refresh_transcript()
        self._after_id = self.root.after(120, self._poll)

    def close(self):
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        if getattr(self.window, "_live_voice_dialog", None) is self:
            self.window._live_voice_dialog = None
        try:
            self.root.destroy()
        except Exception:
            pass
