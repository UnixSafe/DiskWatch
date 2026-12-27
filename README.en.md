<div align="center">

<img src="docs/icon.png" alt="DiskWatch" width="112">

# DiskWatch

<sub>[Français](README.md) · **English**</sub>

**Disk space monitoring — macOS menu bar, Linux service.**

<sub>Tracks what AI agents leave behind — builds, caches, virtual environments,
temporary directories — and alerts you the moment a folder starts swelling.</sub>

[![macOS 14+](https://img.shields.io/badge/macOS-14%2B-000000?logo=apple&logoColor=white)](https://www.apple.com/macos/)
[![Linux](https://img.shields.io/badge/Linux-systemd-FCC624?logo=linux&logoColor=black)](linux/)
[![Swift 6](https://img.shields.io/badge/Swift-6-F05138?logo=swift&logoColor=white)](https://swift.org)
[![No dependencies](https://img.shields.io/badge/dependencies-none-2ea44f)](#architecture)
[![MIT licence](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

<img src="docs/motion.gif" alt="DiskWatch in motion" width="680">

<sub>Animated illustration. Screenshots of the real interface are further down.</sub>

</div>

---

A disk almost never fills up all at once. It fills up through a forgotten build
directory, a cache that never purges, one more Docker image. By the time macOS
warns you, it is too late to find out **who** took the space.

## Why now

Since AI agents started writing code on our machines, this has changed scale.

An agent session installs dependencies, compiles, caches, creates a virtual
environment, launches a test browser, opens a temporary directory — then ends.
What it left behind stays. The artefacts are usually gitignored, so `git status`
never shows them. They are scattered across `~/.cache`, `/var/folders`,
`node_modules`, `.venv`, `target`, `dist`. And nobody decided to create them: no
single file looks guilty, yet the disk melts away.

A few readings taken on the development machine, a workstation where several
agents run in parallel:

| Finding | Measurement |
|---|---|
| Accumulated build directories | **93.4 GB** across 26,007 folders |
| Broken virtual environments, whose project had been moved | 8, for **8.6 GB** |
| Browser code-signing clones left by a test suite | **1,715** clones, **3.3 million inodes** |
| Temporary working directories never cleaned up | **14 GB** under `/var/folders` |
| Tool and model caches | **23.9 GB** under `~/.cache` |

The code-signing clones deserve a word, because they illustrate the problem
well: a Playwright config with `channel: 'chrome'` launched the installed Chrome
instead of the bundled Chromium. macOS makes an APFS clone of the bundle on
every launch and never cleans it up. Two days of testing produced 1,715 clones —
30 % of the volume's inodes, and a general slowdown of every disk analysis tool.
No conventional cleaner looks there.

DiskWatch starts by **tracing**: it samples free space every five minutes,
measures the folders you point it at, and warns you the moment one of them
grows — not three weeks later. What goes is your call, except for a short list of
leftovers that regenerate on their own: since 2.2 it [cleans those up](#cleanup)
itself, carefully.

---

Written in Swift with **no external dependencies**: AppKit, SwiftUI, Swift
Charts and `du`. 3,488 lines, a **1.4 MB** binary.

> **A note on language.** The interface is in French. The code and this README
> are the only parts available in English for now. If you would use an English
> UI, open an issue — localisation is a small, well-scoped change.

## Installation

### Disk image

Download the `.dmg` from the [latest
release](https://github.com/UnixSafe/DiskWatch/releases/latest), then drag
DiskWatch into Applications.

<div align="center">
<img src="docs/install.png" alt="Drag-and-drop installation" width="430">
</div>

**macOS will block the app on first launch**: it is ad-hoc signed, with no
Developer ID certificate. **Right-click DiskWatch.app ▸ Open**, then **Open** in
the dialog. Once is enough.

If the message says the app is "damaged", that is the quarantine attribute:

```bash
xattr -dr com.apple.quarantine /Applications/DiskWatch.app
```

### From source

```bash
git clone https://github.com/UnixSafe/DiskWatch.git
cd DiskWatch
./build.sh                 # installs into ~/Applications
open ~/Applications/DiskWatch.app
```

`./build.sh /Applications` to install elsewhere, `./make-dmg.sh` to build the
disk image. Requires macOS 14 or later and the Xcode command line tools for
`swiftc`.

### Linux

The [`linux/`](linux/) folder holds a Python 3 port with no dependencies: a
systemd user service and a `diskwatch` command. Same samples, same four alerts
(through `notify-send`), same cleanup rules and safeguards — open files are read
from `/proc` instead of `lsof`.

On **GNOME**, an extension adds DiskWatch to the top bar: a mini gauge and free
space, a badge counting active AI agents, and a **graphical drop-down menu** —
capacity ring, 24 h / 7 d / 30 d chart with agent sessions as bands, deltas,
agents grouped by project, folders, cleanup. GNOME loads new extensions at login:
log out once after installing.

<div align="center">
<img src="docs/linux-menu.png" alt="DiskWatch menu in the GNOME top bar" width="400">
</div>

On other desktops (KDE…), a StatusNotifierItem icon offers a text menu.

The menu's “monitor” button, or `diskwatch panel`, opens the full-screen
**dashboard**: free space and six indicators (trend, 1 h / 24 h / 7 d deltas,
active agents, last cleanup), a large 6 h to 30 day chart with hover readout and
agent sessions as bands, active agents, folders, finished sessions, cleanup
preview and run. GTK 4 and libadwaita.

<div align="center">
<img src="docs/linux-panel.png" alt="DiskWatch dashboard on Linux" width="900">
</div>

```bash
./linux/install.sh          # ~/.local/bin/diskwatch + diskwatch.service
diskwatch status            # volume, trend, active agents, folders
diskwatch agents            # AI agent sessions, active and finished
diskwatch clean --dry-run   # cleanup preview
diskwatch scan              # measure watched folders now
```

It adds **AI agent tracking**: every 30 s it spots Claude Code, Codex, Gemini
CLI, Aider, OpenCode, Cursor Agent, Goose… sessions (`agentSignatures`, editable),
records their working directory, measures it at start and end, and follows the
volume's free space during the session. A session that grew its project, or ate
the disk, by more than `agentGrowthGo` (2 GB by default) triggers a notification;
a rapid drop names the agents running at the time. Free space consumed is
volume-wide: with several agents in parallel, it is shared between them.

Settings in `~/.config/diskwatch/config.json` (reloaded live), data in
`~/.local/share/diskwatch/` (`agents.jsonl` on top of the macOS files).
`./linux/install.sh --uninstall` removes the service and the command.

## The panel

<div align="center">
<img src="docs/panel.png" alt="DiskWatch main panel" width="430">
</div>

Left-click the menu bar icon:

- **capacity ring** and free space, with the usage ratio;
- **projected exhaustion** — "saturation dans 20 j à ce rythme", *full in 20
  days at this rate* — shown only when the slope is clearly negative, and never
  beyond a year;
- **chart** over 24 hours, 7 days or 30 days, plus a GB/h trend smoothed over
  3 hours;
- **deltas** at 1 hour, 24 hours and 7 days;
- **watched folders**, fastest-growing first then largest, each with its size,
  its delta and a proportion rule;
- **report copied** as plain text to the clipboard.

Right-click: context menu with settings, report, scan now, clean now, quit.

The same panel in motion, then the settings — these are actual screen captures
of the application:

<div align="center">
<img src="docs/demo.gif" alt="DiskWatch screen captures" width="420">
</div>

The 30-day view shows what 24 hours cannot — here a slow drift, then a big
cleanup:

<div align="center">
<img src="docs/panel-30j.png" alt="30-day view" width="430">
</div>

## The four alerts

| Alert | Trigger | Repeat guard |
|---|---|---|
| Low space | crossing a threshold, 60 / 30 / 15 / 7 GB by default | once per threshold, rearmed if space climbs 8 % above it |
| Rapid drop | losing ≥ 5 GB in 1 hour | 30 min, and triggers a folder scan |
| Steady decline | losing ≥ 25 GB over 24 hours | 24 h |
| Swelling folder | a folder gains ≥ 5 GB between two scans | 6 h per folder |

A rapid drop chains into a folder scan: you first get "−7 GB in 1 hour", then
"Developer/CoreSimulator: +6.8 GB" a few minutes later. The culprit names
itself.

## Cleanup

An AI agent leaves behind build caches, test directories and indexes nobody will
read again. DiskWatch removes them on its own, at the interval you choose (6, 12
or 24 h), or right away when a low-space threshold is crossed. Five rules, each
switchable on its own:

| Rule | What it removes | Default |
|---|---|---|
| Build caches | unused files in `~/Library/Caches/go-build` and `staticcheck`, one by one | on |
| Temporary leftovers | entries of `/private/tmp` and the user temp directory whose name matches a pattern (`*gocache*`, `*.test`, `jest_*`, `eventflow-*`…) | on |
| Orphaned code indexes | `codebase-memory-mcp` databases whose project no longer exists | on |
| Idle `node_modules` | `node_modules` of projects untouched for 14 to 90 days | off |
| Old Playwright runs | the `e2e/test-results/runs/eventflow-playwright-*` directories of every worktree of the listed repositories, untouched for 3 to 30 days (7 by default) | on |

Nothing is removed that a process has **open**, or that was **modified less than
24 hours ago** (adjustable; 3 hours for caches in an emergency). An index is
removed only when walking the disk proves its project is gone: when in doubt, it
stays. A Playwright run is removed only when Git confirms it ignores it and
tracks no file inside; worktrees are those listed by `git worktree list`, and
nothing else leaves `e2e/test-results`. The repository list is empty by default:
the rule does nothing until a repository is added, in the **Nettoyage** settings
tab or through the `playwrightRunsRepos` key of `config.json`. That tab also
offers a **preview** that totals what would go, under the same safeguards,
without deleting anything.

The same pass runs from the terminal, without starting the app:

```bash
~/Applications/DiskWatch.app/Contents/MacOS/DiskWatch --clean --dry-run   # preview
~/Applications/DiskWatch.app/Contents/MacOS/DiskWatch --clean             # real pass
```

`--urgent` lowers the minimum age of caches to 3 hours and the retention of
Playwright runs to 3 days.

## Settings

Five tabs, applied live — no restart needed.

| | |
|---|---|
| <img src="docs/settings-general.png" alt="General tab" width="330"> | <img src="docs/settings-alertes.png" alt="Alerts tab" width="330"> |
| **Général** — menu bar format, sampling and scan intervals, history retention, launch at login. | **Alertes** — notifications, low-space thresholds (freely added and removed), sensitivity of the three drift detectors. |
| <img src="docs/settings-dossiers.png" alt="Folders tab" width="330"> | <img src="docs/settings-apropos.png" alt="About tab" width="330"> |
| **Dossiers** — the list of watched paths with their measured size. Added through a Finder picker. | **À propos** — counters, access to the data folder, reset. |

The **Nettoyage** tab (no screenshot yet) gathers the interval, minimum age, the
rules, the cache and pattern lists, and the preview.

Avoid nesting one watched path inside another: sizes would be counted twice and
the deltas would become meaningless.

## The menu bar icon

<div align="center">
<img src="docs/menubar.png" alt="Icon formats: gauge and plain icon" width="320">
</div>

Four formats: **gauge** (34 pt, left above), **plain icon** (38 pt, right),
**icon + number**, **icon + size**. The gauge gives the usage ratio at a glance
and remains the default — for the reason explained right below.

## Two limits, stated plainly

### The menu bar can be full

When it is saturated, macOS assigns a position to the new item but **does not
draw it**. This is not specific to DiskWatch: the symptom reproduces with a
twelve-line test app.

Measured on the development machine, with a well-filled menu bar:

| Format | Width | Drawn? |
|---|---|---|
| Gauge | 34 pt | yes |
| Plain icon | 38 pt | yes |
| Icon + number | 73 pt | **no** |

In "icon + number", the accessibility API reports a position and a size, but
`CGWindowListCopyWindowInfo` returns no window at all: the slot is reserved,
nothing is painted. Hence the gauge by default. If the icon stays invisible, you
need to free up room in the menu bar.

To tell whether the item is drawn or merely allocated:

```bash
osascript -e 'tell application "System Events" to tell process "DiskWatch" \
  to get {position, size} of menu bar item 1 of menu bar 1'
```

Compare the reported position with that of the leftmost visible item.

### Banners carry the Script Editor's identity

The app is ad-hoc signed. Without a Developer ID certificate, macOS withholds
the `UNUserNotificationCenter` authorisation and the code falls back to
`osascript`. Alerts arrive normally; only the branding is wrong.

With a certificate, replace `codesign --force --sign -` with your identity in
`build.sh`: the code switches to the native API on its own, since the
authorisation is re-read on every send.

## Permissions

Folder measurement reads `~/Documents`, `~/Downloads` and `~/Library`, and the
`node_modules` rule walks `~/Documents`. macOS asks for permission on the first
pass. To stop being interrupted, grant **Full
Disk Access** to DiskWatch.app in System Settings ▸ Privacy & Security. Denied
folders are simply absent from the reading, with no error; for cleanup, an
unreadable folder protects whatever depends on it instead of marking it gone.

## Data

Everything lives in `~/Library/Application Support/DiskWatch/`, in plain text,
and nothing leaves the machine:

| File | Contents |
|---|---|
| `history.jsonl` | one sample per line, pruned by the retention setting (~1 MB/year) |
| `cleanups.jsonl` | one real cleanup pass per line, without the per-item detail |
| `folders.json` | the last two scans, to compute deltas |
| `state.json` | repeat-guard memory for alerts |
| `config.json` | the settings |

[`config.example.json`](config.example.json) is a complete `config.json` with the
default values. Only `playwrightRunsRepos` holds a sample path, to replace with
your repositories or to empty. Every key is optional: a missing key takes its
default value.

## Cost

Sampling free space is a system call, negligible. A cleanup pass reads cache and
temp directory entries at low priority: one to a few seconds in steady state,
cancellable from the panel. Folder measurement runs
`du -skx` under `nice -n 10`, six in parallel, at the chosen interval: a few
minutes of low-priority inode reading, cancellable from the panel.

## Architecture

```
Sources/
  Support/Formatting.swift   French formats, path abbreviation
  Models/Models.swift        samples, snapshots, settings, severity, cleanup
  Core/Disk.swift            data volume reading
  Core/Store.swift           persistence (append-only JSONL)
  Core/FolderScanner.swift   parallel du, cancellable
  Core/Cleaner.swift         the five cleanup rules and their safeguards
  Core/Analyzer.swift        trends and ranking
  Core/Notifier.swift        notifications, with osascript fallback
  Core/LoginItem.swift       SMAppService, with LaunchAgent fallback
  App/AppState.swift         observable state, orchestration, alerts
  App/AppController.swift    status item, panel, settings window
  App/CleanupCLI.swift       DiskWatch --clean, text report
  UI/Theme.swift             colours and metrics
  UI/StatusIcon.swift        menu bar icon rendering
  UI/PanelView.swift         main panel
  UI/SettingsView.swift      settings

Resources/
  make-icon.swift            draws the application icon
  make-icns.sh               assembles the .icns at every size
  make-motion.swift          renders the 120 frames of the animated illustration

build.sh                     compiles, builds the bundle, signs
make-dmg.sh                  builds the distribution disk image
```

The screenshots in this README use a demo dataset: the paths shown are generic
system folders, not those of a real machine.

## Licence

MIT — see [LICENSE](LICENSE).
Changelog: [CHANGELOG.md](CHANGELOG.md).
