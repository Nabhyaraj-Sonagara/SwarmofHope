# Stage 1 peer review: local-network swarm app

Reviewed: `origin/main` at `6926ea3`, which holds the app, the swarm engine, the web UI and the installers.
Reviewer: Claude, at the request of Nabhyaraj-Sonagara. Date: 2026-12-10.

I read all of the Python files and the web UI, and ran these tests:

- `swarmofhope selftest`: passes.
- `python -m tests.test_app`: passes.
- `tests/test_reference.py`: not run, because torch is not installed here.

Each finding has a severity:

- **High** means it can break an answer, hang, or leak data under normal use.
- **Medium** means it is wrong under load or under a hostile LAN peer.
- **Low** means tidy-up.

Each finding is marked **Fixed** (fixed in this change, with a test) or **Open** (follow-up work).

## Summary

The core works and is easy to follow:

- the wire format has no pickle, and payloads are numeric-only with a size cap;
- stale requests are refused with epoch fencing;
- healing works by replaying the work so far;
- a workers-fetch-only-their-layers path is covered by an end-to-end test.

The weak spots are thread safety in the coordinator, bad input reaching the sampler, and an unencrypted, mostly unauthenticated worker port. None of these block the single-user LAN demo. All of them block "a group of people".

## High

| # | Where | Problem | Status |
|---|---|---|---|
| H1 | `coordinator.py` `_spawn_once` | The `_beating` check-and-set ran without a lock. Two heartbeat ticks could start two `info` calls on the same control link at once, and the replies could interleave on one socket. | **Fixed**: check-and-set under `_beat_lock`. |
| H2 | `coordinator.py` `beat()`, `_heartbeat_loop`, `generate` | `Device` fields (`state`, `latency_ms`, `info`, `name`) and `self.stats` are written from heartbeat threads, the generate thread and HTTP threads, with no lock held. `status()` reads them under `self.lock`, but the writers don't take it. Under CPython this mostly works because of the GIL, but compound updates (`state` + `latency_ms` + `log`) can be seen half-done. | **Open**: take `self.lock` for state changes in `beat()` and `generate()`, or give each `Device` its own small lock. |
| H3 | `coordinator.py` `generate`, sampling | `rng.choice(p=p/p.sum())` on float32 logits can raise `ValueError: probabilities do not sum to 1`. That kills the answer mid-stream. | **Fixed**: `sample_index()` normalises in float64. Tested. |
| H4 | `coordinator.py` `generate` / `server._chat` | There was no context cap. `max_new` went up to 4096 on top of any prompt, so the KV cache on every stage grew without bound, and positions ran past `max_position_embeddings`. | **Fixed**: the prompt is refused with a 400 when it is over the model's limit, and `max_new` is trimmed to fit. Tested. |
| H5 | `server.py` `_chat` | `temperature` came straight from `float(...)`. NaN or inf gave NaN probabilities. A negative value silently became greedy. A string gave a 400 with a Python error text. | **Fixed**: `_number()` accepts only finite values in [0, 2], with a clear message. Tested. |
| H6 | `coordinator.py` `generate` `finally` | After a failure, `reset` was sent to every device in the old chain, including the one that just died, waiting 3 s for each. That added seconds to every heal. | **Fixed**: dead and failed devices are skipped. Their sessions die with them. |
| H7 | `worker.py` (`--code` optional) and `protocol.py` | A worker started without `--code` takes `assign` and `forward` from any coordinator on the LAN. All traffic is plaintext TCP, so anyone on the Wi-Fi can read prompts as hidden states and the answers' top-k. The README says so, but the default is the unsafe one. | **Open**: make `--code` required unless `--insecure` is given. Longer term, wrap both links in TLS with a key derived from the group code (PSK). The brief already assumes this for v2. |

## Medium

| # | Where | Problem | Status |
|---|---|---|---|
| M1 | `model.py` `Stage._cache` | With 8 sessions it drops the oldest by insertion order. Once batching lands (brief goal), a long live answer is the oldest one and gets evicted mid-answer. | **Open**: evict by last use, and never evict a session touched in the last N seconds. |
| M2 | `coordinator.py` `status()` | It read every `config.json` on disk on every UI poll (every 0.7–1.5 s per open tab). | **Fixed**: a 5 s cache, cleared when a download finishes. |
| M3 | `server.py` `/api/models/download` | Two clicks could both see "not downloading" and start two writers into the same folder. | **Fixed**: check-and-set under `c.lock`. |
| M4 | `worker.py`, `RemoteWeightStore` | The worker fetches whatever `weights_url` the coordinator sends and reads each tensor into memory with no size check. A hostile coordinator, which is possible when there is no `--code` (H7), can make a worker fetch any LAN URL (SSRF) or run out of memory. | **Open**: only accept a `weights_url` on the coordinator's own IP, and check `Content-Length` against the index. |
| M5 | `server.py` `_given_code` | The group code is accepted in `?code=`. The redirect strips it, but the first request still lands in browser history, proxy logs and the `Referer` of anything loaded before the redirect. | **Open**: keep it (it makes phone join links work), but add `Referrer-Policy: no-referrer` and document that the link is a secret. |
| M6 | `server.py` `/api/join` | Any code holder can register any port on their own IP. That is acceptable within a trusted group, but it lets one member point the coordinator at a non-worker service, which then gets heartbeats every second. | **Open**: check the `info` reply's shape before marking the device online. |
| M7 | `server.py` `_local()` | Every request from 127.0.0.1 skips the group code. On a shared machine, any local user or process can drive the app and download weights. The Origin check stops browser-based attacks, but not a local process. | **Open**: acceptable for v1. Note it in the README. |
| M8 | `server.py` CSP | `style-src 'unsafe-inline'` was needed only because `app.js` set `style="width:…"` attributes. | **Fixed** with the UI redo: styles are set through `element.style`, and the CSP is now `style-src 'self'`. |
| M9 | `coordinator.py` `ensure_ready` | It holds `gen_lock` for the whole plan and load, which can take up to 1800 s. During that time every other chat request blocks with no feedback. | **Open**: return "loading" quickly to callers other than the first. |

## Low

- L1: `plan.py` `split()` and `node.py` repeat logic now in `coordinator.split_layers` and `worker.StageHost`, `top_k_pack`. They are kept for the "stage 1 tools" CLI. Either share the code or mark them as legacy.
- L2: `sysinfo.free_memory` on macOS counts inactive and purgeable pages as free. That is optimistic, so the planner can overcommit and the OS will swap. Use about half of the inactive pages.
- L3: CI runs `tests.test_app` only on Linux and macOS. Windows runs only `selftest`. Process kill and heal are not tested on Windows.
- L4: `generate` reports `finish = "length"` when the context trim (H4) shortened `max_new`. OpenAI clients will read that correctly as "length". The message could say why.
- L5: `heals > 3` gives up for the whole answer, even if each heal moved forward. Count heals that made no progress instead.

## Where stage 1 differs from `concepts_brief.md`

These are expected for a first stage. They are listed so that nobody mistakes them for done.

- **One answer at a time.** `gen_lock` serialises everything. The brief's goal is 500 questions in 30 minutes with batching. Batching needs per-session positions in one forward pass and M1.
- **Dense float32 models.** The brief targets 4-bit MoE (~30B in v1). Memory per parameter is 4 bytes here, against about 0.55 in the brief.
- **Healing replays the whole prompt and every token from the start on the new chain.** That is correct, but slow for long contexts. The brief's design is a spare neighbour stage in RAM plus recompute only up to stage k, and it is not built yet.
- **The coordinator is the single place that holds epochs and plans.** That matches the brief. The coordinator does not heal itself, which also matches.
- **No routing records or golden test.** These matter once MoE lands.

## Tests added

The new section 4b in `tests/test_app.py` checks:

- bad `temperature` values get a 400;
- a prompt over the context limit gets a 400;
- float32 sampling never raises.
