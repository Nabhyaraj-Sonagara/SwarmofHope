# Consolidated Review: app-identity-and-room-chat.md (draft 1)

Date: 2026-12-10. Reviewers (EGM, run in parallel, direct dispatch): Zoom Out and
Inventive Catalyst (Stage 5); Comprehension (Stage 6); Design Critic, Structural and
Style (Stage 7); Implementation Readiness, Codebase Details and Style (Stage 9). Each
finding gives the reviewers who raised it and how draft 2 resolves it.

## 🔴 Blockers

| # | Finding | Raised by | Resolution in draft 2 |
|---|---|---|---|
| B1 | The privacy claim is false: the first stage gets the token ids of the question, the last stage sends back candidate ids. | Design | B6 states what each device sees. Screens say "Your chats show only on this device", not "private". Risk row added. Host-held first and last layers in Alternatives and Future. |
| B2 | A member cannot tell which beacon is its host's. Beacons have no room code. Any device that beacons `room: true` gets the code (today too, in `_join_app`). Probes of other hosts would trip their rate limits. | Design, Zoom Out, Readiness, Codebase | New B1: hello with nonce; host proves the code with HMAC over a PBKDF2 key (200 000 rounds) salted with its id; the member sends the code only after the proof. Once per 10 s per host id, also with lending off. `_join_app` uses the same check (P7). |
| B3 | The handler/queue contract is not defined: `_allowed()` returns a bool, 429 must come before the headers, no queue API. | Readiness | B4 gives the `Queue` API and the order (join before `send_response`). `_allowed()` returns `"local"`, `"group"`, `"room"` or `None`. |
| B4 | Section 12 cannot test anything with two apps on 127.0.0.1 (`_local()` and the throttle skip loopback); it would SKIP with no broadcast. | Codebase, Readiness | Section 12 uses the runner's LAN address and `check_host()`, so it needs no broadcast. |
| B5 | CUJ 5: nothing links the 15 s poll to the open request; the 300 s timeout is shorter than a model load (up to 1800 s) and longer than a sleep. | Comprehension, Inventive, Design, Codebase, Structural | Keepalive comment every 2 s in every phase, the load too. The member ends the answer after 20 s with no byte. CUJ 5 says 20 s. |

## 🟡 Major

| # | Finding | Raised by | Resolution |
|---|---|---|---|
| M1 | The "one session per stage" reason for no concurrency is false (`Stage` keeps 8 sessions). | Inventive | Alternatives row corrected: possible, but KV memory and heals; the owner asked for a queue in send order. In Future Improvements. CUJ 3 says the answers start and finish in order. |
| M2 | The 1024-token cap for members makes them second-class and gives the host priority, against a Non-Goal. | Inventive, Zoom Out | Removed. One limit for all: 4096 new tokens, 8192 prompt tokens. |
| M3 | A deque plus `gen_lock` is two locks for one thing. | Zoom Out | The FIFO `Queue` replaces `gen_lock`; `busy` reads from it. |
| M4 | Per-IP ticket limits are speculative and count a member and its phones as one. | Zoom Out, Inventive, Comprehension, Codebase | Only a global cap of 20. Risk row says when to add a device limit. |
| M5 | Proxying `/v1/chat/completions` was not asked for, breaks OpenAI clients with `data:` queue events, and cannot detect a closed non-stream client. | Zoom Out, Design, Readiness, Codebase | Members' `/v1` stays local (Non-Goal). On the host, `/v1` streams get only comment lines while they wait; non-stream behaviour documented. |
| M6 | Removal in 3 s cannot work: the first write to a closed socket usually succeeds, across two hops. | Design, Readiness, Codebase | `select` and `recv(MSG_PEEK)` every 0.5 s. CUJ 4 says 5 s. |
| M7 | Old-host detection is wrong: an old host answers 401, not 404, and each poll counts as a wrong code. | Design | Hello needs no code; the `Server` header gives the old version. A 401 on info drops the host and checks again. |
| M8 | macOS: pywebview reads `localizedInfoDictionary() or infoDictionary()`, two objects; the app switcher name does not change at run time; non-framework Pythons. | Design, Codebase | Set both dictionaries before `import webview`. Goal 1 and CUJ 1 drop the app switcher. Risk row and a manual Mac check. Non-framework case stated. |
| M9 | `connected` already means lending contact. | Readiness, Codebase | New field `host_connected`. |
| M10 | A member with no model of its own cannot send (`status.model` gate in `app.js`). | Codebase | B7: the composer is ready with `host_model` and `host_connected`. |
| M11 | Section 10 asserts the old member behaviour; phases did not leave tests green. | Readiness, Codebase | "Section 10 Changes" written out. Each phase carries its own test changes. |
| M12 | File list incomplete (CLI texts, version in `pyproject.toml`, dmg texts, `icon-1024.png`, Linux launcher icon, Create/Modify marks). | Readiness, Codebase, Zoom Out | Target Files table rewritten with actions and exact files. A1 lists the CLI texts. |
| M13 | The pywebview `icon` claim had no source; the `>=6` pin conflicted with the `TypeError` fallback; the fallback today drops all options. | Zoom Out, Design, Readiness, Codebase | Source lines from pywebview 6.2.1 cited. Keep `>=5`. Retry order: all options, without `icon`, none. |
| M14 | Terms not defined: lend, beacon, phone link, group code, this device, start list, composer, chain. | Comprehension | Terms list in the Overview. |
| M15 | Risks table lacks queue wait, host sleep and model load rows. | Structural | Rows added. |
| M16 | Alternatives give reviewers and the owner as reasons, with no link; no alternatives for auth or privacy. | Structural, Design | Technical reasons only. Rows added for a per-member token, a plain HMAC and host-held layers. |
| M17 | Goal 4 cannot be measured; lines vanish at 16 px. | Style | Goal 4: dots at least 2 px at 16 and 32 px; lines from 48 px. The 16 px drawing has no lines. |
| M18 | Claims without evidence ("a few milliseconds", "full speed", "usually too small"). | Style | Removed or replaced with facts. |
| M19 | Several names for one idea (mark, logo, icon; requester, address). | Style | Terms list defines mark and tile; "asker" for the person who asks. |

## ⚪ Nits

| # | Finding | Raised by | Resolution |
|---|---|---|---|
| N1 | `/api/room/info` fields `answering` and `waiting` unused on the member. | Zoom Out | Removed. |
| N2 | A3 grid numbers are too detailed for a design. | Zoom Out | Concept and tiles stay; numbers live in `make_icons.py`. |
| N3 | Windows shortcut has no AppUserModelID. | Design | Future Improvements: PowerShell has no plain API for the property. |
| N4 | Icon size test needs a reader; Pillow is not installed in CI. | Readiness | Read PNG IHDR and ICO headers with `struct`. |
| N5 | Queue test with 6 tokens can finish before any `queued` event. | Readiness | The test holds a ticket. |
| N6 | Models select and `/v1/models` on a member undefined. | Readiness | B7 defines both. |
| N7 | Keepalive must end with a blank line, or the page drops the next event. | Codebase | `: waiting\n\n`. |
| N8 | CUJ 5 said "toast"; errors show in the answer. | Codebase | Fixed. |
| N9 | Diagram block has no language; links are code text; Additional Resources placement. | Structural | `text` tag, relative links, section moved after Open Questions. |
| N10 | Goal 2 and Goal 7 have no journey. | Structural | CUJ 1 covers Windows and Linux; CUJ 2 covers Goal 7. |
| N11 | Long sentences, -ing nouns and passive voice (STE). | Style | Rewritten. UI strings follow the app's word rules (they keep "Looking for the room host…"). |
| N12 | "Drafted with EGM" gives no information. | Style | Kept: it marks EGM documents for the EGM tools. |
| N13 | "Open Questions: None" was not true in draft 1. | Design | Draft 2 answers each open item in B1 and B6. |

One nit (N12) was declined, with its reason. No other finding was rejected.
