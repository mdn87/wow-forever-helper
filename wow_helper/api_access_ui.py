"""AI Access & API Key dialog supporting Tester/Sponsored Gateway, BYOK, and BYOS (local CLI)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .api_client import (
    AI_LEVELS,
    AI_LEVEL_DESCRIPTIONS,
    AI_LEVEL_LABELS,
    API_PRESETS,
    API_PROTOCOLS,
    ai_level_spec,
    default_api_config,
    detect_ai_level,
    gateway_models_for_protocol,
    model_choices_for,
    normalize_api_config,
)
from .api_keys import detect_key_input, redact_secrets, validate_base_url, validate_label
from .chat import ChatError
from .journal_ui import JournalDialog
from .theme import palette, scaled_px


_BYOK_PRESET_KEYS = ("openai", "openrouter", "gemini", "custom", "anthropic")
_BYOK_LABEL_TO_KEY = {API_PRESETS[k]["label"]: k for k in _BYOK_PRESET_KEYS}
_BYOK_KEY_TO_LABEL = {k: API_PRESETS[k]["label"] for k in _BYOK_PRESET_KEYS}


class AIAccessDialog(JournalDialog):
    """Configure Sponsored Tester Key, Bring Your Own Key (BYOK), or Local Subscription CLI (BYOS)."""

    def __init__(self, window):
        self.window = window
        self.engine = window.engine
        self.closed = False
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-access-check")
        self._future = None
        self._poll_id = None
        self._show_secret = False
        self._parsed_invite = None

        super().__init__(window.view, "AI access & API key", size=(660, 700), minimum=(500, 560))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.notice.set(
            "Choose your AI access, quality level (Fast / Balanced / Smart), or specific model IDs."
        )

        colors = palette(self.root)
        cfg = self.engine.config
        api_cfg = self.engine.api_config

        initial_mode = self.engine.access_mode
        if initial_mode == "byos" and self.engine.needs_ai_setup():
            initial_mode = "sponsored"
        self.mode_var = self.tk.StringVar(master=self.root, value=initial_mode)
        self.byos_provider_var = self.tk.StringVar(
            master=self.root,
            value=cfg.get("provider") if cfg.get("provider") in ("claude", "codex", "agy") else "claude",
        )
        initial_byok_preset = api_cfg["preset"] if api_cfg["preset"] in _BYOK_PRESET_KEYS else "openai"
        self.preset_label_var = self.tk.StringVar(master=self.root, value=_BYOK_KEY_TO_LABEL[initial_byok_preset])
        self.protocol_var = self.tk.StringVar(master=self.root, value=api_cfg["protocol"])
        self.base_url_var = self.tk.StringVar(master=self.root, value=api_cfg["base_url"])
        self.label_var = self.tk.StringVar(master=self.root, value=api_cfg.get("label") or "")
        self.key_input_var = self.tk.StringVar(master=self.root, value="")
        self.main_model_var = self.tk.StringVar(master=self.root, value=api_cfg["main_model"])
        self.kickoff_model_var = self.tk.StringVar(master=self.root, value=api_cfg["kickoff_model"])
        self.vision_model_var = self.tk.StringVar(master=self.root, value=api_cfg["vision_model"])
        self.scout_model_var = self.tk.StringVar(master=self.root, value=api_cfg["scout_model"])
        cur_effort = str(cfg.get("main_effort") or "medium")
        if cur_effort not in ("low", "medium", "high"):
            cur_effort = "medium"
        self.api_effort_var = self.tk.StringVar(master=self.root, value=cur_effort)
        self.byos_model_var = self.tk.StringVar(master=self.root, value=str(cfg.get("model") or ""))
        self.byos_effort_var = self.tk.StringVar(master=self.root, value=cur_effort)
        self.byos_scout_model_var = self.tk.StringVar(master=self.root, value=str(cfg.get("subagent_model") or ""))
        self.ai_level_hint_var = self.tk.StringVar(master=self.root, value="")
        self.privacy_ack_var = self.tk.BooleanVar(master=self.root, value=bool(api_cfg.get("privacy_acknowledged")))
        self.stored_status_var = self.tk.StringVar(master=self.root)
        self.usage_status_var = self.tk.StringVar(master=self.root)
        self.cli_status_var = self.tk.StringVar(master=self.root)
        self.mask_status_var = self.tk.StringVar(master=self.root)

        # 1. Mode selector
        mode_box = self.frame(self.surface, padding=6)
        mode_box.pack(fill="x", padx=6, pady=(0, 4))
        self.label(mode_box, "Access mode").pack(anchor="w")
        mode_row = self.frame(mode_box)
        mode_row.pack(fill="x", pady=(4, 0))
        for val, text in (
            ("sponsored", "Tester / Sponsored Key"),
            ("byok", "Bring Your Own Key (BYOK)"),
            ("byos", "Local Subscription CLI (BYOS)"),
        ):
            rb = self.ttk.Radiobutton(
                mode_row, text=text, value=val, variable=self.mode_var, command=self._on_mode_changed,
            )
            rb.pack(side="left", padx=(0, 12))

        # 2. Container that swaps between API config (sponsored/byok) and BYOS config
        self.content_host = self.frame(self.surface, padding=0)
        self.content_host.pack(fill="both", expand=True, padx=6)

        # --- API section (used by Sponsored & BYOK) ---
        self.api_frame = self.frame(self.content_host, padding=6)

        # Preset selector (BYOK only)
        self.preset_row = self.frame(self.api_frame)
        self.label(self.preset_row, "API provider:").pack(side="left")
        self.preset_combo = self.ttk.Combobox(
            self.preset_row,
            textvariable=self.preset_label_var,
            values=[_BYOK_KEY_TO_LABEL[k] for k in _BYOK_PRESET_KEYS],
            state="readonly",
            width=30,
        )
        self.preset_combo.pack(side="left", padx=(8, 6))
        self.preset_combo.bind("<<ComboboxSelected>>", self._on_preset_selected)
        self.ttk.Button(
            self.preset_row, text="Reset models", command=self._reset_models_for_current,
        ).pack(side="left")

        # Smart one-paste key / invite input
        key_box = self.frame(self.api_frame)
        key_box.pack(fill="x", pady=(6, 4))
        self.key_prompt_label = self.label(key_box, "Invite token (wfh1:…) or API key:")
        self.key_prompt_label.pack(anchor="w")
        key_row = self.frame(key_box)
        key_row.pack(fill="x", pady=(2, 0))
        self.key_entry = self.ttk.Entry(key_row, textvariable=self.key_input_var, show="•")
        self.key_entry.pack(side="left", fill="x", expand=True)
        self.paste_button = self.ttk.Button(key_row, text="Paste", command=self.paste_key)
        self.paste_button.pack(side="left", padx=(4, 0))
        self.toggle_show_button = self.ttk.Button(key_row, text="Show", command=self._toggle_show_secret)
        self.toggle_show_button.pack(side="left", padx=(4, 0))
        self.clear_key_button = self.ttk.Button(key_row, text="Clear saved", command=self.clear_saved_key)
        self.clear_key_button.pack(side="left", padx=(4, 0))

        self.stored_lbl = self.tk.Label(
            key_box, textvariable=self.stored_status_var, bg=colors.PANEL, fg=colors.MUTED, anchor="w", justify="left",
        )
        self.stored_lbl.pack(fill="x", pady=(3, 0))

        # Endpoint URL, Protocol, Label
        endpoint_box = self.frame(self.api_frame)
        endpoint_box.pack(fill="x", pady=(4, 4))
        url_row = self.frame(endpoint_box)
        url_row.pack(fill="x", pady=(0, 3))
        self.label(url_row, "Endpoint URL:").pack(side="left")
        self.url_entry = self.ttk.Entry(url_row, textvariable=self.base_url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))

        meta_row = self.frame(endpoint_box)
        meta_row.pack(fill="x")
        self.label(meta_row, "Protocol:").pack(side="left")
        self.protocol_combo = self.ttk.Combobox(
            meta_row, textvariable=self.protocol_var, values=list(API_PROTOCOLS), state="readonly", width=12,
        )
        self.protocol_combo.pack(side="left", padx=(6, 12))
        self.protocol_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_model_choices())
        self.label(meta_row, "Label:").pack(side="left")
        self.label_entry = self.ttk.Entry(meta_row, textvariable=self.label_var, width=22)
        self.label_entry.pack(side="left", padx=(6, 0))

        # Quick AI quality level + editable tiered model pickers
        models_box = self.frame(self.api_frame)
        models_box.pack(fill="x", pady=(6, 4))
        level_row = self.frame(models_box)
        level_row.pack(fill="x", pady=(0, 4))
        self.label(level_row, "AI level:").pack(side="left", padx=(0, 6))
        self._api_level_buttons = {}
        for lvl in AI_LEVELS:
            btn = self.ttk.Button(
                level_row,
                text=AI_LEVEL_LABELS[lvl],
                style="Agent.TButton",
                command=lambda k=lvl: self.apply_ai_level(k),
            )
            btn.pack(side="left", padx=(0, 4))
            self._api_level_buttons[lvl] = btn
        self.label(level_row, "Effort:").pack(side="left", padx=(8, 4))
        self.api_effort_combo = self.ttk.Combobox(
            level_row, textvariable=self.api_effort_var, values=("low", "medium", "high"), state="readonly", width=9,
        )
        self.api_effort_combo.pack(side="left")
        self.api_effort_combo.bind("<<ComboboxSelected>>", lambda _e: self._sync_level_buttons())

        grid = self.frame(models_box)
        grid.pack(fill="x", pady=(2, 0))
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)
        self.main_model_combo = self.ttk.Combobox(grid, textvariable=self.main_model_var)
        self.kickoff_model_combo = self.ttk.Combobox(grid, textvariable=self.kickoff_model_var)
        self.vision_model_combo = self.ttk.Combobox(grid, textvariable=self.vision_model_var)
        self.scout_model_combo = self.ttk.Combobox(grid, textvariable=self.scout_model_var)
        for row_i, (lbl1, w1, lbl2, w2) in enumerate((
            ("Main chat:", self.main_model_combo, "Kickoff:", self.kickoff_model_combo),
            ("30s Vision:", self.vision_model_combo, "Research / Scouts:", self.scout_model_combo),
        )):
            self.label(grid, lbl1).grid(row=row_i, column=0, sticky="w", padx=(0, 4), pady=2)
            w1.grid(row=row_i, column=1, sticky="ew", padx=(0, 10), pady=2)
            self.label(grid, lbl2).grid(row=row_i, column=2, sticky="w", padx=(0, 4), pady=2)
            w2.grid(row=row_i, column=3, sticky="ew", pady=2)
        for var in (self.main_model_var, self.scout_model_var):
            var.trace_add("write", lambda *_a: self._sync_level_buttons())

        # Privacy consent + 1-click chat mask
        priv_box = self.frame(self.api_frame)
        priv_box.pack(fill="x", pady=(6, 4))
        self.privacy_check = self.ttk.Checkbutton(
            priv_box,
            text="I understand API mode sends my questions and armed WoW screenshots to this endpoint.",
            variable=self.privacy_ack_var,
        )
        self.privacy_check.pack(anchor="w")
        mask_row = self.frame(priv_box)
        mask_row.pack(fill="x", pady=(4, 0))
        self.apply_mask_button = self.ttk.Button(
            mask_row, text="Apply default WoW chat-box mask", command=self.apply_default_mask,
        )
        self.apply_mask_button.pack(side="left")
        self.tk.Label(
            mask_row, textvariable=self.mask_status_var, bg=colors.PANEL, fg=colors.MUTED, anchor="w",
        ).pack(side="left", padx=(8, 0))

        # --- BYOS section ---
        self.byos_frame = self.frame(self.content_host, padding=6)
        self.label(self.byos_frame, "Choose your local subscription CLI:").pack(anchor="w", pady=(0, 6))
        cli_row = self.frame(self.byos_frame)
        cli_row.pack(fill="x", pady=(0, 8))
        self.ttk.Radiobutton(
            cli_row, text="Claude Code CLI (claude)", value="claude", variable=self.byos_provider_var,
            command=self._on_byos_provider_changed,
        ).pack(side="left", padx=(0, 12))
        self.ttk.Radiobutton(
            cli_row, text="Codex CLI (codex)", value="codex", variable=self.byos_provider_var,
            command=self._on_byos_provider_changed,
        ).pack(side="left", padx=(0, 12))
        self.ttk.Radiobutton(
            cli_row, text="Antigravity CLI (agy)", value="agy", variable=self.byos_provider_var,
            command=self._on_byos_provider_changed,
        ).pack(side="left")

        byos_level_row = self.frame(self.byos_frame)
        byos_level_row.pack(fill="x", pady=(0, 6))
        self.label(byos_level_row, "AI level:").pack(side="left", padx=(0, 6))
        self._byos_level_buttons = {}
        for lvl in AI_LEVELS:
            btn = self.ttk.Button(
                byos_level_row,
                text=AI_LEVEL_LABELS[lvl],
                style="Agent.TButton",
                command=lambda k=lvl: self.apply_ai_level(k),
            )
            btn.pack(side="left", padx=(0, 4))
            self._byos_level_buttons[lvl] = btn

        byos_grid = self.frame(self.byos_frame)
        byos_grid.pack(fill="x", pady=(0, 6))
        byos_grid.columnconfigure(1, weight=1)
        byos_grid.columnconfigure(3, weight=1)
        self.byos_model_combo = self.ttk.Combobox(byos_grid, textvariable=self.byos_model_var)
        self.byos_effort_combo = self.ttk.Combobox(
            byos_grid, textvariable=self.byos_effort_var, values=("low", "medium", "high"), state="readonly", width=10,
        )
        self.byos_scout_combo = self.ttk.Combobox(byos_grid, textvariable=self.byos_scout_model_var)
        self.label(byos_grid, "Main model:").grid(row=0, column=0, sticky="w", padx=(0, 4), pady=2)
        self.byos_model_combo.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=2)
        self.label(byos_grid, "Effort:").grid(row=0, column=2, sticky="w", padx=(0, 4), pady=2)
        self.byos_effort_combo.grid(row=0, column=3, sticky="ew", pady=2)
        self.label(byos_grid, "Scout model:").grid(row=1, column=0, sticky="w", padx=(0, 4), pady=2)
        self.byos_scout_combo.grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=2)
        for var in (self.byos_model_var, self.byos_effort_var):
            var.trace_add("write", lambda *_a: self._sync_level_buttons())

        self.cli_lbl = self.tk.Label(
            self.byos_frame, textvariable=self.cli_status_var, bg=colors.PANEL, fg=colors.TEXT,
            anchor="w", justify="left", wraplength=scaled_px(540, self.root),
        )
        self.cli_lbl.pack(fill="x", pady=(4, 0))

        self.level_hint_lbl = self.tk.Label(
            self.surface, textvariable=self.ai_level_hint_var, bg=colors.PANEL, fg=colors.MUTED,
            anchor="w", justify="left", wraplength=scaled_px(560, self.root),
        )
        self.level_hint_lbl.pack(fill="x", padx=12, pady=(2, 0))

        # 3. Live credit / session usage bar
        usage_box = self.frame(self.surface, padding=6)
        usage_box.pack(fill="x", padx=6, pady=(4, 0))
        self.usage_lbl = self.tk.Label(
            usage_box, textvariable=self.usage_status_var, bg=colors.PANEL, fg=colors.TEXT,
            anchor="w", justify="left", wraplength=scaled_px(560, self.root),
        )
        self.usage_lbl.pack(fill="x")

        # 4. Bottom action buttons
        self.save_button = self.ttk.Button(
            self.actions, text="Save & Activate", style="Primary.TButton", command=self.save_settings,
        )
        self.save_button.pack(side="left", padx=(0, 6))
        self.test_button = self.ttk.Button(
            self.actions, text="Test & Check Credit", command=self.test_connection,
        )
        self.test_button.pack(side="left")

        self._refresh_views()
        self.show(allow_activate=False)

    def _current_preset_key(self) -> str:
        if self.mode_var.get() == "sponsored":
            return "gateway"
        return _BYOK_LABEL_TO_KEY.get(self.preset_label_var.get(), "anthropic")

    def _on_mode_changed(self):
        mode = self.mode_var.get()
        if mode == "byok" and not self.base_url_var.get().strip():
            self._apply_preset_defaults(self._current_preset_key())
        self._refresh_views()

    def _on_preset_selected(self, _event=None):
        key = self._current_preset_key()
        self._apply_preset_defaults(key)
        self._refresh_views()

    def _apply_preset_defaults(self, preset_key: str):
        defaults = default_api_config(preset_key)
        self.protocol_var.set(defaults["protocol"])
        if preset_key != "custom":
            self.base_url_var.set(defaults["base_url"])
        self.main_model_var.set(defaults["main_model"])
        self.kickoff_model_var.set(defaults["kickoff_model"])
        self.vision_model_var.set(defaults["vision_model"])
        self.scout_model_var.set(defaults["scout_model"])

    def _draft_api_config(self) -> dict:
        return normalize_api_config({
            "preset": self._current_preset_key(),
            "protocol": self.protocol_var.get().strip().lower() or "openai",
            "base_url": self.base_url_var.get().strip(),
            "main_model": self.main_model_var.get().strip(),
            "kickoff_model": self.kickoff_model_var.get().strip(),
            "vision_model": self.vision_model_var.get().strip(),
            "scout_model": self.scout_model_var.get().strip(),
        })

    def _on_byos_provider_changed(self):
        prov = self.byos_provider_var.get()
        cur = self.byos_model_var.get().strip()
        if prov == "codex" and cur in ("sonnet", "haiku", "opus", "flash", "flash_lite", "pro"):
            spec = ai_level_spec("balanced", access_mode="byos", provider="codex")
            self.byos_model_var.set(spec["model"])
            self.byos_scout_model_var.set(spec["subagent_model"])
        elif prov == "claude" and cur not in ("sonnet", "haiku", "opus"):
            spec = ai_level_spec("balanced", access_mode="byos", provider="claude")
            self.byos_model_var.set(spec["model"])
            self.byos_scout_model_var.set(spec["subagent_model"])
        elif prov == "agy" and cur not in ("pro", "flash", "flash_lite"):
            spec = ai_level_spec("balanced", access_mode="byos", provider="agy")
            self.byos_model_var.set(spec["model"])
            self.byos_scout_model_var.set(spec["subagent_model"])
        self._refresh_model_choices()

    def apply_ai_level(self, level: str):
        mode = self.mode_var.get()
        if mode == "byos":
            prov = self.byos_provider_var.get()
            spec = ai_level_spec(level, access_mode="byos", provider=prov)
            self.byos_model_var.set(spec["model"])
            self.byos_scout_model_var.set(spec["subagent_model"])
            self.byos_effort_var.set(spec["main_effort"])
            self.notice.set(
                f"Prepared {AI_LEVEL_LABELS[level]} for {prov.title()} CLI ({spec['model']}, {spec['main_effort']} effort). "
                "Click Save & Activate to apply."
            )
        else:
            spec = ai_level_spec(level, access_mode=mode, api_config=self._draft_api_config())
            self.main_model_var.set(spec["main_model"])
            self.scout_model_var.set(spec["scout_model"])
            self.api_effort_var.set(spec["main_effort"])
            self.notice.set(
                f"Prepared {AI_LEVEL_LABELS[level]} ({spec['main_model']}, {spec['main_effort']} effort). "
                "Click Save & Activate to apply."
            )
        self._sync_level_buttons()

    def _refresh_model_choices(self):
        mode = self.mode_var.get()
        api_cfg = self._draft_api_config()
        self.main_model_combo.configure(values=model_choices_for(access_mode=mode if mode != "byos" else "byok", api_config=api_cfg, tier="main"))
        self.kickoff_model_combo.configure(values=model_choices_for(access_mode=mode if mode != "byos" else "byok", api_config=api_cfg, tier="kickoff"))
        self.vision_model_combo.configure(values=model_choices_for(access_mode=mode if mode != "byos" else "byok", api_config=api_cfg, tier="vision"))
        self.scout_model_combo.configure(values=model_choices_for(access_mode=mode if mode != "byos" else "byok", api_config=api_cfg, tier="scout"))
        prov = self.byos_provider_var.get()
        byos_vals = model_choices_for(access_mode="byos", provider=prov)
        self.byos_model_combo.configure(values=byos_vals)
        self.byos_scout_combo.configure(values=byos_vals)
        self._sync_level_buttons()

    def _sync_level_buttons(self):
        if self.closed:
            return
        mode = self.mode_var.get()
        if mode == "byos":
            cur = detect_ai_level(
                access_mode="byos",
                provider=self.byos_provider_var.get(),
                model=self.byos_model_var.get().strip(),
                main_effort=self.byos_effort_var.get(),
            )
            for lvl, btn in self._byos_level_buttons.items():
                btn.configure(style="Primary.TButton" if lvl == cur else "Agent.TButton")
            desc = AI_LEVEL_DESCRIPTIONS.get(cur, "Custom model / effort selection")
            self.ai_level_hint_var.set(f"{AI_LEVEL_LABELS.get(cur, 'Custom')}: {desc}")
        else:
            cur = detect_ai_level(
                access_mode=mode,
                main_effort=self.api_effort_var.get(),
                api_config=self._draft_api_config(),
            )
            for lvl, btn in self._api_level_buttons.items():
                btn.configure(style="Primary.TButton" if lvl == cur else "Agent.TButton")
            desc = AI_LEVEL_DESCRIPTIONS.get(cur, "Custom model / effort selection")
            self.ai_level_hint_var.set(f"{AI_LEVEL_LABELS.get(cur, 'Custom')}: {desc}")

    def _reset_models_for_current(self):
        defaults = default_api_config(self._current_preset_key())
        self.main_model_var.set(defaults["main_model"])
        self.kickoff_model_var.set(defaults["kickoff_model"])
        self.vision_model_var.set(defaults["vision_model"])
        self.scout_model_var.set(defaults["scout_model"])
        self.api_effort_var.set("medium")
        self._sync_level_buttons()
        self.notice.set("Reset tier models to Balanced defaults for this provider.")

    def _toggle_show_secret(self):
        self._show_secret = not self._show_secret
        self.key_entry.configure(show="" if self._show_secret else "•")
        self.toggle_show_button.configure(text="Hide" if self._show_secret else "Show")

    def _apply_gateway_protocol_models(self, protocol: str):
        models = gateway_models_for_protocol(protocol)
        self.main_model_var.set(models["main_model"])
        self.kickoff_model_var.set(models["kickoff_model"])
        self.vision_model_var.set(models["vision_model"])
        self.scout_model_var.set(models["scout_model"])

    def apply_pasted_text(self, raw_text: str) -> dict | None:
        """Inspect a pasted invite token or API key and pre-fill mode/endpoint/preset cleanly."""
        cleaned = str(raw_text or "").strip()
        if not cleaned:
            return None
        try:
            detected = detect_key_input(cleaned)
        except ChatError as err:
            self.notice.set(str(err))
            return None
        self._parsed_invite = None
        if detected["kind"] == "invite":
            self._parsed_invite = detected
            self.mode_var.set("sponsored")
            self.base_url_var.set(detected["base_url"])
            self.protocol_var.set(detected["protocol"])
            self._apply_gateway_protocol_models(detected["protocol"])
            if detected.get("label"):
                self.label_var.set(detected["label"])
            self.key_input_var.set(cleaned)
            self._refresh_views()
            who = f" ({detected['label']})" if detected.get("label") else ""
            self.notice.set(f"Tester invite detected{who}. Review privacy notice and click Save & Activate.")
            return detected
        if detected["kind"] == "byok_key":
            self.mode_var.set("byok")
            preset = detected["preset"]
            if preset in _BYOK_KEY_TO_LABEL:
                self.preset_label_var.set(_BYOK_KEY_TO_LABEL[preset])
                self._apply_preset_defaults(preset)
            self.key_input_var.set(cleaned)
            self._refresh_views()
            self.notice.set(f"Detected {API_PRESETS[preset]['label']} key. Click Save & Activate.")
            return detected
        if detected["kind"] == "gateway_key":
            self.mode_var.set("sponsored")
            self.key_input_var.set(cleaned)
            self._refresh_views()
            self.notice.set("Detected tester gateway key. Confirm the gateway URL and click Save & Activate.")
            return detected
        self.key_input_var.set(cleaned)
        return detected

    def paste_key(self):
        try:
            clip = self.root.clipboard_get()
        except Exception:
            self.notice.set("Clipboard does not contain text.")
            return
        self.apply_pasted_text(clip)

    def clear_saved_key(self):
        try:
            removed = self.engine.credentials.clear()
        except ChatError as err:
            self.notice.set(str(err))
            return
        self.key_input_var.set("")
        self._parsed_invite = None
        self._refresh_views()
        self.notice.set("Removed saved API key from local encrypted storage." if removed else "No saved key on disk.")

    def apply_default_mask(self):
        added = self.engine.apply_default_chat_mask()
        self._refresh_views()
        self.window._sync_observer_chrome()
        self.notice.set(
            "Applied default bottom-left WoW chat-box privacy mask."
            if added else "Default bottom-left WoW chat-box mask is already active."
        )

    def _build_api_payload(self):
        mode = self.mode_var.get()
        raw_input = self.key_input_var.get().strip()
        api_key = None
        if raw_input:
            detected = detect_key_input(raw_input)
            api_key = detected["api_key"]
            if detected["kind"] == "invite":
                mode = "sponsored"
                self.mode_var.set("sponsored")
                self.base_url_var.set(detected["base_url"])
                if self.protocol_var.get().strip().lower() != detected["protocol"]:
                    self._apply_gateway_protocol_models(detected["protocol"])
                self.protocol_var.set(detected["protocol"])
                if detected.get("label"):
                    self.label_var.set(detected["label"])
        preset_key = "gateway" if mode == "sponsored" else self._current_preset_key()
        url_text = self.base_url_var.get().strip()
        if not url_text and preset_key in API_PRESETS and API_PRESETS[preset_key]["base_url"]:
            url_text = API_PRESETS[preset_key]["base_url"]
        validated_url = validate_base_url(url_text)
        proto = self.protocol_var.get().strip().lower()
        if proto not in API_PROTOCOLS:
            raise ChatError("Choose 'anthropic' or 'openai' protocol.")
        label = validate_label(self.label_var.get())
        api_cfg = normalize_api_config({
            "preset": preset_key,
            "protocol": proto,
            "base_url": validated_url,
            "label": label,
            "main_model": self.main_model_var.get().strip(),
            "kickoff_model": self.kickoff_model_var.get().strip(),
            "vision_model": self.vision_model_var.get().strip(),
            "scout_model": self.scout_model_var.get().strip(),
            "vision_max_width": self.engine.api_config["vision_max_width"],
            "privacy_acknowledged": bool(self.privacy_ack_var.get()),
        })
        return mode, api_cfg, api_key

    def save_settings(self):
        mode = self.mode_var.get()
        if mode == "byos":
            try:
                self.engine.set_access_settings(
                    access_mode="byos",
                    provider=self.byos_provider_var.get(),
                    model=self.byos_model_var.get().strip(),
                    main_effort=self.byos_effort_var.get().strip() or "medium",
                    subagent_model=self.byos_scout_model_var.get().strip(),
                )
            except ChatError as err:
                self.notice.set(str(err))
                return
            self.window._sync_ai_level_ui()
            self.window._sync_observer_chrome()
            self.window._sync_mode_ui(rebuild_menu=False)
            self.window._render_coach()
            self.notice.set(f"Switched to {self.engine.api_status_summary()}.")
            self._refresh_views()
            return

        try:
            mode, api_cfg, api_key = self._build_api_payload()
        except ChatError as err:
            self.notice.set(str(err))
            return
        if not api_cfg["privacy_acknowledged"]:
            self.notice.set("Confirm the API screenshot privacy notice before enabling API mode.")
            return
        has_existing = self.engine.credentials.status()["present"]
        if not api_key and not has_existing:
            self.notice.set("Paste a tester invite token or API key before saving.")
            return
        try:
            self.engine.set_access_settings(
                access_mode=mode,
                api_config=api_cfg,
                api_key=api_key,
                main_effort=self.api_effort_var.get().strip() or "medium",
            )
        except ChatError as err:
            self.notice.set(redact_secrets(str(err)))
            return
        self.key_input_var.set("")
        self.window._sync_observer_chrome()
        self.window._sync_mode_ui(rebuild_menu=False)
        self.window._render_coach()
        self._refresh_views()
        self.notice.set("Saved encrypted API key and activated API mode. Checking connection…")
        self.test_connection(auto=True)

    def test_connection(self, *, auto: bool = False):
        if self._future is not None and not self._future.done():
            return
        mode = self.mode_var.get()
        if mode == "byos":
            avail = self.engine.check_cli_availability()
            prov = self.byos_provider_var.get()
            ok = avail.get(prov, False)
            self._refresh_views()
            self.notice.set(
                f"{prov.title()} CLI detected on PATH and ready."
                if ok else f"{prov.title()} CLI was not found on PATH. Install it or switch to API mode."
            )
            return
        try:
            mode, api_cfg, api_key = self._build_api_payload()
        except ChatError as err:
            if not auto:
                self.notice.set(str(err))
            return
        self.test_button.configure(state="disabled")
        self.usage_status_var.set("Testing API connection and checking credit…")

        def run_check():
            return self.engine.check_api_access_now(
                api_config=api_cfg,
                api_key=api_key,
                access_mode=mode,
            )

        self._future = self._worker.submit(run_check)
        self._poll_check()

    def _poll_check(self):
        if self.closed or self._future is None:
            return
        if not self._future.done():
            self._poll_id = self.root.after(80, self._poll_check)
            return
        self._poll_id = None
        self.test_button.configure(state="normal")
        try:
            info = self._future.result()
        except Exception as err:
            self.notice.set(redact_secrets(str(err)))
            self._refresh_views()
            return
        if info.get("label") and not self.label_var.get().strip():
            self.label_var.set(info["label"])
        rem = info.get("remaining_usd")
        bud = info.get("budget_usd")
        if isinstance(rem, (int, float)) and isinstance(bud, (int, float)):
            self.notice.set(f"Connected! Remaining credit: ${rem:.2f} of ${bud:.2f}.")
        elif isinstance(rem, (int, float)):
            self.notice.set(f"Connected! Remaining credit: ${rem:.2f}.")
        else:
            self.notice.set("Connected and verified API key.")
        self.window._sync_observer_chrome()
        self.window._sync_mode_ui(rebuild_menu=False)
        self._refresh_views()

    def _refresh_views(self):
        mode = self.mode_var.get()
        for child in (self.api_frame, self.byos_frame):
            if child.winfo_manager():
                child.pack_forget()
        if mode == "byos":
            self.byos_frame.pack(fill="both", expand=True)
            avail = self.engine.check_cli_availability()
            c_txt = "Installed" if avail["claude"] else "Not found on PATH"
            x_txt = "Installed" if avail["codex"] else "Not found on PATH"
            a_txt = "Installed" if avail.get("agy") else "Not found on PATH"
            self.cli_status_var.set(
                f"Detected local CLIs — Claude Code: {c_txt} · Codex: {x_txt} · Agy: {a_txt}.\n"
                "BYOS uses your existing subscription login and incurs zero API billing from the companion."
            )
            self.test_button.configure(text="Check local CLI")
        else:
            self.api_frame.pack(fill="both", expand=True)
            if mode == "byok":
                if not self.preset_row.winfo_manager():
                    self.preset_row.pack(fill="x", before=self.key_prompt_label.master, pady=(0, 4))
                self.key_prompt_label.configure(text="Paste your API key (saved encrypted locally):")
            else:
                if self.preset_row.winfo_manager():
                    self.preset_row.pack_forget()
                self.key_prompt_label.configure(text="Paste tester invite token (wfh1:…) or gateway key:")
            self.test_button.configure(text="Test & Check Credit")

        snap = self.engine.session_usage_snapshot()
        cred = snap["credentials"]
        if cred["source"] == "env":
            self.stored_status_var.set(f"Active key: {cred['key_hint']} (from WFH_API_KEY environment variable)")
            self.clear_key_button.configure(state="disabled")
        elif cred["source"] == "stored":
            enc = "Windows DPAPI encrypted" if cred["scheme"] == "win_dpapi" else "local 0600 file"
            self.stored_status_var.set(f"Saved key: {cred['key_hint']} ({enc}) — leave box blank to keep it.")
            self.clear_key_button.configure(state="normal")
        elif cred["source"] == "corrupt":
            self.stored_status_var.set("Saved key file could not be read. Paste your key again.")
            self.clear_key_button.configure(state="normal")
        else:
            self.stored_status_var.set("No API key saved yet.")
            self.clear_key_button.configure(state="disabled")

        masks = len(self.engine.config.get("privacy_masks") or [])
        self.mask_status_var.set(f"{masks} privacy mask(s) active" if masks else "No privacy masks set yet")

        gw = snap["gateway"]
        sess = snap["session"]
        parts = []
        if gw.get("label"):
            parts.append(f"Account: {gw['label']}")
        if isinstance(gw.get("remaining_usd"), (int, float)):
            if isinstance(gw.get("budget_usd"), (int, float)):
                parts.append(f"Credit: ${gw['remaining_usd']:.2f} / ${gw['budget_usd']:.2f} left")
            else:
                parts.append(f"Credit: ${gw['remaining_usd']:.2f} left")
        if sess["turns"] > 0:
            parts.append(f"This session: {sess['turns']} API turn(s), ~${sess['est_usd']:.4f} est.")
        if not parts:
            parts.append(f"Current route: {self.engine.api_status_summary()}")
        self.usage_status_var.set(" · ".join(parts))
        self._refresh_model_choices()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        self._worker.shutdown(wait=False)
        if self.window._api_access_dialog is self:
            self.window._api_access_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()
