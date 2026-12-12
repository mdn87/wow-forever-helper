"""Hands-free answers about a frontmost companion dialog: private choices and presses with no button.

Synthetic dialog and names only (character `Testchar`, realms `ExampleRealm` and `OtherRealm`).
"""

from types import SimpleNamespace

import pytest

from wow_helper.voice_commands import Interpreter, private_noun

CHARACTERS = ("Testchar - ExampleRealm", "Testchar - OtherRealm", "Othertest - ExampleRealm")
SETUPS = ("Example raid set", "Copy from Testchar - ExampleRealm", "Copy from Othertest - ExampleRealm")
NAMES = ("testchar", "othertest", "examplerealm", "otherrealm")


@pytest.fixture
def dialog(desktop):
    tk, parent = desktop
    from tkinter import ttk

    top = tk.Toplevel(parent)
    character = ttk.Combobox(top, values=CHARACTERS, state="readonly")
    character.voice_private = "character"
    setup = ttk.Combobox(top, values=SETUPS, state="readonly")
    setup.voice_private = True
    plain = ttk.Combobox(top, values=("Classic Forever", "Retail"), state="readonly")
    for widget in (character, setup, plain):
        widget.pack()
    pressed = []
    ttk.Button(top, text="Review changes", command=lambda: pressed.append("review")).pack()
    top.update()
    picked = []
    character.bind("<<ComboboxSelected>>", lambda _e: picked.append(character.get()))
    manager = SimpleNamespace(windows=[], root=parent)
    window = SimpleNamespace(kind="active_companion", view=None, root=None, display=None,
                             engine=SimpleNamespace(advanced_mode=True))
    interpreter = Interpreter(manager, window)
    interpreter.dialog = lambda: top
    interpreter._menu_rows = lambda: []  # no companion menu in this synthetic stage
    try:
        yield SimpleNamespace(top=top, character=character, setup=setup, plain=plain, interpreter=interpreter,
                              picked=picked, pressed=pressed)
    finally:
        top.destroy()


def no_names(text):
    low = text.casefold()
    return not any(name in low for name in NAMES)


def test_choosing_a_private_value_answers_with_its_position_never_the_name(dialog):
    said = dialog.interpreter.handle("choose testchar otherrealm")
    assert said.kind == "done" and said.detail == "Chose character 2 of 3."
    assert dialog.character.get() == "Testchar - OtherRealm" and dialog.picked == ["Testchar - OtherRealm"]

    said = dialog.interpreter.handle("select copy from othertest examplerealm")
    assert said.kind == "done" and said.detail == "Chose entry 3 of 3."
    assert dialog.setup.get() == "Copy from Othertest - ExampleRealm"
    assert no_names(said.detail)


def test_a_private_near_miss_never_lists_the_names(dialog):
    said = dialog.interpreter.handle("choose testchar")
    assert said.kind == "refused" and no_names(said.detail)
    assert said.detail in ("More than one character matches. Say more of the name.",
                           "More than one entry matches. Say more of the name.")
    assert dialog.character.get() == "" and dialog.setup.get() == ""


def test_a_near_miss_on_one_private_box_names_what_it_holds(dialog):
    dialog.setup.configure(values=("Example set",))
    dialog.top.update()
    said = dialog.interpreter.handle("choose testchar")
    assert said.kind == "refused" and said.detail == "More than one character matches. Say more of the name."


def test_ordinary_choices_still_speak_their_value(dialog):
    said = dialog.interpreter.handle("choose retail")
    assert said.kind == "done" and said.detail == "Chose Retail."
    dialog.plain.configure(values=("Example option one", "Example option two"))
    dialog.top.update()
    said = dialog.interpreter.handle("choose example option")
    assert said.kind == "refused" and said.detail.startswith("Did you mean example option")


def test_private_noun_reads_the_marker():
    assert private_noun(SimpleNamespace()) == ""
    assert private_noun(SimpleNamespace(voice_private=False)) == ""
    assert private_noun(SimpleNamespace(voice_private=True)) == "entry"
    assert private_noun(SimpleNamespace(voice_private=" character ")) == "character"


def test_a_press_with_no_matching_button_in_a_dialog_is_refused_not_sent(dialog):
    said = dialog.interpreter.handle("press apply changes")
    assert said.kind == "refused" and said.detail == "No button named apply changes here."
    said = dialog.interpreter.handle("click the frobnicate button")
    assert said.kind == "refused" and said.detail == "No button named frobnicate here."
    assert dialog.pressed == []
    # A real button is still pressed.
    said = dialog.interpreter.handle("press review changes")
    assert said.kind == "done" and said.detail == "Pressed review changes."


def test_a_press_with_no_dialog_open_still_reaches_the_chat(dialog):
    dialog.interpreter.dialog = lambda: None
    said = dialog.interpreter.handle("press apply changes")
    assert said.kind == "chat" and said.text == "press apply changes"
