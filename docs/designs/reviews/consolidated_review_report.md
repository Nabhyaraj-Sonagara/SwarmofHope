# Consolidated Review: clear-ui-and-desktop-app.md (draft 1)

Date: 2026-12-10. Reviewers (EGM, run in parallel): Zoom Out, Inventive Catalyst (Stage 5);
Comprehension (Stage 6); Design Critic, Structural, Style (Stage 7); Implementation
Readiness, Codebase Details, Style (Stage 9). Each finding below gives the reviewers who
raised it and how draft 2 resolves it.

## 🔴 Blockers

| # | Finding | Raised by | Resolution in draft 2 |
|---|---|---|---|
| B1 | pywebview starts in private mode, so `localStorage` (chat history) is lost on every launch. | Inventive, Zoom Out, Design | `webview.start(private_mode=False, storage_path=<data_dir>/window)`. Risk table notes that each window mode keeps its own history. |
| B2 | The single-instance probe checks one port, but `serve()` moves to the next free port. SO_REUSEADDR on Windows lets two servers bind one port. Two quick launches race. | Design, Zoom Out, Inventive, Codebase | The app writes `app.json` (pid, port) in `data_dir`. A launch probes that port first, then 8470. `allow_reuse_address` is off on Windows. Probe timeout 2 s with one retry. |
| B3 | App lifetime: a Chrome handoff exits at once and stops the coordinator; a console-less launch that falls back to a tab cannot be stopped. | Readiness, Design, Inventive | Only the pywebview mode ties lifetime to the window. In the browser modes the app stops when no page on this device has polled `/api/status` for 60 s. |
| B4 | `tests.yml` is not in the file list; it installs only `.[app]` and skips `test_app` on Windows. | Readiness, Codebase | `tests.yml` added. Desktop unit tests go in a new `tests/test_desktop.py` that runs on all three systems. |
| B5 | The Verification test for `open_window()` would hang (it waits for Ctrl+C). | Codebase | `open_window()` returns at once in the browser modes; the caller waits. |
| B6 | Windows PyInstaller workflow: the self test does not wait, and a second `gh release create` fails. | Readiness | B5 (Windows download) moved to Future Improvements, as Zoom Out also asked. |
| B7 | No Risks & Mitigations section. | Structural, Design | Section added. |

## 🟡 Major

| # | Finding | Raised by | Resolution |
|---|---|---|---|
| M1 | "Devices" names two dialogs (CUJ 2 vs A2/A3). | Comprehension, Inventive, Readiness, Design | One "Devices" dialog: connect a device (room + address), then how the model is split, then recent events. The header button and "Add a device" both open it. |
| M2 | Step 2 is optional but blocks step 3; the Skip flag is extra state. | Inventive | Step 3 is current as soon as a model is ready. Step 2 is an optional row with a button. No flag. |
| M3 | Word list incomplete (subtitle layers, "lends its memory", "group code", heal notice, "Loading layers", server pages). "Details dialogs" undefined. | Readiness, Style, Comprehension, Design | Full string table in A3. Goal 3 scoped to the main screen; technical facts stay only in the device dialog and the "How the model is split" section. CI check for banned words on the main screen. |
| M4 | Two start paths (`desktop._start`, `app_main`). | Zoom Out | `desktop.main` calls `app_main`. One path. |
| M5 | Chromium app tier too wide; paths unspecified; snap profiles fail. | Zoom Out, Inventive, Readiness, Design | Linux only, `shutil.which` names listed, no `--user-data-dir`. Headless Linux (no DISPLAY/WAYLAND_DISPLAY) opens nothing. |
| M6 | Linux pip install gives no pywebview backend. | Readiness, Design | Stated: app-browser mode is the expected Linux path. |
| M7 | Launcher icons: `.lnk` needs `.ico`; Linux icon path depends on Python version; hand-made Mac `.app` duplicates the dmg. | Readiness, Codebase, Zoom Out, Design | `make_icons.py` writes `icon.ico`. Installers copy the icon to the install folder. No hand-made Mac `.app`. |
| M8 | Toast sources: download errors arrive in status, not `alertErr`; dedupe; no toasts on first poll. | Design, Zoom Out | A5 specifies poll diffs with dedupe and a first-poll skip, built on `notification()`. |
| M9 | Start list misses `model_error` and plan-loading states; render key misses remote count. | Codebase, Readiness | A1 table has rows for both; key defined. |
| M10 | Tests do not exercise the changed paths (Add-by-address already inline; no no-model run; alert stub needs init script). | Readiness, Codebase | Bad-repo Download triggers the toast; a no-model app is started for the step-1 check; `add_init_script` stub. |
| M11 | Installer details: `$LASTEXITCODE` fallback, worker role and Termux skip launchers. | Readiness | Specified in B4. |
| M12 | Open Questions already answered; owner quote unsourced; alternatives for single instance and fallback missing; "coordinator" undefined. | Structural, Comprehension, Style | Fixed. |

## 🟢 Nits (all applied)

Header label width with ellipsis; toasts above the composer on phones; Send button is
icon-only (A4 text corrected); "Devices · N" counts online devices that help, this device
included; `.catch` added to `poll1` calls; CUJ 4 full Given/When/Then; `####` headings;
links in Additional Resources; STE rewrites; `<name>` in backticks; reuse `progressBar()`,
`notification()`, `button()`, `mac_entry.py`.

## Traceability

Every finding above maps to a change in `docs/designs/clear-ui-and-desktop-app.md`
draft 2 (Status: Reviewed). No finding was rejected.
