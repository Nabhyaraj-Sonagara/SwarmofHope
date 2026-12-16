# Design: The App's Own Name and Mark, and a Chat for Every Room Member

**Author:** Nabhyaraj-Sonagara
**Status:** Reviewed (EGM review, see [the review report](reviews/app-identity-and-room-chat-review.md))
**Date:** 2026-12-10

## Overview

Swarm of Hope runs one language model across several devices on a home network.

Terms in this document:

- **Room.** A group of devices that share one model. One device makes the room and is
  its **host**. Other devices **join** with a 6-character **room code** and become
  **members**.
- **Lend.** A member lends its memory to the host: the host puts some layers of its
  model on the member's device. A member can turn lending off in the Devices dialog
  and stay in the room.
- **Chain.** The list of devices that hold the layers of the model, in order. One
  answer goes through the chain once for each new token.
- **Beacon.** A UDP broadcast on port 47474 that each app sends every 2 s. An app
  beacon has the app's id, name, HTTP port and `room: true` when the app hosts a room.
  It does not have the room code.
- **Phone link and group code.** Each app has a secret group code. The phone link
  (`http://<lan-ip>:8470/?code=<group code>`) opens the app on a phone or tablet.
- **This device.** A request from 127.0.0.1 with a local `Host` header
  (`Handler._local()` in `server.py`).
- **Mark.** The drawing that is the logo of the app. **Tile** is the mark on its
  coloured background.
- **Start list, composer, header.** The parts of the main screen in
  [Clear UI and desktop app](clear-ui-and-desktop-app.md): the three-step list in an
  empty chat, the text field with the Send button, and the bar at the top.

The owner asked for two changes:

1. On macOS the app shows the name "Python" and the Python icon. It must show the name
   **Swarm of Hope** and a mark that fits the product (A3).
2. Only the host can chat with the room's model. A member lends its memory but gets no
   direct use from the room. Every member must get its own chat with the room's
   model. The host answers the questions one at a time, in the order they were sent.

- **Part A, name and mark.** The app sets its own name and icon on macOS, Windows and
  Linux. A new mark shows a light with six devices around it.
- **Part B, room chat.** A member's app finds and checks its host, then sends its
  questions to the host. The host keeps one queue for all questions, its own too. It
  streams each answer back only to the device that asked.

## Problem Statement

| # | Problem | Who sees it | Cause in the code |
|---|---|---|---|
| P1 | The Dock and the menu bar show "Python" and the Python icon. | Mac users who install with `install.sh` | `desktop._webview()` runs in the Python interpreter. Python's bundle gives the name and icon. `webview.start()` gets no `icon`. |
| P2 | The Windows taskbar shows the Python icon in the Python group. | Windows users | WinForms takes the icon of `python.exe` (pywebview `winforms.py:247`). The process has no AppUserModelID. |
| P3 | The name shows as "SwarmofHope". The owner writes "Swarm of Hope". | All users | The display name is the package name. |
| P4 | The mark is the Carbon "flow" icon, a tree diagram. It does not show a swarm. | All users | `tools/make_icons.py`, `web/icons/mark.svg` (commit `cd10fe5`). |
| P5 | A member cannot use the room's model. A member's chat runs on its own device and its own model. | Each member | `Coordinator.generate()` uses the local chain. A member has no route to the host. |
| P6 | Two questions at the same time are not answered in arrival order. | Host and members | `gen_lock` is a plain `threading.Lock` (`coordinator.py:288`). It does not keep the order of the threads that wait. |
| P7 | A member sends the room code to each device that beacons `room: true`, before that device proves that it is the host. | Each member | `_join_app()` posts `/api/join` with `X-Swarm-Code` (`coordinator.py:640`). |

## Goals

1. On macOS, the Dock icon and the menu bar show the new mark and "Swarm of Hope" when
   the app starts from `install.sh` (framework Python). The `.dmg` app shows the name and
   mark in all places, because its bundle has them.
2. On Windows, the window and its taskbar button show the new mark, in a taskbar group
   of their own. On Linux with GTK or Qt, the window shows the new mark.
3. Each text in the app window, the server pages, the terminal output and the
   launchers says "Swarm of Hope". The package, commands, data folder, repository and
   file names keep `swarmofhope` or `SwarmofHope`.
4. The mark has a square tile and an app tile. At 16 px and 32 px the star and the six
   dots stay visible (each dot at least 2 px wide). The lines show from 48 px.
5. Every member can chat with the room's model from its own app, and from a phone on
   its phone link.
6. The host answers questions one at a time, in the order they arrive at the host. A
   person who waits sees how many questions are before theirs.
7. Only the device that asked shows the question and the answer. The host keeps no
   question or answer text and shows none. (Limits: see Risks, "devices in the chain".)
8. A member sends the room code only to a device that has proved that it knows the code.
9. CI checks Goals 4 to 8 on Linux, macOS and Windows (`tests.test_app` section 12,
   `tests.test_desktop`).

## Non-Goals

- The app does not encrypt traffic between devices. Traffic stays plain HTTP and TCP on
  the home network.
- The app does not show one shared chat to all members.
- The app does not answer two questions at the same time (see Alternatives).
- The app does not give the host a higher place in the queue.
- The app does not change package, command, repository, data folder or file names.
- Members' `/v1/chat/completions` (the OpenAI-compatible API) stays on the member's own
  model in this version.

## Critical User Journeys

### CUJ 1: The app looks like its own app

- **Given** a Mac with Swarm of Hope installed with `install.sh`,
- **When** the user types `swarmofhope`,
- **Then** a window opens. The Dock shows the new mark. The menu bar shows
  "Swarm of Hope".
- On Windows, the taskbar button shows the new mark. On Linux, the window shows it.

### CUJ 2: A member asks a question

- **Given** Asha's laptop hosts room K7Q2PM with Qwen2.5 0.5B Instruct, and Ben's laptop
  joined the room,
- **When** Ben opens Swarm of Hope,
- **Then** the header shows "Model: Qwen2.5 0.5B Instruct". Step 1 of the start list is
  done: "The room host chose Qwen2.5 0.5B Instruct."
- **When** Ben types a question and presses Send,
- **Then** the answer comes in Ben's window, word by word. Asha's subtitle shows
  "Writing an answer for another device". Asha does not see the question or the
  answer.

### CUJ 3: Two people ask at the same time

- **Given** the host writes Ben's answer,
- **When** Asha sends a question, and then Chloe (another member) sends one,
- **Then** Asha sees "1 question is before yours" and Chloe sees "2 questions are
  before yours". The numbers go down when answers finish. The answers start and finish
  in this order: Ben, Asha, Chloe.

### CUJ 4: A member stops waiting

- **Given** Chloe waits in the queue,
- **When** Chloe presses Stop or closes the window,
- **Then** the host removes Chloe's question from the queue in 5 s or less. The people
  after her move up.

### CUJ 5: The host goes away

- **Given** Ben waits for an answer,
- **When** Asha's laptop sleeps,
- **Then** in 20 s or less, Ben's answer shows the error "The room host stopped
  answering. Try again later." The composer shows "Looking for the room host…" until
  the host comes back.

## Technical Plan (Architecture)

### Part A: Name and mark

#### A1. The display name

`swarmofhope/__init__.py` gets `APP_NAME = "Swarm of Hope"`. These texts use it:

- the window title, `index.html` (`<title>`, header, labels), `manifest.webmanifest`
  (`name`, `short_name`), the texts in `app.js`;
- the server's locked page and join page (`server.py`);
- the terminal texts in `__main__.py`, `discovery.py`, `hub.py`, `desktop.py`;
- the `.dmg`: volume name, `CFBundleName`, `CFBundleDisplayName`,
  `NSLocalNetworkUsageDescription`;
- the Linux `.desktop` entry (`Name=`) and the Windows Start menu shortcut name.

File names stay: `SwarmofHope.app`, `swarmofhope.desktop`, the data folders in
`sysinfo.data_dir()`. Old launchers and old data keep working. One file changes: Windows
shows the shortcut's file name in the Start menu, so the shortcut becomes
`Swarm of Hope.lnk`, and `install.ps1` removes the old `SwarmofHope.lnk`.

#### A2. Name and icon of the process

`desktop._identity()` runs before the first `import webview`, because that import makes
the `NSApplication` on macOS.

| System | Step | API |
|---|---|---|
| macOS | Set the menu bar name. | Set `CFBundleName` and `CFBundleDisplayName` to `APP_NAME` in both `NSBundle.mainBundle().infoDictionary()` and `localizedInfoDictionary()` (pywebview reads one of them, `cocoa.py:35`). Then `NSProcessInfo.processInfo().setProcessName_(APP_NAME)`. |
| macOS | Set the Dock icon. | `webview.start(icon=app-icon-1024.png)`; pywebview calls `setApplicationIconImage_` (`cocoa.py:628-630`). |
| Windows | Give the window its own taskbar group. | `shell32.SetCurrentProcessExplicitAppUserModelID("SwarmOfHope.App")`. |
| Windows | Set the window and taskbar icon. | `webview.start(icon=icon.ico)`; WinForms sets `Form.Icon` (`winforms.py:243-244`). |
| Linux | Set the window icon. | `webview.start(icon=app-icon-512.png)` (`gtk.py:267-269`, `qt.py:500-502`). |

Source lines refer to pywebview 6.2.1. The pywebview docstring says that `icon` works
only on GTK and Qt; the code shows that it works on all four backends.

Each step is in its own `try` block. A failure writes one line to stderr, and the window
still opens. A Python that is not a framework build (pyenv, uv) can have an empty
bundle dictionary; then the name does not change, but the icon does.

`pyproject.toml` keeps `pywebview>=5`. `_webview()` calls `start()` in this order and
stops at the first call that does not raise `TypeError`: all options; all options
without `icon`; no options.

The `.dmg` workflow uses `app-icon-1024.png` for the `.icns`, and sets the names of A1
with PlistBuddy.

#### A3. The mark

The mark is the crystal structure of diamond: a strongly linked network. (It replaced the
first mark, a 4-point star with six dots, in December 2026.)

- one cubic unit cell of diamond, seen at an angle: the atoms are the devices of the swarm;
- every inner atom is bonded to four neighbours: the devices hold one model together, and
  the network is strong the way diamond is hard;
- a thin cube outlines the cell; atoms and bonds further back are darker, so it reads as 3D.

White on Carbon Blue 60 (`#0f62fe`, [IBM Carbon](https://carbondesignsystem.com/)), as
the old mark. `tools/make_icons.py` computes the atoms from the diamond lattice and writes
all files from one set of numbers. At 32 px and less it draws one atom with its four bonds
(the tetrahedron diamond is built from) and a smaller margin (Goal 4); `mark.svg` is this
small drawing, because the app shows it at 16 to 32 px.

| Tile | Shape | Files | Use |
|---|---|---|---|
| Square | Full square, mark in the middle 72 % | `mark.svg` (small drawing), `icon-1024.png`, `icon-512.png`, `icon-192.png`, `apple-touch-icon.png` | Favicon, header, chat avatar, PWA, iPhone home screen |
| App | Rounded square (radius 22.5 % of its side) with a 10 % clear margin, as macOS app icons | `app-icon-1024.png`, `app-icon-512.png`, `icon.ico` (16 to 256 px) | Dock, `.icns`, Windows window and shortcut, Linux launcher |

The answer avatar in the chat shows `mark.svg` in place of the Carbon `flow` icon.

### Part B: A chat for every room member

#### B1. How a member finds and checks its host

A beacon does not have the room code. So a member checks each host that beacons
`room: true`, at most once every 10 s for each host id. The check works also when
lending is off.

1. The member sends `GET /api/room/hello?nonce=<32 random hex>` with no code.
2. The host answers
   `{"id": <host id>, "version": "0.3.0", "proof": HMAC-SHA256(K, nonce)}`.
   `K = PBKDF2-HMAC-SHA256(room code, salt = "swarmofhope-room:" + host id, 200 000)`.
   The host makes `K` one time for each room.
3. The member makes `K` from its own room code and the host id (about 0.1 s, one time
   for each host id), and compares the proof with `hmac.compare_digest`.
4. Only if the proof is correct does the member keep `room["host_url"]`, and only then
   does it send the room code to that host (`/api/join` for lending, `/api/room/info`,
   `/api/chat`).

A device that does not know the code cannot make the proof. The slow `K` makes it
too slow to find the code from one proof (32^6 codes × 200 000 rounds).

`/api/room/hello` needs no code and gets no code, so it does not count toward the
rate limit. The host answers it only when it hosts a room (else 404). An old host (0.2.x)
answers 401; its `Server` header (`SwarmofHope/0.2.0`) shows the version. If a member
finds no checked host in 15 s, and an old host answered, the member shows "A room host
on this network runs an older Swarm of Hope. Update it to chat in this room."

`_join_app()` uses the same check, so lending also sends the code only to the checked
host (P7).

Tests call `Coordinator.check_host(url)`, the same check without a beacon, because CI
cannot always broadcast.

#### B2. What the member knows about its host

Every 5 s the member calls `GET <host_url>/api/room/info` with `X-Swarm-Code`. The host
answers `{"version", "host_name", "model": {"id", "name"} | null}`. The member adds to
`status.room`:

- `host_model`: the host's model, or null;
- `host_connected`: true when the last call worked less than 15 s ago.

The old field `connected` keeps its meaning (the host used this device for lending in
the last 10 s). A 401 means that the room code changed: the member drops `host_url`
and checks again (B1).

#### B3. The route of a member's question

```text
Ben's window ─POST /api/chat─▶ Ben's app ─POST /api/chat, X-Swarm-Code─▶ Asha's app
      ▲                             │                                      │
      └──── event stream ◀──────────┴──────────── event stream ◀── queue ◀─┘
```

1. Ben's page posts to its own app. A phone on Ben's phone link does the same.
2. Ben's app is a member with a checked host, so it does not run the model. It sends
   the body to the host with `http.client`. It sends only `Content-Type`,
   `Content-Length` and `X-Swarm-Code`, never cookies or `Authorization`.
3. Ben's app copies the host's status, `Content-Type` and each byte of the stream
   (`read1()`) to the page.

Errors on Ben's app:

| Case | Answer to the page |
|---|---|
| No checked host | 503 `{"error": "Looking for the room host. Try again in a moment."}` |
| The host does not answer before its headers | 503 `{"error": "The room host does not answer. Try again later."}` |
| No byte from the host for 20 s, or the host closes the stream before `done` | the event `{"type": "error", "error": "The room host stopped answering. Try again later."}` |
| The page goes away | Ben's app closes its connection to the host. |

#### B4. The queue

The host keeps one first-in, first-out queue for every question: its own, its phones'
and the members'. It replaces `gen_lock`.

```python
class Queue:
    def join(self, who: str) -> Ticket       # raises QueueFull when 20 tickets wait
    def wait_turn(self, t: Ticket, on_wait, gone) -> bool  # False: the asker went away
    def leave(self, t: Ticket) -> None       # always, in try/finally
    def info(self) -> dict                   # {"answering": bool, "for": "here"|"other", "waiting": n}
```

- **Order.** `join()` gives each ticket the next number when the request arrives at
  the host. The host answers in that order. It does not use the clocks of other
  devices.
- **Before the headers.** `_chat()` calls `join()` before `send_response()`. A full
  queue gets 429 `{"error": "The queue is full. Try again when an answer is done."}`.
- **While a ticket waits.** Every 0.5 s, `wait_turn()` checks the asker's socket with
  `select` and `recv(MSG_PEEK)`. An empty read means that the asker went away, and the
  ticket leaves. When the number of tickets before it changes, the stream gets
  `{"type": "queued", "ahead": n}`.
- **Keepalive.** A small thread writes `: waiting\n\n` every 2 s from `join()` to the
  end of the answer, also while `ensure_ready()` loads the model. An SSE comment does
  not break a page or an OpenAI client.
- **While a ticket runs.** `generate()` runs as today. When it ends (done, error or
  stop), `leave()` starts the next ticket.
- **Who.** `who` is `"here"` for this device and `"other"` for a request with the group
  code or the room code (`_allowed()` returns `"local"`, `"group"`, `"room"` or `None`).
  Only `Queue.info()` uses it.
- **Limits.** 20 tickets in all. One limit of 4096 new tokens and 8192 prompt tokens
  for every asker. There is no limit for each device (see Risks).
- `/v1/chat/completions` on the host uses the same queue. A stream gets only comment
  lines while it waits. A request with no stream waits with no output; its client sets
  its own timeout.
- `status()["busy"]` reads the queue: true while a ticket runs.

#### B5. Who may ask the host

| Request | This device | Group code | Room code (host only) |
|---|---|---|---|
| `POST /api/chat` | yes | yes | yes |
| `POST /v1/chat/completions` | yes | yes | no |
| `GET /api/room/hello` | yes | yes | yes (no code needed) |
| `GET /api/room/info` | yes | no | yes |
| `POST /api/join`, `GET /weights/…` | yes | yes | yes (as today) |
| all other requests | as today | as today | no |

Wrong codes count toward the rate limit (10 in 60 s, then 120 s blocked), as today.

#### B6. Privacy

- The answer goes back only on the connection that asked.
- The host keeps no question or answer text: not in `events`, not in a log, not on
  disk. Its status has only `Queue.info()`.
- Each chat history stays in the browser storage of the device that shows it.
- The member's app does not log the text.
- The devices in the chain compute each answer. The first stage gets the token ids of
  the question. The last stage sends back the candidate token ids. So a person who
  changes the code on a device in the chain can read a question. Room members trust
  each other's devices, as for lending. The screens say "Your chats show only on this
  device", not "private", and the join page says that the room shares the work.

#### B7. Screens

The words follow the rules of [Clear UI and desktop app](clear-ui-and-desktop-app.md),
section A3. UI texts use the same plain words as the rest of the app.

| Place | Host | Member |
|---|---|---|
| Header model button | "Model: name" | "Model: name"; the dialog says "The room host chooses the model." and "Use" is off |
| Start list step 1 | as today | done: "The room host chose name." Current: "Waiting for the room host to choose a model." |
| Composer | as today | ready when `host_model` and `host_connected`; else the placeholder "Looking for the room host…" |
| Answer while it waits | Carbon inline loading with "1 question is before yours" or "N questions are before yours" | same |
| Subtitle | "Writing an answer for another device · N waiting" while it answers another device | "Writing the answer" while its own answer runs |
| Room panel | "Members can chat with the model too. Each chat shows only on the device that asked." | "You can chat with this room's model. Your chats show only on this device." |
| Join page | "This device will join the room. It lends its memory to the room, and you can chat with the room's model. The devices in a room share the work on each answer." | — |

The server refuses `/api/models/select` on a member with 400 "The room host chooses the
model." `/v1/models` on a member lists its own model, as today.

#### B8. Version

The version goes to 0.3.0 (`__init__.py` and `pyproject.toml`). A member and its host
both need 0.3.0 to chat (B1 shows the message for an old host). Lending to an old host
stops, because an old host cannot make the proof.

## Alternatives Considered

| Option | Why not |
|---|---|
| A small `.app` launcher in `~/Applications`, made by `install.sh` | The process is still Python, so it must set its name and icon anyway. A second bundle would also show a second Dock icon. |
| Rename the package and commands to `swarm-of-hope` | Breaks every install, link and data folder for a name that only people read. |
| The member's page talks to the host directly | The page would need the room code, and the browser blocks the cross-site request. The member's own app has the code. |
| Order by the time on the sender's clock | Device clocks can differ by seconds. |
| Answer several questions at the same time (one session per question, token by token across the stages) | `Stage` can keep 8 sessions (`model.py:232`), so this is possible. Each session needs its own KV cache on small devices, and a heal must replay every running answer. The owner asked for a queue in send order. This is in Future Improvements. |
| Send the room code in the beacon, or check the host with a plain HMAC of the code | Anyone on the network could try all 32^6 codes against it in minutes. |
| A token for each member in place of one room code | More state on the host and a new join step. One code is what members already type. |
| Keep the first and last layers on the host, so no member sees token ids | The host would hold two parts of the chain. The chain code allows one part for each device. Future Improvements. |

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Devices in the chain can read token ids (B6). | Rooms are for devices that trust each other. The join page says that the room shares the work. Future: first and last layers on the host. |
| Plain HTTP and TCP on the network. A person who records Wi-Fi traffic can read the room code, questions and answers. | Same as lending and phone links today. The README says so. Future: encryption. |
| Anyone with the room code can ask questions. | The code is the room's key, as for lending. Rate limit, 20 tickets, 4096 tokens. The host can leave and make a new room. |
| One device fills the queue. | 20 tickets in all. A device limit is not added; add it only if this happens. |
| The wait grows with members. The 20th ticket can wait for 19 answers (up to 19 × 4096 tokens). | The page asks for 768 tokens. People see their place. Stop removes a ticket. |
| The host sleeps or leaves during an answer. | The keepalive gives a byte every 2 s; 20 s with no byte ends the answer with the CUJ 5 error. |
| The model load (`ensure_ready()`, up to 1800 s) is longer than the member's idle limit. | The keepalive also runs during the load. |
| On macOS the app switcher (Cmd+Tab) may still show "Python". LaunchServices reads the bundle when the process starts. | The Dock icon and menu bar change. The `.dmg` app is named by its own bundle. Manual check on a Mac (Verification). |
| An old host (0.2.x) in the room. | B1 detects it and shows the update message. |

## Non-Functional Requirements

- **Latency.** The member adds one local HTTP hop. It writes each byte when it arrives.
- **Fairness.** No question waits behind a question that arrived later.
- **Load.** One check for each host id in 10 s; one `/api/room/info` call in 5 s.
- **Accessibility.** The queue text is in an `aria-live="polite"` area.

## Future Improvements

- Answer several questions at the same time when the devices have memory for it.
- Keep the first and last layers on the host.
- Encrypt traffic between devices.
- Set `System.AppUserModel.ID` on the Windows shortcut, so that a pinned window and the
  shortcut share one taskbar button. PowerShell has no plain API for this property.
- Members' `/v1/chat/completions` through the host.

## Open Questions

None. The review questions (privacy in the chain, host check) are answered in B1 and B6.

## Additional Resources

- [pywebview `start()`](https://pywebview.flowrl.com/api/#webview-start)
- [Apple: `NSApplication.applicationIconImage`](https://developer.apple.com/documentation/appkit/nsapplication/applicationiconimage)
- [Microsoft: `SetCurrentProcessExplicitAppUserModelID`](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nf-shobjidl_core-setcurrentprocessexplicitappusermodelid)
- [Clear UI and desktop app](clear-ui-and-desktop-app.md) and its
  [review](reviews/consolidated_review_report.md)

## Detailed Implementation Plan

### Phases

Each phase leaves the tests green.

1. **Name and mark** (A1–A3), with `tests/test_desktop.py` changes.
2. **Queue on the host** (B4, B5): `Queue`, `_allowed()` kinds, 429, keepalive,
   `/api/room/info`, `/api/room/hello`. Test section 12 parts 3–6.
3. **Member route** (B1–B3): host check, `_join_app()` change, proxy, models select
   refused. Section 10 changes and section 12 parts 1–2 in the same phase.
4. **Screens** (B7), screen checks, README.

### Target Files

| File | Action | Change |
|---|---|---|
| `swarmofhope/__init__.py` | Modify | `APP_NAME`, `__version__ = "0.3.0"` |
| `pyproject.toml` | Modify | `version = "0.3.0"` |
| `swarmofhope/desktop.py` | Modify | `_identity()`, icon paths, `start()` retry order, name in texts |
| `swarmofhope/coordinator.py` | Modify | `Queue`, `generate(ticket=)`, `check_host()`, host check in the beacon handler, `_room_info_loop`, `room_info()` fields, `_join_app()` |
| `swarmofhope/rooms.py` | Modify | `room_key()`, `proof()` |
| `swarmofhope/server.py` | Modify | `_allowed()` kinds, `/api/room/hello`, `/api/room/info`, queue in `_chat()`, proxy, keepalive, models select refused, texts |
| `swarmofhope/__main__.py`, `discovery.py`, `hub.py` | Modify | `APP_NAME` in texts |
| `tools/make_icons.py` | Modify | New mark, both tiles, writes `mark.svg` |
| `swarmofhope/web/icons/mark.svg`, `icon-1024.png`, `icon-512.png`, `icon-192.png`, `apple-touch-icon.png`, `icon.ico` | Modify (generated) | New mark |
| `swarmofhope/web/icons/app-icon-1024.png`, `app-icon-512.png` | Create (generated) | App tile |
| `swarmofhope/web/index.html`, `manifest.webmanifest`, `app.js`, `app.css` | Modify | Name, avatar, member states, queue text |
| `.github/workflows/macos-dmg.yml` | Modify | `app-icon-1024.png`, bundle names, volume name |
| `install.sh` | Modify | `Name=Swarm of Hope`, copy `app-icon-512.png` |
| `install.ps1` | Modify | Shortcut description and messages |
| `tests/test_app.py` | Modify | Section 10 member checks, new section 12 |
| `tests/test_desktop.py` | Modify | `_identity()`, retry order, icon sizes (PNG IHDR and ICO header read with `struct`) |
| `tools/ui_screens.py` | Modify | Member screen, waiting text |
| `README.md` | Modify | Name, mark, room chat, privacy and plain-HTTP notes |
| `swarmofhope/sysinfo.py` | No change | Data folders keep their names |

### Section 10 Changes

The check "the member can still use its own device, and it comes first" changes to:

- "the member's chat runs on the room's model": `done.devices` on the member's answer
  equals the host's chain, and the answer equals the host's own answer at
  temperature 0.
- "the member cannot pick a model": `/api/models/select` on the member gives 400.

### Verification Plan

`tests.test_app` section 12 runs in the existing CI test job on Linux, macOS and
Windows. It uses the LAN address of the runner, so that the host sees the member as
another device (a request from 127.0.0.1 counts as this device). It SKIPs when the
runner has no LAN address. It uses `check_host()`, so it needs no broadcast.

1. The member's chat runs on the host's model and gives the host's own answer at
   temperature 0.
2. The test takes a ticket and keeps it. It sends three questions 0.2 s apart. Each
   gets `queued` with `ahead` 1, 2 and 3. It frees the ticket. The answers finish in the
   order sent.
3. The host's status and events have no question text.
4. `/api/chat` from the LAN address with a wrong code gets 401; with the room code, 200.
   `/api/room/info` with the group code gets 401.
5. A client that closes while it waits leaves the queue in 5 s or less.
6. With 20 tickets held, the next question gets 429 before any event.
7. `check_host()` refuses a fake host that answers with a wrong proof, and sends it no
   code.

`tests.test_desktop`: `_identity()` runs before the import of `webview`; a failing
PyObjC import does not stop the window; `start()` gets `icon`, and the retry order is
as in A2; each icon file exists with the sizes in A3.

`tools/ui_screens.py`: a member screen with a host model shows "Model: …" and step 1
done; the waiting text shows.

Manual check on a Mac: start from `install.sh`, look at the Dock, the menu bar and
Cmd+Tab. Manual check of the mark at 16 px in a browser tab.

The `.dmg` job builds with the new names, and its self test passes.

*Drafted with EGM*
