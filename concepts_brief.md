# SwarmofHope: Pooled, Self-Healing MoE Inference on Community Hardware

* **Author:** Nabhyaraj-Sonagara
* **Date:** 2026-11-28

## Overview

SwarmofHope lets a group of people pool their desktops and laptops to run large Mixture-of-Experts (MoE) language models that none of them could run alone. No cloud AI provider is involved, and there is no money. You pay for your use by lending your computer's spare capacity.

Machines in a group split a 4-bit model by layers (pipeline parallelism) and answer large batches of questions together. An example is 500 questions in about 30 minutes, which is roughly 83 output tokens per second overall with about 100 answers in progress at once. When a machine leaves, the work continues on the remaining machines without losing finished answers.

**v1 is for trusted groups on one local network**: your own devices, or people you invited and vouched for. Open groups where strangers can join come later as an opt-in. They are clearly labelled and carry a privacy warning, because anyone running the middle layers of a model with public weights can largely reconstruct the text (see Analysis §1). A thin global layer for discovery and reputation belongs to that later, open phase. It never carries model traffic.

The user interface is one web app built on the IBM Carbon Design System. v1 ships a local OpenAI-compatible batch API, a thin CLI that uses it, and one local Carbon page served by the Python node. The desktop wrapper, hosted web interface and mobile app shell come later from the same codebase.

**Targets:**
- **v1:** a 30B-class MoE with about 3B parameters active per token (about 17–19 GB at 4-bit).
- **Stretch:** a ~70B-class 4-bit MoE on 7 or more desktops that survives 2 of them leaving, at a stated minimum throughput.

Trillion-parameter models are dropped for now.

**Review history:**
- **First pass:** 7 Goldfish lenses (architecture, scope, user experience, implementation readiness, technical accuracy, structure, inventive transforms).
- **Revision:** updated with the author's decisions.
- **Second pass:** a focused re-review by the architecture, technical-accuracy and scope lenses, whose corrections are folded in below.

**Token budget used for every number below: 200 prompt tokens + 300 answer tokens = 500 tokens per sequence**, about 100 sequences in flight. Where a figure for long contexts (1,500 tokens) matters, it is given separately.

## Analysis

### 1. Privacy: what is possible, and the chosen model

Running the embedding and output head on the requester's machine keeps raw token IDs and final text off the network. It does **not** stop middle nodes from reading the content:
- **The weights are public.** A middle node knows exactly what the requester's first layers computed.
- **The input stays readable.** Each layer adds to the hidden state instead of replacing it, so the input tokens remain recoverable for many layers. Published attacks on split inference recover input text almost perfectly.
- **The answer leaks too.** The last middle node can apply the public output head to its hidden state (the "logit lens" technique) and read off each next token.
- **Scrambling doesn't help.** A node holding the public weights can undo secret rotations, noise or permutations.
- **Cryptography is too slow.** Multi-party computation and homomorphic encryption cost 100–10,000× on consumer machines.

**Decision (author): privacy comes from *who* computes, not *how*.**
- **Default tier: "my devices / vouched members".** Every v1 group is invite-only.
- **Open groups (v2) are opt-in**, labelled, and warn: "Middle nodes can likely reconstruct your prompt and answer."
- **In every tier:**
  - the requester's machine runs the embedding and output head;
  - traffic between nodes uses encrypted, authenticated QUIC with node identity keys;
  - the UI states exactly what leaves the device.
- **When strangers are present (v2):** traffic enters the pipeline through relays inside the group, batches mix sequences from many requesters, and one user's questions are spread across pipelines.
- **No activation logs in v1.** Healing replays from the requester (§3), so no node stores hidden states.

### 2. Capacity: the model, the cache and spares must all fit

KV cache per token for the v1 model:

2 (key and value) × 4 KV heads × 128 dimensions × 2 bytes × 48 layers ≈ 96 KB

**Memory for one pipeline with the spare ring (§3), at the 500-token budget:**

| Item | Size |
|---|---|
| Weights (running copy) | 17–19 GB |
| Spare copy of the next stage on each node, i.e. one extra full model copy per pipeline | 17–19 GB |
| KV cache: 100 sequences × 500 tokens × 96 KB | ≈ 4.8 GB (≈ 2.4 GB at 8-bit) |
| GPU driver context | ≈ 0.3–0.5 GB per GPU |
| **Total including 25% headroom** | **≈ 51 GB** |

Without the spare ring, the same pipeline needs about 29 GB.

At 1,500 tokens per sequence, the KV cache grows to about 15 GB, and one pipeline with the ring needs about 64 GB.

**What machines provide:**
- An 8 GB laptop has about 4–5 GB usable after the OS. Three of them cannot hold even the weights.
- Six 16 GB machines (about 70 GB usable) hold **one pipeline with spares, or two pipelines without spares**, not both. This trade-off between redundancy and throughput is the group's to choose. The capacity dashboard shows it.

**Rules for the spec:**
- **Capacity rule:** usable memory ≥ (copies × weights) + spares + KV budget + driver overhead, with 25% headroom on top.
- **Per-node minimum:** own stage + next stage in RAM (if it holds a spare) + its KV share + OS + 25%.
- **Batch admission:** the number of sequences in flight is capped by the KV memory actually free on each node, not by a fixed target of 100. Nodes enforce this locally by refusing new sequences, and requesters back off when refused.
- **v1 success test:** "Survives departures with zero lost sequences while the remaining memory covers model + cache. Below that, jobs pause and resume when capacity returns."

### 3. v1 healing design (author decision: simplest first)

1. **Full model on every node's SSD.** At 18 GB, disk is cheap. Any node can load any layer range from its own disk without a network download.
   - NVMe at 2–7 GB/s loads a 4 GB stage in about 1–2 s.
   - SATA SSD at about 0.5 GB/s takes about 8 s.
2. **A ring of spare stages in RAM, over the middle stages only.**
   - Each node running a middle stage also holds the *next* middle stage's weights in system RAM, in pinned memory so the GPU can copy it quickly.
   - The last middle stage holds the spare for the first, which closes the ring.
   - The requester's ends are not part of the ring.
   - **Takeover:** when stage *k* dies, the node running *k−1* copies the spare to its GPU and takes over. That is under a second at 6–25 GB/s over PCIe for a ~4 GB stage. Consumer cards on x8 slots and copies from ordinary unpinned memory sit at the low end. It also removes one network hop.
   - **Spares are optional per node.** A node without room for one relies on the SSD fallback, and the dashboard lists "stages without a spare".
   - **Unified memory and CPU-only machines:** on Apple Silicon and CPU-only machines the spare comes out of the same memory pool as the running stage, so it costs the full amount.
3. **Fixed stage map per group.** Every pipeline splits the layers at the same boundaries, so spares always match.
4. **Replay from the requester, as a recompute-only pass up to stage *k*.**
   - The requester holds every prompt and every generated token, and re-sends them as one batched prompt pass.
   - A flag in the frame header marks it as replay:
     - stages before *k* compute their outputs but do **not** write KV, because theirs is still intact;
     - only stage *k* writes KV;
     - stages after *k* are not involved.
   - **Cost at the 500-token budget:** 100 sequences × 500 tokens = 50k tokens, about 300 TFLOP through the whole model (2 × 3B active × 50k).
     - GPU stages: about 10–30 s.
     - An adopted stage running on a CPU: roughly 1–2.5 minutes for its share. Three times longer at 1,500 tokens.
   - Finished answers are never lost.
5. **One coordinator owns epochs, the stage map and admission.** See §12.
   - Every stage assignment carries an increasing epoch number issued only by the coordinator.
   - Nodes drop messages from an older epoch, so a "dead" machine that wakes up cannot corrupt answers.
6. **Failure detection that tolerates Wi-Fi.**
   - Heartbeats go out about every 1 s. "Suspect" only means "send no new work".
   - A node is declared dead after 3–5 s on wired LAN and 10–15 s on Wi-Fi, where power saving and roaming routinely cause 2–10 s gaps.
   - A suspect node that returns within the grace period keeps its epoch and its KV cache, so no replay is needed.
   - A "Leave gracefully" button drains work first.

**Caveats:**
- **The adopting node now does two stages' work.** In a compute-limited system, that pipeline runs at about half speed until the stage map changes. The node either moves the adopted stage onto its GPU (if it has room) or runs it on its CPU. If neither fits, the coordinator admits fewer new sequences. Reserving spare GPU memory on every node was rejected (see Alternatives).
- **Two neighbours dying together.** Node *k−2* adopts *k−1* from its spare. The coordinator then assigns stage *k* to the node with the most free memory, which loads it from SSD. If no node has room, the job pauses and admission shrinks.
- **Rebuilding gives slightly different numbers.** The replay pass is a batched prompt pass, while the original cache was built one generation step at a time. The kernels differ, and so does the order in which numbers are added, so the rebuilt cache differs slightly and near-tied expert routing can flip. This is expected and never treated as an error (see the golden tests in §15).
- **Rebuild-from-neighbour's-log is deferred.** It's added only if measurements show replay is too slow.

### 4. Releasing memory when a requester disappears

A requester that sleeps or crashes is detected by heartbeat, using the same grace periods as §3.6. Middle nodes then free its KV cache all at once, for the whole job on every stage. The job pauses and resumes later through replay.

A separate KV-lease protocol is not needed in v1.

### 5. The requester is a stage, a bottleneck and a single point of failure

The requester runs the first and last layers, including the ~152k-vocabulary output head, which is about 62 GFLOP per step for 100 sequences. Every token of its job passes through its connection twice. A weak requester slows its own job, and if it sleeps, its own job stops.

**Requirements:**
- block sleep while a job runs;
- store job state on disk (prompts, generated tokens, sampling seeds) so a job can pause and resume (milestone M1);
- never charge users for recomputation caused by someone else leaving.

**Deferred to v2:** a capacity pre-check UI and delegating your ends to a desktop you own (a "home node", which is also how phones take part).

### 6. Throughput is limited by compute, not network

- **Bandwidth is negligible.** About 4 KB per token per hop at bf16, so about 330 KB/s per hop at 83 tokens/s.
- **Latency is hidden by batching.** About 5 hops × 20 ms on Wi-Fi (under 1 ms each on wired LAN). With 100 sequences in flight, that delay disappears.
- **Compute and memory reads set the limit.**
  - To keep about 5 stages busy, the 100 sequences move as micro-batches of about 20.
  - At 20 sequences × 8 of 128 experts, about 72% of experts are used per micro-batch, so most of the stage's weights are read on every step. Each sequence also reads its own KV cache every step.
  - **Every CPU-only throughput figure is an unmeasured estimate until the M0 spike benchmarks a real stage.** Memory bandwidth alone would allow a few hundred tokens/s per stage, so the real limit will come from compute or the slowest machine.
- **Per-sequence speed** is the group's total divided by the number in flight: at 83 tokens/s and 100 sequences, about 0.8 tokens/s per answer. Batching trades per-answer speed for total throughput.
- **Answer length:** the target assumes about 300 tokens per answer. Reasoning-style answers of 1,000+ tokens break it.

**Fix:**
- state the token budget;
- assign layers by measured speed, not just free memory;
- for v1, require at least one GPU per stage, or relax the CPU-only target.

### 7. Verification and anti-freeloading (deferred to v2, open groups)

In a trusted v1 group, freeloading is a social problem. **v1 keeps a display-only contribution ledger** (layers × tokens served per node), with no enforcement.

The design below is kept for v2:
- **Receipts prove delivery, not correctness.**
  - Two colluding identities placed back to back can sign each other's receipts.
  - "No same IP range on adjacent stages" applies only to open groups.
  - The last receipt comes from the requester, who has a reason to withhold it. Fix: reserve the requester's credits up front and release them against a hash of the output.
- **Spot-check tolerance gives cheaters room.** Planned checks:
  - compare single stages on identical inputs, using recorded router margins;
  - mix in canary sequences with known answers (they carry no user data);
  - have idle standbys do the checking;
  - roll out in steps: shadow mode, then warnings, then penalties backed by evidence a third node can re-run.
- **Bit-exact integer maths is deferred (author decision).** It would make every machine produce identical output and turn checks into hash comparisons, but it costs speed and custom kernels.
- **Expert-routing records (author decision: record them).**
  - Routing patterns are derived from user content, so they reveal something about it. In v1 they are kept only in memory for the life of each answer, and are written to disk only in test runs.
  - The frame schema has an optional routing field, so v2 checks can use it without a format change.

### 8. Ledger and reputation (v2)

- **Ledger:** an append-only log of requester-signed receipts. Balances are computed from it, not stored. When an offline partition reconnects, a defined merge rule applies (eventual consistency).
- **Credits:** stay in the group where they were earned, decay (for example a 30-day half-life), and follow a published exchange rate.
- **Reputation:** subjective, computed locally through trust paths that start from a group's own members. A group made of fake identities earns no trust outside itself.
- **Vouching has a cost:** the voucher loses reputation if the newcomer cheats.

### 9. The engine: "our own system" stops at the kernels

- **Python owns the distributed system:** discovery, placement, scheduling, healing, accounting.
- **The compute engine sits behind one narrow interface:** `run_layers(layer_range, hidden_states, positions, kv_handle, write_kv=True)`.
- **v1 uses one kernel library**, ggml-class kernels being the leading candidate for mixed consumer hardware, and **one named model family** through a small adapter.

**This interface must be proven before anything else (milestone M0 spike).** The library has to be able to:
- run only a range of layers;
- accept hidden states from outside, not just token IDs;
- keep a batched KV cache for about 100 sequences that can be addressed and freed per sequence;
- skip KV writes for replay passes;
- run in a reproducible mode on at least one backend.

If any of these is missing, the project maintains a fork of the kernel runtime. The plan and schedule must then account for that cost.

### 10. Formats, versions and security of the wire

- **One versioned frame format:** protobuf or FlatBuffers headers plus raw tensor bytes. Fields:
  `protocol_version, model_manifest_hash, pipeline_id, assignment_epoch, job_id, seq_id, step_index, positions, stage_from, stage_to, replay_flag, dtype, shape, payload, routing (optional), trace_id`.
- **Activations travel as bf16** (fp32 in test mode). fp16 can overflow on some models.
- **Never use `pickle` or `torch.load` on peer data.** It lets that peer run code on your machine.
- **Model manifest:** a content hash per shard, quantisation scheme, tokenizer hash, layer ranges and engine numeric class. A pipeline forms only from nodes with identical manifests.
- **v1 version rule:** the handshake rejects mismatched protocol versions with a clear message ("update SwarmofHope on this machine"). Compatibility with the previous version and peer-to-peer release distribution are v2.
- **Traffic** between nodes is encrypted, authenticated QUIC.

### 11. Network and "offline"

v1 groups live on one LAN and work fully offline. Machines find each other through local discovery and join with an invite code.

Regional groups (v2) connect through ISPs. About 10–20% of home connections need hole punching or a relay, and each relay adds a 10–30 ms hop.

The accurate claim: "LAN groups work fully offline; regional groups need the internet but no company server."

### 12. Control plane: one coordinator, requesters run their own jobs

The earlier "each requester heals its own jobs" design had a hole. When a stage dies, every requester using it would try to issue a new epoch and pick a replacement, with no rule for who wins (split-brain). Every requester would also be filling the same nodes' KV memory with no single owner (over-commit).

**v1 design:**
- **Control plane:**
  - Membership, the stage map, epochs and admission are owned by **one coordinator**: the reachable desktop with the lowest node ID.
  - It holds a renewable term lease. If it disappears, the next-lowest desktop takes over once the lease expires.
  - The coordinator's state is small and can be rebuilt from what nodes report.
- **Job plane:** requesters still schedule, batch and replay their own sequences.
- **Admission:** nodes enforce their KV limits locally. Requesters back off when refused.
- **Later:** a Raft group of reliable desktops replaces the single coordinator if groups grow.

### 13. Stretch goal: a ~70B-class MoE (author decision; replaces trillion-scale)

**Author's plan:**
- 5–10 desktops with at least 42 GB of VRAM in total run a ~70B 4-bit MoE (about 38–42 GB of weights).
- Attention, the KV cache and the most-used experts sit in VRAM. The remaining experts sit in RAM and run on the CPU, so no weights cross PCIe each step.
- The setup survives 1–2 desktops leaving.

**Corrections from stress-testing and re-review:**
- **Choose the model first.** Real MoE models of this size have 32–48 layers, not the 80 of dense 70B models.
  - Standard attention: about 130–190 KB of KV cache per token.
  - Hybrid or compressed attention: about 25 KB per token.
  - At the 500-token budget × 100 sequences, that's about 6–10 GB with standard attention, or about 1–2 GB hybrid. At 1,500 tokens, about 20–30 GB vs 4 GB.
  - Few MoE models sit at exactly 70B; nearby options are mostly 80B or 100–120B.
- **42 GB of VRAM covers the weights only.** The fast mode needs:

  (weights + 8-bit KV) × 1.25 + 0.3–0.5 GB driver context per GPU

  That is roughly 55–65 GB across the group at the 500-token budget, plus room for the adopted stage after a loss.
- **Why CPU-run experts slow down batches.** The CPU computes 50–100× slower than a GPU. Even if only 15–30% of routed tokens land on CPU-held experts, the CPU becomes the slowest stage.
  - Treat CPU-run experts as a **degraded mode** after node loss, not the default.
  - Before committing, measure the share of routed tokens each expert receives at the real batch size, not just which experts get used.
  - "No copying across PCIe" holds for weights. Activations for CPU-routed tokens still cross PCIe, but they are small.
- **What "survives 2 leaving" requires:**
  - On 5 desktops, losing 2 removes about 40% of VRAM. At least one stage then runs on a CPU, and replay through it takes minutes.
  - With 5–7 desktops there is only one pipeline, so every loss stalls the whole group.

**M4 entry criteria:**
- a model with compressed or hybrid attention preferred;
- at least 7 desktops;
- the 2-loss case worked out as a VRAM/RAM budget;
- a stated minimum total throughput after 2 losses;
- a stated maximum stall time per replay.

**Throughput** is stated as one total figure, derived from the slowest stage's time per micro-batch and the number of micro-batches in flight. Per-sequence speed is that total divided by the number of sequences.

Trillion-scale is revisited only after M4 works.

### 14. User experience (Carbon)

Each item is marked **[v1]** or **[later]**.

- **[v1] One programmatic surface.**
  - A local OpenAI-compatible batch API: JSONL in, results streamed out, resumable jobs. Existing clients and tools work with it unchanged.
  - The CLI is a thin client of that API, not a second code path.
  - The API is protected by a per-install token and an Origin-header check.
- **[v1] One Carbon page (milestone M3).** It shows:
  - group members and their status;
  - a jobs `DataTable` with progress per row;
  - job states as icon + text `Tag`s (never colour alone): Queued, Running, Recovering, Slowed, Paused, Failed with a reason, Done;
  - routine recovery as a calm `InlineNotification`;
  - the contribution ledger;
  - a "Leave gracefully" button;
  - a basic resource cap (max RAM, VRAM and disk).
- **[v1] Plain vocabulary by default:** Group, slice of the model, backup, recovered automatically. Engineering terms appear in an "Advanced" view with `Toggletip` explanations.
- **[later]**
  - first-run `ProgressIndicator` wizard;
  - trust-tier `Tag`s (v1 has only one tier);
  - contribute only when plugged in or idle;
  - "what my machine is doing" panel;
  - hardware check before joining;
  - recovery phrase;
  - QR pairing of phones;
  - home-node delegation;
  - discovery list ranked by latency;
  - desktop wrapper, hosted web interface, and a mobile WebView shell (Carbon has no native mobile kit).

### 15. Observability and testing

- **[v1] Structured per-frame logs** carrying job, sequence, step and epoch IDs, with queue, compute and send times. Logs never contain activations or token text.
- **[v1, M1] Heal report for each recovery:**
  - how the failure was detected;
  - old and new epoch;
  - whether the stage came from the RAM spare or SSD;
  - load time, replay time and stall length.
- **[v1] Test harness** on the real transport with three controls: kill a node, add delay, and rejoin with a stale epoch. Jitter, loss and partition injection, plus the capacity dashboard's failure forecasting, come later when a real bug calls for them.
- **Golden tests, split in two:**
  1. **Distributed equals single-process, exactly.** CPU backend, fixed thread count, fp32 on the wire in test mode, routing choices must match.
  2. **Healed vs. unhealed, within tolerance.** KV and output scores within a stated tolerance, routing flips below a threshold, generated tokens compared only up to the first difference.

  Bit-exact equality is impossible here, because replay uses a different kernel path than step-by-step generation.
- **Chaos tests:**
  - kill a node during the prompt pass and during generation;
  - kill two adjacent stages together;
  - kill the requester (resume from on-disk job state);
  - a node rejoining with an old epoch;
  - a Wi-Fi gap shorter than the grace period (no replay expected);
  - the coordinator dying.
- **Acceptance test (end of M2):**
  - 500 prompts of ~200 input and ~300 output tokens, on 6 nodes.
  - 2 nodes are killed at random.
  - Pass criteria: zero lost sequences, and the job finishes within **1.7× the baseline time**.
  - With a 7th idle node that takes over the adopted stage after the first heal, the target tightens to 1.3×.
  - Why 1.7×: losing 2 of 6 compute nodes in a compute-limited system, with one node doing double work, makes 1.3× unreachable.

### Ideal Final Result (inventive lens)

The group's spare resources keep it healthy, with nothing extra built for that purpose:
- every SSD is a weight cache;
- spare RAM holds the neighbour's stage;
- the requester already holds everything needed to replay;
- later, idle standbys check work and trust is computed locally from signed evidence.

What leaves a user's machine goes only to the trust tier the user chose. The one hard limit is that whoever computes on activations can try to read them. That limit is stated openly, not hidden.

## Goals vs. Non-Goals

* **In-Scope Goals (v1):**
  * Pipeline-parallel inference of a 30B-class 4-bit MoE across machines in a trusted, invite-only group on one LAN.
  * Batch jobs with a stated token budget (200 in + 300 out per question).
  * Self-healing with zero lost answers:
    * full model on every SSD, plus an optional ring of spare middle stages in RAM;
    * one coordinator issuing epochs;
    * Wi-Fi-tolerant heartbeats;
    * recompute-only replay from the requester;
    * requester job state saved on disk.
  * Placement by memory and measured speed.
  * Raw tokens and final text never leave the requester. Encrypted QUIC. No activation logs. Routing records kept in memory only.
  * Display-only contribution ledger.
  * From day 1: versioned frames with IDs, epochs and a replay flag; a model manifest; no hard-coded stage count; mismatched versions rejected.
  * A local OpenAI-compatible batch API, a thin CLI and one local Carbon page.
  * Per-frame logs, heal reports, a kill/delay/stale-epoch test harness, and the two golden tests.
* **Stretch Goal:**
  * A ~70B-class 4-bit MoE on 7 or more desktops that survives 2 leaving, at a stated minimum throughput and a stated maximum stall per replay.
* **Out-of-Scope Non-Goals (v1):**
  * Open groups with strangers.
  * Receipts, spot-checks, penalties, reputation and the global layer.
  * Bit-exact integer maths.
  * Rebuild from activation logs.
  * KV-lease protocol.
  * Power-event drain triggers.
  * Reliability scoring.
  * Compatibility with the previous version, and peer-to-peer release distribution.
  * Trillion-parameter models.
  * Desktop wrapper, hosted web interface and mobile shell.
  * Home-node delegation, QR pairing and recovery phrase.
  * Phones as compute contributors.
  * Training or fine-tuning.
  * Tensor or expert parallelism across machines.
  * Confidentiality of activations against a determined middle node.
  * Interactive chat latency guarantees.
  * Moving credits between groups.
  * Cryptographic privacy.

## Alternatives Weighed

* **Tensor parallelism across machines.** Rejected by author: data is exchanged at every layer, about 50–100 times per token, which costs seconds per token over home networks.
* **Expert parallelism across machines.** Rejected by author for the same reason: an all-to-all exchange at every MoE layer.
* **Phones as main contributors.** Rejected by author: iOS suspends background work, Android throttles under heat, phones have about 2–4 GB of usable memory, and cellular links are slow and metered.
* **KV-cache checkpoints as the main healing mechanism.** Replaced during ideation: replay from the requester needs no extra bandwidth or stored data.
* **Encrypting checkpoints with the requester's long-term key.** Rejected: handing that key to a replacement node exposes the requester's identity.
* **Wrapping existing distributed-inference tools.** Rejected by author: they don't meet the self-healing and cross-network goals. An existing low-level kernel library is still used for the maths.
* **A free quota for every identity.** Rejected: fake identities multiply it.
* **Credits that move between groups with late settlement.** Rejected: allows double spending while groups are offline.
* **Noise, permutation or rotation defences presented as privacy.** Rejected by reviewers: a node holding the public weights can undo them.
* **Warm standbys as full extra pipelines in GPU memory, or reserved spare GPU memory on every node.** Rejected: GPU memory is the scarcest resource. Replaced by SSD copies plus an optional spare neighbour stage in system RAM.
* **Comparing whole outputs end to end in spot-checks.** Rejected by reviewers: small differences grow and routing flips make the comparison meaningless.
* **A global relay carrying pipeline traffic.** Rejected: it would put the global layer in the inference path.
* **Open swarm as the default privacy tier.** Rejected by author: strangers running the middle layers can largely reconstruct the text.
* **Rebuild-from-neighbour's-log in v1.** Deferred by author: replay is simpler and stores no hidden states.
* **Bit-exact integer maths in v1.** Deferred by author: cheat detection is not the main problem in trusted groups.
* **Trillion-parameter tier on pipeline-only.** Dropped by author: a single ~8–9 GB layer can't be split, 50–60 consumer machines can't hold one copy plus spares, and a node is lost every few minutes.
* **CPU-run experts as the normal mode for the 70B stretch.** Rejected after stress-testing: CPUs compute 50–100× slower than GPUs, so even a modest share of routed tokens makes the CPU the slowest stage.
* **Every requester issuing epochs and healing on its own.** Rejected in re-review: concurrent heals of the same stage cause split-brain and over-committed KV memory. Replaced by one coordinator for epochs and admission.
* **A separate KV-lease protocol in v1.** Rejected in re-review: heartbeat-based requester death detection already frees memory.
* **Bit-identical "healed equals unhealed" golden test.** Rejected in re-review: replay uses a different kernel path than step-by-step generation, so it is replaced by a tolerance-based comparison.
* **1.3× acceptance target with 2 of 6 nodes killed.** Rejected in re-review: losing a third of compute in a compute-limited system makes it unreachable. Set to 1.7×, or 1.3× with an idle 7th node.

## Key Decisions & Staging for Next Steps

**Resolved:**
1. Pipeline parallelism only, with a fixed stage map per group.
2. Desktops and laptops contribute compute. Phones are clients (home-node delegation in v2).
3. Privacy is by trust tier. Default is "my devices / vouched members". Open groups are a labelled v2 opt-in. Requester-local ends, encrypted QUIC.
4. v1 scope: one trusted LAN group. API + thin CLI + one Carbon page.
5. v1 healing:
   * SSD copies and an optional ring of spare middle stages in RAM;
   * one coordinator owns epochs, the stage map and admission;
   * heartbeats tolerant of Wi-Fi gaps;
   * recompute-only replay from the requester;
   * no activation logs.
6. A 30B-class MoE with one model family through an adapter.
7. Python owns the distributed system. One kernel library sits behind `run_layers(...)`, proven first by a spike.
8. Display-only contribution ledger in v1. Stranger protections in v2. Routing choices recorded in memory only.
9. From the first commit: versioned frames with IDs, epochs and a replay flag; a model manifest; no pickle.
10. Stretch: a ~70B-class MoE on 7 or more desktops with explicit 2-loss criteria. Trillion-scale dropped.
11. Token budget: 200 in + 300 out per question.

**Open decisions for the author:**
1. **Which v1 model and kernel library.** The arithmetic above assumes a Qwen3-30B-A3B-style shape (48 layers, 4 KV heads, ~152k vocabulary).
2. **Which ~70B-class MoE for M4.** Hybrid or compressed attention is preferred.
3. **Minimum hardware per contributing machine:** VRAM, system RAM (stage + optional spare + OS) and SSD type. Also: may CPU-only laptops host stages in v1, or only act as requesters? Desktop-only compute in v1 would remove most power and sleep edge cases.

**Milestones:**
* **M0:**
  1. **Spike first:** name the v1 model and kernel library. Prove `run_layers` on one machine as two in-process stages passing hidden states, with a batch of 100, freeing per sequence, KV writes that can be skipped, and a reproducible CPU mode. Benchmark one real stage.
  2. Then: frame schema, manifest, a 2-machine static split, the batch API and CLI, requester-local ends, and golden test 1.
* **M1 (3–4 machines, hand-written stage map):**
  * coordinator with epochs, heartbeats with grace periods;
  * spare ring and SSD fallback, recompute-only replay;
  * requester job state on disk with resume;
  * heal reports and golden test 2;
  * kill tests, including adjacent-pair and requester kills.
* **M2:** LAN discovery, invite codes, automatic placement by memory and speed. 6 mixed machines and the acceptance test (1.7×, zero lost sequences).
* **M3:** the contribution ledger and the local Carbon page.
* **M4 (stretch):** choose the ~70B model, measure the routed-token share per expert at real batch size, then run on 7 or more desktops against the entry criteria.
* **v2:**
  * open groups and NAT traversal;
  * receipts, canaries and spot-checks in shadow mode, then penalties;
  * subjective reputation and the global layer;
  * home-node delegation;
  * the desktop wrapper, hosted web interface and mobile shell.

**Hard to retrofit, so done from the start:**
* requester-local ends;
* IDs, epochs and a replay flag on every message;
* the full model on every node's disk;
* no hard-coded stage count;
* versioned formats;
* an optional routing field in the frame.
