"""Spoken companion commands for hands-free voice.

A finished turn is matched as a whole utterance against a small grammar. A match
operates the companion's own interface: Settings menu entries, the frontmost
companion dialog's buttons, check boxes, choices, tabs and text fields, the bound
chat's session and draft, an armed gear comparison, and the companion's own voice
browser window (voice_browser). Anything else is chat.
Nothing here sends game input; game commands are recognized by assist.resolve and
executed by the hands-free controller through the existing assistive input path.
"""

from dataclasses import dataclass
import difflib
import re
import unicodedata

from .active_state import ADVANCED_MODE_REFUSAL, BEGINNER_SCOUT_SOFT_CAP, SIMPLE_MODE_REFUSAL, SIMPLE_THINKING_LABELS

MAX_SPOKEN = 1200
HELP = ("Say a menu item, like open Journal or turn on keep above other windows. In Play mode, say what's next, "
        "refresh quests, pop out quests, dock quests, target quest and a name, clear quest, or switch to Dev mode. "
        "In a dialog, say press and a button name, check or uncheck a box, choose an option, show a tab, type some "
        "text, read it, send, or close. For chat, say switch to a session name, new Codex chat, type then send, read "
        "the reply, or just talk. With the gear comparison open and its shortcut enabled, say compare. For the voice "
        "browser, say open the browser, look up and a name, open the first result, read the page, read more, scroll "
        "down, or go back. For the test walkthrough, say next test, a moment such as fight tests, pass test, skip "
        "test, or test status. Say stop hands free to disconnect.")
ACTIVE_BEGINNER_HELP = (
    "You are in Beginner mode. Say start observing, pause observing, refresh snapshot, what's nearby, tell me more, "
    "dismiss discovery, clear scouts, show or hide scouts, read coach tip, or what am I doing. "
    "Open Live gear compare, Voice input, Hands-free voice, WoW setup, Addons, Saved notes, Dungeon journal, "
    "Quick actions, Interface, Chat appearance, "
    "or Check for updates, or say compare "
    "when gear compare is armed. Say turn off tooltips or turn on tooltips, or say turn on advanced mode for presets, "
    "privacy masks, sessions, map pin format, and combat log. Say read the reply, use the voice browser, or just talk. "
    "Say stop hands free to disconnect."
)
ACTIVE_ADVANCED_HELP = (
    "You are in Advanced mode. Say start or pause observing, go crazy, balanced, or quiet mode, snap once, scout nearby "
    "now, refresh snapshot, what's nearby, tell me more, dismiss discovery, clear scouts, or what am I doing. "
    "Open Privacy mask regions, Switch session, Session calibration review, Live gear compare, Voice input, WoW setup, "
    "Addons, Saved notes, Dungeon journal, Quick actions, or Check for updates, "
    "or turn on combat log, tooltips, or keep above other windows. Say switch to beginner mode to return to Beginner "
    "mode, read the reply, use the voice browser, or just talk. Say stop hands free to disconnect."
)


@dataclass(frozen=True)
class Outcome:
    kind: str        # "done", "refused", "chat", "game", "browser" or "disconnect"
    detail: str = ""  # for "browser", the voice_browser action
    text: str = ""   # the chat or game text, or the browser action's argument


def words(text):
    text = unicodedata.normalize("NFKC", str(text)).casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^\w' ]+", " ", text).replace("_", " ").split())


def spoken_label(label):
    # Menu labels carry shortcut hints after two spaces and trailing ellipses.
    label = re.split(r"\s{2,}", str(label))[0]
    return words(label.replace("…", " ").replace("...", " "))


FILLER = re.compile(
    r"^(?:(?:please|okay|ok|hey|lugos|helper|companion|wow helper|um|uh|so|just|quickly|now|"
    r"can you|could you|would you|will you|would you mind|can i get you to|"
    r"i want to|i wanna|i'd like to|i would like to|i need to|i need you to|i want you to|"
    r"let's|lets|let us|go ahead and)\s+)+")
TRAILER = re.compile(r"(?:\s+(?:please|for me|real quick|thanks|thank you))+$")
# "in the browser" and the like may close any browser request.
AT = r"(?: (?:in|on|with) (?:the |my |your |a )?(?:voice )?(?:browser|chrome)(?: window)?)?"


def command_words(text):
    return TRAILER.sub("", FILLER.sub("", words(text)))


def best(target, candidates):
    """The single candidate whose label matches the spoken target, or (None, close matches)."""
    target = re.sub(r"^(?:the|a|an|my) ", "", target)
    scored = []
    for item in candidates:
        label = spoken_label(item[0])
        if not label:
            continue
        if label == target:
            score = 1.0
        else:
            score = difflib.SequenceMatcher(None, target, label).ratio()
            tokens, label_tokens = target.split(), label.split()
            if tokens and all(any(t == l or (len(t) > 3 and l.startswith(t)) for l in label_tokens) for t in tokens):
                score = max(score, 0.8 + 0.1 * len(tokens) / len(label_tokens))
        scored.append((score, label, item))
    scored.sort(key=lambda row: -row[0])
    if not scored or scored[0][0] < 0.75:
        return None, []
    top = scored[0]
    rivals = [row for row in scored[1:] if row[0] > top[0] - 0.08 and row[1] != top[1]]
    if top[0] < 1.0 and rivals:
        return None, [top[1]] + [row[1] for row in rivals[:2]]
    return top[2][1], []


PRESS = r"(?:press|click|hit|push|tap) (?:the )?(.+?)(?: button)?"


# Menu walking -----------------------------------------------------------------

def menu_entries(menu, path=()):
    """Every command and check button in a menu tree: (label, menu, index, type, path)."""
    rows = []
    end = menu.index("end")
    for index in range(0 if end is None else end + 1):
        kind = menu.type(index)
        if kind in {"separator", "tearoff"}:
            continue
        label = menu.entrycget(index, "label")
        if kind == "cascade":
            name = menu.entrycget(index, "menu")
            if name:
                rows += menu_entries(menu.nametowidget(name), path + (label,))
        elif kind in {"command", "checkbutton", "radiobutton"}:
            rows.append((label, menu, index, kind, path))
    return rows


def checked(menu, index):
    variable = menu.entrycget(index, "variable")
    if not variable:
        return False
    value = str(menu.getvar(variable))
    on = str(menu.entrycget(index, "onvalue") or 1)
    if on == "1":
        try:
            return bool(menu.tk.getboolean(value))
        except Exception:
            return False
    return value == on


# Dialog walking ---------------------------------------------------------------

def dialog_objects():
    """Open companion dialogs (JournalDialog and its subclasses) whose window still exists."""
    from .journal_ui import OPEN_DIALOGS
    alive = []
    for owner in list(OPEN_DIALOGS):
        try:
            if owner.root.winfo_exists():
                alive.append(owner)
        except Exception:
            pass
    return alive


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def widget_class(widget):
    try:
        return widget.winfo_class()
    except Exception:
        return ""


def visible(widget):
    try:
        return bool(widget.winfo_ismapped())
    except Exception:
        return False


def text_of(widget):
    try:
        return str(widget.cget("text"))
    except Exception:
        return ""


def enabled(widget):
    try:
        return not widget.instate(["disabled"])
    except Exception:
        try:
            return str(widget.cget("state")) != "disabled"
        except Exception:
            return True


def private_noun(widget):
    """What a combobox's values are called when they must not be spoken, else "".

    A dialog sets `voice_private` on a combobox whose values hold names (for example
    character and realm names): True, or a word such as "character". Answers about it then
    give a position, never the value.
    """
    marker = getattr(widget, "voice_private", False)
    if not marker:
        return ""
    return marker.strip() if isinstance(marker, str) and marker.strip() else "entry"


def toplevels(root):
    """Mapped companion toplevels, lowest first."""
    try:
        names = root.tk.splitlist(root.tk.call("wm", "stackorder", "."))
        found = [root.nametowidget(name) for name in names]
    except Exception:
        found = []
    if not found:
        found = [w for w in descendants(root.nametowidget(".")) if widget_class(w) == "Toplevel" and visible(w)]
    return found


# The interpreter ---------------------------------------------------------------

class Interpreter:
    """Applies one spoken turn to the companion. `dialogs` lists dialog objects with a `.root`."""

    def __init__(self, manager, window, *, exclude=(), game=None):
        self.manager, self.window = manager, window
        self.exclude = set(exclude)
        self.game = game          # callable(text) -> True when text is a recognized game command

    # -- targets
    def view(self):
        window = self.window
        view = window.view or getattr(getattr(window, "display", None), "views", {}).get(
            getattr(getattr(window, "display", None), "active", None))
        return view if view is not None and hasattr(view, "editor") else None

    def _is_play(self):
        return getattr(self.window, "kind", None) == "play_mode"

    def _is_active(self):
        return getattr(self.window, "kind", None) == "active_companion"

    def dialog(self):
        mains = {str(w.root) for w in self.manager.windows}
        for top in reversed(toplevels(self.manager.root)):
            if getattr(top, "_companion_popout", False) or getattr(top, "_companion_tooltip", False):
                continue
            if not visible(top):
                continue
            try:
                if top.overrideredirect():
                    continue
            except Exception:
                pass
            top_name = str(top)
            if top_name in mains or top_name in self.exclude:
                continue
            if top_name == "." and any(m != "." for m in mains):
                continue
            if any(m.startswith(top_name + ".") for m in mains):
                continue
            return top
        return None

    def later(self, action):
        # Report first; an action that opens a file picker must not hold the reply.
        self.manager.root.after_idle(action)

    # -- entry point
    def handle(self, text):
        phrase = command_words(text)
        if not phrase:
            return Outcome("refused", "Nothing was heard.")
        for pattern, method in self.GRAMMAR:
            match = re.fullmatch(pattern, phrase)
            if match:
                outcome = getattr(self, method)(*match.groups())
                if outcome is not None:
                    return outcome
        if self.game and self.game(text):
            return Outcome("game", text=text)
        menu = self.menu_command(phrase, bare=True)
        if menu is not None:
            return menu
        pressed = re.fullmatch(PRESS, phrase)
        if pressed and self.dialog() is not None:
            # A press meant for the open dialog never becomes a chat message.
            return Outcome("refused", f"No button named {pressed.group(1)} here.")
        return Outcome("chat", text=text.strip())

    GRAMMAR = [
        (r"(?:what can i say|voice help|help|list (?:voice )?commands)", "help"),
        (r"(?:stop|end|disconnect|turn off) hands ?free(?: voice)?|disconnect voice", "disconnect"),
        (r"(?:tell|ask|say to) (?:the )?(?:agent|chat|codex|claude|agy) (.+)", "chat"),
        (r"(?:open|open up|start|launch|show|bring up|pull up|get) (?:the |my |a |your )?(?:voice )?browser(?: window)?",
         "browser_open"),
        (r"(?:close|quit|shut) (?:down )?(?:the |my |your )?(?:voice )?browser(?: window)?", "browser_close"),
        (r"(?:start|begin|resume|run) (?:the )?(?:live |in[- ]?game )?tests?(?: walkthrough| guide| checklist)?|next(?: live)? test",
         "live_test_next"),
        # Moments in play and editions; live_test_guide.MOMENT_WORDS maps the same words.
        (r"(?:(?:start|begin|run|do|next) )?(?:the |a |an |my )?"
         r"(login|log in|logging in|reload|play|playing|questing|fights?|combat|boss|pull|town|city|break|downtime|"
         r"logout|log out|logging out|any ?time) (?:live )?tests?", "live_test_moment"),
        (r"(?:(?:start|run|next|the) )?(?:live )?tests? (?:for|after|when|while|in|at|during) (?:a |an |the |my )?"
         r"(login|log in|logging in|reload|play|playing|questing|fights?|combat|boss|pull|town|city|break|downtime|"
         r"logout|log out|logging out)", "live_test_moment"),
        (r"(?:i'?m |i am )?(?:playing|on|in|testing) (?:classic )?(retail|forever)(?: now)?"
         r"|(?:classic )?(retail|forever) (?:live )?tests?", "live_test_edition"),
        (r"(?:(?:playing|on|in|testing) )?(?:any|either|both|all|every) editions?", "live_test_edition"),
        (r"(?:repeat|read|reread|what(?:'s| is)) (?:the )?(?:current )?(?:live )?test(?: instructions?)?",
         "live_test_repeat"),
        (r"(?:live )?test status|how many tests?(?: are)? left", "live_test_status"),
        (r"(?:go to|jump to|select|start) (?:live )?test (\d+)", "live_test_goto"),
        (r"(?:pass(?:ed)?(?: the)?(?: live)? test|test passed)(?:[,:]? (.+))?", "live_test_pass"),
        (r"(?:fail(?:ed)?(?: the)?(?: live)? test|test failed)(?:[,:]? (.+))?", "live_test_fail"),
        (r"skip(?: the)?(?: live)? test(?:[,:]? (.+))?", "live_test_skip"),
        (r"reset (?:the )?live tests?", "live_test_reset"),
        (r"(?:price check|check (?:the )?price (?:of|for)|what(?:'s| is) the price (?:of|for)|how much is|auction house price (?:of|for)|ah price (?:of|for)) (.+?)(?: on (?:the )?(?:auction house|ah))?",
         "bnet_market"),
        (r"(?:item stats (?:of|for)|stats (?:of|on|for)|what are the stats (?:of|on|for)|forever item) (.+)",
         "bnet_item"),
        (r"(?:google|search google for|search the web for|web search for|web search|search online for) (.+?)" + AT,
         "browser_web"),
        (r"(?:look up|lookup|look for|search for|search wowhead for|search|wowhead|find|find me|check wowhead for|pull up) (.+?) (?:on|in) classic(?: wowhead)?" + AT, "browser_classic"),
        (r"look (.+?) up(?: on wowhead)?" + AT, "browser_search"),
        (r"(?:look up|lookup|look for|search for|search wowhead for|search|wowhead|find|find me|check wowhead for|pull up) (.+?)(?: (?:on|in) wowhead)?" + AT, "browser_search"),
        (r"(?:browse to|browser go to|go to website|open website|open the website|go to the site) (.+?)" + AT,
         "browser_go"),
        (r"(?:open|open up|click|click on|follow|show me|go to|pick|take me to)(?: the)? (first|second|third|fourth|fifth|top|\d+)(?:st|nd|rd|th)? (?:result|one|link|hit)" + AT,
         "browser_result"),
        (r"(?:open|click|follow) result (one|two|three|four|five|\d+)" + AT, "browser_result"),
        (r"(?:open|click|click on|follow) (?:the )?link(?: called| named| for| that says)? (.+?)" + AT, "browser_follow"),
        (r"(?:scroll|page|go) (down|up)(?: a bit| a little| some| more| the page)?" + AT + "|scroll to the (top|bottom)",
         "browser_scroll"),
        (r"(?:go |browser )?(back|forward)(?: a page| one page| to the last page)?" + AT, "browser_history"),
        (r"(?:previous|last) page", "browser_back"),
        (r"(?:read|read me|read out|read aloud)(?: what's on| what is on)? (?:the |this )?(?:page|article|guide|browser|web page|site)"
         r"(?: to me| aloud| out loud)?|what does (?:the |this )?page say", "browser_read"),
        (r"(?:read more|keep reading|continue reading|read on|continue|keep going|go on|more|next part|what else)",
         "browser_more"),
        (r"(?:what's|what is) (?:on )?(?:the |my )?(?:browser|page)(?: showing| on)?|browser status|where is the browser",
         "browser_where"),
        (r"(?:turn on|enable|switch on|switch to|enter|use) simple(?: chat)? mode|simple(?: chat)? mode(?: on)?",
         "active_simple_on"),
        (r"(?:turn off|disable|switch off|exit|leave) simple(?: chat)? mode|simple(?: chat)? mode off",
         "active_simple_off"),
        (r"(?:set |use |switch to )?(quick|medium|thinking)(?: mode)?", "active_simple_thinking"),
        (r"(?:new|clear|reset) chat", "active_simple_new_chat"),
        (r"(?:turn on|enable|switch on|switch to|enter|use) advanced mode|advanced mode on|"
         r"(?:turn off|disable|switch off|exit|leave) beginner mode", "active_advanced_on"),
        (r"(?:turn off|disable|switch off|exit|leave) advanced mode|advanced mode off|"
         r"(?:turn on|enable|switch on|switch to|enter|use) beginner mode", "active_advanced_off"),
        (r"(?:turn on|enable|switch on|show) (?:hover )?(?:tooltips?(?: and (?:guided |coach )?tips?)?|"
         r"(?:guided |coach )?tips?)|(?:tooltips?|tips?) on", "active_tooltips_on"),
        (r"(?:turn off|disable|switch off|hide) (?:hover )?(?:tooltips?(?: and (?:guided |coach )?tips?)?|"
         r"(?:guided |coach )?tips?)|(?:tooltips?|tips?) off", "active_tooltips_off"),
        (r"(?:show|open|expand) (?:the )?scouts?(?: drawer)?", "active_show_scouts"),
        (r"(?:hide|collapse|close) (?:the )?scouts?(?: drawer)?", "active_hide_scouts"),
        (r"(?:read|what'?s|what is) (?:the )?(?:coach|coach tip|guided tip|tip|tips)", "active_read_coach"),
        (r"scout nearby(?: now)?", "active_scout_nearby"),
        (r"snap once|take (?:a )?snap|capture frame", "active_snap_once"),
        (r"(?:pause|stop) (?:the )?(?:companion|observing|screenshots|polling)", "active_pause"),
        (r"(?:resume|start) (?:the )?(?:companion|observing|screenshots|polling)", "active_resume"),
        (r"(?:what did you find|what'?s nearby|what is nearby|nearby finds|read discoveries)", "active_nearby"),
        (r"(?:tell me more|expand discovery|more about that)", "active_tell_more"),
        (r"(?:dismiss|ignore) (?:the )?(?:discovery|scout|card|that)", "active_dismiss"),
        (r"clear (?:all |unpinned )?(?:scouts?|discoveries|cards)", "active_clear_unpinned"),
        (r"(?:what am i doing|companion status|narrative|where am i)", "active_narrative"),
        (r"(?:switch to |set )?(go crazy|balanced|quiet)(?: mode)?", "active_preset"),
        (r"(?:what'?s next|what is next|next up|next quest|suggest next)", "play_next_up"),
        (r"(?:refresh quests|refresh snapshot|reload snapshot|update quests)", "play_refresh"),
        (r"(?:pop out|popout) (?:the )?quests?|open quests window", "play_popout_quests"),
        (r"dock (?:the )?quests?", "play_dock_quests"),
        (r"(?:show|open) (?:the )?quests?(?: list| drawer)?", "play_show_quests"),
        (r"(?:hide|close) (?:the )?quests?(?: list| drawer| window)?", "play_hide_quests"),
        (r"(?:target|ask about|focus|select) quest (.+)", "play_target_quest"),
        (r"(?:clear|remove|untarget|stop targeting) (?:the )?quest(?: target)?", "play_clear_quest"),
        (r"(?:switch to|enter|open) (play|dev) mode", "switch_ui_mode"),
        (r"(?:cancel|never mind|nevermind|close(?: (?:this|the|that))?(?: (?:dialog|panel|popup|box|form))?)", "close"),
        (PRESS, "press"),
        (r"(?:check|tick|turn on|enable|switch on) (.+)", "check_on"),
        (r"(?:uncheck|untick|turn off|disable|switch off) (.+)", "check_off"),
        (r"(?:new|start (?:a )?new|open (?:a )?new) (codex|claude|agy)(?: chat| session| conversation)?", "new_session"),
        (r"(?:show|open|go to) (?:the )?(.+?) tab", "tab"),
        (r"(?:switch to|go to|talk to|change to) (?:the )?(.+?)(?: chat| session| conversation)?", "switch"),
        (r"(?:choose|select|pick) (.+)", "choose"),
        (r"(?:set|put) (?:the )?(.+?) to (.+)", "set_field"),
        (r"(?:type|write|dictate|draft) (.+)", "type"),
        (r"send(?: it| that| this| the draft| draft| the message| message| the question)?", "send"),
        (r"(?:clear|delete|erase) (?:the )?draft", "clear_draft"),
        (r"read(?: me| back)?(?: the| that| last| latest)* (?:reply|answer|response)", "read_reply"),
        (r"read(?: it| that| this| back| the dialog| the digest| the review| the draft| the notice)?", "read"),
        (r"compare(?: gear| items| this| now| it| tooltips)?|capture(?: now| it| tooltips?)?", "compare"),
        (r"(?:open|show|run|start|launch|bring up|go to) (.+)", "open"),
    ]

    # -- the voice browser; the hands-free controller runs these off the interface thread
    def browser_open(self):
        return Outcome("browser", "open")

    def browser_close(self):
        return Outcome("browser", "close")

    def browser_search(self, query):
        return Outcome("browser", "search", query)

    def browser_classic(self, query):
        return Outcome("browser", "classic", query)

    def browser_web(self, query):
        return Outcome("browser", "web", query)

    def browser_go(self, site):
        return Outcome("browser", "go", site)

    def browser_result(self, which):
        return Outcome("browser", "result", which)

    def browser_follow(self, name):
        return Outcome("browser", "follow", name)

    def browser_scroll(self, direction, edge=None):
        return Outcome("browser", "scroll", direction or edge)

    def browser_history(self, step):
        return Outcome("browser", step)

    def browser_back(self):
        return Outcome("browser", "back")

    def browser_read(self):
        return Outcome("browser", "read")

    def browser_more(self):
        return Outcome("browser", "read", "more")

    def browser_where(self):
        return Outcome("browser", "where")

    # -- Active Agentic Companion spoken commands
    def active_simple_on(self):
        if not self._is_active():
            return None
        if self.window.engine.simple_mode:
            return Outcome("done", "Simple chat mode is already on.")
        self.window.set_simple_mode(True)
        return Outcome("done", "Simple chat mode on. Choose Quick, Medium, or Thinking.")

    def active_simple_off(self):
        if not self._is_active():
            return None
        if not self.window.engine.simple_mode:
            return Outcome("done", "Simple chat mode is already off.")
        self.window.set_simple_mode(False)
        return Outcome("done", "Exited Simple chat mode.")

    def active_simple_thinking(self, level):
        if not self._is_active() or not self.window.engine.simple_mode:
            return None
        lvl = self.window.set_simple_thinking(level)
        return Outcome("done", f"Switched Simple chat to {SIMPLE_THINKING_LABELS[lvl]}.")

    def active_simple_new_chat(self):
        if not self._is_active() or not self.window.engine.simple_mode:
            return None
        self.window.start_fresh_simple_chat()
        return Outcome("done", "Started a fresh chat.")

    def active_advanced_on(self):
        if not self._is_active():
            return None
        if self.window.engine.advanced_mode:
            return Outcome("done", "Advanced mode is already on.")
        self.window.set_advanced_mode(True)
        return Outcome("done", "Advanced mode on. Full Settings and toolbar controls are now available.")

    def active_advanced_off(self):
        if not self._is_active():
            return None
        if not self.window.engine.advanced_mode and not self.window.engine.simple_mode:
            return Outcome("done", "Already in Beginner mode.")
        if self.window.engine.simple_mode:
            self.window.engine.config["simple_mode"] = False
        self.window.set_advanced_mode(False)
        return Outcome("done", f"Switched to Beginner mode. Research uses Balanced with a {BEGINNER_SCOUT_SOFT_CAP}-card soft cap.")

    def active_tooltips_on(self):
        if not self._is_active():
            return None
        if self.window.engine.show_tooltips:
            return Outcome("done", "Tooltips and guided tips are already on.")
        self.window.set_tooltips_enabled(True)
        return Outcome("done", "Tooltips and guided tips are now on.")

    def active_tooltips_off(self):
        if not self._is_active():
            return None
        if not self.window.engine.show_tooltips:
            return Outcome("done", "Tooltips and guided tips are already off.")
        self.window.set_tooltips_enabled(False)
        return Outcome("done", "Tooltips and guided tips are now off.")

    def active_show_scouts(self):
        if not self._is_active():
            return None
        if not self.window._scouts_collapsed:
            return Outcome("done", "Scouts are already shown.")
        self.window.toggle_scouts_drawer()
        return Outcome("done", "Showing Scouts.")

    def active_hide_scouts(self):
        if not self._is_active():
            return None
        if self.window._scouts_collapsed:
            return Outcome("done", "Scouts are already collapsed.")
        self.window.toggle_scouts_drawer()
        return Outcome("done", "Collapsed Scouts.")

    def active_read_coach(self):
        if not self._is_active():
            return None
        return Outcome("done", self.window.coach_tip_text()[:MAX_SPOKEN])

    def active_scout_nearby(self):
        if not self._is_active():
            return None
        if not self.window.engine.advanced_mode:
            return Outcome("refused", ADVANCED_MODE_REFUSAL)
        self.later(self.window.scout_nearby_now)
        return Outcome("done", "Scouting nearby now.")

    def active_snap_once(self):
        if not self._is_active():
            return None
        self.later(self.window.snap_once)
        return Outcome("done", "Staging one privacy-masked WoW screenshot locally (not sent yet).")

    def active_pause(self):
        if not self._is_active():
            return None
        if self.window.engine.simple_mode:
            return Outcome("refused", SIMPLE_MODE_REFUSAL)
        self.later(lambda: self.window.set_observing(False))
        return Outcome("done", "Paused the 30-second visual observer and nearby scouts.")

    def active_resume(self):
        if not self._is_active():
            return None
        if self.window.engine.simple_mode:
            return Outcome("refused", SIMPLE_MODE_REFUSAL)
        self.later(lambda: self.window.set_observing(True))
        return Outcome("done", "Observing armed.")

    def active_nearby(self):
        if not self._is_active():
            return None
        all_items = self.window._ordered_discoveries() if hasattr(self.window, "_ordered_discoveries") else []
        items = [item for item in all_items if item.get("origin") != "voice"]
        if not items:
            if any(item.get("origin") == "voice" for item in all_items):
                return Outcome("refused", "Voice content stays on screen and isn't read back.")
            return Outcome("done", "No active nearby discoveries yet.")
        prox_map = getattr(self.window, "_discovery_proximity", {}) or {}
        lines = []
        for item in items[:3]:
            prox = prox_map.get(item["id"])
            prefix = f"{prox['badge']}: " if prox and prox.get("nearby") else ""
            lines.append(f"{prefix}{item['title']}: {item['why_for_you']}")
        return Outcome("done", " ".join(lines)[:MAX_SPOKEN])

    def active_tell_more(self):
        if not self._is_active():
            return None
        all_items = self.window._ordered_discoveries() if hasattr(self.window, "_ordered_discoveries") else []
        items = [item for item in all_items if item.get("origin") != "voice"]
        if not items:
            if any(item.get("origin") == "voice" for item in all_items):
                return Outcome("refused", "Voice cards stay on screen; click Tell me more in the window.")
            return Outcome("refused", "There is no active discovery to expand.")
        top = items[0]
        self.later(lambda did=top["id"]: self.window.engine.engage_discovery(did, "tell_me_more"))
        return Outcome("done", f"Asking for details on {top['title']}.")

    def active_dismiss(self):
        if not self._is_active():
            return None
        all_items = self.window._ordered_discoveries() if hasattr(self.window, "_ordered_discoveries") else []
        items = [item for item in all_items if item.get("origin") != "voice"]
        if not items:
            if any(item.get("origin") == "voice" for item in all_items):
                return Outcome("refused", "Voice cards stay on screen; dismiss them in the window.")
            return Outcome("done", "No active discovery to dismiss.")
        target = next((item for item in items if not item.get("pinned")), None)
        if target is None:
            return Outcome("refused", "All active scout cards are starred. Unstar one first to dismiss it.")
        self.later(lambda did=target["id"]: self.window.engine.engage_discovery(did, "dismissed"))
        return Outcome("done", f"Dismissed {target['title']}.")

    def active_clear_unpinned(self):
        if not self._is_active():
            return None
        items = self.window.engine.all_active_discoveries() if hasattr(self.window.engine, "all_active_discoveries") else (
            self.window.engine.discoveries.active() if self.window.engine.discoveries else []
        )
        unpinned = sum(1 for item in items if not item.get("pinned"))
        if not unpinned:
            return Outcome("done", "No unpinned scout cards to clear.")
        pinned = len(items) - unpinned
        self.later(self.window.engine.clear_unpinned_discoveries)
        keep = f" Keeping {pinned} pinned." if pinned else ""
        return Outcome("done", f"Cleared {unpinned} unpinned scout card{'s' if unpinned != 1 else ''}.{keep}")

    def active_narrative(self):
        if not self._is_active():
            return None
        ribbon = self.window.engine.narrative.context_ribbon_text()
        summary = self.window.engine.narrative.data["activity"].get("summary", "")
        return Outcome("done", f"{ribbon}. {summary}".strip()[:MAX_SPOKEN])

    def active_preset(self, mode):
        if not self._is_active():
            return None
        if not self.window.engine.advanced_mode:
            return Outcome("refused", ADVANCED_MODE_REFUSAL)
        key = mode.strip().lower().replace(" ", "_")
        self.later(lambda k=key: self.window.set_preset(k))
        return Outcome("done", f"Switched research mode to {mode.strip()}.")

    # -- Play mode local helpers & mode switch
    def play_next_up(self):
        if not self._is_play():
            return None
        title = self.window.next_title_var.get().strip()
        detail = self.window.next_detail_var.get().strip()
        fresh = self.window.freshness_var.get().strip()
        parts = [p for p in (title, detail, fresh) if p]
        return Outcome("done", ". ".join(parts)[:MAX_SPOKEN] or "No Next up suggestion is loaded yet.")

    def play_refresh(self):
        if self._is_active():
            self.later(self.window.refresh_snapshot_now)
            return Outcome("done", "Refreshing your local WoW snapshot.")
        if not self._is_play():
            return None
        self.later(self.window.refresh_snapshot)
        return Outcome("done", "Refreshing your local WoW snapshot.")

    def play_popout_quests(self):
        if not self._is_play():
            return None
        self.later(self.window.pop_out_quests)
        return Outcome("done", "Popped out Quests.")

    def play_dock_quests(self):
        if not self._is_play():
            return None
        self.later(self.window.dock_quests)
        return Outcome("done", "Docked Quests.")

    def play_show_quests(self):
        if not self._is_play():
            return None
        if self.window.quests_popout is not None and not self.window.quests_popout.closed:
            self.later(self.window.quests_popout.root.lift)
            return Outcome("done", "Showing Quests window.")
        self.later(self.window.open_quests_drawer)
        return Outcome("done", "Showing Quests.")

    def play_hide_quests(self):
        if not self._is_play():
            return None
        def _hide():
            self.window.close_quests_drawer()
            self.window.close_quests_popout()
        self.later(_hide)
        return Outcome("done", "Hid Quests.")

    def play_target_quest(self, name):
        if not self._is_play():
            return None
        quest = self.window.find_quest_by_name(name)
        if quest is None:
            return Outcome("refused", f"No quest matching {name} is in the current snapshot.")
        self.later(lambda q=quest: self.window.target_quest(q))
        return Outcome("done", f"Targeting {quest['title']}. Ask a question or say a quick question.")

    def play_clear_quest(self):
        if not self._is_play():
            return None
        if not self.window.view.quest_target:
            return Outcome("done", "No quest was targeted.")
        self.later(self.window.clear_quest_target)
        return Outcome("done", "Cleared quest target.")

    def switch_ui_mode(self, mode):
        if not hasattr(self.manager, "ui_mode") or not hasattr(self.manager, "switch_mode"):
            return None
        mode = mode.lower()
        if self.manager.ui_mode == mode:
            return Outcome("done", f"Already in {'Play' if mode == 'play' else 'Dev'} mode.")
        self.later(lambda: self.manager.switch_mode(mode))
        return Outcome("done", f"Switching to {'Play' if mode == 'play' else 'Dev'} mode.")

    # -- cached Battle.net Forever item and auction house lookups (off the UI thread)
    def bnet_item(self, query):
        return Outcome("bnet", "item", query)

    def bnet_market(self, query):
        return Outcome("bnet", "market", query)

    # -- spoken in-game live-test walkthrough (local runtime state only)
    def _live_tests(self):
        from .live_test_guide import LiveTestGuide
        return LiveTestGuide()

    def live_test_next(self):
        return Outcome("done", self._live_tests().next_prompt())

    def live_test_moment(self, word):
        from .live_test_guide import MOMENT_WORDS
        return Outcome("done", self._live_tests().moment(MOMENT_WORDS[word]))

    def live_test_edition(self, first=None, second=None):
        return Outcome("done", self._live_tests().set_edition(first or second))

    def live_test_repeat(self):
        return Outcome("done", self._live_tests().repeat_prompt())

    def live_test_status(self):
        return Outcome("done", self._live_tests().status_spoken())

    def live_test_goto(self, number):
        return Outcome("done", self._live_tests().goto(int(number)))

    def live_test_pass(self, note=None):
        _, spoken = self._live_tests().record("pass", note=note or "")
        return Outcome("done", spoken)

    def live_test_fail(self, note=None):
        _, spoken = self._live_tests().record("fail", note=note or "")
        return Outcome("done", spoken)

    def live_test_skip(self, note=None):
        _, spoken = self._live_tests().record("skipped", note=note or "")
        return Outcome("done", spoken)

    def live_test_reset(self):
        return Outcome("done", self._live_tests().reset())

    # -- general
    def help(self):
        if self._is_active():
            return Outcome("done", ACTIVE_ADVANCED_HELP if self.window.engine.advanced_mode else ACTIVE_BEGINNER_HELP)
        return Outcome("done", HELP)

    def disconnect(self):
        return Outcome("disconnect", "Hands-free voice disconnected.")

    def chat(self, text):
        return Outcome("chat", text=text)

    # -- dialogs
    def _buttons(self, top):
        return [(text_of(w), w) for w in descendants(top)
                if widget_class(w) in {"TButton", "Button"} and visible(w) and text_of(w).strip()]

    def close(self):
        top = self.dialog()
        if top is None:
            return Outcome("refused", "No companion dialog is open.")
        for label, button in self._buttons(top):
            if spoken_label(label) in {"close", "cancel"}:
                self.later(button.invoke)
                return Outcome("done", "Closed.")
        try:
            command = top.protocol("WM_DELETE_WINDOW")
            if command:
                self.later(lambda: top.tk.eval(command))
                return Outcome("done", "Closed.")
        except Exception:
            pass
        return Outcome("refused", "That dialog has no Close button.")

    def press(self, target):
        target = re.sub(r"^pin to play$", "pin card", target)
        target = re.sub(r"^back to play$", "compact", target)
        top = self.dialog()
        candidates = self._buttons(top) if top is not None else []
        view = self.view()
        if view is not None and top is None:
            if self._is_active():
                active_buttons = [
                    view.send_button,
                    self.window.observe_button,
                    self.window.mask_button,
                    self.window.snap_button,
                ]
                save_btn = getattr(self.window, "save_note_btn", None)
                if save_btn is not None:
                    active_buttons.append(save_btn)
                candidates += [(text_of(b), b) for b in active_buttons if visible(b)]
            elif self._is_play():
                play_buttons = [
                    view.send_button,
                    self.window.quests_button,
                    self.window.refresh_snapshot_button,
                    self.window.ask_how_button,
                    self.window.ask_why_button,
                    self.window.target_next_button,
                    self.window.gear_toggle_button,
                    self.window.ask_gear_button,
                    self.window.onb_install_button,
                    self.window.onb_check_button,
                    self.window.onboarding_skip_button,
                    *list(getattr(view, "quick_buttons", ())),
                ]
                candidates += [(text_of(b), b) for b in play_buttons if visible(b)]
            else:
                candidates += [(text_of(b), b) for b in (view.send_button, view.new_chat_button, view.model_button)
                               if visible(b)]
        if not candidates:
            if self._is_active() and top is None and not self.window.engine.advanced_mode:
                adv_btn, _ = best(target, self.window.advanced_only_button_targets())
                if adv_btn is not None:
                    return Outcome("refused", ADVANCED_MODE_REFUSAL)
            return None  # Leave "press ..." to a menu entry of that name, then chat.
        button, close = best(target, candidates)
        if button is None:
            if not close and self._is_active() and top is None and not self.window.engine.advanced_mode:
                adv_btn, _ = best(target, self.window.advanced_only_button_targets())
                if adv_btn is not None:
                    return Outcome("refused", ADVANCED_MODE_REFUSAL)
            return Outcome("refused", "Did you mean " + " or ".join(close) + "?") if close else None
        if (spoken_label(text_of(button)) == 'send once with provider billing settings'
                and target != 'send once with provider billing settings'):
            return Outcome("refused", "Say the full billing action to use extra provider usage, or say keep draft.")
        if self._is_active() and spoken_label(text_of(button)) == "save note":
            if getattr(self.window, "_latest_reply_is_voice_derived", lambda: False)():
                return Outcome("refused", "Replies that used voice aren't saved.")
        if not enabled(button):
            return Outcome("refused", f"{spoken_label(text_of(button)).capitalize()} is unavailable right now.")
        if self._is_active() and (
            (view is not None and button is getattr(view, "send_button", None))
            or button is getattr(self.window, "send_button", None)
        ):
            return self.send()
        self.later(button.invoke)
        return Outcome("done", f"Pressed {spoken_label(text_of(button))}.")

    def _checks(self, top):
        return [(text_of(w), w) for w in descendants(top) if widget_class(w) in {"TCheckbutton", "Checkbutton"}
                and visible(w)]

    def _set_check(self, target, on):
        top = self.dialog()
        if top is not None:
            box, close = best(target, self._checks(top))
            if close:
                return Outcome("refused", "Did you mean " + " or ".join(close) + "?")
            if box is not None:
                state = box.instate(["selected"]) if hasattr(box, "instate") else None
                # A ttk box in the "alternate" state is neither on nor off yet (a not-set addon).
                unset = bool(hasattr(box, "instate") and box.instate(["alternate"]))
                label = spoken_label(text_of(box))
                if state == on and not unset:
                    return Outcome("done", f"{label.capitalize()} is already {'on' if on else 'off'}.")
                if not enabled(box):
                    return Outcome("refused", f"{label.capitalize()} is unavailable right now.")
                box.invoke()
                if unset and not on and box.instate(["selected"]):
                    box.invoke()  # the first press of an unset box turns it on; the second turns it off
                return Outcome("done", f"{label.capitalize()} {'on' if on else 'off'}.")
        return self.menu_command(target, toggle=on)

    def check_on(self, target):
        return self._set_check(target, True)

    def check_off(self, target):
        return self._set_check(target, False)

    def choose(self, target):
        top = self.dialog()
        if top is not None:
            options = []
            private = {}  # spoken value -> what it is called, for values that must not be spoken
            for w in descendants(top):
                kind = widget_class(w)
                if kind in {"TRadiobutton", "Radiobutton"} and visible(w):
                    options.append((text_of(w), ("radio", w, None)))
                elif kind == "TCombobox" and visible(w):
                    values = list(w.cget("values"))
                    options += [(value, ("combo", w, value)) for value in values]
                    noun = private_noun(w)
                    if noun:
                        for value in values:
                            private.setdefault(spoken_label(value), noun)
            choice, close = best(target, options)
            if close:
                nouns = {private[label] for label in close if label in private}
                if nouns:
                    noun = nouns.pop() if len(nouns) == 1 else "entry"
                    return Outcome("refused", f"More than one {noun} matches. Say more of the name.")
                return Outcome("refused", "Did you mean " + " or ".join(close) + "?")
            if choice is not None:
                kind, widget, value = choice
                if not enabled(widget):
                    return Outcome("refused", "That choice is unavailable right now.")
                if kind == "radio":
                    widget.invoke()
                    return Outcome("done", f"Chose {spoken_label(text_of(widget))}.")
                widget.set(value)
                widget.event_generate("<<ComboboxSelected>>")
                noun = private_noun(widget)
                if noun:
                    values = list(widget.cget("values"))
                    position = values.index(value) + 1 if value in values else 0
                    return Outcome("done", f"Chose {noun} {position} of {len(values)}." if position
                                   else f"Chose the {noun}.")
                return Outcome("done", f"Chose {value}.")
        view = self.view()
        if view is None or not hasattr(view, "attachable_sessions"):
            return None
        return self.switch(target)

    def tab(self, target):
        top = self.dialog()
        roots = [top] if top is not None else []
        if self.window.root is not None:
            roots.append(self.window.root)
        for root in roots:
            tabs = []
            for book in (w for w in descendants(root) if widget_class(w) == "TNotebook" and visible(w)):
                tabs += [(book.tab(tab_id, "text"), (book, tab_id)) for tab_id in book.tabs()]
            found, close = best(target, tabs)
            if close:
                return Outcome("refused", "Did you mean " + " or ".join(close) + "?")
            if found is not None:
                found[0].select(found[1])
                return Outcome("done", f"Showing {spoken_label(found[0].tab(found[1], 'text'))}.")
        return None

    def _dialog_object(self, top):
        """The dialog object behind a toplevel, found through its Close button's owner."""
        for owner in dialog_objects():
            if str(getattr(owner, "root", "")) == str(top):
                return owner
        return None

    def _editors(self, top):
        """Named text fields of a discussion dialog, else its visible text boxes and entries."""
        rows = []
        owner = self._dialog_object(top)
        for key, widget in (getattr(owner, "editors", {}) or {}).items():
            rows.append((key, widget))
        if not rows:
            rows = [(str(i), w) for i, w in enumerate(w for w in descendants(top)
                    if widget_class(w) in {"Text", "TEntry", "Entry"} and visible(w) and enabled(w))]
        return rows

    def set_field(self, name, value):
        top = self.dialog()
        if top is None:
            return None
        widget, close = best(name, [row for row in self._editors(top) if not row[0].isdigit()])
        if close:
            return Outcome("refused", "Did you mean " + " or ".join(close) + "?")
        if widget is None:
            return None
        return self._write(widget, value, replace=True, name=name)

    def _write(self, widget, value, *, replace, name="the field"):
        if widget_class(widget) == "Text":
            if str(widget.cget("state")) == "disabled":
                return Outcome("refused", "That field is read-only.")
            if replace:
                widget.delete("1.0", "end")
            current = widget.get("1.0", "end-1c")
            widget.insert("end", (" " if current and not current[-1].isspace() else "") + value)
            widget.event_generate("<<Modified>>")
        else:
            if replace:
                widget.delete(0, "end")
            current = widget.get()
            widget.insert("end", (" " if current and not current[-1].isspace() else "") + value)
        return Outcome("done", f"Typed into {name}.")

    def type(self, value):
        top = self.dialog()
        if top is not None:
            try:
                focus = top.focus_get()
            except Exception:
                focus = None
            target = None
            if focus is not None and str(focus).startswith(str(top)) and widget_class(focus) in {"Text", "TEntry", "Entry"}:
                target = focus
            else:
                rows = self._editors(top)
                target = rows[0][1] if rows else None
            if target is not None:
                return self._write(target, value, replace=False, name="the dialog")
        view = self.view()
        if view is None:
            return Outcome("refused", "There is no draft or dialog field to type into.")
        from .chat import MAX_MESSAGE
        current = view.editor.get("1.0", "end-1c")
        addition = (" " if current and not current[-1].isspace() else "") + value
        if len(current + addition) > MAX_MESSAGE:
            return Outcome("refused", "The draft is full; nothing was added.")
        view.editor.insert("end", addition)
        view.on_change()
        return Outcome("done", "Added to the draft. Say send when it is ready.")

    def send(self):
        top = self.dialog()
        if top is not None:
            for label, button in self._buttons(top):
                if spoken_label(label) == 'send once with provider billing settings':
                    return Outcome("refused", "Choose Keep draft or explicitly name the billing action.")
                if spoken_label(label).startswith("send"):
                    if not enabled(button):
                        return Outcome("refused", "Send is unavailable until the review is prepared.")
                    self.later(button.invoke)
                    return Outcome("done", f"Pressed {spoken_label(label)}.")
            return Outcome("refused", "This dialog has no Send button. Say close to return to the chat.")
        view = self.view()
        if view is None or not view.editor.get("1.0", "end-1c").strip():
            return Outcome("refused", "The draft is empty. Say type and your message first, or just talk.")
        draft = view.editor.get("1.0", "end-1c").strip()
        if self._is_active():
            if not view.send_message(draft, clear_draft=True):
                return Outcome("refused", view.status.get() or "The draft was kept.")
            return Outcome("done", "Draft sent.")
        if self._is_play():
            if view.selected is None and not getattr(view, "active_provider", None):
                return Outcome("refused", "No AI provider detected. Install Codex or Claude Code first.")
            sent = (self.window.send_targeted_composer(draft) if view.quest_target
                    else view.send_message(draft, clear_draft=True))
            if not sent:
                return Outcome("refused", view.status.get() or "The draft was kept.")
            return Outcome("done", "Draft sent.")
        if view.selected is None:
            view.choose_chat()
            return Outcome("refused", "Your draft is here. Say switch to a chat name or new Codex chat, then send.")
        if not view.send_message(draft, clear_draft=True):
            return Outcome("refused", view.status.get() or "The draft was kept.")
        return Outcome("done", "Draft sent.")

    def clear_draft(self):
        view = self.view()
        if view is None:
            return Outcome("refused", "This window has no draft.")
        view.editor.delete("1.0", "end")
        view.on_change()
        return Outcome("done", "Draft cleared.")

    def read_reply(self):
        if self._is_active():
            replies = getattr(self.window, "_reply_messages", None) or []
            flags = getattr(self.window, "_reply_voice_flags", None) or []
            for idx in range(len(replies) - 1, -1, -1):
                txt = str(replies[idx] or "").strip()
                if not txt:
                    continue
                is_voice = bool(flags[idx]) if idx < len(flags) else False
                if is_voice:
                    return Outcome("refused", "Voice content stays on screen and isn't read back.")
                return Outcome("done", txt[:MAX_SPOKEN])
            return Outcome("refused", "There is no reply to read yet.")
        view = self.view()
        messages = view.history_cache.get(view.selection_key, []) if view is not None else []
        reply = next((m.text for m in reversed(messages) if m.role == "assistant" and m.text.strip()), "")
        if not reply:
            return Outcome("refused", "There is no reply to read yet.")
        return Outcome("done", reply.strip()[:MAX_SPOKEN])

    def read(self):
        top = self.dialog()
        if top is not None:
            owner = self._dialog_object(top)
            if (
                getattr(owner, "voice_private", False)
                or getattr(top, "voice_private", False)
                or type(owner).__name__ == "LiveVoiceDialog"
            ):
                return Outcome("refused", "Voice content stays on screen and isn't read back.")
            parts = [str(owner.notice.get())] if owner is not None and hasattr(owner, "notice") else []
            editors = getattr(owner, "editors", {}) or {}
            if editors:
                # Named fields read as "Question: ..."; review JSON is for the screen, not for speech.
                parts += [f"{key.capitalize()}: {box.get('1.0', 'end-1c')}" for key, box in editors.items()
                          if box.get("1.0", "end-1c").strip()]
            else:
                parts += [box.get("1.0", "end-1c") for box in descendants(top) if widget_class(box) == "Text" and visible(box)]
            text = "\n".join(p.strip() for p in parts if p and p.strip())
            return Outcome("done", text[:MAX_SPOKEN] if text else "This dialog has no text to read.")
        view = self.view()
        draft = view.editor.get("1.0", "end-1c").strip() if view is not None else ""
        return Outcome("done", ("The draft says: " + draft)[:MAX_SPOKEN] if draft else "The draft is empty.")

    def compare(self):
        gear = next((owner for owner in dialog_objects() if type(owner).__name__ == "GearDialog"), None)
        if gear is None or getattr(gear, "closed", False):
            return Outcome("refused", "Open Live gear comparison and enable its shortcut first.")
        if not gear.key:
            return Outcome("refused", "Enable the comparison shortcut in the gear comparison panel first.")
        from .chat import ChatError
        try:
            gear.engine.begin()
        except ChatError as error:
            return Outcome("refused", str(error))
        return Outcome("done", "Comparing. Keep the tooltips on screen.")

    # -- chat sessions
    def new_session(self, provider):
        if self._is_active():
            return None
        view = self.view()
        if view is None or not hasattr(view, "start_session"):
            return Outcome("refused", "This window has no chat.")
        if getattr(view, "_picker", None):
            view._picker.create(provider)
        elif not view.start_session(provider):
            return Outcome("refused", "Wait for the current action before starting a chat.")
        return Outcome("done", f"Starting a new {provider.capitalize()} chat.")

    def switch(self, target):
        if self._is_active():
            found = self.window.engine.store.find_by_name(target)
            if found:
                if not self.window.engine.advanced_mode:
                    return Outcome("refused", ADVANCED_MODE_REFUSAL)
                self.later(lambda sid=found["id"]: self.window.engine.switch_session(sid, announce=True))
                return Outcome("done", f"Switching to session {found['name'][:60]}.")
            return None
        view = self.view()
        if view is None or not hasattr(view, "attachable_sessions"):
            return None
        sessions = view.attachable_sessions()
        if not sessions:
            return None
        from collections import Counter
        from .conversation_picker import session_labels
        counts = Counter(spoken_label(s.title) for s in sessions)
        candidates = [(s.title, s) for s in sessions]
        matches = [s for title, s in candidates if spoken_label(title) == target]
        if len(matches) > 1:
            view.choose_chat()
            return Outcome("refused", "More than one chat has that title. Choose one by provider and its identifying details.")
        if len(counts) < len(candidates):
            candidates = [(s.title if counts[spoken_label(s.title)] == 1 else label, s)
                          for label, s in zip(session_labels(sessions), sessions)]
        session, close = best(target, candidates)
        if close:
            return Outcome("refused", "Did you mean " + " or ".join(close) + "?")
        if session is None:
            return None
        view.session_picker.current(view.sessions.index(session))
        view._select_session(session)
        if view._picker:
            view._picker.close()
        return Outcome("done", f"Now talking to {session.title[:60]}.")

    # -- menus and companion commands
    def _menu_rows(self):
        rows = [(label, ("menu", menu, index, kind)) for label, menu, index, kind, _ in
                menu_entries(self.window.options_menu)]
        if self._is_active():
            return rows
        if self._is_play():
            rows += [(label, ("menu", menu, index, kind)) for label, menu, index, kind, _ in
                     menu_entries(self.window.actions_menu)]
            view = self.view()
            if view is not None:
                play_aliases = [
                    ("Journal", view.show_journal_sheet),
                    ("Screen adviser", view.show_screen_adviser),
                    ("Live gear comparison", view.show_live_gear),
                    ("Gear compare", view.show_live_gear),
                    ("Ask about the last fight", view.show_fight_question),
                    ("Fight question", view.show_fight_question),
                    ("Bookmark this moment", view.bookmark_moment),
                    ("Goals and wishlist", view.show_goals),
                ]
                names = {spoken_label(row[0]) for row in rows}
                for title, fn in play_aliases:
                    if spoken_label(title) not in names:
                        rows.append((title, ("play_action", fn, title)))
            return rows
        from .search import TYPES, SETTINGS_ACTIONS
        names = {spoken_label(row[0]) for row in rows}
        for kind, (title, _) in TYPES.items():
            if spoken_label(title) not in names:
                rows.append((title, ("search", "command", kind, "Open " + title)))
        for action, title in SETTINGS_ACTIONS:
            if spoken_label(title) not in names:
                rows.append((title, ("search", "command", action, title)))
        return rows

    def open(self, target):
        return self.menu_command(target)

    def _match_advanced_only_menu(self, target, *, bare=False):
        if not self._is_active() or self.window.engine.advanced_mode:
            return False
        adv_rows = self.window.advanced_only_voice_targets()
        if bare:
            return any(spoken_label(row[0]) == target for row in adv_rows)
        found, close = best(target, adv_rows)
        return found is not None or bool(close)

    def menu_command(self, target, *, toggle=None, bare=False):
        target = re.sub(r"\bpin\b(.*?)\bto play\b", r"pin\1as card", target)
        rows = self._menu_rows()
        if bare:
            # A bare utterance is a command only when it names an entry exactly.
            rows = [row for row in rows if spoken_label(row[0]) == target]
        found, close = best(target, rows)
        if close and not bare:
            return Outcome("refused", "Did you mean " + " or ".join(close) + "?")
        if found is None:
            if self._match_advanced_only_menu(target, bare=bare):
                return Outcome("refused", ADVANCED_MODE_REFUSAL)
            return None
        if found[0] == "play_action":
            if toggle is not None:
                return None
            _, fn, title = found
            self.later(fn)
            return Outcome("done", f"Opening {spoken_label(title)}.")
        if found[0] == "search":
            _, kind, action, title = found
            from .search import open_row
            self.later(lambda: open_row(self.manager, self.window, {"kind": kind, "target": action}))
            return Outcome("done", f"Opening {spoken_label(title)}.")
        _, menu, index, kind = found
        label = spoken_label(menu.entrycget(index, "label"))
        if str(menu.entrycget(index, "state")) == "disabled":
            return Outcome("refused", f"{label.capitalize()} is unavailable right now.")
        if kind == "checkbutton":
            state = checked(menu, index)
            if toggle is None:
                return Outcome("refused", f"Say turn on or turn off {label}.")
            if state == toggle:
                return Outcome("done", f"{label.capitalize()} is already {'on' if toggle else 'off'}.")
            menu.invoke(index)
            return Outcome("done", f"{label.capitalize()} {'on' if toggle else 'off'}.")
        if toggle is not None:
            return None
        self.later(lambda: menu.invoke(index))
        return Outcome("done", f"{label.capitalize()}.")
