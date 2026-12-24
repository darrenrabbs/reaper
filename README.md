# mac-reaper

A disk and memory watchdog for macOS, with a SwiftBar menu. Version 2 is one bash script.
Version 3, now in preview, is a Python rewrite that also shows where your disk space goes,
what inside each app is using memory, and asks you about space you could free before you
run out. See [3.0 preview](#30-preview-python) below, or install it with Homebrew:

```
brew install python
brew install darrenrabbs/reaper/mac-reaper
mac-reaper setup
```

It was written for an 8 GB Mac that kept filling its disk: memory ran out, macOS wrote
many gigabytes of swap, the disk hit zero and the machine froze. The reaper clears
regenerable caches before that happens and warns when swap is climbing.

## What it does

A background check runs every 10 minutes (a launchd agent). On each run it:

1. Measures free disk and swap.
2. Works out what could be cleared and sorts each item into one of two groups:
   - **Safe**: caches whose app is not open, Xcode build data while Xcode is closed,
     the npm cache, dangling Docker images, old Homebrew downloads.
   - **Needs your OK**: caches of apps that are open right now, Gradle and Maven
     caches, `~/.cache`, the Docker build cache, Trash items older than 30 days.
3. If free disk is below `WARN_FREE_GB` (10 GB), clears the safe group, then shows a
   dialog listing the rest and waits for "Clear all" or "Not now".
4. Warns about memory when macOS reports memory pressure and swap is above
   `SWAP_WARN_MB` (4 GB), when swap grows quickly between two checks, or when swap
   passes `SWAP_CRIT_MB` (10 GB). The warning names the apps using the most memory,
   measured the way Activity Monitor does. Swap left on disk after a busy spell does
   not count as pressure.

It never quits an app unless you pick Quit in the menu, and never touches documents, logs
or crash reports.

## Menu bar

With [SwiftBar](https://github.com/swiftbar/SwiftBar) installed, a scythe icon shows
the disk percentage. The dropdown shows free space, swap and the biggest memory users,
how much was cleared (today, 7 days, all time), every item that could be cleared with
its size, and a full HTML report. Items can be cleared one at a time from the menu.

Click an app in the memory list to quit it, so the fix for a memory warning is in the
same menu. Ordinary apps end in "quit…"; system processes are listed but can't be
clicked. A dialog offers Quit, which closes the app the normal way so it can ask about
unsaved work, Force quit, which stops it at once and asks once more first, or Not now.
The first time, macOS asks whether SwiftBar may control that app; allow it.

Warnings can be snoozed from the menu for 1, 4 or 24 hours. Critical warnings still come
through, and safe clean-ups still run. The report also lists large things the reaper
leaves alone (virtual machine disks, simulators, model downloads), so nothing hides.

## Install

```
brew install --cask swiftbar      # optional, for the menu bar icon
open -a SwiftBar                  # choose a plugin folder when asked
bash mac-reaper.sh --install
```

`--install` copies the script to `~/.mac-reaper/`, schedules the background check and
adds a three-line launcher to the SwiftBar plugin folder. If SwiftBar isn't running, it
starts it; turn on Launch at Login in SwiftBar's settings to keep the icon after a
restart. Run `--install` again after editing the script to deploy the new version.

## Commands

| Command | What it does |
|---|---|
| `--install` | Schedule the background check and add the SwiftBar plugin |
| `--install-plugin [folder]` | Add or refresh only the SwiftBar plugin |
| `--uninstall` | Remove the schedule and the plugin |
| `--status` | Disk, swap, what was cleared, what could be |
| `--report` | Build the HTML report and open it |
| `--dry-run` | Show what a clean-up would do, delete nothing |
| `--force` | Run a clean-up now, whatever the free space is |
| `--scan` | Refresh the list of what could be cleared |
| `--clean-safe` | Clear every safe item now |
| `--approve <item> [--yes]` | Clear one item; asks first if it needs an OK |
| `--approve-all [--yes]` | Clear everything that needs an OK, after one dialog |
| `--snooze <minutes>` | Silence warnings for that long; `0` resumes |
| `--app <App.app path>` | The dialog the menu shows: Quit, Force quit or Not now |
| `--quit-app <App.app path>` | Ask an app to quit the normal way, after a confirmation |
| `--kill-app <App.app path>` | Force quit an app, after a confirmation |

## Settings

Edit `~/.mac-reaper/config` (created on install). The main ones:

| Setting | Default | Meaning |
|---|---|---|
| `WARN_FREE_GB` | 10 | Act when free disk drops below this |
| `CRIT_FREE_GB` | 5 | Urgent warning below this |
| `WARN_USED_PCT` | 0 | Also act when the disk is this % full; 0 = off |
| `SWAP_WARN_MB` | 4096 | Notify when swap in use passes this |
| `SWAP_CRIT_MB` | 10240 | Urgent notification past this |
| `SWAP_RISE_MB` | 1024 | Also warn when swap grows this much between two checks |
| `AUTO_STOP_COLIMA` | 0 | 1 = run `colima stop` at `SWAP_CRIT_MB` |
| `TRASH_MAX_AGE_DAYS` | 30 | Offer Trash items older than this; 0 = never |
| `KEEP_CACHES` | empty | Folders in `~/Library/Caches` to keep, colon-separated |
| `ASK_MIN_MB` | 200 | Only ask for an OK when at least this much is at stake |

## Files

Everything lives in `~/.mac-reaper/`:

- `mac-reaper.sh`: the installed script
- `config`: settings
- `reaper.log`: what each run did
- `history.tsv`: every deletion (when, how, KB freed, item)
- `candidates.tsv`, `caches.tsv`: the latest scan
- `memory.tsv`: memory by app at the last check
- `large.tsv`: large items it leaves alone
- `report.html`: the latest report

## Notes

- Written for the bash 3.2 that macOS ships; no dependencies beyond macOS tools.
- SwiftBar runs the script directly when you click a menu item, so it must stay
  executable. `--install` sets this. If clicks stop doing anything, run
  `chmod 755 ~/.mac-reaper/mac-reaper.sh`. Every click is recorded in the log as a
  "menu action" line, so a click that fails still leaves a trace.
- The Trash is only reachable if `/bin/bash` has Full Disk Access; otherwise it is skipped.
- The schedule is the launchd agent `local.mac-reaper` in `~/Library/LaunchAgents/`.

## 3.0 preview (Python)

Version 3 is a rewrite in Python, on the `python` branch. It is aimed at developers' Macs,
where most of the space goes to build output, dependencies, simulators, editor extensions
and downloaded models, and most of the memory goes to editors, browsers and virtual
machines. It needs Python 3.12 or later from Homebrew (`brew install python`); the
`/usr/bin/python3` that comes with Xcode is 3.9 and too old. It uses only the standard
library and reads and writes the same `~/.mac-reaper` files as version 2, which still runs
the background check, the report and the installer while the rest is ported.

### What's new

The menu bar shows disk and memory side by side, each with its own icon, and turns orange
or red when either runs low. Each has a submenu.

**Disk**

- *Free up space…*: one list of everything that can go, biggest first, with the safe items
  already ticked. Press Enter to delete the ticked ones. Anything that needs a reinstall or
  loses data asks once more.
- *Clear now*: the routine clean-up from version 2, split into "Needs your OK" and "Safe to clear".
- *Find more space*: a scan for big things the routine clean-up leaves alone, in three groups:
  - **Safe to delete** (green): comes back by itself. Build output in your projects
    (`.build`, `DerivedData`, `cdk.out`, `.next`, `build-*` and more, skipping anything git
    tracks and any release archive), tool caches (uv, Gradle, Maven, Cargo, Go, pnpm, Bun,
    pre-commit, DerivedData, preview simulators), VS Code's and Cursor's own caches while
    they're closed, old versions of editor extensions, Claude Code and JetBrains or Android
    Studio settings, old iOS device support files.
  - **Check first** (orange): needs a reinstall or a download, or loses data.
    `node_modules` and `.venv` in projects idle for two weeks, `_to_delete` folders,
    iOS simulators, unused simulator runtimes, colima, Ollama models, editor extensions
    that haven't run since the oldest log the editor keeps, and the editor's saved state for
    project folders that no longer exist.
  - **Your call**: shown in Finder with advice. Large old files (found with Spotlight),
    apps not opened for 90 days, all editor extensions, Hugging Face and LM Studio models,
    pyenv and nvm versions, Android SDKs, Docker Desktop data, iPhone backups and Claude's
    app data.

  Every deletion asks first and checks the folder again just before deleting it. Items that
  grew since the previous scan say by how much.
- *Where the space goes*: how much macOS, your files, swap and Time Machine snapshots take,
  from APFS, then your biggest folders three levels deep with what grew in the last week.
- When free space falls by 1 GB or more in an hour, the Disk line says so and the submenu
  says whether swap is the cause. Swap files live on the disk, so a memory problem often
  shows up as a disk problem first.

**Memory**

- Apps using the most memory, with helpers and the background processes they started added
  in. Each app opens a submenu showing what inside it uses the memory, for example an
  editor's extension host and each language server by extension name.
- Everything running in the iOS Simulator counts as one entry with "shut down…", and a
  virtual machine is named after colima, Docker Desktop or the app that started it.
- Programs started from a terminal hours ago and still holding memory, such as a dev
  server, with the project they run in and "stop…".
- "Restart recommended" when swap has stayed high for hours on a Mac that hasn't
  restarted in a day.

**The watcher**

A second background job, every 30 minutes. It reads free space, which costs nothing, and
scans for space you could free when the last scan is more than two hours old or the disk is
low. When the disk is low, or something grew by 1 GB or more since the last scan, it shows
what grew and offers *Review…*, which opens the Free up space list. It asks at most once an
hour and stays quiet while warnings are snoozed.

**Activity**

What Mac Reaper did lately, in plain words: scans, deletions, warnings, questions and
anything it left alone and why. Repeats fold into one line with a count, and memory
warnings name the app using the most. Click a line to read it in full. The first two lines
show when the background check and the watcher last ran; click either to run it now.

While it deletes something or waits for an app to quit, the menu bar shows a bin and the top
of the menu says what it's doing; while it scans, an hourglass.

**Keeping the schedule**

launchd's timers pause while the Mac sleeps, and on some Macs a job stops firing after its
first run. The menu redraws every minute while the Mac is awake, so it starts the background
check or the watcher when either is more than two intervals late, and schedules the
background check again if macOS has dropped it. Activity says when it had to.

**Copies that share data**

On APFS a copy can be a clone that shares its data with the original, so `du` counts it in
full but deleting it frees almost nothing. Mac Reaper asks macOS how much of each folder is
its own, sizes suggestions by that, and marks folders in Where the space goes that are mostly
shared. After a delete it reports what the disk actually gained, not what was counted.

### How it finds things

It asks macOS and the tools rather than walking the disk wherever it can: APFS for volume
sizes, Spotlight for file sizes and when files and apps were last opened, `xcrun simctl`
for simulator runtimes, `ollama list` for models, the editors' own logs for which
extensions ran, `ps` and `top` for the process tree and memory footprint, and `lsof` for
the folder a program was started in. One `du` pass per root covers the rest.

### Install

```
brew install python
brew install --cask swiftbar
open -a SwiftBar
brew install darrenrabbs/reaper/mac-reaper
mac-reaper setup
```

Choose a plugin folder when SwiftBar first opens. `mac-reaper setup` installs the
background check and the watcher, builds `~/.mac-reaper/mac-reaper.pyz` and adds the menu to
SwiftBar. It also installs Homebrew's Python if you don't have it. To update:

```
brew upgrade mac-reaper
mac-reaper setup
```

`mac-reaper --uninstall` removes the background jobs and the menu and keeps your settings
and history. Without Homebrew, download `mac-reaper.pyz` and `mac-reaper.1m.sh` from the
[latest release](https://github.com/darrenrabbs/reaper/releases), put the `.pyz` in
`~/.mac-reaper` and the `.sh` in your SwiftBar plugin folder. The menu uses version 2 when
the `.pyz` or Python 3.12+ is missing, so removing the `.pyz` goes back.

### Commands

The Python version takes the same commands as version 2, handing the ones it hasn't ported
yet to `~/.mac-reaper/mac-reaper.sh`. New ones:

| Command | What it does |
|---|---|
| `--find-space` | Scan for more space and map where it goes |
| `--pick` | The Free up space list: tick, press Enter, deleted |
| `--free <id>` | Act on one suggestion, after asking |
| `--watch` | Run the watcher once now |
| `--install-watch`, `--uninstall-watch` | Switch the watcher on or off |
| `--event <time>` | Show one Activity line in full |
| `--own-size <path>...` | How much deleting each path would really free, next to what `du` counts |
| `--restart` | Show macOS's Restart dialog, to get back the disk space swap uses |
| `--shutdown-simulators` | Shut down the iOS simulators, after asking |
| `--stop-process <pid> <started>` | Stop a program left running from a terminal, after asking |

New settings in `~/.mac-reaper/config`:

| Setting | Default | Meaning |
|---|---|---|
| `MENU_TITLE` | both | Menu bar text: `both`, `disk`, `memory` or `icon` |
| `PROJECT_DIRS` | `~/Developer:~/Projects:~/git_repos:~/code:~/src` | Where to look for build output; missing folders are skipped |
| `BUILD_IDLE_DAYS` | 2 | Suggest build output not rebuilt for this long |
| `DEPS_IDLE_DAYS` | 14 | Suggest `node_modules` and `.venv` in projects idle this long |
| `LARGE_FILE_MB` | 500 | Large files are at least this big … |
| `LARGE_FILE_DAYS` | 30 | … and not opened or changed for this long |
| `APP_IDLE_DAYS` | 90 | Suggest apps not opened for this long |
| `RUNTIME_IDLE_DAYS` | 30 | Suggest simulator runtimes not used for this long |
| `DEV_PROCESS_HOURS` | 2 | Offer to stop terminal programs running longer than this |
| `SUGGEST_MIN_MB` | 100 | Leave out suggestions smaller than this |
| `WATCH_EVERY_MIN` | 30 | How often the watcher runs (applied by `--install-watch`) |
| `WATCH_SCAN_HOURS` | 2 | The watcher scans when the last scan is older than this |
| `WATCH_GROWTH_GB` | 1 | The watcher asks when something grew this much |

New files in `~/.mac-reaper`: `suggestions.json` (the last scan), `diskmap.json` (where
the space goes, and a baseline about a week old), `apps.json` (memory by app, refreshed
at most every five minutes) and `disk.tsv` (free space and swap every ten
minutes, kept for a week). The watcher's schedule is `local.mac-reaper.watch` in
`~/Library/LaunchAgents/`.

### Develop

```
/opt/homebrew/bin/python3 -m unittest discover -s tests
/opt/homebrew/bin/python3 reaper.py --menu
/opt/homebrew/bin/python3 tools/build_pyz.py
```

The last line builds `dist/mac-reaper.pyz`, a single file that runs the package.
