# Launch runbook (operator)

The operator's steps to ship the addon manager, Dungeon Journal and self-updating release to testers. Work top to
bottom and tick each box; each step says what "done" looks like. Details live in [RELEASING.md](RELEASING.md) and
[DUNGEON_JOURNAL.md](DUNGEON_JOURNAL.md). Run commands from the repository root on the Windows machine with the game.

Never paste a token into chat, an issue, a file or a command line. Project IDs are public; tokens are secret.

## 1. Merge the pull request

- [ ] Open [pull request 53](https://github.com/mdn87/wow-forever-helper/pull/53) and wait for CI to pass.
- [ ] Read the three new dated bullets in `AGENTS.md` (Addon management, Dungeon Journal reading, App updates).
      They are the product rules these features run under. Ask for wording changes before merging if any is wrong.
- [ ] Merge it, then update your local checkout:

  ```powershell
  git checkout main
  git pull
  .venv\Scripts\python.exe -m pip install -e ".[chat]"
  ```

  The last command refreshes the package version the build checks. **Done:** `main` has both commits.

## 2. Check it in game (about 20 minutes)

Do this before testers get it. It is the only proof that `/wdj` works on Classic Forever.

- [ ] Start the companion from the checkout: `.venv\Scripts\python.exe -m wow_helper chat`.
- [ ] **⚙ → WoW setup & addon health… → Install addon** (installs addon 0.5.0). Start the game and enable it.
- [ ] Follow "Manual in-game check (operator)" in [DUNGEON_JOURNAL.md](DUNGEON_JOURNAL.md), steps 1 to 8: `/wdj`,
      `/reload`, `check-snapshot`, then the Dungeon journal window, `/dungeon`, `/boss` and an agent question.
- [ ] Compare the result with that section's outcome table.
  - **Done:** "saved: N dungeons and raids, M bosses", with abilities and loot above 0.
  - **Stop and report** (the chat lines and the `dungeon_journal` check line, never file paths) if you see
    "Could not put back every journal setting", "Stopped (an error)", or a changed difficulty or loot filter.
  - A "no Dungeon Journal for addons" or "turned off" result is not a blocker: the rest still ships, and the agent
    uses the web instead.
- [ ] Write the date, client build and counts into the "Result" line of that section.
- [ ] Addon toggling: quit the game, open **⚙ → Addons…**, toggle one harmless addon, **Review changes… →
      Apply changes**, start the game and confirm it at character select. Then quit, **Undo last apply**, and
      confirm it is back. **Done:** both changes show in the game's AddOns list.

## 3. Set up Wago and CurseForge (once)

Full detail: "One-time setup (operator)" in [RELEASING.md](RELEASING.md).

- [ ] Create the CurseForge project (World of Warcraft addon). Copy its numeric project ID.
- [ ] Create the Wago project at <https://addons.wago.io/developers>. Copy its project ID.
- [ ] Create an upload token on each site (CurseForge author API tokens page; <https://addons.wago.io/account/apikeys>).
- [ ] Store each token as a GitHub secret. Each command prompts for the value; type or paste it there only:

  ```powershell
  gh secret set CF_API_KEY --app actions --repo mdn87/wow-forever-helper
  ```

  ```powershell
  gh secret set WAGO_API_TOKEN --app actions --repo mdn87/wow-forever-helper
  ```

  **Done:** `gh secret list --repo mdn87/wow-forever-helper` shows both names.
- [ ] Add the two IDs to `wow_addon/WoWCompanion/WoWCompanion.toc`, under `## Version:`, with the real values:

  ```text
  ## X-Curse-Project-ID: 123456
  ## X-Wago-ID: AbCd1234
  ```

  Then run the release check and commit to `main` (through a pull request if you prefer):

  ```powershell
  .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_addon_release.py
  ```

  **Done:** the test passes and the toc change is on `main`.

## 4. Release the desktop app (v0.1.8)

This is the first release with the updater, so testers install it by hand once.

- [ ] Set the version to `0.1.8` in `pyproject.toml` (`version = "0.1.8"`) and `packaging/installer.iss`
      (`#define AppVersion "0.1.8"`). Commit to `main`.
- [ ] Tag and push:

  ```powershell
  git tag -a v0.1.8 -m "WoW Companion 0.1.8"
  ```

  ```powershell
  git push origin v0.1.8
  ```

- [ ] Watch the build: `gh run watch` (or the Actions tab). **Done:** the v0.1.8 release shows
      `WoWCompanion-Setup-v0.1.8.exe`, the zip and `SHA256SUMS.txt`, and is marked Latest.

## 5. Release the addon (addon-v0.5.0)

- [ ] Confirm the addon version is `0.5.0` in all three places: the toc `## Version:`, `ADDON_VERSION` in
      `WoWCompanion.lua`, and `ADDON_VERSION` in `wow_helper/check.py`. It is, as merged.
- [ ] Tag and push:

  ```powershell
  git tag -a addon-v0.5.0 -m "WoW Companion addon 0.5.0"
  ```

  ```powershell
  git push origin addon-v0.5.0
  ```

- [ ] Watch the run: `gh run watch`. **Done:** the log shows uploads to both sites with no "skipped" notice, the
      addon appears on both project pages for Classic Forever, and an `addon-v0.5.0` GitHub release exists that is
      **not** marked Latest (v0.1.8 must stay Latest, because the app's updater reads it).
- [ ] If CurseForge labels the game version wrongly, see "Game versions" in [RELEASING.md](RELEASING.md).

## 6. Tell testers

Send them this, in your own words:

1. Install **WoW Companion 0.1.8** from the latest release on
   <https://github.com/mdn87/wow-forever-helper/releases> (one last manual download).
2. Install the **WoW Companion** addon through the Wago app or the CurseForge app, for the Classic Forever install.
   It updates itself from then on.
3. In game: `/reload` once. For the Dungeon Journal, type `/wdj`, wait for "saved", then `/reload`.
4. From now on, app updates arrive in the companion: **⚙ → Check for updates…** (or `/update`), then **Download and
   install**. It also says "Update vX.Y.Z is ready" on its own at most twice a day.

## 7. Prove the updater (on the next app release)

The silent upgrade has not been run for real yet. On the next app release (v0.1.9):

- [ ] On a machine running the installed v0.1.8, open **⚙ → Check for updates…**. **Done:** it offers v0.1.9 with
      its notes.
- [ ] Press **Download and install**. **Done:** the companion closes, the installer runs without questions, the
      companion reopens as v0.1.9, and your draft, layout and chat history are still there.
- [ ] If it does not reopen, or the installer complains that files are in use, report it before telling testers to
      rely on in-app updates.

## Every later release

- **Addon:** bump the version in the three places, merge, tag `addon-vX.Y.Z`, push the tag. Testers' Wago or
  CurseForge app picks it up.
- **App:** bump `pyproject.toml` and `installer.iss`, merge, tag `vX.Y.Z`, push the tag. Testers press **Download and
  install** when the companion says an update is ready.
