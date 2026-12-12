"""Check for updates: show the latest release, and download and install it on one explicit press.

Network work runs on a single worker thread; Tk only reads its results from `root.after` polls.
The startup check is passive: it may set a notice line in the Active window and never opens,
raises or focuses anything. Nothing here retries on its own.
"""

from concurrent.futures import ThreadPoolExecutor
import threading
import time

from . import runtime_paths, updater
from .journal_ui import JournalDialog
from .task_window import replace_text
from .updater import AVAILABLE, SOURCE_CHECKOUT, UNAVAILABLE, UP_TO_DATE, UpdateError, UpdateInfo

MENU_LABEL = "Check for updates…"
RELEASES_PAGE = updater.RELEASES_PAGE_PREFIX.rstrip("/")
STARTUP_DELAY_MS = 4000
POLL_MS = 80
CHECKING = "Checking for updates…"
SOURCE_TEXT = "Updates come from git in a source checkout."
SAVE_FAILED = "Your companion state could not be saved, so the installer was not started."
REPLY_PENDING = "A reply is still on its way. Press Download and install again once it arrives."
UNEXPECTED = "The update check failed."


def notice_text(version):
    """The passive line the startup check leaves in the Active window."""
    return f"Update v{version} is ready. ⚙ → {MENU_LABEL}"


def installing_text(version):
    return f"Installing v{version}. The companion will close and reopen."


def size_text(count):
    return f"{max(0, count) / (1024 * 1024):.1f} MB"


def progress_text(done, total):
    if total > 0:
        return f"Downloaded {size_text(done)} of {size_text(total)}"
    return f"Downloaded {size_text(done)}"


class Transfer:
    """Shared by the dialog and the download worker: the worker only records numbers here, and stops
    when the dialog closes. It holds no Tk object, so the worker never keeps one alive."""

    def __init__(self, total=0):
        self.cancelled = False
        self.done, self.total = 0, total

    def update(self, done, total):
        if self.cancelled:
            raise UpdateError(updater.MSG_DOWNLOAD_FAILED)
        self.done, self.total = done, total


class UpdateService:
    """The update steps the app uses; tests replace the parts that would reach the network or start a process."""

    def __init__(self, *, fetch=None, popen=None, frozen=None, version=None, prefs_path=None, dest_dir=None,
                 clock=time.time):
        self.fetch, self.popen, self.clock = fetch, popen, clock
        self._frozen, self._version = frozen, version
        self._prefs_path, self._dest_dir = prefs_path, dest_dir
        # The check worker records last_checked while the Tk thread may save a skip or the startup
        # box; one writer at a time keeps either from losing the other's value.
        self._prefs_lock = threading.Lock()

    def is_frozen(self):
        return bool(runtime_paths.is_frozen() if self._frozen is None else self._frozen)

    def current(self):
        if self._version:
            return self._version
        from .feedback import app_version  # the one version source, shared with tester feedback
        return app_version()

    @property
    def prefs_path(self):
        return self._prefs_path or updater.prefs_path()

    @property
    def dest_dir(self):
        return self._dest_dir or updater.updates_dir()

    def prefs(self):
        return updater.load_prefs(self.prefs_path)

    def save_prefs(self, **values):
        with self._prefs_lock:
            return updater.save_prefs(self.prefs_path, **values)

    def check(self):
        """One check (worker thread). A source checkout answers at once, without the network."""
        current = self.current()
        if not self.is_frozen():
            return UpdateInfo(status=SOURCE_CHECKOUT, current=current, message=updater.MSG_SOURCE)
        info = updater.check(current, fetch=self.fetch, frozen=True)
        try:
            self.save_prefs(last_checked=self.clock())
        except UpdateError:
            pass  # the next startup simply checks again
        return info

    def download(self, info, *, progress=None):
        return updater.download(info, self.dest_dir, fetch=self.fetch, progress=progress)

    def launch(self, path):
        updater.launch_installer(path, popen=self.popen)


class StartupUpdateCheck:
    """At most one passive check per run, only in the installed app, only when due by the 12-hour gate."""

    def __init__(self, manager):
        self.manager = manager
        self.ran = False
        self.closed = False
        self.after = None
        self.future = None
        self.worker = None
        self.info = None

    def schedule(self, delay_ms=STARTUP_DELAY_MS):
        if not self.closed:
            self.after = self.manager.root.after(delay_ms, self.run)

    def run(self):
        """Start the check if it is allowed; returns True when one was started."""
        self.after = None
        if self.ran or self.closed or self.manager.closed:
            return False
        self.ran = True
        service = self.manager.updates
        if not service.is_frozen():
            return False

        def work():
            prefs = service.prefs()
            if not updater.startup_check_due(prefs, now=service.clock()):
                return None
            info = service.check()
            return info, service.prefs()

        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="update-check")
        self.future = self.worker.submit(work)
        self._poll()
        return True

    def _poll(self):
        if self.closed or self.future is None:
            return
        if not self.future.done():
            self.after = self.manager.root.after(POLL_MS * 2, self._poll)
            return
        future, self.future, self.after = self.future, None, None
        self.worker.shutdown(wait=False)
        try:
            result = future.result()
        except Exception:
            return  # a passive check stays silent; the dialog shows errors when the player asks
        if result is None or self.manager.closed:
            return
        info, prefs = result
        self.info = info
        window = self.manager.window
        if info.status == AVAILABLE and not updater.is_skipped(info, prefs) and not window.closed:
            # Text only, in the companion's own notice line: no window is shown, raised or focused.
            window.set_notice(notice_text(info.latest))

    def clear_notice(self, version):
        window = self.manager.window
        if not window.closed and getattr(window, "_user_notice", "") == notice_text(version):
            window.set_notice("")

    def close(self):
        self.closed = True
        if self.after is not None:
            try:
                self.manager.root.after_cancel(self.after)
            except Exception:
                pass
            self.after = None
        if self.worker is not None:
            self.worker.shutdown(wait=False)


class UpdatesDialog(JournalDialog):
    """Current version, the latest release and its notes. Download and install runs only on its own press."""

    def __init__(self, manager, window, *, service=None):
        self.manager, self.window = manager, window
        self.service = service or manager.updates
        self.closed = False
        self.future = None
        self.after = None
        self.info = None
        self.busy = False
        self.transfer = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="updates")
        view = window.view or getattr(window.display, "views", {}).get(getattr(window.display, "active", None))
        if view is None:
            from types import SimpleNamespace
            from .appearance import DEFAULTS
            view = SimpleNamespace(tk=manager.tk, root=window.root, appearance=dict(DEFAULTS))
        super().__init__(view, "Check for updates", size=(560, 540), minimum=(420, 420))

        top = self.frame(self.surface)
        top.pack(fill="x", padx=10, pady=(2, 0))
        self.current_label = self.label(top, f"This copy: v{self.service.current()}")
        self.current_label.pack(side="left")
        self.progress = self.tk.StringVar(master=self.root, value="")
        self.progress_label = self.tk.Label(top, textvariable=self.progress, bg=self.current_label.cget("bg"),
                                            fg=self.current_label.cget("fg"))
        self.progress_label.pack(side="right")

        self.label(self.surface, "Release notes").pack(anchor="w", padx=10, pady=(8, 0))
        pane = self.frame(self.surface)
        pane.pack(fill="both", expand=True, padx=10, pady=(2, 4))
        self.notes_text = self.text(pane, "")
        # Named so hands-free voice "read notes" speaks them.
        self.editors = {"notes": self.notes_text}

        try:
            startup = bool(self.service.prefs().get("check_at_startup", True))
        except Exception:
            startup = True
        self.startup = self.tk.BooleanVar(master=self.root, value=startup)
        self.startup_check = self.ttk.Checkbutton(self.surface, text="Check for updates at startup",
                                                  variable=self.startup, command=self._startup_changed)
        self.startup_check.pack(anchor="w", padx=10, pady=(0, 2))

        self.install_row = self.frame(self.surface)
        self.install_row.pack(fill="x", padx=8, pady=(2, 0))
        self.install_button = self.ttk.Button(self.install_row, text="Download and install",
                                              command=self.download_and_install)
        self.skip_button = self.ttk.Button(self.install_row, text="Skip this version", command=self.skip_version)

        self.check_button = self.ttk.Button(self.actions, text="Check again", command=self.check_again)
        self.check_button.pack(side="left")
        self.page_button = self.ttk.Button(self.actions, text="Release page", command=self.open_release_page)
        self.page_button.pack(side="left", padx=(6, 0))

        self._render()
        self.check_again()
        self.show()

    # -- Background work -------------------------------------------------------------------------

    def _run_bg(self, work, on_done, on_error):
        if self.future is not None or self.closed:
            return False
        self.future = (self.worker.submit(work), on_done, on_error)
        self._set_busy(True)
        self._poll()
        return True

    def _poll(self):
        if self.closed or self.future is None:
            return
        fut, on_done, on_error = self.future
        if self.transfer is not None:
            self.progress.set(progress_text(self.transfer.done, self.transfer.total))
        if not fut.done():
            self.after = self.root.after(POLL_MS, self._poll)
            return
        self.future = None
        self.after = None
        self._set_busy(False)
        try:
            result = fut.result()
        except Exception as error:
            on_error(error)
            return
        on_done(result)

    def _set_busy(self, busy):
        self.busy = busy
        self._render_buttons()

    # -- Check -----------------------------------------------------------------------------------

    def check_again(self):
        if self.busy or self.closed:
            return
        self.notice.set(CHECKING)
        self.progress.set("")
        self._run_bg(self.service.check, self._checked, lambda _error: self._show_message(UNEXPECTED))

    def _checked(self, info):
        self.info = info
        self._render()

    def _skipped(self):
        try:
            return updater.is_skipped(self.info, self.service.prefs()) if self.info else False
        except Exception:
            return False

    def _render(self):
        info = self.info
        if info is None:
            self.notice.set(CHECKING)
            replace_text(self.notes_text, "")
        elif info.status == AVAILABLE:
            message = f"Version v{info.latest} is available. You have v{info.current}."
            if self._skipped():
                message += " You chose to skip it, so startup checks do not mention it."
            self.notice.set(message)
            replace_text(self.notes_text, info.notes or "This release has no notes.")
        elif info.status == UP_TO_DATE:
            self.notice.set(f"This copy is up to date. The latest release is v{info.latest}.")
            replace_text(self.notes_text, "")
        elif info.status == SOURCE_CHECKOUT:
            self.notice.set(SOURCE_TEXT)
            replace_text(self.notes_text, "")
        else:
            self.notice.set(info.message if info.status == UNAVAILABLE and info.message else UNEXPECTED)
            replace_text(self.notes_text, "")
        self._render_buttons()

    def _render_buttons(self):
        if self.closed:
            return
        available = self.info is not None and self.info.status == AVAILABLE
        if available and not self.install_button.winfo_manager():
            self.install_button.pack(side="left")
            self.skip_button.pack(side="left", padx=(6, 0))
        elif not available and self.install_button.winfo_manager():
            self.install_button.pack_forget()
            self.skip_button.pack_forget()
        idle = "disabled" if self.busy else "normal"
        self.check_button.configure(state=idle)
        self.install_button.configure(state=idle)
        self.skip_button.configure(state="disabled" if self.busy or self._skipped() else "normal")

    def _show_message(self, text):
        if not self.closed:
            self.notice.set(text)

    # -- Actions ---------------------------------------------------------------------------------

    def _startup_changed(self):
        value = bool(self.startup.get())
        try:
            self.service.save_prefs(check_at_startup=value)
        except UpdateError as error:
            self.startup.set(not value)
            self._show_message(str(error))

    def skip_version(self):
        info = self.info
        if self.busy or info is None or info.status != AVAILABLE:
            return
        try:
            self.service.save_prefs(skipped_version=info.latest)
        except UpdateError as error:
            self._show_message(str(error))
            return
        startup = getattr(self.manager, "_startup_updates", None)
        if startup is not None:
            startup.clear_notice(info.latest)
        self._render()
        self._show_message(f"Skipped v{info.latest}. Startup checks will not mention it; "
                           "Download and install still works here.")

    def open_release_page(self):
        url = self.info.page_url if self.info is not None and self.info.page_url else RELEASES_PAGE
        self.window._open_link(url)

    def download_and_install(self):
        """Runs only from the player's own press of Download and install; never on its own."""
        info = self.info
        if self.busy or self.closed or info is None or info.status != AVAILABLE:
            return
        if self._reply_pending():
            self._show_message(REPLY_PENDING)
            return
        transfer = self.transfer = Transfer(info.setup_size)
        service = self.service
        self.notice.set(f"Downloading v{info.latest}…")
        self.progress.set(progress_text(0, info.setup_size))

        def failed(error):
            self.transfer = None
            self.progress.set("")
            self._show_message(str(error) if isinstance(error, UpdateError) else updater.MSG_DOWNLOAD_FAILED)

        # The worker gets only the service, the release and the transfer record, never this dialog.
        self._run_bg(lambda: service.download(info, progress=transfer.update),
                     lambda path: self._install(info, path), failed)

    def _reply_pending(self):
        """A model reply, Quick take, or scout turn in flight would be lost on close, and its worker
        thread would keep this process alive while the installer tries to replace its files."""
        engine = getattr(self.manager, "engine", None)
        return bool(
            getattr(engine, "_main_inflight", False)
            or getattr(engine, "_kickoff_inflight", False)
            or getattr(engine, "_vision_inflight", False)
            or getattr(engine, "_voice_scout_inflight", False)
            or int(getattr(engine, "active_subagents", 0) or 0) > 0
        )

    def _install(self, info, path):
        self.transfer = None
        if self._reply_pending():
            # The verified installer stays; the next press reuses it after checking it again.
            self.progress.set("")
            self._show_message(REPLY_PENDING)
            return
        self.notice.set(installing_text(info.latest))
        self.root.update_idletasks()
        # Everything the app keeps on quit is saved first; without it the installer is not started.
        if not self.manager.save_layout():
            self._show_message(SAVE_FAILED)
            return
        try:
            self.service.launch(path)
        except UpdateError as error:
            self._show_message(str(error))
            return
        # The installer is running and must find this process gone: after the normal close, the
        # entry point ends the process even if a background thread is still waiting on the network.
        self.manager.exit_after_close = True
        self.manager.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.transfer is not None:
            self.transfer.cancelled = True
        if self.after is not None:
            try:
                self.root.after_cancel(self.after)
            except Exception:
                pass
            self.after = None
        self.worker.shutdown(wait=False)
        if getattr(self.manager, "_updates_dialog", None) is self:
            self.manager._updates_dialog = None
        self.root.destroy()
