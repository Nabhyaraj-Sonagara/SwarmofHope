# SwarmofHope: Pooled, Self-Healing MoE Inference on Community Hardware

* **Author:** Nabhyaraj-Sonagara
* **Date:** 2026-11-28

## Overview

SwarmofHope lets a group of people pool their desktops and laptops to run large Mixture-of-Experts (MoE) language models that none of them could run alone. No cloud AI provider is involved, and there is no money. You pay for your use by lending your computer's spare capacity.

Machines in a group split a 4-bit model by layers (pipeline parallelism) and answer large batches of questions together. An example is 500 questions in about 30 minutes, which is roughly 83 output tokens per second overall with about 100 answers in progress at once. When a machine leaves, the work continues on the remaining machines without losing finished answers.

**v1 is for trusted groups on one local network:** your own devices, or people you have invited and vouched for. Open groups where strangers can join come later as an opt-in. They are clearly labelled and come with a privacy warning, because anyone running the middle layers of a model with public weights can largely reconstruct the text (see Analysis §1). A thin global layer for discovery and reputation is part of that later, open phase. It never carries model traffic.

The user interface is one web app built on the IBM Carbon Design System. v1 ships a CLI plus one local Carbon page served by the Python node. The desktop wrapper, the hosted web interface and the mobile app shell come later, all from the same codebase.

**Targets:**
- **v1:** a ~30B MoE (about 3B parameters active per token, about 17–19 GB at 4-bit).
- **Stretch:** a ~70B-class 4-bit MoE on 5–10 desktops that survives 1–2 of them leaving.

Trillion-parameter models are dropped for now.

Reviewed by 7 Goldfish lenses (architecture, scope, user experience, implementation readiness, technical accuracy, structure, inventive transforms), then revised with the author's decisions.

## Analysis

### 1. Privacy: what is possible, and the chosen model

Running the embedding and output head on the requester's machine keeps raw token IDs and final text off the network. It does **not** stop middle nodes from reading the content:
- **The weights are public.** A middle node knows exactly what the requester's first layers computed.
- **The input stays readable for many layers.** Each layer adds to the hidden state rather than replacing it, so the input tokens remain recoverable. Published attacks on split inference recover input text almost perfectly.
- **The answer leaks too.** The last middle node can apply the public output head to its hidden state (the "logit lens" technique) and read off each next token.
- **Rotations and noise do not help.** A node holding the public weights can undo secret rotations, noise or permutations.
- **Cryptographic privacy is too slow.** Multi-party computation and homomorphic encryption cost 100–10,000× on consumer machines.

**Decision (author):** privacy comes from *who* computes, not *how*.
- **Default tier: "my devices / vouched members".** Every v1 group is invite-only.
- **Open groups (v2) are opt-in.** They carry a clear label and the warning "Middle nodes can likely reconstruct your prompt and answer."
- **Always on, in every tier:**
  - The requester's machine runs the embedding and output head.
  - Traffic between nodes uses encrypted, authenticated QUIC with node identity keys.
  - The UI wording says exactly what leaves the device.
- **When strangers are present (v2):**
  - Traffic enters the pipeline through relays inside the group.
  - Batches mix sequences from many requesters.
  - One user's questions are spread across pipelines.
- **No activation logs in v1.** Healing replays from the requester (§4), so no node stores hidden states.
- **If logs or encrypted KV checkpoints arrive later,** they live in memory only, use a per-job key, and are deleted when each answer finishes. Encryption protects only backup copies at rest. The node running a stage always holds its KV cache unencrypted.

### 2. Capacity: the model, the cache and spares must all fit

Per-token KV cache for the v1 model: 2 (key and value) × 4 KV heads × 128 dimensions × 2 bytes × 48 layers ≈ 96 KB.

The memory needed for one working pipeline:

| Item | Size |
|---|---|
| KV cache: 100 sequences × ~1,500 tokens × 96 KB | ≈ 15 GB (≈ 7.5 GB at 8-bit) |
| Weights | 17–19 GB |
| **One working pipeline** | **≈ 25–35 GB of usable memory** |

What smaller machines provide:
- An 8 GB laptop has about 4–5 GB usable after the OS. Three of them cannot hold even the weights.
- Six 16 GB machines give about 70 GB usable, which is about two pipelines.

**Rules for the spec:**
- **Capacity rule:** usable memory ≥ (copies × weights) + spare stages + KV budget + 25% headroom.
- **Batch size:** the scheduler caps sequences in flight by the KV memory actually available, not by a fixed target of 100.
- **v1 success test:** "Survives N departures while the remaining memory still covers model + cache. Below that, jobs pause without losing finished answers and resume when capacity returns."

### 3. v1 healing design (author decision: simplest first)

1. **Full model on every node's SSD.** At 18 GB, disk space is cheap. Any node can load any layer range from its own disk in seconds (NVMe reads at 2–7 GB/s), with no network download.
2. **A ring of spare stages in RAM.** Each desktop runs its own stage and also holds the *next* stage's weights in system RAM. When stage *k* dies, the node running stage *k−1* takes it over.
   - **Speed:** it copies the spare from RAM to the GPU (12–25 GB/s over PCIe, under a second for a ~4 GB stage).
   - **One fewer hop:** that node now runs two consecutive stages, so the network round trip gets shorter.
3. **Fixed stage map per group.** Every pipeline splits the layers at the same boundaries, so spares always match. Hardware is assigned to stages, not stages to hardware.
4. **Replay from the requester.** Every sequence in flight on that pipeline lost stage *k*'s KV cache. The requester holds every prompt and every generated token, so it re-sends them as one batched prompt pass. That rebuilds all the caches.
   - **Cost:** 100 sequences × ~1,500 tokens is about 150k tokens. That's roughly 30–90 s on desktop GPUs and several minutes on CPUs. Finished answers are never lost.
5. **Epochs and heartbeats from day 1.**
   - Every stage assignment carries an increasing epoch number. Nodes drop messages from an older epoch, so a "dead" laptop that wakes up cannot corrupt answers.
   - Heartbeats run about every 1 s: a node is suspect after 2 s and dead after 3–5 s.
   - A "leave gracefully" message drains work first.
   - Low battery, idle timers and scheduled sleep trigger a drain in advance.

**Caveats the design must handle:**
- **The node that takes over carries double the load.** It needs GPU memory for two stages plus two shares of the KV cache. Either reserve that headroom on every node, or run the adopted stage on its CPU at reduced speed until a new node arrives. If neither fits, the scheduler admits fewer new sequences.
- **Two neighbours dying together.** If stages *k−1* and *k* die at once (two machines on one power strip), the spare for *k* is gone too. Recovery falls back to any surviving node loading stage *k* from its SSD.
- **Rebuilding gives slightly different numbers.** The replayed cache differs a little from the original, because batched maths adds numbers in a different order and near-tied expert routing can flip. This is acceptable and is never treated as an error.
- **Rebuild-from-neighbour's-log is deferred.** Rebuilding one stage from the activations its upstream neighbour sent is cheaper than a full replay. It's added only if measurements show replay is too slow.

### 4. KV leases

Middle nodes hold each sequence's KV cache under a lease that the requester renews. If the requester sleeps or crashes, the lease expires and the memory is freed. Its own job then pauses, and the job resumes later through replay.

### 5. The requester is a stage, a bottleneck and a single point of failure

The requester runs the first and last layers, including the ~152k-vocabulary output head, which is about 62 GFLOP per step for 100 sequences. Every token of its job passes through its connection twice. A weak requester slows its own job. If it sleeps, its job stops.

**Requirements:**
- Check the requester's capacity before the job starts.
- Block sleep while a job runs.
- Store job state on disk (prompts, generated tokens, sampling seeds) so a job can pause and resume.
- Let a user delegate their ends to a desktop they own (a "home node"). This is also how phones take part.
- Never charge users for recomputation caused by someone else leaving.

### 6. Throughput is limited by compute, not network

- **Bandwidth is negligible.** About 4 KB per token per hop, or about 330 KB/s per hop at 83 tokens/s.
- **Batching hides latency.** About 5 hops × 20 ms on Wi-Fi (under 1 ms each on wired LAN), and with 100 sequences in flight that delay disappears.
- **Compute is the real limit.** With 100 sequences × 8 of 128 experts, nearly every expert is used every step, so each step reads the stage's full weights. CPU-only setups land around 55–90 tokens/s, close to the target.
- **The target assumes about 300 output tokens per question.** Longer, reasoning-style answers of 1,000+ tokens break it.

**Fix:**
- State the token budget.
- Assign layers by measured speed, not just free memory.
- For v1, require at least one GPU per stage, or relax the CPU-only target to 45–60 minutes.

### 7. Verification and anti-freeloading (deferred to v2, open groups)

In a trusted v1 group, freeloading is a social problem, not a technical one. **v1 keeps a display-only contribution ledger** (layers × tokens served per node) so members can see who contributes. It has no enforcement. The design below is kept for v2, when open groups admit strangers:

- **Receipts prove delivery, not correctness.** Two colluding identities placed back to back can sign each other's receipts.
  - "No same IP range on adjacent stages" is defeated by VPNs and carrier-grade NAT, and it would block every single-LAN group. It applies only to open groups.
  - For the last stage, the requester has a reason to withhold the receipt. Fix: reserve the requester's credits up front and release them against a hash of the output.
- **Spot-check tolerance gives cheaters room.** Honest 4-bit results differ across hardware, and the tolerance that allows for this also hides shortcuts: 2-bit weights, fewer experts, skipped layers. Planned answers:
  - Compare single stages on identical inputs, using the router margins nodes record.
  - Mix in canary sequences with known answers (they carry no user data).
  - Let idle standbys do the checking.
  - Roll out in steps: shadow mode, then warnings, then penalties with evidence a third node can re-run.
- **Bit-exact integer maths is deferred** (author decision). The idea: 4-bit weights × 8-bit activations, integer sums and a fixed order of operations would make every machine produce identical output, turning checks into hash comparisons. It costs speed and custom kernels, so it is reconsidered when open groups arrive.
- **v1 still records each token's expert-routing choices and router margins**, so v2 checks have the data they need.

### 8. Ledger and reputation (v2)

- **Ledger:** an append-only log of requester-signed receipts. Balances are computed from it, never stored separately. Eventual consistency, with a defined merge rule when an offline partition reconnects.
- **Credits:**
  - Stay in the group where they were earned.
  - Decay over time (for example a 30-day half-life) to stop hoarding.
  - Follow a published exchange rate (node-hours per 500-question job).
- **Reputation is subjective, not one global score.** Each group rates outsiders only through trust paths that start from its own members, computed locally from cached signed statements. A group made of fake identities earns no trust outside itself, and this works offline.
- **Vouching has a cost.** A voucher loses reputation if the newcomer cheats. The newcomer allowance is small and fixed.

### 9. The engine: "our own system" stops at the kernels

Writing fast 4-bit MoE kernels for CPU (AVX2/NEON), CUDA, ROCm, Metal and Intel GPUs is years of work, and Python can't do it.
- **Python owns the distributed system:** discovery, placement, scheduling, healing, accounting.
- **The compute engine sits behind one narrow interface:** `run_layers(layer_range, hidden_states, positions, kv_handle)`.
- **One kernel library for v1.** ggml-class kernels cover mixed consumer hardware best.
- **One or two model families in v1,** through a small adapter per family. A fully model-agnostic engine isn't realistic: families differ in attention type, router design, dense first layers and normalisation placement.

### 10. Formats, versions and security of the wire

These are needed from the first commit because they are hard to retrofit.
- **One versioned frame format** (protobuf or FlatBuffers headers plus raw tensor bytes) with:
  `protocol_version, model_manifest_hash, pipeline_id, assignment_epoch, job_id, seq_id, step_index, positions, stage_from, stage_to, dtype, shape, payload, trace_id`.
- **Activations travel as bf16 or fp32.** fp16 can overflow on some models.
- **Never use `pickle` or `torch.load` on peer data.** It lets that peer run code on your machine.
- **Model manifest:** a content hash per shard, quantisation scheme, tokenizer hash, layer ranges and engine numeric class. A pipeline forms only from nodes with identical manifests, and each job is pinned to one manifest.
- **Compatibility:** versions are negotiated in the handshake, with N−1 compatibility.
- **Releases** are signed and can be shared peer to peer inside a group.
- **Traffic** is encrypted and authenticated QUIC between nodes.

### 11. Network and "offline"

v1 groups live on one LAN, so they work fully offline. They find each other through local discovery and join with an invite code.

For regional groups (v2), "offline" is only partly true. Those groups connect through ISPs, and about 10–20% of home connections need hole punching or a relay. Each relay hop adds 10–30 ms, which placement must count. The accurate claim is: "LAN groups work fully offline; regional groups need the internet but no company server."

### 12. Control plane owner

**Default: requester-centric scheduling.** Each requester schedules and heals its own jobs. The only shared state is membership, plus the stage map that every node keeps a copy of. The requester is already in the loop for every token, so this avoids a laptop-hosted leader becoming a single point of failure.

**Alternative:** a small Raft group of reliable desktops.

### 13. Stretch goal: a ~70B-class MoE on 5–10 desktops (author decision; replaces trillion-scale)

**Author's plan:**
- 5–10 desktops with at least 42 GB of VRAM in total run a ~70B 4-bit MoE (about 38–40 GB of weights).
- Attention, the KV cache and the most-used experts sit in VRAM. The remaining experts sit in system RAM and run on the CPU, so no weights cross PCIe each step.
- The setup survives 1–2 desktops leaving.

**Corrections from stress-testing:**
- **Choose the model first; it sets every number below.**
  - Few MoE models sit at exactly 70B. Nearby options are mostly 80B or 100–120B.
  - The attention design matters a great deal. With standard grouped-query attention (for example 80 layers × 8 KV heads × 128 dimensions), the KV cache is about 2 × 8 × 128 × 2 bytes × 80 ≈ 330 KB per token. That's ≈ 50 GB at 100 sequences × 1,500 tokens, more than the weights. Models with compressed or hybrid attention need several times less.
- **42 GB of VRAM covers the weights only.** The normal fast mode needs VRAM for weights + 8-bit KV cache + 25% headroom. With a standard-attention model that is roughly 70–80 GB across the group, and much less with compressed attention.
- **CPU experts slow down large batches.** Keeping "most-used experts" on the GPU helps when one user is chatting. With ~100 sequences each picking 8 experts per layer, nearly every expert is used at every step. So the CPU computes a large share of tokens each step and becomes the slowest stage.
  - Treat CPU-run experts as a **degraded mode** used after a node loss, not the default.
  - Before committing, measure how expert use spreads out at the real batch size.
  - "No copying across PCIe" is true for weights. Activations for tokens routed to CPU experts still cross PCIe, but they are small.
- **What "survives 1–2 desktops leaving" means here.** The spare-ring design (§3) still applies, with a stage of about 4–8 GB per desktop. After a loss, the adopting node may hold its extra stage in RAM and run it on the CPU, so the job continues at lower speed. The success test should state the minimum acceptable throughput after losing 1–2 nodes, not just "keeps going".
- **Per-sequence speed.** With 5–10 hops on wired LAN, each sequence gets roughly 5–20 tokens/s on GPUs. With ~100 sequences in flight, the group's total throughput is set by the slowest stage.

Trillion-scale is revisited only after this stretch goal works.

### 14. User experience (Carbon)

- **First run:** one numbered flow with a target time and size per step, shown as a Carbon `ProgressIndicator`. For example: install 2 min, join by invite code 30 s, download ~1.5 GB of ends, first answer under 10 min.
- **Two vocabularies.** Engineering terms (stage, standby, KV cache, epoch) live in an "Advanced" view with `Toggletip` explanations. Default views use plain terms: Group, slice of the model, backup, recovered automatically, trust tier.
- **Privacy tier is visible on every job.** "My devices", "Vouched members" or "Open (warning)", shown as a `Tag` with icon and text.
- **Fixed job states:** Queued, Running, Recovering, Slowed, Paused (your device is offline), Failed with a reason, Done. Show them as icon + text `Tag`s, never colour alone. Routine recovery appears as a calm `InlineNotification`.
- **Contributor controls:**
  - maximum RAM, VRAM and disk;
  - contribute only when plugged in or idle;
  - a "what my machine is doing" panel;
  - a hardware check before joining;
  - a "Leave gracefully" button.
- **Batch interface:** JSONL/CSV in, results streamed out, resumable jobs, a local OpenAI-compatible HTTP API and a thin CLI. Jobs appear in a `DataTable` with progress per row.
- **Identity:** a key pair per device, linked to a user identity.
  - Recovery via a recovery phrase or export file, with a clear warning about what is lost without a backup.
  - Phones pair with a desktop by QR code.
  - The local API is protected by a per-install token and an Origin-header check.
- **Mobile:** Carbon has no native mobile kit. The mobile app is the responsive web UI inside a WebView shell, with touch-size adjustments.

### 15. Observability and testing

- **Per-token tracing.** Every frame carries job, sequence, step, epoch and trace IDs. Nodes record queue, compute and send times. Ordering uses (epoch, step) rather than clocks. Logs never contain activations or token text.
- **Heal report for each recovery:** how the failure was detected, old and new epoch, whether the stage came from the RAM spare or SSD, load time, replay time, and how long the pipeline stalled.
- **Capacity dashboard:** usable memory against need, copies per stage, stages without a spare, and expected time between failures.
- **Simulator:** many virtual nodes on a fake network with injectable delay, jitter, loss, partitions and kills. The scheduler is seeded so runs repeat. A tiny toy MoE runs on CI CPUs.
- **Golden tests:**
  - Distributed output equals single-process output.
  - Healed output equals unhealed output.
  - Both run on the same backend, in a deterministic kernel mode, with a fixed batch makeup, because GPU kernels can give slightly different results depending on how a batch is composed.
  - Recorded expert-routing choices must also match.
- **Chaos matrix:**
  - kill a node during prompt processing (prefill) and during generation (decode);
  - kill two adjacent stages together;
  - kill the requester;
  - a node rejoining with an old epoch;
  - network partitions.
- **Numeric acceptance test (v1):** 500 prompts of ~200 input and ~300 output tokens on 6 nodes, with 2 killed at random. The job must finish within 1.3× the baseline time with zero lost sequences.

### Ideal Final Result (inventive lens)

The group's spare resources keep it healthy, and nothing extra has to be built for that:
- every SSD acts as a weight cache;
- each node's spare RAM holds its neighbour's stage;
- the requester already holds everything needed to replay;
- later, idle standbys check work and trust is computed locally from signed evidence.

What leaves a user's machine goes only to the trust tier the user chose. The one hard limit is that whoever computes on activations can try to read them. The design states this limit openly instead of hiding it.

## Goals vs. Non-Goals

* **In-Scope Goals (v1):**
  * Pipeline-parallel inference of 4-bit MoE models across desktops and laptops in a trusted, invite-only group on one LAN.
  * Batch jobs from many users, with a stated token budget per question.
  * Self-healing without losing finished answers:
    * full model on every SSD;
    * a ring of spare neighbour stages in RAM;
    * epoch fencing and heartbeats;
    * replay from the requester.
  * Placement that accounts for capacity, speed and reliability.
  * Raw tokens and final text never leave the requester (or its home node). Encrypted QUIC between nodes. No activation logs.
  * A display-only contribution ledger. Expert-routing choices are recorded.
  * From day 1: a versioned wire format, model manifest, IDs and epochs on every message, and no hard-coded stage count.
  * A CLI, a local OpenAI-compatible API and one local Carbon web page.
  * An observability and simulation harness built before features.
* **Stretch Goal:**
  * A ~70B-class 4-bit MoE on 5–10 desktops that survives 1–2 leaving, at a stated minimum throughput.
* **Out-of-Scope Non-Goals (v1):**
  * Open groups with strangers.
  * Receipts, spot-checks, penalties, reputation and the global layer. These are all v2.
  * Bit-exact integer maths (reconsidered in v2).
  * Rebuilding from activation logs (added only if measured as needed).
  * Trillion-parameter models.
  * The desktop wrapper, hosted web interface and mobile shell.
  * Phones as compute contributors.
  * Training or fine-tuning.
  * Tensor or expert parallelism across machines.
  * Confidentiality of activations against a determined middle node.
  * Interactive chat latency guarantees.
  * Moving credits between groups.
  * Cryptographic privacy (multi-party computation, homomorphic encryption, trusted hardware enclaves).

## Alternatives Weighed

* **Tensor parallelism across machines.** Rejected by author: data is exchanged at every layer, about 50–100 times per token, which costs seconds per token over home networks.
* **Expert parallelism across machines.** Rejected by author for the same reason: an all-to-all exchange at every MoE layer.
* **Phones as main contributors.** Rejected by author:
  * iOS suspends background work;
  * Android throttles under heat;
  * phones have about 2–4 GB of usable memory;
  * cellular upload speed and data caps are limiting.
* **KV-cache checkpoints as the main healing mechanism.** Superseded during ideation: replay from the requester needs no extra bandwidth or stored data.
* **Encrypting checkpoints with the requester's long-term key.** Rejected: handing that key to a replacement node exposes the requester's identity.
* **Wrapping existing distributed-inference tools.** Rejected by author: they don't meet the self-healing and cross-network goals. An existing low-level kernel library is still used for the maths.
* **A free quota for every identity.** Rejected: fake identities multiply it (a Sybil attack).
* **Credits that move between groups with late settlement.** Rejected: this allows double spending while groups are offline.
* **Noise, permutation or rotation defences presented as privacy.** Rejected by reviewers: a node holding the public weights can undo them.
* **Warm standbys as full extra pipelines in GPU memory.** Rejected: GPU memory is the scarcest resource. Replaced by SSD copies plus one spare neighbour stage in system RAM.
* **Comparing whole outputs end to end in spot-checks.** Rejected by reviewers: small differences grow, and routing flips make the comparison meaningless.
* **A global relay carrying pipeline traffic.** Rejected: it would put the global layer in the inference path.
* **Open swarm as the default privacy tier.** Rejected by author: strangers running the middle layers can largely reconstruct the text. Open groups become an opt-in with a warning.
* **Rebuild-from-neighbour's-log in v1.** Deferred by author: replay is simpler and stores no hidden states. It's added only if measured replay time is too long.
* **Bit-exact integer maths in v1.** Deferred by author: cheat detection is not the main problem in trusted groups, and it costs speed plus custom kernels.
* **Trillion-parameter tier on pipeline-only.** Dropped by author:
  * a single ~8–9 GB layer can't be split;
  * 50–60 consumer machines can't hold one copy plus spares;
  * a node is lost every few minutes.

  Replaced by the ~70B stretch goal.
* **CPU-run experts as the normal mode for the 70B stretch.** Rejected after stress-testing: with ~100 sequences, almost every expert is used every step, so the CPU becomes the bottleneck. CPU experts are kept as a degraded mode after node loss.

## Key Decisions & Staging for Next Steps

**Resolved:**
1. Pipeline parallelism only, with several short pipelines and a fixed stage map per group.
2. Desktops and laptops contribute compute. Phones are clients through a home node.
3. Privacy is set by trust tier: "my devices / vouched members" by default, open groups as a labelled opt-in (v2). Requester-local ends, encrypted QUIC, honest wording.
4. v1 scope is one trusted LAN group, a CLI and one local Carbon page.
5. v1 healing: full model on SSD, a ring of spare neighbour stages in RAM, replay from the requester, epochs and heartbeats. No activation logs.
6. 4-bit MoE with one or two model families through adapters. A ~30B MoE as the v1 model.
7. Python owns the distributed system. One kernel library sits behind `run_layers(...)`.
8. Display-only contribution ledger in v1. Receipts, spot-checks, reputation and the global layer come in v2. Bit-exact maths is reconsidered in v2. Routing choices are recorded from v1.
9. From the first commit: a versioned frame schema, a model manifest, IDs and epochs on every message, no pickle.
10. Stretch goal: a ~70B-class MoE on 5–10 desktops. Trillion-scale is dropped for now.

**Open decisions for the author:**
1. **Which ~70B-class MoE.** Its attention design decides whether the KV cache is about 5 GB or about 50 GB at full batch, and so the VRAM requirement.
2. **Token budget.** The average prompt and answer length the 500-in-30-minutes target is measured against.
3. **Minimum hardware for a desktop.** VRAM, system RAM (stage + spare + OS) and free SSD space, plus whether CPU-only laptops may host stages in v1.

**Milestones:**
* **M0:**
  * toy-MoE simulator, frame schema, manifest;
  * 2 machines on one LAN with a static split, the CLI and requester-local ends;
  * benchmark against a single-machine baseline.
* **M1:** spare-neighbour ring, epochs, heartbeats, SSD fallback and replay. Kill nodes mid-job with zero lost answers.
* **M2:** LAN discovery and invite codes. 3–6 mixed machines, placement by memory and speed, random churn during real jobs.
* **M3:** display-only contribution ledger and the local Carbon web page.
* **M4 (stretch):** choose the ~70B model, measure how expert use spreads at batch size, run on 5–10 desktops, kill 1–2 nodes and meet the stated minimum throughput.
* **v2:**
  * open groups and NAT traversal;
  * receipts, canaries and spot-checks in shadow mode, then penalties;
  * subjective reputation and the global layer;
  * the desktop wrapper, hosted web interface and mobile shell.

**Hard to retrofit, so done from the start:**
* requester-local ends;
* IDs and epochs on every message;
* the full model on every node's disk;
* no hard-coded stage count;
* versioned formats;
* recorded routing choices.
