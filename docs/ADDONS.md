# Addons

This page describes the addon manager as it is built now. It is tested on synthetic
game folders only and has not yet been checked against a live game client; see
[what was tested](#what-was-tested-and-on-what).

## What it does

**Addons** lists the addons installed for the game edition chosen under **Game edition**
and shows, for one character you pick, which are enabled, disabled or **Not set**. You can
stage changes and write them to that one character's addon list with one reviewed
**Apply changes**, while the game is closed.

It reads two things, and only after you open the window:

- the `.toc` files in each folder under that edition's `Interface/AddOns`. Only the
  `## Key: value` header lines are used: title, version, author, notes, interface
  numbers, required and optional addons, load on demand, and saved-variable names;
- the character folders under `WTF/Account`, and the selected character's `AddOns.txt`,
  the file where the game keeps one `Folder: enabled` or `Folder: disabled` line per
  addon. Another character's `AddOns.txt` is read only when you load **Copy from** that
  character.

It does not install, update, download, edit or delete addons, and it never reads or runs
addon code. It does not touch SavedVariables. It sends no game input, does not reload the
interface, and does not start or close the game. Built-in `Blizzard_*` modules are not
listed and their lines are never changed.

## How to use it

Open **⚙ → Addons…** in the Active Companion window. `/addons` in the message box opens
the same window, and `/addons some words` opens it with that filter. **Ctrl+K** and
hands-free voice ("open addons") reach it too.

- **Character** lists every character folder found for the edition as `Name - Realm`,
  with an account number only when there is more than one account folder. The last
  character you picked is selected next time. These names are shown in this window only.
- The line below shows the edition, whether WoW is closed, running or unknown, and how
  many addons are shown.
- **Filter** matches an addon's title, folder name or author. **Show** narrows the list
  to **All**, **Enabled**, **Disabled**, **Not set** or **Problems**. At most 400 rows
  are drawn; filter to reach the rest.
- Select a row to read its details: folder, version, author, notes, whether it was made
  for this game version, what it requires, optional addons and saved-variable names.
  With no row selected the pane shows counts, including addons that are in the
  character's list but not installed.
- Rows carry short labels: **Pending**, **Not set**, **Companion** (the companion's own
  addon), **No toc file**, **Out of date**, **Needs X (disabled)** and **Missing X**.
  **Problems** lists addons with no `.toc`, addons made for an older game version, and
  addons whose required addon is missing or disabled. A disabled addon appears there
  only for a missing `.toc`.

### Toggling

Tick a box to enable an addon and untick it to disable it. This only stages the change:
the line below the list counts **changes pending** and nothing is written.
**Discard changes** drops everything staged for the selected character. Staged changes
are kept per character while the window is open.

Closing the window with **Close**, Esc or the window's close button while changes are
staged, for any character, first asks **Discard N staged changes?** in the window's own
confirmation. **Discard** drops them and closes; **Keep editing** leaves everything as it
was. Quitting the companion closes the window without asking. Neither writes anything.

### Not set

An addon with no line in the character's list is **Not set**, drawn as a dash. Whether
the game loads such an addon by default is not known, so the companion never calls it
enabled or disabled and never writes a line for it unless the review names it. The first
click on a Not set box stages **enabled**; the next stages **disabled**. Clicking does not
return a box to Not set; **Discard changes** does.

### Review and apply

**Review changes…** checks again that WoW is closed and that the list on disk is still
what was read, then opens **Review addon changes**. It lists the addons to **Enable**,
those **Also enabling** because an addon you enabled requires them (with the addon that
needs each), those to **Disable**, and notes such as a required addon that is not
installed or an enabled addon that needs one you are turning off. Untick
**Enable required addons too** to leave required addons alone; the list is planned again
and the affected addons are noted instead. Optional addons are never added.

**Apply changes** makes one write to the selected character's list. On success the
window says how many changes were applied and to start WoW to load them. A refusal or
failure closes the review and shows a fixed message; the list and game status are read
once more, and the write is not retried. **Cancel** closes the review with nothing
written. If the new list was swapped in but could not be read back to confirm it, the
window says so, and **Undo last apply** is still offered for that write.

By voice, "press apply changes" works only while the review is open, because the button
exists only there.

### Undo

**Undo last apply** puts back the exact bytes saved before the last apply for the
selected character. It is available only while WoW is closed and the list still holds
exactly what that apply wrote; once the game or anything else has changed the file, Undo
is off. The record of the last apply is kept across restarts, one per character, and is
dropped after an Undo.

### Sets

A set is a named group of addon choices kept on this computer.

- **Save as set…** asks for a name (cut to 40 characters; 30 sets at most) and saves the
  selected character's choices, including pending changes: every installed addon that is
  enabled or disabled. Not set addons are left out. Saving under an existing name asks
  you to press **Save set** again to replace it.
- Pick a set under **Setup** and press **Load** to stage the changes that would make the
  selected character match it. Loading replaces what was already staged for that
  character. Addons the set does not name are left alone, and set entries that are not
  installed are counted in the notice and skipped.
- **Delete set** asks for confirmation and removes only the saved set.

A set holds addon folder names with an on or off value, under the name you typed.

### Copy from a character

**Setup** also lists **Copy from** each other character that has an addon list. **Load**
reads that character's list and stages the changes that would give the selected
character the same enabled and disabled choices for installed addons. The other
character's file is only read.

Loading a set or another character's setup writes nothing. It goes through the same
**Review changes…** and **Apply changes**, for the selected character only.

### Sharing the list

**Copy addon list** copies a plain list (title, version, state, and an out-of-date or
no-toc mark) to the clipboard. **Put list in chat draft** adds the same list to your
unsent message, shortened if needed to fit one message. Neither sends anything; the list
reaches an agent only if you send that draft yourself.

### When the window is view only

Boxes, **Review changes…**, **Load** and **Undo last apply** are off when:

- WoW is running from this edition's folder;
- the companion could not confirm that WoW is closed;
- the character has no `AddOns.txt` yet. Log in once and change any addon in game, then
  press **Refresh**.

If no addon folder is found for the edition, the window says so and offers
**WoW setup & addon health…** to choose the game folder.

## The bounds, and why

- **The game must be closed.** The game is understood to rewrite a character's addon
  list when it exits, so a change made while it runs would be lost or half applied. The
  companion looks at the running-process list for the game's executable names and treats
  the game as running when one of them runs from a folder named for this edition. If the
  process list cannot be read, or a game process cannot be identified (for example one
  started with higher rights), the answer is unknown and the write is refused. A game
  started through a short (8.3) folder name, such as `_FOREV~1`, is matched by the full
  folder name; if the full name cannot be worked out, the answer is unknown. A game
  running from another edition's folder does not block. The check runs when the window
  opens, on **Refresh**, when you switch character, on **Review changes…**, and again
  inside every apply and undo.
  It uses a process snapshot and a query-only process handle; no window is enumerated.
- **The file must be what you reviewed.** An apply is refused if the list's content,
  size or timestamp differs from what the review was made from. Refresh and review again.
- **A backup comes first.** The original bytes are saved to the companion's local
  storage and read back before anything is written. If the backup cannot be saved, the
  list is not touched. The newest ten backups per character are kept. Older ones are
  removed only after a write went through; an attempt that fails before the swap removes
  its own backup, so failed attempts never push out the backup behind **Undo last apply**.
- **Only reviewed lines change.** Each reviewed addon's line is rewritten in place with
  its original spelling and line ending; if the list names an addon more than once, each
  of those lines is set. A reviewed addon with no line gets one appended. Every other
  line, including malformed lines and `Blizzard_*` lines, is kept byte for byte. The
  only other change is completing a final line ending when the file lacked one. The
  result is checked against these rules before the write.
- **One attempt.** The new content is written to a temporary file beside the list and
  swapped in once. There is no retry. A failed swap removes the temporary file and leaves
  the list as it was. After the swap the list is read back and compared.
- **Never created, never forced.** A missing list is not created. A read-only list, or one
  whose Windows permissions deny writing, is refused without clearing the attribute or
  changing the permissions; the check opens the file for writing and closes it without
  writing. Undo makes the same check. A list that is a link or junction, or that
  sits outside the edition's `WTF/Account` folder tree, is refused.
- **One character per apply.** Each apply writes one character's list. Sets and
  **Copy from** only stage changes, so there is no write to several characters at once.
- **Names stay local.** Character and realm names appear only in this window's
  **Character** and **Copy from** lists. Choosing those entries by voice answers with a
  position, not a name. Notices, the copied list and the draft
  text carry addon titles, versions, states and counts; a notice may also quote a set
  name. Error messages are fixed text without paths. Nothing here is added to logs,
  feedback reports or agent prompts.

## Where local state is kept

Everything is under an `addons` folder in the companion's local data folder: `.runtime/`
in a repository checkout (ignored by git), the packaged app's per-user data folder, or
the folder named by `WFH_DATA_DIR`.

| What | Holds |
| --- | --- |
| Addon settings (`addons.json`) | The last character picked and, per character, the record of its last apply: each identified by a hashed key, with the backup's file name, a checksum of what was written, and a change count. Saved sets: set name, addon folder names, on or off. |
| Backups (`backups/`, one folder per hashed character key) | Copies of a character's addon list as it was before each apply, named by UTC time and a short checksum. The newest ten per character. |

No account folder name, realm name, character name or path is stored. A set name is
whatever you typed. Staged changes are held in memory only.

## What was tested and on what

- **Automated tests, 2026-12-10, Windows, Python 3.14:**
  `python -m pytest -q -p no:cacheprovider tests/test_addons.py tests/test_game_process.py tests/test_addons_ui.py tests/test_no_input.py`
  gave 209 passed, 4 skipped. All of them run over synthetic installs built in temporary
  folders (account `000000000`, realm `ExampleRealm`, character `Testchar`), a
  hand-written fixture `.toc`, and injected process rows. Window tests run on the
  isolated, non-visible test desktop. Two Windows-only tests call the real process list,
  read-only. Two more Windows-only tests use a temporary folder: one expands a real short
  folder name, and one denies writing to a synthetic list with `icacls` and checks that
  apply and undo refuse it.
- **Skipped there:** four cases that need real symbolic links (a linked `.toc`, a linked
  addon folder, and a linked addon list for reading and for applying). That session could
  not create symbolic links, so those refusals were exercised only through simulated
  links and directory junctions.
- **Covered by those tests:** header parsing, `.toc` choice, the three states, planning
  with required addons, byte-for-byte rendering, every refusal on the write path (game
  running or unknown, changed file, missing file, read-only file, failed backup, failed
  swap, link, path outside the account tree, write-deny permissions), backup trimming
  and that failed attempts leave the backup behind Undo in place, undo and its own
  read-only and read-back checks, Undo after a write that could not be confirmed, the
  short-name game check, the question before closing with staged changes, that another
  character's list is read only on **Copy from** Load, sets, copy from a character, the absence of names and paths in messages and saved state, and the window
  at its minimum size in both themes.
- **Not run:** the suite on Python 3.11, the version CI uses, and on Linux.
- **Not yet checked against a live game client:** that the client accepts a list written
  this way; that it rewrites the list on exit; that it reads the `_Forever` `.toc`
  suffix the companion prefers; and how the window behaves beside a running game. The
  interface number `16001` used for the out-of-date label was confirmed separately on
  2026-10-10 (see [quest companion](QUESTS.md)).
- **Unknown:** whether an addon with no line in the list loads by default. That is why
  it is labelled **Not set**.
