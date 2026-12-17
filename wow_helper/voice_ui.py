"""Session-only voice input for an explicitly chosen companion composer."""

from .chat import MAX_MESSAGE
from .journal_ui import JournalDialog
from .theme import palette, scaled_px, ui_font
from .voice_input import Dictation, PushToTalkKey


class VoiceDialog(JournalDialog):
    def __init__(self, manager, window, *, dictation_factory=Dictation, key_factory=PushToTalkKey):
        self.manager, self.window = manager, window
        self.dictation_factory, self.key_factory = dictation_factory, key_factory
        self.dictation = self.key = None
        self.target = None
        self.after = None
        super().__init__(window.view, 'Voice input · Keypad -', size=(430, 360), minimum=(360, 350))
        self.notice.set('Enable voice for this window, then hold Keypad - to record for this chat. '
                        'Speak when Recording appears; release to transcribe into the draft.')
        info = self.label(self.surface, 'Local Whisper · English · default mic · 30s max · no audio saved · other apps unaffected.')
        info.configure(wraplength=scaled_px(330), justify='left', anchor='w'); info.pack(fill='x', padx=8, pady=(2, 6))
        self.surface.bind('<Configure>', lambda e: info.configure(wraplength=max(200, e.width - 24)), add='+')
        self.enable_button = self.ttk.Button(self.surface, text='Enable for this chat window', style='Primary.TButton', command=self.enable)
        self.enable_button.pack(fill='x', padx=8)
        self.hold = self.ttk.Button(self.surface, text='Or hold here to talk', state='disabled')
        self.hold.pack(fill='x', padx=8, pady=5)
        self.hold.bind('<ButtonPress-1>', lambda _: self.start())
        self.hold.bind('<ButtonRelease-1>', lambda _: self.stop())
        self.hold.bind('<KeyPress-space>', lambda _: self.start())
        self.hold.bind('<KeyRelease-space>', lambda _: self.stop())
        self.ttk.Button(self.surface, text='Disable / cancel recording', command=self.disable).pack(fill='x', padx=8)
        self._transcript_shown = False
        self.transcript_toggle = self.ttk.Button(self.actions, text='Show transcript', command=self.toggle_transcript)
        self.transcript_toggle.pack(side='left')
        self._transcript_box = self.frame(self.surface, padding=6)
        self.label(self._transcript_box, 'Last transcript — select and copy if the destination changed').pack(anchor='w')
        self.transcript = self.text(self._transcript_box)
        self.after = self.root.after(30, self.poll)
        self.show()

    def toggle_transcript(self):
        self._transcript_shown = not self._transcript_shown
        if self._transcript_shown:
            self._transcript_box.pack(fill='both', expand=True, padx=4, pady=(4, 0))
            self.transcript_toggle.configure(text='Hide transcript')
        else:
            self._transcript_box.pack_forget()
            self.transcript_toggle.configure(text='Show transcript')

    def enable(self):
        if self.dictation:
            return
        self.dictation = self.dictation_factory()
        self.key = self.key_factory()
        self.enable_button.configure(state='disabled')
        self.hold.configure(state='normal')
        self.set_status('Connecting to microphone… other apps keep their own microphone settings.')
        self.manager.refresh_mode_badges()

    def start(self):
        if not self.dictation or self.dictation.busy:
            return
        view = self.window.view
        if self.window.closed or not view or not view.editor.winfo_exists():
            self.disable(); return
        self.target = (view, view.selection_key, view.selection_revision)
        if self.dictation.start():
            self.set_status('Starting this recording… keep holding; speak when Recording appears.')

    def stop(self):
        if self.dictation:
            self.dictation.stop()

    def set_status(self, text):
        self.notice.set(text)
        if not self.window.closed:
            self.window.set_notice(text)

    def poll(self):
        if self.after:
            self.root.after_cancel(self.after)
        self.after = None
        if self.dictation:
            for kind, text in self.dictation.poll():
                if kind == 'ready' and not self.dictation.busy:
                    self.set_status('Mic connected · not recording. Hold Keypad - to record for this chat only.')
                elif kind == 'listening':
                    self.set_status('Recording for this chat · release Keypad - to finish (30 seconds maximum).')
                elif kind == 'transcribing':
                    self.set_status('Recording stopped · Whisper is transcribing locally. Mic remains connected.')
                elif kind in ('error', 'device_error'):
                    self.set_status(text)
                elif kind == 'text':
                    self.deliver(text)
        if self.key:
            for event in self.key.poll():
                if event == 'press':
                    self.start()
                elif event == 'release':
                    self.stop()
                elif event == 'unavailable':
                    self.set_status('Keypad - is unavailable or already used. Hold the button in this panel instead.')
                elif event == 'tap':
                    self.set_status('Shortcut arrived as a tap; no held input detected. Hold Keypad - or the panel button to record.')
        self.after = self.root.after(30, self.poll)

    def deliver(self, text):
        from .task_window import replace_text
        if not text:
            self.set_status('No speech recognized. Mic remains connected; hold the button while speaking and try again.'); return
        replace_text(self.transcript, text)
        view, selection, revision = self.target
        if (self.window.closed or self.window.view is not view or view.selection_key != selection
                or view.selection_revision != revision or not view.editor.winfo_exists()):
            self.set_status('The destination changed. Transcript kept here for copying; no draft changed.'); return
        current = view.editor.get('1.0', 'end-1c')
        addition = (' ' if current and not current[-1].isspace() else '') + text
        if len(current + addition) > MAX_MESSAGE:
            self.set_status('The draft is full. Transcript kept here for copying; existing text is unchanged.'); return
        view.editor.insert('end', addition)
        view.on_change()
        self.set_status('Voice text added to this chat draft. Review it, then Send. Mic connected; not recording.')

    def disable(self):
        if self.key:
            self.key.close(); self.key = None
        if self.dictation:
            self.dictation.close(); self.dictation = None
        self.enable_button.configure(state='normal')
        self.hold.configure(state='disabled')
        self.set_status('Voice disabled; companion released its mic connection. Other apps are unaffected. Draft and transcript kept.')
        self.manager.refresh_mode_badges()

    def close(self):
        if self.after:
            self.root.after_cancel(self.after)
        self.disable()
        self.manager._voice_dialog = None
        self.manager.refresh_mode_badges()
        self.root.destroy()



class HandsFreeDialog(JournalDialog):
    """Status and controls for the manager's hands-free controller."""

    def __init__(self, manager, window):
        from .handsfree import END_PHRASE, WAKE_PHRASE
        self.manager, self.window = manager, window
        self.controller = manager.handsfree
        super().__init__(window.view, 'Hands-free voice · Lugos Voice', minimum=(440, 540))
        self.controller.exclude.add(str(self.root))
        self.phrases = self.label(self.surface, f'Say "{WAKE_PHRASE}", speak, then say "{END_PHRASE}".')
        self.phrases.configure(wraplength=scaled_px(390), justify='left', font=ui_font(10, 'bold', root=self.root))
        self.phrases.pack(fill='x', padx=8, pady=(8, 0))
        info = self.info = self.label(
            self.surface, 'Lugos Voice listens and owns both phrases; '
            'this companion only receives its finished turns and answers each one aloud. '
            'Spoken commands run companion menus, dialogs and chat. Anything else is sent to the '
            "connected window's selected chat without draft review. Turns older than a minute and "
            'repeats are refused. Chat never triggers game input; only the recognized teleport '
            'command uses assistive input, with its usual checks.')
        info.configure(wraplength=scaled_px(390), justify='left'); info.pack(fill='x', padx=8, pady=8)
        self.bound = self.tk.StringVar(master=self.root)
        bound = self.label(self.surface, '')
        bound.configure(textvariable=self.bound); bound.pack(fill='x', padx=8, pady=(0, 6))
        self.connect_button = self.ttk.Button(self.surface, text='Connect this window', command=self.connect)
        self.connect_button.pack(fill='x', padx=8)
        self.disconnect_button = self.ttk.Button(self.surface, text='Disconnect', command=self.disconnect)
        self.disconnect_button.pack(fill='x', padx=8, pady=6)
        self.auto = self.tk.BooleanVar(master=self.root, value=self.controller.auto)
        self.ttk.Checkbutton(self.surface, text='Connect this window automatically when the companion starts',
                             variable=self.auto, command=lambda: self.controller.set_auto(self.auto.get())
                             ).pack(anchor='w', padx=8)
        self.commands_only = self.tk.BooleanVar(master=self.root, value=getattr(self.controller, 'commands_only', False))
        self.ttk.Checkbutton(self.surface, text='Commands only',
                             variable=self.commands_only,
                             command=lambda: self.controller.set_commands_only(self.commands_only.get())
                             ).pack(anchor='w', padx=8, pady=(2, 0))
        hint = self.label(self.surface, 'Chat then needs "ask the agent …" or "tell the agent …".')
        hint.configure(fg=palette(self.root).MUTED, justify='left', anchor='w', wraplength=scaled_px(360))
        hint.pack(fill='x', padx=(28, 8), pady=(0, 4))
        self.surface.bind('<Configure>', lambda e: hint.configure(wraplength=max(160, e.width - 44)), add='+')
        book = self.ttk.Notebook(self.surface)
        book.pack(fill='both', expand=True, padx=8, pady=(4, 0))
        turns_tab = self.frame(book, padding=4)
        help_tab = self.frame(book, padding=4)
        book.add(turns_tab, text='Recent turns')
        book.add(help_tab, text='What you can say')
        self.transcript = self.text(turns_tab)
        self.help = self.text(help_tab, self._help_text())
        self.controller.listeners.append(self.refresh)
        self.refresh()
        self.show()

    def _help_text(self):
        from .handsfree import END_PHRASE, WAKE_PHRASE
        return f'EVERY TURN\n  "{WAKE_PHRASE}" · your words · "{END_PHRASE}"\n\n' + self._commands_help()

    def _commands_help(self):
        from .voice_commands import ACTIVE_ADVANCED_HELP, ACTIVE_BEGINNER_HELP, HELP
        if getattr(self.window, 'kind', None) == 'active_companion':
            if self.window.engine.advanced_mode:
                return (
                    'MODE & TOOLTIPS\n'
                    '  "Switch to beginner mode" · "Turn off/on tooltips"\n\n'
                    'OBSERVER & SCOUTS\n'
                    '  "Start/pause observing" · "Go crazy/balanced/quiet mode" · "Snap once" · "Scout nearby now"\n'
                    '  "What\'s nearby" · "Tell me more" · "Dismiss discovery" · "Clear scouts" · "Show/hide scouts"\n\n'
                    'MENUS & LIVE TOOLS\n'
                    '  "Open Live gear compare" · "Compare" · "Open Privacy mask regions" · "Open Session calibration review"\n'
                    '  "Turn on/off combat log" · "Open WoW setup" · "Refresh snapshot"\n\n'
                    'CHAT & BROWSER\n'
                    '  "Read the reply" · "Open browser" · "Look up <name>" · "Read the page" · "Stop hands free"\n\n'
                    + ACTIVE_ADVANCED_HELP
                )
            return (
                'BEGINNER MODE & TOOLTIPS\n'
                '  "Turn on advanced mode" · "Turn off/on tooltips" · "Read coach tip"\n\n'
                'OBSERVER & SCOUTS\n'
                '  "Start/pause observing" · "Refresh snapshot" · "What\'s nearby" · "Tell me more"\n'
                '  "Dismiss discovery" · "Clear scouts" · "Show/hide scouts" · "What am I doing"\n\n'
                'VOICE & LIVE GEAR\n'
                '  "Open Live gear compare" · "Compare" · "Open Voice input" · "Open WoW setup"\n\n'
                'CHAT & BROWSER\n'
                '  "Read the reply" · "Open browser" · "Look up <name>" · "Read the page" · "Stop hands free"\n\n'
                + ACTIVE_BEGINNER_HELP
            )
        return (
            'MENUS & WINDOWS\n'
            '  "Open Journal" · "Open Command library" · "Turn on keep above other windows"\n\n'
            'DIALOGS\n'
            '  "Press <button>" · "Check/uncheck <box>" · "Show <tab>" · "Type <text>" · "Read it" · "Send" · "Close"\n\n'
            'CHAT\n'
            '  "Switch to <session>" · "New Codex/Claude chat" · "Read the reply" · or speak directly\n\n'
            'GEAR & BROWSER\n'
            '  "Compare" (when armed) · "Open browser" · "Look up <name>" · "Read the page" · "Go back"\n\n'
            'DISCONNECT\n'
            '  "Stop hands free"\n\n'
            + HELP
        )

    def refresh_help(self):
        from .task_window import replace_text
        if self.root.winfo_exists():
            replace_text(self.help, self._help_text())

    def refresh(self):
        from .task_window import replace_text
        if not self.root.winfo_exists():
            return
        controller = self.controller
        if controller.connected:
            self.bound.set(f'Connected to: {controller.window.caption or "companion window"}')
        else:
            self.bound.set('Not connected.')
        self.connect_button.configure(state='disabled' if controller.connected and controller.window is self.window
                                      else 'normal')
        self.disconnect_button.configure(state='normal' if controller.connected else 'disabled')
        lines = [f'{status}: {text}  →  {detail}' if text else f'{status}: {detail}'
                 for text, status, detail in reversed(controller.history)]
        replace_text(self.transcript, '\n'.join(lines))
        if controller.history:
            self.notice.set(controller.history[-1][2][:300])

    def connect(self):
        self.controller.connect(self.window)

    def disconnect(self):
        self.controller.disconnect()

    def close(self):
        if self.refresh in self.controller.listeners:
            self.controller.listeners.remove(self.refresh)
        self.controller.exclude.discard(str(self.root))
        self.manager._handsfree_dialog = None
        self.root.destroy()
