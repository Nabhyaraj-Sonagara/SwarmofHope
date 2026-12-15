# Design: Guess Ahead (Speculative Decoding) and a Battery-Aware Live Split

**Author:** Nabhyaraj-Sonagara
**Status:** Built, tested on one computer. Not tested yet on real phones, PCs and Macs together.
**Date:** 2026-12-12

## Overview

Swarm of Hope splits one model over several devices. Each token makes one trip through the
chain of devices, so the Wi-Fi time between devices is often the slow part. The network now has
mostly PCs and Macs, and some phones.

This design adds two things:

1. **Guess ahead.** A drafter guesses the next tokens. The chain checks all the guesses in one
   trip. One trip can then make more than one token.
2. **A battery-aware live split.** Each device reports its battery, charging, CPU load and heat.
   The app gives fewer layers to a weak device, and moves layers **during** an answer, with no
   restart.

Terms in this document:

- **Chain, stage, epoch.** The chain is the list of devices that hold the layers, in order. Each
  device holds one stage (a range of layers). Each new assignment has a higher epoch number.
- **Drafter.** The part that guesses tokens: prompt lookup or a small draft model.
- **Rows.** The tokens that go through the chain in one trip: the last token and the guesses.
- **KV cache.** The keys and values of each layer for the tokens of a chat.
- **Factor.** A number from 0.05 to 1 for each device. Battery, load and heat make it lower.

## 1. Guess ahead

### 1.1 Flow of one round

1. The coordinator asks the drafter for k guesses (k is 1 to 8, see 1.4).
2. It sends `[last token] + guesses` through the chain as one `forward` with `rows = k + 1`.
3. Each stage runs all rows in one pass (one matrix multiply for k + 1 positions).
4. The last stage returns the top_k token ids and logits for **each** row
   (`kind: "topk_rows"`, shape `(rows, 2, top_k)`). top_k is the sampling top_k (40 by default).
5. The coordinator keeps the guesses that the big model agrees with, and adds one token from the
   big model after them (see 1.2). It sends `kept + 1` tokens to the user.
6. The next round starts at `pos + 1 + kept`.

### 1.2 Which guesses to keep

- **Greedy (temperature 0).** Keep guess i when it is the top token of row i. At the first
  miss, use the top token of that row. The answer is the same as with no guesses (tested).
- **Sampling.** Accept-or-resample (Leviathan et al., 2023): keep guess x with probability
  `min(1, p(x) / q(x))`. On a miss, draw from `max(0, p - q)`, normalised. p is the big model's
  top-k distribution from those logits, the same distribution that sampling with no guesses uses. For prompt lookup, q is 1 for the guessed token. The first
  token follows p (tested with 40 000 draws).

### 1.3 Rolling back rejected guesses

Each stage writes keys and values for all rows. The next round starts at `pos + 1 + kept`, which
is before the rejected rows. `Stage._cache` cuts the cache to the start position when the cache is
longer, so the rejected rows are gone. No extra message is needed. A test with random guesses
(almost all wrong) gives the same tokens as one device.

### 1.4 Drafters and k

- **Prompt lookup.** Find the newest place in the chat where the last 3 (then 2, then 1)
  tokens occur, and copy the tokens that came after. Copies can overlap, so a repeating run gives
  many guesses. No extra model.
- **Draft model.** A small model with the same token ids (checked by comparing the
  `tokenizer.json` vocabularies). The coordinator device holds all of it. It uses at most 25% of
  the memory budget of that device. Example: Qwen2.5-0.5B-Instruct for Qwen2.5-3B or 7B.
- **Mode `auto`.** Use a draft model if one fits, else prompt lookup.
- **k control.** k goes up by 1 when all guesses are kept and down by 1 when fewer than half are
  kept. After 3 rounds of misses at k = 1, guessing stops for 16 tokens (then 32, 64, up to 128)
  and starts again. This limits the cost of bad guesses (see section 3).
- **Older workers.** Workers report `features`. If a device in the chain has no `verify`
  feature, the coordinator sends no guesses.

## 2. Battery-aware live split

### 2.1 What each device reports

`sysinfo.power()` (cached 10 s) returns `battery`, `charging`, `load` and `hot`:

| System | Battery | Load from other work | Heat |
|---|---|---|---|
| Linux | `/sys/class/power_supply` | `/proc/stat` minus this process | thermal zones |
| Android (Termux) | `termux-battery-status` | `/proc/stat` | thermal zones |
| macOS | `pmset -g batt` | load average | `pmset -g therm` |
| Windows | `GetSystemPowerStatus` | `GetSystemTimes` minus this process | none |

The load does not count the CPU time of Swarm of Hope itself, so a device does not lose layers
because it works for the swarm.

### 2.2 Factor and split

`balance.power_factor()`:

- Battery and not charging: below 10% gives 0.05, below 20% gives 0.2, below 40% gives 0.45,
  below 70% gives 0.75, else 0.9. Charging or no battery gives 1.
- Load: times `max(0.3, 1 - 0.7 x load)`.
- Hot: times 0.5.

The split gives layers in proportion to `memory budget x factor`, never more than the memory
budget. A device with a factor below 0.1 sits out when the other devices can hold the model.
Desktops (no battery) get layers by free memory and load.

### 2.3 Moving layers during an answer

The balance loop runs every 2 s. It makes a new split when the factors change. It moves only when
at least `max(1, layers / 12)` layers change, and not within 20 s of the last move.

1. **Prepare.** Each device gets `prepare` with its new range and the next epoch. It loads the
   new stage beside its current stage. It reuses the layer objects that it already holds, so
   only new layers use more memory. The answer goes on during this time.
2. **Switch.** At a token boundary (between two rounds), the coordinator:
   - asks the old owners for the keys and values of each moving layer (`export_kv`),
   - sends `commit` to every device (new epoch; each device keeps the cache of the layers that it
     keeps),
   - sends the moved keys and values to the new owners (`import_kv`),
   - releases devices that left the chain.
3. Heartbeats accept the old and the new epoch during the switch.
4. If a step fails, the existing heal path replays the prompt and the tokens on the devices that
   are left.

When no answer runs, the switch happens at once.

The user sees one notice: "The devices shared out the work again, because a battery, the heat or
other work changed. The answer went on."

## 3. Measurements

`python tools/bench_speculative.py` on one Linux computer (4 CPU cores), 3 worker servers on
localhost, model with the shape of Qwen2.5-0.5B (24 layers, hidden 896, vocabulary 151 936),
**random weights**, 96 new tokens, greedy. `--delay-ms` adds a wait to each trip through each
device, to act like Wi-Fi.

A random model does not write real text, so it cannot show how many guesses a real drafter gets
right. So an "oracle" drafter knows the right next tokens and is right with a set chance for each
guess. The compute, the protocol and the rollback are real. All runs gave the same tokens as the
run with no guesses.

| Delay per device per trip | No guesses | 0% right | 50% right | 80% right | 100% right |
|---|---|---|---|---|---|
| 0 ms | 17.0 tok/s | 14.8 (x0.87) | 14.7 (x0.87) | 19.8 (x1.17) | 55.0 (x3.25) |
| 5 ms | 13.6 tok/s | 12.6 (x0.93) | 12.0 (x0.88) | 15.7 (x1.15) | 42.2 (x3.09) |
| 20 ms | 8.5 tok/s | 7.7 (x0.91) | 7.8 (x0.92) | 13.0 (x1.53) | 35.6 (x4.20) |

Tokens per trip: 1.0, 1.0, 1.09, 2.57 and 7.92.

What this shows:

- Guesses help more when the network is slower, because they save trips.
- Bad guesses cost about 10%: the pause in 1.4 stops most of the cost (before the pause, 0%
  right was x0.41 at 0 ms).
- On one CPU, each extra row costs real compute in the last stage (the vocabulary of 151 936 is
  large). Spread over real devices, this cost is shared.

Live move (same setup, no delay): device 2 drops to 25% battery at token 20. One move, a pause of
14 ms at the switch, 0.8 MB of keys and values moved, no heal, same tokens.

Not measured yet:

- How many guesses a real Qwen2.5 draft model or prompt lookup gets right on real chats. Run the
  app with real weights and read "kept" in the Devices dialog.
- Real Wi-Fi between real phones, PCs and Macs.

## 4. Tests

`tests/test_speculative_balance.py` (runs on Linux, macOS and Windows in CI):

1. Accept-or-resample keeps the big model's distribution. k control and the pause.
2. Prompt lookup.
3. Stage reuse and moving a KV cache.
4. Greedy answers are the same with no guesses, prompt lookup, a draft model with the same weights
   (every guess kept), a draft model with other weights, and random guesses (guessing pauses).
5. Sampling with guesses; a worker of an older version gets no guesses.
6. Power factors, split weights, `sysinfo.power()`.
7. A device on a low battery gives up layers while an answer runs. Same tokens, no heal.
8. A move with no answer running; a device at 5% leaves the chain.

## 5. Limits and next steps

- The draft model runs only on the coordinator device. A draft model on another fast device would
  need one more message per round.
- Int8 weights (done: the "Compact" setting, see the README) make the memory budget bigger, so a
  draft model fits more often. The draft model itself stays float32, for speed.
- iPhone and iPad cannot report a battery to the app, because they do not run a worker.
