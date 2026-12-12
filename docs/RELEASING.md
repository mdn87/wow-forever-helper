# Releasing

For the first launch, follow the step-by-step checklist in [LAUNCH_RUNBOOK.md](LAUNCH_RUNBOOK.md).

WoW Forever Helper ships two things, and each has its own release channel.

| | In-game addon | Desktop companion |
|---|---|---|
| Source | `wow_addon/WoWCompanion` (a `.toc` and a `.lua`) | `wow_helper/`, `packaging/`, `scripts/build_windows.py` |
| Tag | `addon-vX.Y.Z` | `vX.Y.Z` |
| Workflow | `.github/workflows/addon-release.yml` | `.github/workflows/release.yml` |
| Published to | CurseForge and Wago, plus a GitHub release that is never marked "latest" | GitHub Releases, marked "latest" |
| Testers update through | the Wago app or the CurseForge app | **Check for updates…** in the app (first install from the Releases page) |

The desktop companion cannot go on Wago or CurseForge. Those sites host addon zips only and do not accept
executables. The opt-in `WoWCompanionProbe` measuring addon is not published anywhere.

The two tag patterns do not overlap: `release.yml` runs on `v*`, which does not match `addon-v1.2.3`.

## One-time setup (operator)

Do these once, in order. Steps 1 to 4 happen on the two sites and in GitHub; only step 5 changes the repository.

1. **Create the CurseForge project.** In the CurseForge author console, create a World of Warcraft addon
   project named for the addon. Its numeric project ID is shown in the "About Project" box on the project page.
2. **Create the Wago project.** At the Wago Addons developer dashboard (<https://addons.wago.io/developers>),
   create the project. The dashboard lists its project ID, a short string of letters and digits.
3. **Create the two upload tokens.**
   - CurseForge: the packager's guide points to <https://wow.curseforge.com/account/api-tokens>. CurseForge now
     keeps author tools at <https://authors.curseforge.com>; use the API tokens page there if the old address
     does not lead to it.
   - Wago: <https://addons.wago.io/account/apikeys>.
4. **Store the tokens as GitHub Actions secrets** named exactly `CF_API_KEY` and `WAGO_API_TOKEN`. Let `gh` read
   each value from standard input so the token never lands in a command line, shell history, a file or a chat:

   ```bash
   gh secret set CF_API_KEY --app actions --repo mdn87/wow-forever-helper
   gh secret set WAGO_API_TOKEN --app actions --repo mdn87/wow-forever-helper
   ```

   Each command prompts for the value. To pipe it from a password or secret manager instead, put that
   manager's read command in front: `<command that prints the token> | gh secret set CF_API_KEY --app actions --repo mdn87/wow-forever-helper`.
   Never use `--body`, and never put a token in `.env`, the workflow file or an issue.
5. **Put the two project IDs in the toc.** Add these lines to `wow_addon/WoWCompanion/WoWCompanion.toc`, under
   `## Version:`, with the real values from steps 1 and 2:

   ```text
   ## X-Curse-Project-ID: <CurseForge project ID, digits only>
   ## X-Wago-ID: <Wago project ID>
   ```

   The packager reads both fields from the toc to decide where to upload
   (<https://github.com/BigWigsMods/packager#readme>). They are public identifiers, not
   secrets. Do not commit placeholder values: `tests/test_addon_release.py` rejects anything that is not a
   plausible ID. Commit this change before the first `addon-v` tag.

Until a project ID and its token are both present, the workflow skips that site and says so in a notice; the
GitHub release is still created.

## Releasing the addon

1. **Bump the version in three places together.** The workflow refuses a tag that disagrees with any of them.
   - `wow_addon/WoWCompanion/WoWCompanion.toc`: `## Version:`
   - `wow_addon/WoWCompanion/WoWCompanion.lua`: `local ADDON_VERSION = "..."`
   - `wow_helper/check.py`: `ADDON_VERSION = "..."` (and its comment saying what the version adds)

   Update the synthetic fixtures and tests that pin the addon version (search `tests/` for the old version
   string), then run the addon tests:

   ```bash
   python -m pytest -q -p no:cacheprovider tests/test_addon_release.py tests/test_dungeon_journal_addon.py \
     tests/test_display_addon.py tests/test_wpin_addon.py tests/test_quests.py tests/test_check.py tests/test_no_input.py
   ```

   If the release supports a new game patch, update the `## Interface:` line too.
2. **Merge the change to `main`** the usual way.
3. **Tag and push** from an up-to-date `main`. Use an annotated tag, as the packager's guide asks:

   ```bash
   git tag -a addon-v0.5.1 -m "WoW Companion addon 0.5.1"
   git push origin addon-v0.5.1
   ```

   The pre-push leak check runs on the push as usual. Tags must be exactly `addon-vX.Y.Z`; alpha and beta
   suffixes are refused.
4. **Watch the run** with `gh run watch` or on the Actions tab. The workflow:
   1. runs the addon tests above (with `lupa`) on a GitHub-hosted Ubuntu runner, which is free because the
      repository is public;
   2. checks that the tag, the toc, the Lua file and `check.py` carry the same version;
   3. writes `.addon-changelog.md` from the commits that touched `wow_addon/WoWCompanion` since the previous
      `addon-v` tag (the file starts with a period, so the packager never puts it in the zip);
   4. builds the zip with the pinned BigWigsMods packager without uploading, and fails unless the zip holds
      exactly `WoWCompanion/WoWCompanion.lua` and `WoWCompanion/WoWCompanion.toc`;
   5. builds again and uploads to CurseForge and Wago;
   6. attaches the zip to a GitHub release named for the version, with `make_latest` set to false so the
      desktop app's release stays the repository's latest release.

A manual run (`gh workflow run addon-release.yml`, or **Run workflow** on the Actions tab) only builds and
checks the zip and keeps it as a workflow artifact named `WoWCompanion-addon`. It uploads nowhere.

The packager names the zip and the upload after the tag, for example `WoWCompanion-addon-v0.5.1.zip`.

### Game versions

The packager reads game versions from the toc's `## Interface:` line; no `-g` flag and no `_Forever` or
`_Camelot` toc file is needed for a single toc. In packager v2.7.0 (the pinned version), interface numbers
`16xxx` map to its `forever` game type, so `16001` is uploaded as Classic Forever `1.60.1`, and `120001` as
Retail `12.0.1` (`toc_to_type` and `set_build_version` in
<https://github.com/BigWigsMods/packager/blob/v2.7.0/release.sh>). Wago's game data
(<https://addons.wago.io/api/data/game>) lists a `forever` game with patch `1.60.1`, and the packager sends
Classic Forever uploads to CurseForge under its own game version type.

Not yet confirmed: how CurseForge's file page labels the Classic Forever version on the first real upload. If
CurseForge or Wago does not list an exact patch, the packager picks the nearest older one of the same game type
and warns in the log. To publish for Classic Forever only, pass `args: -g forever` to the upload step.

### When the companion installs its bundled addon

The desktop companion also carries a copy of the addon and can install it. A player who gets addon updates from
Wago or CurseForge can therefore hold a newer addon than the companion bundles. The companion's addon install
never replaces a newer installed copy: it compares the `## Version:` lines, skips that game folder and reports
the skip. A suffix such as `-beta` is ignored. An equal, older or unversioned copy, or one whose version does not
read like `1.2.3` (a commit hash or a date, for example), is replaced as before.

## Releasing the desktop companion

1. Bump `version` in `pyproject.toml` and `#define AppVersion` in `packaging/installer.iss` together.
2. Merge to `main`, then tag and push:

   ```bash
   git tag -a v0.1.8 -m "WoW Companion 0.1.8"
   git push origin v0.1.8
   ```

3. `release.yml` builds on Windows, runs the packaging checks and publishes `WoWCompanion-Setup-vX.Y.Z.exe`,
   `WoWCompanion-win64-vX.Y.Z.zip` and `SHA256SUMS.txt` as the repository's latest GitHub release.

Installing a newer setup over an older one upgrades in place: the installer keeps the same `AppId`, and the
player's data under `%LOCALAPPDATA%\WoWForeverHelper` is left alone.

## What testers do

- **Addon:** install WoW Companion once through the Wago app or the CurseForge app, choosing the Classic
  Forever game install. The app then offers each new addon release; no download from GitHub is needed. After an
  update, `/reload` in game or restart the game.
- **Desktop companion:** the first install is still a download: install `WoWCompanion-Setup-vX.Y.Z.exe` from the
  Releases page. Testers on v0.1.7 or earlier also download once, because those versions have no updater. After
  that, **⚙ → Check for updates…** (or `/update`) shows the latest release and its notes. **Download and install**
  downloads that release's setup and `SHA256SUMS.txt`, checks the SHA-256, saves the draft and layout, starts the
  setup silently and closes the companion; the setup reopens it when done. While a reply is still on its way the
  button waits for it and says so. Settings and history are kept. With
  **Check for updates at startup** on (the default), the installed app checks at most once every 12 hours and only
  writes "Update vX.Y.Z is ready" in its notice line; **Skip this version** silences that for one version. No
  update installs without the button press. The silent upgrade and relaunch have not been run end to end yet.
