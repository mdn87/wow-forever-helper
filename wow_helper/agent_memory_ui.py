"""Settings dialog for editing companion INSTRUCTIONS.md, coordinating AGENTS.md/CLAUDE.md pointers,
picking a custom synced workspace folder, and managing the persistent Markdown memory library.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

from .agent_memory import MEMORY_CATEGORIES
from .chat import ChatError
from .theme import attach_tooltip, palette, scaled_px, ui_font
from .window_frame import setup_dialog


def _open_folder_in_file_manager(path: Path) -> None:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and hasattr(os, "startfile"):
        os.startfile(str(target))
    else:
        subprocess.Popen(["xdg-open", str(target)], shell=False)


class AgentMemoryDialog:
    """Native-framed Settings dialog for INSTRUCTIONS.md, pointer sync, and memory/ notes."""

    def __init__(self, manager, window, *, tab="instructions", query=""):
        from tkinter import ttk

        self.manager = manager
        self.window = window
        self.parent = window.root
        self.engine = window.engine
        self.closed = False
        self._last_loaded_instructions = ""
        self._revisions = []
        self._memories = []
        self._selected_memory_id = None

        tk = manager.tk
        self.tk = tk
        self.ttk = ttk
        self.root = tk.Toplevel(manager.root)
        self.root.withdraw()
        self.chrome = setup_dialog(
            self.root, self.parent,
            title="Instructions & Memory",
            close=self.close,
            minimum=(580, 620),
            size=(780, 760),
        )
        colors = palette(self.root)
        body = self._body = tk.Frame(self.chrome.content, bg=colors.PANEL, padx=12, pady=10)
        body.pack(fill="both", expand=True)

        # Header + workspace folder bar
        tk.Label(
            body, text="Companion Instructions & Memory Library",
            bg=colors.PANEL, fg=colors.TEXT, font=ui_font(14, "bold"), anchor="w",
        ).pack(fill="x")

        ws_frame = tk.Frame(body, bg=colors.PANEL)
        ws_frame.pack(fill="x", pady=(6, 4))
        self.workspace_var = tk.StringVar(master=self.root, value="")
        self.workspace_label = tk.Label(
            ws_frame, textvariable=self.workspace_var,
            bg=colors.PANEL, fg=colors.MUTED, font=ui_font(9),
            anchor="w", justify="left", wraplength=scaled_px(680),
        )
        self.workspace_label.pack(fill="x")

        ws_btns = tk.Frame(body, bg=colors.PANEL)
        ws_btns.pack(fill="x", pady=(4, 4))
        self.choose_folder_btn = ttk.Button(
            ws_btns, text="Choose folder…", style="Agent.TButton", command=self.choose_folder,
        )
        self.choose_folder_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(
            self.choose_folder_btn,
            "Pick a custom folder (e.g., Documents\\WoWCompanion or an Obsidian subfolder) shared across installs",
        )
        self.reset_folder_btn = ttk.Button(
            ws_btns, text="Use default", style="Agent.TButton", command=self.reset_folder,
        )
        self.reset_folder_btn.pack(side="left", padx=(0, 4))
        self.open_folder_btn = ttk.Button(
            ws_btns, text="Open folder", style="Agent.TButton", command=self.open_folder,
        )
        self.open_folder_btn.pack(side="left", padx=(0, 4))
        self.sync_pointers_btn = ttk.Button(
            ws_btns, text="Sync pointers", style="Agent.TButton", command=self.sync_pointers,
        )
        self.sync_pointers_btn.pack(side="left", padx=(0, 8))
        attach_tooltip(
            self.sync_pointers_btn,
            "Re-coordinate AGENTS.md and CLAUDE.md pointers to INSTRUCTIONS.md and rebuild memory/INDEX.md",
        )
        self.pointer_status_var = tk.StringVar(master=self.root, value="")
        self.pointer_status_label = tk.Label(
            ws_btns, textvariable=self.pointer_status_var,
            bg=colors.PANEL, fg=colors.ACCENT, font=ui_font(8, "bold"), anchor="e",
        )
        self.pointer_status_label.pack(side="right")

        self.scout_auto_var = tk.BooleanVar(master=self.root, value=self.engine.scout_memory_auto_save)
        self.scout_auto_check = ttk.Checkbutton(
            body,
            text="Let background scouts auto-save high-confidence verified world facts to memory/world/",
            variable=self.scout_auto_var,
            command=self._toggle_scout_auto_save,
        )
        self.scout_auto_check.pack(anchor="w", pady=(0, 6))

        # Footer notice & close button packed bottom-first so always visible
        footer = tk.Frame(body, bg=colors.PANEL)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.notice_var = tk.StringVar(master=self.root, value="")
        self.notice_label = tk.Label(
            footer, textvariable=self.notice_var, bg=colors.PANEL, fg=colors.MUTED,
            font=ui_font(9), anchor="w", justify="left", wraplength=scaled_px(620),
        )
        self.notice_label.pack(side="left", fill="x", expand=True)
        ttk.Button(footer, text="Close", command=self.close).pack(side="right", padx=(8, 0))

        # Main Notebook (Instructions | Memory Library)
        self.notebook = ttk.Notebook(body)
        self.notebook.pack(fill="both", expand=True)

        # -- Tab 1: Instructions (INSTRUCTIONS.md) ------------------------------------------------
        self.instructions_tab = tk.Frame(self.notebook, bg=colors.PANEL, padx=8, pady=8)
        self.notebook.add(self.instructions_tab, text="Instructions (INSTRUCTIONS.md)")

        self._inst_hint = tk.Label(
            self.instructions_tab,
            text=(
                "Edit your companion instructions below, or ask in chat (e.g., "
                "\"Update your instructions to always include /way coordinates\"). "
                "AGENTS.md and CLAUDE.md automatically point here; every change saves a backup you can undo."
            ),
            bg=colors.PANEL, fg=colors.MUTED, font=ui_font(9),
            anchor="w", justify="left", wraplength=scaled_px(680),
        )
        self._inst_hint.pack(fill="x", pady=(0, 6))

        inst_actions = tk.Frame(self.instructions_tab, bg=colors.PANEL)
        inst_actions.pack(side="bottom", fill="x", pady=(8, 0))
        self.save_instructions_btn = ttk.Button(
            inst_actions, text="Save instructions", style="Primary.TButton", command=self.save_instructions,
        )
        self.save_instructions_btn.pack(side="left", padx=(0, 6))
        self.undo_instructions_btn = ttk.Button(
            inst_actions, text="Undo last change", style="Agent.TButton", command=self.undo_instructions,
        )
        self.undo_instructions_btn.pack(side="left", padx=(0, 6))
        self.reload_instructions_btn = ttk.Button(
            inst_actions, text="Reload", style="Agent.TButton", command=self.reload_instructions,
        )
        self.reload_instructions_btn.pack(side="left", padx=(0, 10))

        tk.Label(inst_actions, text="Backups:", bg=colors.PANEL, fg=colors.MUTED, font=ui_font(9)).pack(side="left", padx=(0, 4))
        self.revision_var = tk.StringVar(master=self.root, value="")
        self.revision_choice = ttk.Combobox(
            inst_actions, textvariable=self.revision_var, state="readonly", width=30,
        )
        self.revision_choice.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.restore_revision_btn = ttk.Button(
            inst_actions, text="Restore", style="Agent.TButton", command=self.restore_selected_revision,
        )
        self.restore_revision_btn.pack(side="right")

        inst_holder = tk.Frame(self.instructions_tab, bg=colors.PANEL)
        inst_holder.pack(fill="both", expand=True)
        self.instructions_editor = tk.Text(
            inst_holder, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, bg=colors.EDITOR, fg=colors.TEXT,
            insertbackground=colors.TEXT, font=ui_font(10), padx=8, pady=6, undo=True,
        )
        inst_scroll = ttk.Scrollbar(inst_holder, command=self.instructions_editor.yview)
        self.instructions_editor.configure(yscrollcommand=inst_scroll.set)
        inst_scroll.pack(side="right", fill="y")
        self.instructions_editor.pack(side="left", fill="both", expand=True)
        self.instructions_editor.bind("<Control-s>", lambda _e: (self.save_instructions(), "break")[1])

        # -- Tab 2: Memory Library (memory/) ------------------------------------------------------
        self.memory_tab = tk.Frame(self.notebook, bg=colors.PANEL, padx=8, pady=8)
        self.notebook.add(self.memory_tab, text="Memory Library (memory/)")

        mem_filter = tk.Frame(self.memory_tab, bg=colors.PANEL)
        mem_filter.pack(fill="x", pady=(0, 6))
        self.memory_query = tk.StringVar(master=self.root, value=str(query or ""))
        self.memory_search_entry = ttk.Entry(mem_filter, textvariable=self.memory_query)
        self.memory_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.memory_category_filter = tk.StringVar(master=self.root, value="all")
        self.memory_category_box = ttk.Combobox(
            mem_filter, textvariable=self.memory_category_filter,
            values=("all", *MEMORY_CATEGORIES), state="readonly", width=10,
        )
        self.memory_category_box.pack(side="left", padx=(0, 6))
        self.new_note_btn = ttk.Button(mem_filter, text="New note", style="Agent.TButton", command=self.new_memory_note)
        self.new_note_btn.pack(side="left", padx=(0, 4))
        self.reload_memory_btn = ttk.Button(mem_filter, text="Reload", style="Agent.TButton", command=self.reload_memories)
        self.reload_memory_btn.pack(side="left")

        list_holder = tk.Frame(self.memory_tab, bg=colors.PANEL)
        list_holder.pack(fill="x", pady=(0, 8))
        self.memory_tree = ttk.Treeview(
            list_holder, columns=("category", "tags", "updated"), show="tree headings",
            height=6, selectmode="browse",
        )
        self.memory_tree.heading("#0", text="Title")
        self.memory_tree.heading("category", text="Category")
        self.memory_tree.heading("tags", text="Tags")
        self.memory_tree.heading("updated", text="Updated")
        self.memory_tree.column("#0", width=240, minwidth=140)
        self.memory_tree.column("category", width=75, minwidth=65)
        self.memory_tree.column("tags", width=150, minwidth=80)
        self.memory_tree.column("updated", width=130, minwidth=95)
        mscroll = ttk.Scrollbar(list_holder, command=self.memory_tree.yview)
        self.memory_tree.configure(yscrollcommand=mscroll.set)
        mscroll.pack(side="right", fill="y")
        self.memory_tree.pack(side="left", fill="both", expand=True)
        self.memory_tree.bind("<<TreeviewSelect>>", self._on_memory_selected)

        # Note editor
        note_meta = tk.Frame(self.memory_tab, bg=colors.PANEL)
        note_meta.pack(fill="x", pady=(0, 4))
        tk.Label(note_meta, text="Title:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9)).grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.note_title_var = tk.StringVar(master=self.root, value="")
        self.note_title_entry = ttk.Entry(note_meta, textvariable=self.note_title_var)
        self.note_title_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        tk.Label(note_meta, text="Category:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9)).grid(row=0, column=2, sticky="w", padx=(0, 4))
        self.note_category_var = tk.StringVar(master=self.root, value="player")
        self.note_category_box = ttk.Combobox(
            note_meta, textvariable=self.note_category_var,
            values=MEMORY_CATEGORIES, state="readonly", width=10,
        )
        self.note_category_box.grid(row=0, column=3, sticky="w")
        tk.Label(note_meta, text="Tags:", bg=colors.PANEL, fg=colors.TEXT, font=ui_font(9)).grid(row=1, column=0, sticky="w", padx=(0, 4), pady=(4, 0))
        self.note_tags_var = tk.StringVar(master=self.root, value="")
        self.note_tags_entry = ttk.Entry(note_meta, textvariable=self.note_tags_var)
        self.note_tags_entry.grid(row=1, column=1, columnspan=3, sticky="ew", pady=(4, 0))
        note_meta.columnconfigure(1, weight=1)

        note_btns = tk.Frame(self.memory_tab, bg=colors.PANEL)
        note_btns.pack(side="bottom", fill="x", pady=(6, 0))
        self.save_note_btn = ttk.Button(note_btns, text="Save note", style="Primary.TButton", command=self.save_memory_note)
        self.save_note_btn.pack(side="left", padx=(0, 6))
        self.delete_note_btn = ttk.Button(note_btns, text="Delete note", style="Agent.TButton", command=self.delete_memory_note)
        self.delete_note_btn.pack(side="left")

        note_body_holder = tk.Frame(self.memory_tab, bg=colors.PANEL)
        note_body_holder.pack(fill="both", expand=True, pady=(4, 0))
        self.note_body = tk.Text(
            note_body_holder, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=colors.EDGE, bg=colors.EDITOR, fg=colors.TEXT,
            insertbackground=colors.TEXT, font=ui_font(10), padx=8, pady=6, undo=True,
        )
        nb_scroll = ttk.Scrollbar(note_body_holder, command=self.note_body.yview)
        self.note_body.configure(yscrollcommand=nb_scroll.set)
        nb_scroll.pack(side="right", fill="y")
        self.note_body.pack(side="left", fill="both", expand=True)

        body.bind("<Configure>", self._on_resize, add="+")
        self.memory_query.trace_add("write", lambda *_: self._refresh_memory_list())
        self.memory_category_filter.trace_add("write", lambda *_: self._refresh_memory_list())

        self.refresh_all(force_reload_instructions=True)
        self.select_tab(tab, query=query)
        self.root.deiconify()

    def _on_resize(self, event):
        if self.closed or not self.root.winfo_exists():
            return
        wrap = max(240, event.width - 40)
        self.workspace_label.configure(wraplength=wrap)
        self._inst_hint.configure(wraplength=wrap)
        self.notice_label.configure(wraplength=max(180, wrap - 90))

    def select_tab(self, tab="instructions", *, query=""):
        if self.closed or not self.root.winfo_exists():
            return
        if tab == "memory":
            self.notebook.select(self.memory_tab)
            if query is not None and str(query).strip():
                self.memory_query.set(str(query).strip())
            self.memory_search_entry.focus_set()
        else:
            self.notebook.select(self.instructions_tab)
            self.instructions_editor.focus_set()

    def _workspace(self):
        ws = self.engine.memory_workspace()
        ws.ensure_workspace()
        return ws

    def _instructions_dirty(self) -> bool:
        current = self.instructions_editor.get("1.0", "end-1c")
        return current.strip() != self._last_loaded_instructions.strip()

    def refresh_all(self, *, force_reload_instructions=False):
        if self.closed or not self.root.winfo_exists():
            return
        try:
            ws = self._workspace()
            pstat = ws.pointer_status()
            self.workspace_var.set(f"Workspace folder: {pstat['workspace_dir']}")
            a_ok = "✓" if pstat["agents_md_ok"] else "!"
            c_ok = "✓" if pstat["claude_md_ok"] else "!"
            i_ok = "✓" if pstat["index_exists"] else "!"
            self.pointer_status_var.set(f"AGENTS.md {a_ok} · CLAUDE.md {c_ok} · INDEX.md {i_ok}")
            self.scout_auto_var.set(self.engine.scout_memory_auto_save)

            disk_text = ws.read_instructions()
            if force_reload_instructions or not self._instructions_dirty():
                self.instructions_editor.delete("1.0", "end")
                self.instructions_editor.insert("1.0", disk_text)
                self._last_loaded_instructions = disk_text
            elif disk_text.strip() != self._last_loaded_instructions.strip():
                self.notice_var.set("INSTRUCTIONS.md changed on disk — click Reload to view or Save to keep your edits.")

            self._refresh_revisions(ws)
            self._refresh_memory_list(ws)
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def _refresh_revisions(self, ws=None):
        ws = ws or self._workspace()
        self._revisions = ws.list_instruction_revisions()
        labels = [
            f"{r['saved_at'][:16].replace('T', ' ')} · {r['source']} · {r['summary'][:40]}"
            for r in self._revisions
        ]
        self.revision_choice.configure(values=labels)
        if labels:
            self.revision_var.set(labels[0])
            self.undo_instructions_btn.configure(state="normal")
            self.restore_revision_btn.configure(state="normal")
        else:
            self.revision_var.set("")
            self.undo_instructions_btn.configure(state="disabled")
            self.restore_revision_btn.configure(state="disabled")

    def _refresh_memory_list(self, ws=None):
        if self.closed or not self.root.winfo_exists():
            return
        try:
            ws = ws or self._workspace()
            cat = self.memory_category_filter.get()
            cat_arg = None if cat == "all" else cat
            q = self.memory_query.get().strip()
            self._memories = ws.search_memories(q, category=cat_arg, limit=100) if q else ws.list_memories(category=cat_arg)
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))
            return

        for item in self.memory_tree.get_children():
            self.memory_tree.delete(item)
        for note in self._memories:
            tags_str = ", ".join(note["tags"][:4])
            upd = note["updated_at"][:16].replace("T", " ")
            self.memory_tree.insert(
                "", "end", iid=note["id"], text=note["title"],
                values=(note["category"], tags_str, upd),
            )
        if self._selected_memory_id and self.memory_tree.exists(self._selected_memory_id):
            self.memory_tree.selection_set(self._selected_memory_id)
        elif self._memories and self._selected_memory_id is None:
            first_id = self._memories[0]["id"]
            self.memory_tree.selection_set(first_id)
            self._load_memory_into_editor(first_id)

    def _on_memory_selected(self, _event=None):
        sel = self.memory_tree.selection()
        if sel:
            self._load_memory_into_editor(sel[0])

    def _load_memory_into_editor(self, memory_id):
        try:
            note = self._workspace().read_memory(memory_id)
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))
            return
        self._selected_memory_id = note["id"]
        self.note_title_var.set(note["title"])
        self.note_category_var.set(note["category"])
        self.note_tags_var.set(", ".join(note["tags"]))
        self.note_body.delete("1.0", "end")
        self.note_body.insert("1.0", note["content"])

    # -- Actions ----------------------------------------------------------------------------------

    def _toggle_scout_auto_save(self):
        enabled = self.engine.set_scout_memory_auto_save(self.scout_auto_var.get())
        self.notice_var.set(
            "Scouts will auto-save high-confidence verified world facts." if enabled
            else "Scouts will read memory only (auto-save off)."
        )

    def choose_folder(self):
        from tkinter import filedialog
        initial = str(self.engine.memory_workspace().root)
        chosen = filedialog.askdirectory(parent=self.root, initialdir=initial, title="Choose companion instructions & memory folder")
        if not chosen:
            return
        self.apply_workspace_folder(chosen)

    def apply_workspace_folder(self, folder_path, *, copy_existing=True):
        try:
            new_path = self.engine.set_agent_workspace_dir(folder_path, copy_existing=copy_existing)
            self.refresh_all(force_reload_instructions=True)
            self.notice_var.set(f"Workspace set to {new_path} (AGENTS.md & CLAUDE.md pointers synced).")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def reset_folder(self):
        try:
            new_path = self.engine.reset_agent_workspace_dir(copy_existing=True)
            self.refresh_all(force_reload_instructions=True)
            self.notice_var.set(f"Switched back to default workspace: {new_path}")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def open_folder(self):
        try:
            _open_folder_in_file_manager(self._workspace().root)
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def sync_pointers(self):
        try:
            ws = self._workspace()
            ws.rebuild_index()
            ws.sync_pointers()
            self.refresh_all(force_reload_instructions=False)
            self.notice_var.set("Coordinated AGENTS.md and CLAUDE.md pointers and rebuilt memory/INDEX.md.")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def save_instructions(self):
        text = self.instructions_editor.get("1.0", "end-1c")
        try:
            res = self._workspace().update_instructions(
                mode="replace_full", content=text, summary="Edited in Settings", source="settings",
            )
            self.engine._on_workspace_tool_changed("instructions_updated", res)
            self.refresh_all(force_reload_instructions=True)
            self.notice_var.set(
                "Saved INSTRUCTIONS.md (previous version backed up; AGENTS.md & CLAUDE.md synced)."
                if res["status"] == "updated" else "Instructions are already up to date."
            )
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def undo_instructions(self):
        try:
            res = self._workspace().undo_instructions()
            self.engine._on_workspace_tool_changed("instructions_updated", res)
            self.refresh_all(force_reload_instructions=True)
            self.notice_var.set(f"Restored INSTRUCTIONS.md from backup ({res['restored_from']}).")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def restore_selected_revision(self):
        idx = self.revision_choice.current()
        if idx < 0 or idx >= len(self._revisions):
            self.notice_var.set("Select a backup revision first.")
            return
        rev = self._revisions[idx]
        try:
            res = self._workspace().undo_instructions(revision_id=rev["id"])
            self.engine._on_workspace_tool_changed("instructions_updated", res)
            self.refresh_all(force_reload_instructions=True)
            self.notice_var.set(f"Restored INSTRUCTIONS.md from {rev['saved_at']} ({rev['source']}).")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def reload_instructions(self):
        self.refresh_all(force_reload_instructions=True)
        self.notice_var.set("Reloaded INSTRUCTIONS.md from disk.")

    def reload_memories(self):
        try:
            self._workspace().rebuild_index()
            self.refresh_all(force_reload_instructions=False)
            self.notice_var.set(f"Reloaded {len(self._memories)} memory note(s) from disk.")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def new_memory_note(self):
        self._selected_memory_id = None
        for sel in self.memory_tree.selection():
            self.memory_tree.selection_remove(sel)
        self.note_title_var.set("")
        cat = self.memory_category_filter.get()
        self.note_category_var.set(cat if cat in MEMORY_CATEGORIES else "player")
        self.note_tags_var.set("")
        self.note_body.delete("1.0", "end")
        self.note_title_entry.focus_set()
        self.notice_var.set("Editing a new memory note. Click Save note when ready.")

    def save_memory_note(self):
        title = self.note_title_var.get().strip()
        cat = self.note_category_var.get().strip() or "general"
        tags = self.note_tags_var.get().strip()
        body = self.note_body.get("1.0", "end-1c").strip()
        slug = None
        if self._selected_memory_id and self._selected_memory_id.startswith(f"{cat}/"):
            slug = self._selected_memory_id.split("/", 1)[1]
        try:
            note = self._workspace().save_memory(
                category=cat, title=title, content=body, slug=slug, tags=tags, source="settings",
            )
            self._selected_memory_id = note["id"]
            self.engine._on_workspace_tool_changed("memory_updated", {"id": note["id"]})
            self.refresh_all(force_reload_instructions=False)
            self.notice_var.set(f"Saved memory note '{note['id']}' and updated memory/INDEX.md.")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def delete_memory_note(self):
        if not self._selected_memory_id:
            self.notice_var.set("Select a memory note to delete.")
            return
        try:
            res = self._workspace().delete_memory(self._selected_memory_id)
            self._selected_memory_id = None
            self.note_title_var.set("")
            self.note_tags_var.set("")
            self.note_body.delete("1.0", "end")
            self.engine._on_workspace_tool_changed("memory_updated", res)
            self.refresh_all(force_reload_instructions=False)
            self.notice_var.set(f"Deleted memory note '{res['id']}'.")
        except (ChatError, OSError) as err:
            self.notice_var.set(str(err))

    def close(self):
        if self.closed:
            return
        self.closed = True
        if getattr(self.manager, "_agent_memory_dialog", None) is self:
            self.manager._agent_memory_dialog = None
        if self.root.winfo_exists():
            self.root.destroy()
