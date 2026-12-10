# Design: A UI That Is Clear at First Look, in a Desktop App Window

**Author:** Nabhyaraj-Sonagara
**Status:** Reviewed (EGM review, see `reviews/consolidated_review_report.md`)
**Date:** 2026-12-10

## Overview

SwarmofHope runs one language model across several devices on a home network. The
device where the user opens the app runs the **coordinator**: it holds the model files,
splits the model across the devices and serves the app pages on port 8470. Other devices
run a worker, or the app in a room.

Commit `cd10fe5` redid the app with the IBM Carbon Design System. The owner likes the
look. Two problems remain:

1. A new user does not know what to do first.
2. The app opens in a browser tab, not in its own window.

This design fixes both. It keeps the Carbon look and the Cormorant, system sans and
system mono typography.

- **Part A, clear screens.** The empty chat shows a three-step start list. Each header
  control shows a text label on wide screens. The main screen uses one plain word for
  each idea. Carbon toasts replace browser alert boxes.
- **Part B, desktop app.** `swarmofhope` opens its own window on macOS, Windows and
  Linux. The installers add a launcher. Phones and tablets keep the web app.

## Problem Statement

The current screens assume that the user knows how the swarm works.

| Place | What a new user sees | Why it is hard |
|---|---|---|
| Header (`#open-models`, `#open-map`, `#new-chat`) | Three icons with no text | A new user cannot guess that the "flow" icon shows how the model is split. |
| Empty chat, no model | "Add a model" and one button | No sign that devices and questions come next. |
| Empty chat, model ready | "Ask the swarm" and a paragraph | No example of what to ask. |
| Side nav | Room, This device, Swarm, Add Device, Group link | Five sections. Two codes: the 6-character room code and the 8-character group code in the phone link. |
| Device rows, subtitle | "layers 0–11", "not lending", "12 layers" | Internal terms. |
| Swarm map dialog | "Every Device / Fewest Devices", "Share Out Again" | The switcher does not say what each choice gives. |
| Composer with no model | A disabled Send button | It does not say why. |
| Errors | `window.alert` | A browser box that blocks the page. |
| Launch | A browser tab at `127.0.0.1:8470` | It looks like a web site. The tab is easy to lose. |

The owner's request, in this task's thread on 2026-12-10: "Anyone should know how to use
it immediately, with no tutorial just by how it looks."

## Goals

1. **First answer with no help.** From a new install, the start list has a button for
   each step to a first answer. CI checks that step 1 is current with no model, and that
   step 3 is current with a model.
2. **Labeled header.** At widths of 720 px and more, each header control shows text of 2
   or more characters. CI checks this.
3. **One term per idea on the main screen.** The header, side nav, start list and chat
   do not show the words "layer", "lend", "plan", "chain", "swarm map" or "group code".
   Technical facts stay in two places only: the device dialog and the "How the model is
   split" section of the Devices dialog. CI checks the main screen text.
4. **No alert boxes.** `web/app.js` has no `window.alert` call. CI checks this.
5. **Own window.** `swarmofhope` opens a pywebview window when a backend works. On Linux
   with no backend, it opens Chrome, Chromium or Edge in app mode. Else it opens a
   browser tab. With no display (a server), it opens nothing.
6. **One coordinator.** A second launch opens a window on the running app. It does not
   start a second coordinator.
7. **Launcher.** `install.sh` adds a Linux app menu entry. `install.ps1` adds a Start
   menu shortcut. Both have the SwarmofHope icon.
8. **Same look.** Same Carbon tokens, components, colors and typography.

## Non-Goals

- No new design system and no new fonts.
- No change to the worker protocol, rooms or discovery. One status field is added.
- No tour, coach marks or help pages.
- No native app for phones.
- No tray icon. In the pywebview window, closing the window stops the app. A device
  that must keep helping runs `swarmofhope --no-window` or the worker.
- No signed installers and no Windows download (see Future Improvements).

## Critical User Journeys

### CUJ 1: First answer with no help

- **Given** a new install with no model,
- **When** the user opens SwarmofHope,
- **Then** the window shows "Get started" and three numbered steps. Step 1 "Get a model"
  is current and has a "Choose a model" button.
- **When** the user clicks "Choose a model", then "Download" on a suggested model,
- **Then** step 1 shows the download progress. The app selects the model when the
  download ends, and step 1 shows a check mark.
- **Then** step 3 "Ask a question" is current. Three example questions show as buttons.
  Step 2 "Add your other devices" shows "Optional" and an "Add a device" button.
- **When** the user clicks an example question,
- **Then** the app sends it and the answer streams in.

### CUJ 2: Connect a second device

- **Given** the app runs on a laptop with a model,
- **When** the user clicks "Devices" in the header or "Add a device" in the side nav,
- **Then** the Devices dialog opens. Its first section, "Connect another device", has a
  "Start a room" button and one sentence on what a room does.
- **When** the user clicks "Start a room",
- **Then** the section shows the 6-character room code in large type and the steps for
  the other device: "Open SwarmofHope. Click Join a room. Type this code."
- **When** the other device joins,
- **Then** its row in the side nav shows "Online · helps run the model". A toast says
  "Living Room iPad joined".

### CUJ 3: Open the app again

- **Given** SwarmofHope already runs on this computer,
- **When** the user opens the launcher again,
- **Then** a new window opens on the running app. No second coordinator starts.

### CUJ 4: Something goes wrong

- **Given** the models dialog is open,
- **When** the user types `not a repo` and clicks "Download",
- **Then** a red error toast shows the reason. It stays until the user closes it. No
  browser alert shows.
- **Given** a download is running,
- **When** the download fails,
- **Then** one error toast shows the reason, and step 1 shows the error.

### CUJ 5: Use the app on a phone

- **Given** the app runs on a laptop,
- **When** the user looks at "Use on a phone" in the side nav,
- **Then** the user sees one link, a Copy button and the text "Open this link on a phone
  on the same Wi-Fi." The words "group code" do not show.

## Technical Plan (Architecture)

### Part A: Clear screens

#### A1. Start list

`emptyState()` shows the title "Get started" in Cormorant and a Carbon vertical progress
indicator with three steps. The state comes from `/api/status`:

| State | Step 1 "Get a model" | Step 2 "Add your other devices" | Step 3 "Ask a question" |
|---|---|---|---|
| No model, no download | current, "Choose a model" | incomplete, optional | incomplete |
| No model, download running | current, progress bar | incomplete, optional | incomplete |
| No model, `model_error` or a download error | current, error notification | incomplete, optional | incomplete |
| Model ready | complete (model name) | complete if a remote device is online, else optional with "Add a device" | current, three example questions |
| Model ready, `plan_state` is `loading` | complete | as above | current, "Getting devices ready" and the per-device progress list |

Step 2 never blocks step 3. On a browser that is not on this device (`status.here` is
false), step 2 has no button, because only this device can start a room. The list shows
while the chat is empty.

Example questions: "Explain how a rainbow forms, in three sentences.", "Give me three
ideas for a weekend project.", "What is a good first step to learn to code?"

#### A2. Header labels

The three header buttons keep the class `cds--header__action` and get a text label:

| id | Label at 720 px and more | Under 720 px |
|---|---|---|
| `#open-models` | `Model: {name}`, or "Choose a model" | icon only, `aria-label` kept |
| `#open-map` | `Devices · {N}` (N = online devices that help, this device included) | icon only |
| `#new-chat` | "New chat" | icon only |

A long model name ends in an ellipsis at 220 px. The full name is in `title`. On phones
the start list gives the labeled path.

#### A3. Words

| Where | Old text | New text |
|---|---|---|
| Header subtitle | `12 layers · 3 devices · room K7Q2PM · 9 tokens/s` | `3 devices · room K7Q2PM` (speed stays under each answer) |
| Subtitle while loading | Sharing out the layers | Getting devices ready |
| Side nav heading | This device / Swarm | Your devices |
| Device row | `layers 0–11` / `not lending` | `helps run the model` / `not used` |
| Device row progress | Loading layers | Getting ready |
| Side nav button | Add Device… | Add a device |
| Room panel | Create Room / Join Room… / Room Details… / Leave Room | Start a room / Join a room / How to join / Leave room |
| Room panel, member | This device lends its memory to … | This device helps … run its model. |
| Join dialog | This device then lends its memory to the host. | This device then helps the host run its model. |
| Side nav bottom | Group link for phones and tablets | Use on a phone |
| Devices dialog | Swarm map / Every Device / Fewest Devices / Share Out Again | How the model is split / Use every device (bigger models) / Use fewest devices (faster answers) / Split again |
| Chat loading | The swarm is answering | Writing the answer |
| Heal notice | … moved its layers to the devices that are left … | … The other devices took over its part, and the answer went on. |
| Composer placeholder | Ask the swarm | Ask anything |
| Server pages (`server.py`) | group link / group code | phone link / phone link code |

"Room" stays: room codes are a common idea in party games and video calls.

#### A4. Composer states

With no model, the field is disabled and its placeholder is "Choose a model first".
While the app answers, the placeholder is "Writing the answer…". The Send button stays
icon-only with its `aria-label`.

#### A5. Toasts

`toast(text, kind)` wraps the existing `notification()` helper. It adds a close button
and puts the toast in a fixed `#toasts` region (`aria-live="polite"`): top right on wide
screens, under the header on phones. Info and success toasts close after 5 s. Error
toasts stay until closed. Sources:

- `alertErr(e)` (every failed API call; the two `poll1` calls without `.catch` get one).
- Poll changes: a download changes to `error` (one toast per repo and error text), a
  room member joins or leaves. The first poll after load makes no toast.

#### A6. Side nav order

1. "Your devices": device rows, then "Add a device".
2. "Room": the room panel.
3. "Use on a phone": the link and "Copy link".

#### A7. One Devices dialog

The header "Devices" button (`#open-map`) and "Add a device" (`#add-device`) open one
dialog, "Devices", with three sections:

1. "Connect another device": the room actions or room code, the worker command and "Add
   by address".
2. "How the model is split": the split bar, the device order and the switcher.
3. "Recent": the last six events.

### Part B: Desktop app

#### B1. Window

`desktop.open_window(url, wait) -> str` returns the mode that it used:

1. **`webview`.** If `webview` imports and a display exists:
   `webview.create_window("SwarmofHope", url, width=1280, height=820, min_size=(380, 560))`,
   then `webview.start(private_mode=False, storage_path=<data_dir>/window)`. On Windows it
   passes `gui="edgechromium"`. `start()` blocks until the window closes. If it raises,
   go to step 2.
2. **`app-browser`** (Linux only). Find the first of `google-chrome`,
   `google-chrome-stable`, `chromium`, `chromium-browser`, `microsoft-edge`,
   `microsoft-edge-stable` with `shutil.which`, and start it with
   `--app=<url> --new-window`. Do not wait.
3. **`browser`.** `webbrowser.open(url)`. Do not wait.
4. **`none`.** No display (Linux with no `DISPLAY` and no `WAYLAND_DISPLAY`). Open
   nothing.

A display exists on macOS and Windows always, and on Linux when `DISPLAY` or
`WAYLAND_DISPLAY` is set.

#### B2. Lifetime

- `webview` mode: the app stops when the window closes.
- `app-browser` and `browser` modes: the caller runs `wait_for_pages(coord)`. The app
  stops when no page on this device has polled `/api/status` for 60 s. Until the first
  poll, the limit is 120 s. The server records `coord.last_local_poll` for each
  `/api/status` request from this device.
- `none` mode and `--no-window`: the app runs until Ctrl+C.

This also covers a Chrome process that hands the URL to a running Chrome and exits.

#### B3. One start path

`desktop.main()` handles `--selftest` and `--version`, then calls
`__main__.app_main(argv)`. `app_main` is the only code that starts a coordinator. New
flags: `--browser` (open a normal tab), `--no-window` (open nothing). `--no-browser`
stays as an alias of `--no-window`. `tools/mac_entry.py` does not change.

#### B4. Single instance

When the server starts, `app_main` writes `<data_dir>/app.json` with `pid` and `port`.
It deletes the file on a clean stop. Before it starts a coordinator, `app_main` calls
`desktop.running_app(ports)`:

- It probes the port in `app.json`, then 8470, with `GET /api/status` on `127.0.0.1`,
  timeout 2 s, one retry.
- A reply counts only if it has a `devices` list and a `version` string.
- If an app runs, `app_main` prints its URL, opens a window on it (B1) and exits when
  the window closes or at once in the browser modes. It starts no coordinator. If the
  launch had `--room`, `--new-room`, `--leave-room` or `--port`, it prints "SwarmofHope
  already runs at {url}. Stop it first to use these options." and exits with code 1.

`AppServer.allow_reuse_address` is false on Windows, so two servers cannot share a port.

#### B5. Installers and launchers

- `tools/make_icons.py` also writes `web/icons/icon.ico` (16 to 256 px).
- `install.sh`, app role, not Termux: install `"$SRC[desktop]"`; if pip fails, install
  `"$SRC[app]"`. On Linux, copy `icon-512.png` to `$DIR/icon.png` and write
  `~/.local/share/applications/swarmofhope.desktop` (`Exec=$DIR/venv/bin/swarmofhope`,
  `Icon=$DIR/icon.png`, `Terminal=false`, `Categories=Utility;`). On macOS, print that
  the `.dmg` gives a Dock app.
- `install.ps1`, app role: install `"$src[desktop]"`; if `$LASTEXITCODE` is not 0, install
  `"$src[app]"`. Copy `icon.ico` to the install folder. Make `SwarmofHope.lnk` in the
  Start menu Programs folder with `WScript.Shell`, target
  `<venv>\Scripts\swarmofhope-desktop.exe` (a gui-script, no console), icon `icon.ico`.
- The worker role gets no launcher.

## Alternatives Considered

| Alternative | Why not |
|---|---|
| Electron | Adds Node and about 150 MB per install. The app is Python. |
| Tauri | Needs a Rust toolchain in CI and a second process model. |
| pywebview with the Qt backend everywhere | About 150 MB of wheels. pywebview uses the system web view on macOS and Windows. |
| pywebview only, no app-browser step | Most Linux venvs have no GTK or Qt backend, so Linux users would get a plain tab. |
| A tour (coach marks) | It adds a step before the first answer. Goal 1 wants no extra step. |
| Rename "room" to "group" | "Group" was the phone-link code. Removing that code from the UI changes one block. Renaming "room" changes every room string. |
| Single instance with a lock file only | A stale lock after a crash blocks launch. The HTTP probe checks a live app. |
| Single instance with an OS mutex | Needs different code on each system. The HTTP probe is one function. |
| Server stops when the last window closes, in all modes | pywebview gives a reliable close event. Browsers do not, so B2 uses the poll timeout there. |

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| pywebview `start()` hangs instead of raising on a broken backend. | `webview` is tried only with a display. `--browser` is a manual way out. |
| Each window mode has its own `localStorage`, so chat history differs between the window and a browser tab. | README says so. History is local and short (200 messages). |
| A background browser tab slows its timers, the poll stops and the app stops early. | The timeout is 60 s; browsers slow timers to once a minute at most. |
| Another program answers on 8470 with `devices` and `version`. | Unlikely. The probe goes only to `127.0.0.1`. |
| `pip install .[desktop]` fails (old pip, no wheels). | The installers fall back to `.[app]`. |
| Windows asks for firewall access for `0.0.0.0:8470`. | Same as today. README already says to allow it. |
| Stale `app.json` after a crash. | The probe checks the port. A dead port is ignored and the file is replaced. |

## Non-Functional Requirements

- **Look:** New parts use Carbon classes in `web/carbon.css` or new classes built from its
  tokens. The type scale does not change.
- **Accessibility:** Steps use `aria-current="step"`. Toasts are in an `aria-live`
  region. Each icon-only button keeps its `aria-label`.
- **Performance:** No new JavaScript dependencies. The start list redraws only when its
  key changes.
- **Security:** The window opens only `http://127.0.0.1:<port>/`. The probe goes only to
  `127.0.0.1`.
- **Compatibility:** Python 3.9+. pywebview stays optional. `--no-window` runs on
  servers.

## Additional Resources

- [concepts_brief.md](../../concepts_brief.md): the earlier EGM concept brief.
- [Carbon progress indicator](https://carbondesignsystem.com/components/progress-indicator/usage/)
  and [Carbon notification](https://carbondesignsystem.com/components/notification/usage/).
- [pywebview documentation](https://pywebview.flowrl.com/).

## Future Improvements

- Tray icon, so a device keeps helping after the window closes.
- QR code for the phone link.
- Remember the window size and position.
- Windows download built with PyInstaller, after the `install.ps1` path works on a real
  Windows computer. Signed installers.

## Open Questions

None. The owner can change the tray decision (Non-Goals) later.

## Detailed Implementation Plan

Phase 1 is the web UI. Phase 2 is `desktop.py` and the command line. Phase 3 is the
installers and CI.

### Target Files to Create/Modify

| Phase | File | Change |
|---|---|---|
| 1 | `swarmofhope/web/index.html` | Header label spans; `#toasts`; side nav order (A6); "Use on a phone". |
| 1 | `swarmofhope/web/app.js` | A1 start list (key: model id, model error, download states, plan state, remote online count, `here`, chat length); A2 labels in `renderTitle()`; A3 words; A4 placeholders; A5 `toast()`; A7 `devicesSheet()` replaces `mapSheet` and `addSheet`; ids `#create-room`, `#join-room`, `#open-map`, `#add-device` stay. |
| 1 | `swarmofhope/web/app.css` | Header labels, start list, example buttons, toasts. |
| 1 | `swarmofhope/web/carbon.css` | `cds--progress` vertical steps (`cds--progress-step--complete/current/incomplete`, `cds--progress-label`, `cds--progress-line`) and `cds--toast-notification` (`--error/--success/--info`, `__details`, `__close-button`). |
| 1 | `swarmofhope/server.py` | A3 server words; `coord.last_local_poll`; `allow_reuse_address` false on Windows. |
| 2 | `swarmofhope/desktop.py` | `open_window()`, `running_app()`, `wait_for_pages()`, `has_display()`; `main()` calls `app_main`. |
| 2 | `swarmofhope/__main__.py` | `app_main` uses B3/B4, writes `app.json`, new flags. |
| 3 | `tools/make_icons.py`, `swarmofhope/web/icons/icon.ico` | `.ico` output. |
| 3 | `install.sh`, `install.ps1` | B5. |
| 3 | `.github/workflows/tests.yml` | Install `.[desktop]`; run `tests.test_desktop` on all three systems; `import webview` check. |
| 3 | `tools/ui_screens.py` | New checks (Verification 3). |
| 3 | `tests/test_desktop.py` | New (Verification 2). |
| 3 | `README.md` | The app opens in its own window; flags; history note. |

### Verification Plan

1. `python -m swarmofhope selftest` passes. `python -m tests.test_app` passes on Linux
   and macOS CI (Windows stays skipped, as today).
2. `python -m tests.test_desktop` passes on Linux, macOS and Windows CI:
   - `running_app()` finds a running test server and returns `None` for a closed port and
     for JSON with no `version`.
   - `open_window()` with no display returns `"none"`.
   - With `webview` made to raise, on Linux with a fake Chrome on `PATH`, it returns
     `"app-browser"`. With no Chrome, it returns `"browser"` and calls `webbrowser.open`
     (patched).
   - `wait_for_pages()` returns after the timeout with no poll, and does not return while
     polls arrive (short test timeouts).
   - `app_main` flags: `--browser`, `--no-window`, `--no-browser`.
3. `tools/ui_screens.py` (CI screens job) adds:
   - An init script that replaces `window.alert` with a recorder. The run fails if it
     records a call.
   - At 1440 px, `#open-models`, `#open-map` and `#new-chat` each show 2 or more
     characters of text.
   - With a model and an empty chat, `.cds--progress` shows 3 steps and step 3 has
     `aria-current="step"`.
   - A second app with no model: step 1 has `aria-current="step"`.
   - Models dialog: type `not a repo`, click Download, expect `.cds--toast-notification--error`.
   - The main screen text (header, side nav, thread) has none of the Goal 3 words.
   - All existing layout checks pass at desktop, tablet and phone sizes, light and dark.
4. CI installs `.[desktop]` on each system and runs `python -c "import webview"`.
5. The Mac dmg workflow builds and its app passes `--selftest`.

*Drafted with EGM*
