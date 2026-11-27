# SwarmofHope: Pooled, Self-Healing MoE Inference on Community Hardware

* **Author:** Nabhyaraj-Sonagara
* **Date:** 2026-11-27

## Overview

SwarmofHope lets a group of people pool their desktops and laptops to run large Mixture-of-Experts (MoE) language models that none of them could run alone. No cloud AI provider is involved, and there is no money. You pay for your use by lending your computer's spare capacity.

The system is a set of regional sub-networks.
- **Inside a sub-network**, machines split a 4-bit model by layers (pipeline parallelism) and answer large batches of questions. An example is 500 questions in about 30 minutes, which is roughly 83 output tokens per second overall with about 100 answers in progress at once.
- **When a machine leaves**, the work continues on the remaining machines without losing finished answers.
- **A thin global layer**, used only when the internet is available, handles discovery and cross-network reputation. It never carries model traffic.

The user interface is one web app built on the IBM Carbon Design System. It is served by the local Python node on desktops, opened in a browser, and wrapped in a mobile app shell.

The v1 target is a ~30B MoE model (about 3B parameters active per token, about 17–19 GB at 4-bit). The stretch target is a trillion-parameter MoE.

Reviewed by 7 Goldfish lenses: architecture, scope, user experience, implementation readiness, technical accuracy, structure, and inventive transforms. All 7 completed.

## Analysis

### 1. The privacy promise does not hold as written (raised by 5 of 7 lenses)

Running the embedding and output head on the requester's machine keeps raw token IDs and final text off the network. It does **not** stop middle nodes from reading the content.
- **The weights are public.** A middle node knows exactly what the requester's first layers computed.
- **Each layer adds to the hidden state rather than replacing it.** So the input tokens stay recoverable for many layers. Published attacks on split inference recover input text almost perfectly.
- **The answer leaks too.** The last middle node can apply the public output head to the hidden state it holds (the "logit lens" technique) and read off the next token with high accuracy, step by step.
- **Secret rotations of the hidden state don't help.** A node can compare its rotated weights with the public ones and solve for the rotation.
- **Cryptographic privacy is far too slow for consumer machines.** Multi-party computation and homomorphic encryption cost 100–10,000x.

So the honest statement is: **"Middle nodes can likely reconstruct your prompt and answer. Your tokens are not sent in plain text."** Privacy then has to come from *who* computes, not *how*. The lenses proposed four mechanisms:
- **Trust tiers per job.** The requester chooses where a job may run: "my own devices", "vouched members", or "anyone in this sub-network". Sensitive work stays on trusted machines.
- **Unlinkability.** Traffic enters the pipeline through one or two relays inside the sub-network, and each batch mixes sequences from many requesters. A middle node then sees *a* question, not *whose* question.
- **Spreading.** One user's 500 questions are scattered across pipelines, so no single node sees the whole job.
- **Short-lived logs.** Activation logs stay in memory only, encrypted with a per-job key, and are deleted when each sequence finishes. The same applies to "encrypted KV checkpoints": encryption protects only backup copies at rest, because the node running the stage holds the KV cache unencrypted.

### 2. The v1 hardware floor cannot hold the model, the cache and spares

Per-token KV cache for the v1 model: 2 (key and value) × 4 KV heads × 128 dimensions × 2 bytes × 48 layers ≈ 96 KB.

The memory needed for one working copy:

| Item | Size |
|---|---|
| KV cache: 100 sequences × ~1,500 tokens × 96 KB | ≈ 15 GB |
| Weights | 17–19 GB |
| **One working pipeline** | **≈ 32–35 GB of usable memory** |

What the stated v1 setups actually provide:
- An 8 GB laptop has about 4–5 GB usable after the OS. Three of them give about 13–15 GB, which is not enough for even one copy of the weights.
- Six 16 GB machines give about 70 GB usable, which is about two pipelines.
- "Survives several nodes leaving" is therefore impossible at the low end.

**Fix:**
- Write a capacity rule into the spec: usable memory ≥ (number of copies × weights) + KV budget + 25% headroom.
- Have the scheduler cap the number of sequences in flight by the KV memory actually available, not by a fixed target of 100.
- Restate the v1 success test as: "Survives N departures while the remaining memory still covers model + cache. Below that, jobs pause without losing finished answers and resume when capacity returns."

### 3. Warm standbys: the idea is right, but RAM is the wrong place to keep them

A stage in a parallel pipeline is busy, not idle. Taking over a dead stage doubles its compute and adds that stage's KV share (about 3.7 GB in v1), which most 8–16 GB nodes do not have spare.

The lenses converged on three changes:
- **Every node keeps the full model on local SSD.** 18 GB of disk is cheap. A "warm standby" is then any node with spare RAM: it memory-maps the needed layer range from its own disk in seconds (NVMe reads at 2–7 GB/s). There is no network download, and no RAM sits idle.
- **Fixed stage map per sub-network.** Every pipeline splits the layers at the same boundaries, so any copy of stage *k* can stand in for any other. Hardware is assigned to stages, not stages to hardware.
- **Pay standbys.** Credit nodes for holding capacity in reserve. Check it with random "hash bytes X–Y of layer 37 with this nonce" challenges, which only a node that really holds the weights can answer quickly. Without payment, rational users avoid standby duty and redundancy disappears.

### 4. Self-healing mechanics

**Rebuilding is correct in principle.** For standard attention, a layer's keys and values at a position depend only on that layer's input at that position. So re-running a stage over its logged inputs rebuilds its KV cache exactly in principle. In practice the result differs slightly:
- batched maths adds numbers in a different order;
- near-tied expert routing can flip to a different expert.

That drift is acceptable. It must never be counted as cheating.

**Gaps the lenses found:**
- **Rebuild cost.** 100 sequences × 1,500 tokens = 150k tokens through about 12 layers. That takes about 10–20 s on a mid-range GPU and several minutes on a laptop CPU, and the affected pipeline is stalled meanwhile.
- **Correlated failures.** If stages *k−1* and *k* die together (two laptops in the same house), the log for *k* is gone. Recovery must fall back stage by stage: nearest surviving upstream log, then a full replay by the requester.
- **Split-brain.** A Wi-Fi hiccup can look like a dead node, and the "dead" node can come back and keep sending. Every stage assignment needs an increasing **epoch number**, and nodes drop messages from old epochs. Receipts are valid only for the current epoch.
- **Failure detection.** A closed laptop lid drops the connection silently, and TCP can take tens of seconds to notice. Use application-level heartbeats: about 1 s, suspect after 2 s, dead after 3–5 s. Also add a "leave gracefully" message that drains work first.
- **Heal triggers.** Low battery, idle timers and scheduled sleep usually warn in advance. Treat them as drain requests.
- **KV leases.** Middle nodes hold each sequence's KV under a lease the requester renews. If the requester sleeps, the memory frees itself.

### 5. The requester is a stage, a bottleneck and a single point of failure

The requester runs the first and last layers, including the ~152k-vocabulary output head (about 62 GFLOP per step for 100 sequences). Every token of its job passes through its home connection twice, so a weak requester laptop slows its own job. If it sleeps, its own job stops and there is nothing to fail over to.

Requirements:
- check the requester's capacity before a job starts;
- block sleep while a job runs;
- store job state on disk (prompts, generated tokens, sampling seeds) so a job can pause and resume;
- let users delegate their ends to their own desktop (a "home node"), which is also how phones take part;
- never charge users for recomputation caused by someone else leaving.

### 6. Throughput is limited by compute, not network

- **Bandwidth is negligible.** One activation is about 4 KB per token per hop, so 83 tokens/s is about 330 KB/s per hop.
- **Latency is hidden by batching.** About 5 hops × 20 ms ≈ 100 ms per token per sequence. With 100 sequences in flight, the network ceiling is several hundred tokens/s.
- **Compute sets the limit.** With 100 sequences × 8 of 128 experts, nearly every expert is used every step, so each step reads the stage's full 4–5 GB of weights. On laptop CPUs that's about 0.2–0.5 s per step. Real-world losses (slowest stage, Wi-Fi jitter, thermal throttling) put CPU-only setups at roughly 55–90 tokens/s, just around the target.
- **The target assumes about 300 output tokens per question.** Reasoning-style answers of 1,000+ tokens break it.

**Fix:**
- state the token budget;
- assign layers by measured speed, not free memory, and rebalance while running;
- for v1, require at least one GPU-class node per stage, or relax the target on CPU-only setups to 45–60 minutes.

### 7. Anti-freeloading: receipts prove delivery, not correctness

- **Colluding identities.** Two identities placed back to back can sign each other's receipts. "No same IP range on adjacent stages" is defeated by VPNs and carrier-grade NAT. It also blocks every household or single-LAN sub-network, so apply it only in open sub-networks.
- **The last receipt.** For the last middle stage, the "next stage" is the requester, which has a reason to withhold the receipt. Fix it with a fair exchange: the requester's credits are reserved up front and released against a hash of the output.
- **Spot-check tolerance gives cheaters room.** The tolerance needed for honest 4-bit differences across hardware also hides cheap shortcuts: 2-bit weights, top-2 instead of top-8 experts, skipped layers. Comparing whole answers end to end doesn't work, because small differences grow and routing flips make them jump.

The lenses proposed four answers to the tolerance problem:
- **Bit-exact compute (inventive transform).** Use integer maths: 4-bit weights × 8-bit activations, integer sums, fixed-point scales and a fixed order of operations. Results are then identical on every machine, routing ties stop flipping, and checking becomes a hash comparison with no tolerance. Cost: slower on GPUs built for fp16, and probably custom kernels.
- **Per-stage checks that know about routing.** If bit-exact is not adopted, compare single stages on identical logged inputs. Nodes record the router's margin; low-margin tokens are judged by whether they chose an allowed expert set. Tolerances are calibrated per pair of hardware backends from measured data.
- **Canary sequences.** Mix synthetic known-answer sequences into real batches. Nodes only see hidden states, so they cannot tell canaries apart. Canaries carry no user data, so checking them costs no privacy. Each one is used once only.
- **Standbys check work.** Idle standbys replay sampled entries from the healing log, using capacity that would otherwise sit unused.

Penalties roll out in stages: shadow mode (log only), then warnings, then penalties after several independent failed checks, each with an evidence bundle a third node can re-run. Reliability ("this laptop leaves often") is tracked separately from honesty ("this node failed checks").

### 8. Ledger and reputation

**Who owns the ledger is undefined.** "No server" plus "members are strangers" needs a stated owner and consistency model. The lenses recommend:
- **Ledger:** an append-only log of requester-signed receipts. Balances are computed from it, not stored. Consistency is eventual, with a defined merge rule when an offline partition reconnects.
- **Credits:** stay in the sub-network they were earned in, with decay (for example a 30-day half-life) to stop overnight hoarding. Publish the exchange rate, for example node-hours per 500-question job.
- **Reputation:** subjective, not one global score. Each sub-network rates outsiders only through trust paths starting from its own members (web-of-trust or EigenTrust style), computed locally from cached signed statements. A sub-network full of fake identities earns no trust outside itself, and this works offline by design.
- **Vouching:** has a cost. A voucher loses reputation if the newcomer cheats. The newcomer allowance is small and fixed.

### 9. The engine: "our own system" must stop at the kernels

Writing fast 4-bit MoE kernels for CPU (AVX2/NEON), CUDA, ROCm, Metal and Intel GPUs is years of work, and Python can't do it. The lenses agree:
- **Python owns the distributed system:** discovery, placement, scheduling, healing, credits, verification.
- **The compute engine** sits behind one narrow interface: `run_layers(layer_range, hidden_states, positions, kv_handle)`.
- **Pick one library for v1.** ggml-class kernels cover mixed consumer hardware best. Alternatives are PyTorch with an existing int4 kernel, or MLX for Apple machines.
- **"Model-agnostic" is not realistic for v1.** MoE families differ in attention type, router design, dense first layers, positional encoding and normalisation placement. Use a small adapter per model family and support one or two families in v1.

### 10. Formats, versions and security of the wire

Strangers will run mixed software versions indefinitely, and offline sub-networks cannot be upgraded together.
- **One versioned frame format**, defined in a schema language such as protobuf or FlatBuffers, with raw tensor bytes. Fields: `protocol_version, model_manifest_hash, pipeline_id, assignment_epoch, job_id, seq_id, step_index, positions, stage_from, stage_to, dtype, shape, payload, trace_id, signature`.
- **Activation dtype:** use bf16 or fp32. Some models produce activations large enough to overflow fp16, and bandwidth is not a concern.
- **Never use `pickle` or `torch.load` on anything from a peer.** Loading it lets that peer run code on your machine.
- **Model manifest:** a content hash per shard, quantisation scheme, tokenizer hash, layer ranges and engine numeric class. A pipeline forms only from nodes with identical manifests, and each job is pinned to one manifest.
- **Upgrades:** blue/green across parallel pipelines, with the previous shards cached for rollback.
- **Version negotiation** in the handshake, with N−1 compatibility.
- **Signed releases**, distributable peer to peer inside a sub-network.
- **Encryption:** traffic between stages is encrypted and authenticated end to end (Noise or QUIC/TLS with node identity keys), because a relay is a stranger in the middle.

### 11. Network and "offline"

"Works without internet" is true only for sub-networks on one LAN. A regional sub-network spread across homes connects through ISPs. About 10–20% of home connections sit behind symmetric NAT or carrier-grade NAT and need hole punching or a relay. Each relay adds a 10–30 ms hop, which placement must count. Restate the claim as "LAN sub-networks work fully offline; regional sub-networks need the internet but no company server."

### 12. Control plane owner

The concept doesn't say who runs placement, decides that a stage is dead, or starts a heal. The recommended default is **requester-centric scheduling**: each requester schedules and heals its own jobs, and the only shared state is the receipt log. The requester is already in the loop on every token, and this avoids a laptop-hosted leader as a single point of failure. The alternative is a small Raft group of reliable desktops.

### 13. The trillion-parameter stretch goal conflicts with pipeline-only

- **A single layer doesn't fit.** A trillion-parameter layer is about 8–9 GB at 4-bit, and pipeline-only cannot split it. An 8 GB machine can host nothing, and a 16 GB machine hosts one layer with no KV room.
- **The fleet is too small.** 55 machines × ~12 GB ≈ 660 GB raw, about 440 GB usable, against ~550 GB of weights. Surviving 5 departures needs about 1.1 TB.
- **Failures are constant.** If laptop sessions average about 2 hours, a 60-node pipeline loses a node every 2–5 minutes, so it is always healing.
- **Per-sequence speed is about 0.5–1 tokens/s.**

Options:
- (a) require desktops with at least 32 GB for this tier and exclude laptops;
- (b) allow a stage to be a small group of machines on one LAN sharing a layer's experts, which is limited expert parallelism, local only;
- (c) keep experts used less often on NVMe (helps only at small batch sizes, so measure first);
- (d) drop the goal until v1 is proven.

### 14. User experience (Carbon)

- **First run:** one numbered flow with a target time and size per step, shown with a Carbon `ProgressIndicator`. For example: install 2 min, join by code 30 s, download ~1.5 GB of ends, first answer under 10 min. State what a newcomer can do before earning quota.
- **Two vocabularies.** Engineering terms (sub-network, stage, standby, KV cache, receipt) live in an "Advanced" view with `Toggletip` explanations. Default views use plain terms: Group, slice of the model, backup, recovered automatically, sponsor, trust score.
- **Quota in plain units.** "About 120 questions of average length", with a cost estimate and an earn-rate estimate in the submit `Modal`. Show one balance `Tile` per group.
- **Fixed job states:** Queued, Running, Recovering, Slowed, Paused (your device is offline), Failed with a reason, Done. Show them as icon + text `Tag`s (never colour alone), and show routine recovery as a calm `InlineNotification`.
- **Contributor controls:** maximum RAM and disk, contribute only when plugged in or idle, bandwidth cap, a "what my machine is doing" panel, a hardware check before joining, and a "Leave gracefully" button.
- **Batch interface:** JSONL/CSV in, results streamed out, jobs resumable. A local HTTP API (OpenAI-compatible) and a thin CLI sit alongside the UI. Jobs appear in a `DataTable` with per-row progress.
- **Identity:** a key pair per device, linked to a user identity, with a recovery phrase or export file and a clear warning about what is lost without a backup. Phones pair with a desktop by QR code. The local API is protected by a per-install token and an Origin-header check.
- **Status indicators:** the UI Shell header shows connection state ("Global: offline. Your group still works."). Discovery ranks groups by measured latency (Good / OK / Too far), model, health and newcomer policy.
- **Mobile:** Carbon has no native mobile kit. The mobile app is the responsive web UI in a WebView shell, with touch-size adjustments.

### 15. Observability and testing

- **Per-token tracing.** Every frame carries job, sequence, step, epoch and trace IDs. Nodes record queue, compute and send times. Ordering uses (epoch, step), not clocks, because offline groups have no shared time. Logs never contain activations or token text.
- **Heal report per recovery:** detection reason, old and new epoch, log source, load time, rebuild speed, stall length.
- **Capacity dashboard:** usable memory against need, copies per stage, stages with no backup, expected time between failures.
- **Simulator:** many virtual nodes on a fake network with injectable delay, jitter, loss, partitions and kills, a seeded scheduler, and a tiny toy MoE that runs on CI CPUs.
- **Golden tests:** distributed output equals single-process output, and healed output equals unhealed output (on the same backend).
- **Chaos matrix:** kill during prefill and decode, kill two adjacent stages, kill the requester, a node rejoining with an old epoch, partitions. Plus adversarial nodes: noise, small perturbations, stale replays, forged receipts, many fake identities.
- **Numeric acceptance test:** for example, 500 prompts of ~200 input / ~300 output tokens on 6 nodes, 2 killed at random. The job finishes within 1.3× baseline time with zero lost sequences.
- **Calibration study before any penalties:** measure honest divergence across CUDA, Metal, ROCm and CPU, against known cheats.

### Ideal Final Result (inventive lens)

The swarm's spare resources keep it healthy without anything extra built for the purpose:
- idle standbys check work;
- healing logs supply the inputs for checking;
- every SSD is a shared, paid weight cache;
- the requester's local ends also host a small draft model for speculative decoding (2–3× fewer round trips for interactive use);
- trust is computed locally from signed evidence.

What leaves a user's machine may be decodable, but it cannot be tied to the user, and it goes only to the trust level the user chose. The remaining hard limit, that whoever computes on activations can try to read them, is stated openly.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * Pipeline-parallel inference of 4-bit MoE models across desktops and laptops in a sub-network.
  * Batch jobs from many users, with a stated token budget per question.
  * Self-healing on node loss without losing finished answers: SSD-resident weights, epoch fencing, rebuild from upstream logs, replay by the requester as the last resort.
  * Placement that accounts for capacity and reliability: laptops in roles where loss is cheap, desktops on single-copy stages.
  * Raw tokens and final text never leave the requester (or its home node). Per-job trust tiers.
  * Credits earned from verified contribution, kept per sub-network, with decay. Receipts signed by the requester.
  * A versioned wire format, model manifest and signed releases from day 1.
  * One Carbon web UI plus a CLI and local HTTP API.
  * An observability and simulation harness built before features.
* **Out-of-Scope Non-Goals:**
  * Training or fine-tuning.
  * Tensor parallelism across machines. Expert parallelism across machines, except possibly inside a single LAN for the stretch tier (open decision).
  * Confidentiality of activations against a determined middle node.
  * Interactive chat latency guarantees (v1 is batch).
  * Moving credits between sub-networks.
  * Phones as compute contributors in v1.
  * Supporting every model family in v1.
  * Cryptographic privacy (multi-party computation, homomorphic encryption, trusted hardware enclaves).

## Alternatives Weighed

* **Tensor parallelism across machines.** Rejected by author: it needs data exchanged at every layer (about 50–100 times per token), which costs seconds per token over home networks.
* **Expert parallelism across machines.** Rejected by author for the same reason: an all-to-all exchange at every MoE layer. Possibly reopened only inside one LAN for the trillion-parameter tier.
* **Phones as main contributors.** Rejected by author: iOS suspends background work, Android throttles under heat, phones have about 2–4 GB usable memory, and cellular upload and metering are limits.
* **KV-cache checkpoints as the main healing mechanism.** Replaced during ideation: rebuilding from the logged stage inputs (about 4 KB per token, already sent over the network) or a replay by the requester costs far less bandwidth. Encrypted KV checkpoints stay an option for very long contexts.
* **Encrypting checkpoints with the requester's long-term key.** Rejected: handing that key to a replacement node exposes the requester's identity. A per-job key is used instead.
* **Wrapping existing distributed-inference tools.** Rejected by author: they don't fit the self-healing, cross-network and anti-freeloading goals. An existing low-level kernel library is still used for the maths.
* **A free quota for every identity.** Rejected: fake identities multiply it (a Sybil attack). Quota is earned instead.
* **Credits that move between sub-networks with late settlement.** Rejected: allows double spending while sub-networks are offline.
* **Noise, permutation or rotation defences presented as privacy.** Rejected by reviewers: a node holding the public weights can undo them.
* **Keeping warm standbys in RAM.** Superseded by reviewers' proposal: weights on SSD, memory-mapped when needed. RAM is scarce and disk is cheap.
* **Comparing whole outputs end to end with a tolerance in spot-checks.** Rejected by reviewers: small differences grow and routing flips make that comparison meaningless. Use per-stage checks or bit-exact integer maths instead.
* **A global relay carrying pipeline traffic.** Rejected: it would put the global layer in the inference path. Relays for pipeline traffic stay inside the region.

## Key Decisions & Staging for Next Steps

**Resolved:**
1. Pipeline parallelism only. Several short pipelines with a fixed stage map per sub-network.
2. Desktops and laptops contribute compute; phones are clients through a home node.
3. Regional sub-networks. A thin global layer for discovery, reputation and control relays only.
4. 4-bit MoE. One or two model families in v1 through adapters, with a ~30B MoE as the development model.
5. Python owns the distributed system. One kernel library sits behind `run_layers(...)`.
6. Requester-local embedding and output head. Per-job keys. Logs in memory only.
7. Earned, per-sub-network, decaying credits. Requester-signed receipts. Subjective reputation. Vouching with a cost.
8. A versioned frame schema, model manifest, epochs and signed releases from the first commit. No pickle.
9. One Carbon web UI, a CLI and a local OpenAI-compatible API.

**Open decisions for the author:**
1. **Privacy model.** Accept "trust tiers + unlinkability + honest wording" in place of "privacy from strangers"?
2. **v1 healing.** Simplest version first (reload layers from SSD, requester replays affected sequences), or upstream activation-log rebuild from the start?
3. **v1 scope.** Single-LAN sub-network with a CLI and a local Carbon page first, with internet sub-networks, anti-cheat and the global layer in later milestones?
4. **Stretch tier.** Require desktops with ≥32 GB, allow LAN-local expert grouping, or drop the goal for now?
5. **Bit-exact integer compute** for verifiable results, at a speed cost?

**Proposed milestones:**
* **M0:** toy-MoE simulator, frame schema, manifest. Then 2 machines on one LAN with a static split, the CLI and requester-local ends. Benchmark against a single-machine baseline.
* **M1:** kill a node mid-job. Epoch fencing, SSD reload and replay. Zero lost answers.
* **M2:** LAN discovery and invite codes. 3–6 mixed machines, placement by memory and speed, random churn during real jobs.
* **M3:** display-only contribution ledger and the local Carbon web UI.
* **Later:** NAT traversal and regional sub-networks, then receipts, canaries and spot-checks in shadow mode, then penalties, then the global layer, then larger models.

**Things to get right from the start, because they are hard to retrofit:**
* requester-local ends;
* IDs and epochs on every message;
* the full model on every node's disk;
* no hard-coded stage count;
* versioned formats.
