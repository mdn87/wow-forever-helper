"""Play mode Quests panel (docked drawer & adjacent non-overlapping pop-out) and quest quick questions."""

import webbrowser

from . import wtf
from .interface import WindowOpacity
from .journal_ui import style_journal_tree
from .markdown_text import valid_http_url
from .play_state import POPOUT_MINIMUM, adjacent_bounds
from .quest_chat import quest_identity
from .theme import palette, ui_font, scaled_px
from .window_frame import WindowFrame


def quick_questions_for(quest):
    """Return 2-3 compact (button_label, full_question) quick-question pairs for a targeted quest."""
    title = str(quest.get("title") or "this quest").strip()
    action = quest.get("action")
    if action == "turn in":
        return [
            ("Where do I turn this in?", f"Where do I turn in {title}?"),
            ("Follow-up quests?", f"Are there any follow-up quests after turning in {title}?"),
        ]
    if action == "pickup":
        return [
            ("Where do I pick this up?", f"Where do I pick up {title} and what are any prerequisites?"),
            ("Worth doing?", f"Is {title} worth picking up at my level and what does it lead to?"),
        ]
    if action == "restart":
        return [
            ("How do I restart?", f"Where do I pick up {title} again and how do I avoid failing it?"),
            ("Watch-outs?", f"What are the main watch-outs for {title}?"),
        ]
    return [
        ("How do I finish this?", f"How do I finish {title}? Give short step-by-step directions."),
        ("Where do I go?", f"Where do I go for {title} (area, NPCs, or coordinates)?"),
        ("Watch-outs?", f"Any important watch-outs, drop tips, or shortcuts for {title}?"),
    ]


def group_quests(quest_data):
    """Group quests.plan items and nearby pickups for Play mode display without mutating input."""
    if not isinstance(quest_data, dict):
        return []
    plan = quest_data.get("plan") or []
    player = quest_data.get("player") or {}
    here = (player.get("zone") or "").strip()
    here_cf = here.casefold()

    turn_ins = []
    current_zone = []
    in_progress = []
    for item in plan:
        action = item.get("action")
        if action in ("turn in", "restart"):
            turn_ins.append(item)
        elif here_cf and (item.get("zone") or "").strip().casefold() == here_cf:
            current_zone.append(item)
        else:
            in_progress.append(item)

    groups = []
    if turn_ins:
        groups.append(("ready", f"Ready to turn in ({len(turn_ins)})", True, turn_ins))
    if current_zone:
        zone_label = f"Current zone · {here} ({len(current_zone)})"
        groups.append(("zone", zone_label, True, current_zone))
    if in_progress:
        groups.append(("progress", f"In progress ({len(in_progress)})", True, in_progress))

    available = quest_data.get("available") or []
    if available:
        pickups = []
        for raw in available:
            coords = (f"at {raw['x']:g}, {raw['y']:g}"
                      if raw.get("x") is not None and raw.get("y") is not None else "")
            pickups.append({
                "action": "pickup",
                "id": raw.get("id"),
                "title": raw.get("title") or "Available quest",
                "zone": here or None,
                "level": None,
                "remaining": [coords] if coords else [],
                "notes": [raw["quest_line"]] if raw.get("quest_line") else [],
                "link": raw.get("link"),
            })
        groups.append(("pickups", f"Nearby pickups ({len(pickups)})", False, pickups))
    return groups


class QuestListPanel:
    """Reusable grouped quest list for Play mode (docked drawer or popped-out window).

    Clicking a quest targets it locally in the composer without triggering any web research or send.
    """

    def __init__(self, parent, *, mode="docked", on_select=None, on_toggle_popout=None,
                 on_refresh=None, on_close=None):
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.mode = mode
        self.on_select = on_select
        self.on_toggle_popout = on_toggle_popout
        self.on_refresh = on_refresh
        self.on_close = on_close
        self._items = {}
        self._identity_to_iid = {}
        self._current_link = None
        self._suppress_select = False

        colors = palette(parent)
        self.frame = tk.Frame(
            parent, bg=colors.PANEL, padx=8, pady=6,
            highlightthickness=1, highlightbackground=colors.EDGE,
        )

        # Panel header
        hdr = tk.Frame(self.frame, bg=colors.PANEL)
        hdr.pack(fill="x", pady=(0, 4))
        self.title_var = tk.StringVar(master=parent, value="Quests")
        self.title_label = tk.Label(
            hdr, textvariable=self.title_var, bg=colors.PANEL, fg=colors.ACCENT,
            font=ui_font(8, "bold"), anchor="w",
        )
        self.title_label.pack(side="left")

        if on_close is not None:
            self.close_button = ttk.Button(
                hdr, text="×", style="Window.TButton", command=on_close,
            )
            self.close_button.pack(side="right", padx=(2, 0))
        else:
            self.close_button = None

        if on_refresh is not None:
            self.refresh_button = ttk.Button(
                hdr, text="↻", style="Agent.TButton", command=on_refresh,
            )
            self.refresh_button.pack(side="right", padx=(2, 0))
        else:
            self.refresh_button = None

        if on_toggle_popout is not None:
            pop_label = "Pop out ↗" if mode == "docked" else "Dock ↙"
            self.popout_button = ttk.Button(
                hdr, text=pop_label, style="Agent.TButton", command=on_toggle_popout,
            )
            self.popout_button.pack(side="right", padx=(2, 0))
        else:
            self.popout_button = None

        # Grouped quest tree
        tree_wrap = tk.Frame(self.frame, bg=colors.PANEL)
        tree_wrap.pack(fill="both", expand=True)
        height = 7 if mode == "docked" else 16
        self.tree = ttk.Treeview(
            tree_wrap, columns=("info",), show="tree",
            selectmode="browse", height=height, style="Journal.Treeview",
        )
        self.tree.column("#0", width=210, minwidth=120, stretch=True)
        self.tree.column("info", width=110, minwidth=70, anchor="e", stretch=False)
        scroll = ttk.Scrollbar(tree_wrap, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Return>", self._on_tree_activate)
        self.tree.bind("<Double-1>", self._on_tree_activate)

        # Compact detail & Wowhead link strip for the selected quest
        detail_bar = tk.Frame(self.frame, bg=colors.PANEL)
        detail_bar.pack(fill="x", pady=(4, 0))
        self.detail_var = tk.StringVar(
            master=parent, value="Click a quest to target it in Ask without retyping its name.",
        )
        self.detail_label = tk.Label(
            detail_bar, textvariable=self.detail_var, bg=colors.PANEL, fg=colors.MUTED,
            font=ui_font(8), anchor="w", justify="left", wraplength=scaled_px(290),
        )
        self.detail_label.pack(side="left", fill="x", expand=True)
        self.link_button = ttk.Button(
            detail_bar, text="Wowhead ↗", style="Agent.TButton", command=self._open_link,
        )

        self._refresh_theme()

    def _refresh_theme(self):
        if not self.tree.winfo_exists():
            return
        style_journal_tree(self.tree)
        colors = palette(self.tree)
        self.tree.tag_configure("group", foreground=colors.ACCENT, font=ui_font(9, "bold"))
        self.tree.tag_configure("turnin", foreground=colors.ACCENT)
        self.tree.tag_configure("pickup", foreground=colors.MUTED)
        self.tree._companion_theme_refresh = self._refresh_theme

    def set_wrap(self, width):
        if self.detail_label.winfo_exists():
            self.detail_label.configure(wraplength=max(160, width - 90))

    def _clear_suppress(self):
        self._suppress_select = False

    def set_report(self, quest_report, *, edition="_forever_", targeted_identity=None):
        self._suppress_select = True
        try:
            self.tree.delete(*self.tree.get_children())
            self._items.clear()
            self._identity_to_iid.clear()
            qdata = quest_report.get("data") if isinstance(quest_report, dict) else None
            if not isinstance(qdata, dict):
                self.title_var.set("QUESTS")
                self.tree.insert("", "end", text="No snapshot loaded yet. /reload in game and Refresh.", values=("",))
                self._show_detail(None)
                return
            plan = qdata.get("plan") or []
            self.title_var.set(f"QUESTS ({len(plan)})" if plan else "QUESTS")
            groups = group_quests(qdata)
            if not groups:
                self.tree.insert("", "end", text="No active quests in the latest snapshot.", values=("",))
                self._show_detail(None)
                return
            counter = 0
            for key, label, opened, quests in groups:
                gid = f"grp-{key}"
                self.tree.insert("", "end", iid=gid, text=label, values=("",), open=opened, tags=("group",))
                for q in quests:
                    counter += 1
                    iid = f"q-{counter}"
                    action = q.get("action")
                    if action == "turn in":
                        info = "Turn in"
                        tags = ("turnin",)
                    elif action == "restart":
                        info = "Restart"
                        tags = ("turnin",)
                    elif action == "pickup":
                        info = (q.get("remaining") or ["Pickup"])[0]
                        tags = ("pickup",)
                    else:
                        rem = q.get("remaining") or []
                        info = rem[0][:24] if rem else (q.get("zone") or "")[:24]
                        tags = ()
                    self.tree.insert(gid, "end", iid=iid, text=q["title"], values=(info,), tags=tags)
                    self._items[iid] = q
                    ident = quest_identity(q, wtf.edition_label(edition))
                    self._identity_to_iid[ident] = iid
            if targeted_identity and targeted_identity in self._identity_to_iid:
                iid = self._identity_to_iid[targeted_identity]
                self.tree.selection_set(iid)
                self.tree.see(iid)
                self._show_detail(self._items[iid])
                self.tree.after_idle(self._clear_suppress)
            else:
                self._show_detail(None)
                self._suppress_select = False
        except Exception:
            self._suppress_select = False
            raise

    def select_quest_identity(self, ident):
        iid = self._identity_to_iid.get(ident)
        current = self.tree.selection()
        if iid and self.tree.exists(iid):
            if current != (iid,):
                self._suppress_select = True
                self.tree.selection_set(iid)
                self.tree.after_idle(self._clear_suppress)
            self.tree.see(iid)
            self._show_detail(self._items.get(iid))
        else:
            if current:
                self._suppress_select = True
                self.tree.selection_remove(current)
                self.tree.after_idle(self._clear_suppress)
            self._show_detail(None)

    def _show_detail(self, quest):
        if quest is None:
            self._current_link = None
            self.detail_var.set("Click a quest to target it in Ask without retyping its name.")
            if self.link_button.winfo_manager():
                self.link_button.pack_forget()
            return
        bits = []
        if quest.get("zone"):
            bits.append(quest["zone"])
        if quest.get("action") == "turn in":
            bits.append("Ready to turn in")
        elif quest.get("remaining"):
            bits.append("; ".join(quest["remaining"][:2]))
        elif quest.get("notes"):
            bits.append(quest["notes"][0])
        self.detail_var.set(f"{quest['title']}: " + (" · ".join(bits) if bits else "Targeted in Ask."))
        safe = valid_http_url(quest.get("link") or "")
        self._current_link = safe
        if safe:
            if not self.link_button.winfo_manager():
                self.link_button.pack(side="right", padx=(4, 0))
        elif self.link_button.winfo_manager():
            self.link_button.pack_forget()

    def _on_tree_select(self, _event=None):
        if self._suppress_select:
            return
        sel = self.tree.selection()
        if not sel:
            return
        quest = self._items.get(sel[0])
        if quest is None:
            return
        self._show_detail(quest)
        if self.on_select:
            self.on_select(quest)

    def _on_tree_activate(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        quest = self._items.get(sel[0])
        if quest is not None and self.on_select:
            self._show_detail(quest)
            self.on_select(quest)
            return "break"

    def _open_link(self):
        if self._current_link:
            try:
                webbrowser.open(self._current_link)
            except (OSError, webbrowser.Error):
                pass


class QuestsPopoutWindow:
    """Non-overlapping adjacent pop-out window showing the Play mode Quests list."""

    def __init__(self, play_window):
        self.play_window = play_window
        self.manager = play_window.manager
        self.closed = False
        tk = play_window.tk

        self.root = tk.Toplevel(play_window.root)
        self.root._companion_manager = self.manager
        self.root._companion_popout = True
        self.root.withdraw()
        colors = palette(self.root)
        self.root.configure(bg=colors.BACKGROUND)
        self.root.minsize(*POPOUT_MINIMUM)
        self.root.attributes("-topmost", play_window.topmost.get())

        saved = play_window.state.get("quests_popout_bounds")
        self.bounds = adjacent_bounds(
            play_window.capture_bounds(), self.manager.areas, saved=saved,
        )
        title = f"Quests · {wtf.edition_label(play_window.edition)}"
        self.root.title(title)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda _e: self.close(), add="+")
        self.root.bind("<Configure>", self._configure, add="+")

        self.chrome = WindowFrame(self.root, title=title, close=self.close, minimum=POPOUT_MINIMUM)
        self.panel = QuestListPanel(
            self.chrome.content,
            mode="popout",
            on_select=play_window.target_quest,
            on_toggle_popout=play_window.dock_quests,
            on_refresh=play_window.refresh_snapshot,
            on_close=self.close,
        )
        self.panel.frame.pack(fill="both", expand=True, padx=6, pady=6)
        self.panel.set_report(
            play_window.quest_report,
            edition=play_window.edition,
            targeted_identity=play_window.targeted_quest_identity(),
        )

        self._place()
        self.root.deiconify()
        self.chrome.apply_native()
        self.opacity = WindowOpacity(self.root, lambda: self.manager.display_settings)

    def _place(self):
        b = self.bounds
        self.chrome.place(f"{b['width']}x{b['height']}+{b['x']}+{b['y']}")

    def set_topmost(self, value):
        if not self.closed and self.root.winfo_exists():
            self.root.attributes("-topmost", bool(value))

    def set_edition_title(self, flavor):
        if not self.closed and self.root.winfo_exists():
            title = f"Quests · {wtf.edition_label(flavor)}"
            self.root.title(title)
            self.chrome.caption.set(title)

    def refresh_report(self, quest_report, edition, targeted_identity=None):
        if not self.closed and self.root.winfo_exists():
            self.panel.set_report(quest_report, edition=edition, targeted_identity=targeted_identity)

    def select_quest_identity(self, ident):
        if not self.closed and self.root.winfo_exists():
            self.panel.select_quest_identity(ident)

    def capture_bounds(self):
        if not self.closed and self.root.winfo_exists() and self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.bounds = {
                "width": self.root.winfo_width(), "height": self.root.winfo_height(),
                "x": self.root.winfo_x(), "y": self.root.winfo_y(),
            }
        return dict(self.bounds)

    def _configure(self, event):
        if event.widget is not self.root or self.closed:
            return
        self.panel.set_wrap(event.width)
        if self.root.state() == "normal" and self.root.winfo_width() > 1:
            self.play_window.state["quests_popout_bounds"] = self.capture_bounds()
            self.manager.schedule_save()

    def close(self, *, save=True):
        if self.closed:
            return
        self.closed = True
        self.play_window.state["quests_popout_bounds"] = self.capture_bounds()
        self.play_window.state["quests_popout_open"] = False
        if self.play_window.quests_popout is self:
            self.play_window.quests_popout = None
        self.opacity.close()
        if self.root.winfo_exists():
            self.root.destroy()
        if save and not self.play_window.closed:
            self.manager.schedule_save()
