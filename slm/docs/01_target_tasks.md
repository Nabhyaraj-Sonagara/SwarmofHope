# Target tasks for a 15–20M-parameter SLM family

## What a 20M model can and cannot do

A 20M-parameter model is about 40 MB in fp32, 10 MB in int8, and runs in milliseconds on a laptop CPU. That size works for some jobs and fails at others. The useful test is where the answer comes from.

* **Transduction (good fit).** The answer is already in the input and the model only has to *read, reformat or label* it. Examples are a text line in an image becoming characters, or "5 Mar 2024" becoming `2024-03-05`. Precedents show this works at this size. CRNN, a classic text-line recogniser, is about 8M parameters. The TinyStories work (Eldan & Li, 2023) showed models under 30M parameters writing fluent text within a narrow domain.
* **Recall (bad fit).** The answer has to come from facts stored in the weights, as in "who wrote X" or "what does this API do". Knowledge-capacity studies (Allen-Zhu & Li, *Physics of Language Models 3.3*) estimate about 2 bits of stored knowledge per parameter. For 20M parameters that is roughly 5 MB of facts, so tasks that need world knowledge are out.
* **Reasoning (bad fit).** Multi-step reasoning, open chat, long summaries and general translation are also out.

So a family member should take a short input and produce a short output, where the output is a function of the input.

## Selection rubric

Score every candidate 0–2 on each criterion. Anything under 8/12 waits.

| # | Criterion | Why it matters at 20M |
|---|---|---|
| 1 | **Answer is in the input** (transduction, not recall) | No capacity for world knowledge |
| 2 | **Verifiable output** (exact match, CER, F1) | You can't improve what you can't score automatically |
| 3 | **Cheap labels** (synthetic, programmatic, or distilled from a big LLM) | You'll need 10⁵–10⁷ examples |
| 4 | **Short sequences** (< ~300 tokens incl. image tokens) | Attention cost and model capacity |
| 5 | **Deployment pull**: has to run on CPU, phone, browser, at high volume, or with data that may not leave the machine | Otherwise a big hosted model is simpler |
| 6 | **Beatable baseline**: regex, Tesseract or a big LLM that is too slow, costly or private for the job | Gives a clear ship/no-ship bar |

## Candidates, scored

| Task | In input | Verify | Labels | Short | Deploy | Baseline | **Total** |
|---|---|---|---|---|---|---|---|
| **Printed text-line OCR** (receipts, invoices, screenshots) | 2 | 2 | 2 (render fonts) | 2 | 2 | 2 (Tesseract) | **12** |
| **Text normalisation** (dates, money, units, phone numbers to canonical form, and back for TTS) | 2 | 2 | 2 (programmatic) | 2 | 1 | 1 (regex soup) | **10** |
| **Field extraction** (an OCR'd receipt/invoice to JSON fields) | 2 | 2 | 1 (distil from LLM) | 1 | 2 | 2 (LLM cost) | **10** |
| **PII redaction** (tag names, emails, IDs, addresses) | 2 | 2 | 1 (synthetic + distil) | 2 | 2 | 1 (regex/NER) | **10** |
| **Transliteration** (romanised Hindi, Gujarati, Arabic and similar to native script) | 2 | 2 | 1 (public pairs) | 2 | 2 | 1 | **10** |
| **Request router / length predictor** (category, or expected answer length, for a prompt) | 1 | 2 | 2 (log + label) | 2 | 2 | 1 | **10** |
| Spelling correction (one language) | 2 | 1 | 2 (noise injection) | 2 | 1 | 1 | 9 |
| Log-line parsing to template + fields | 2 | 2 | 1 | 2 | 1 | 1 | 9 |
| Printed math to LaTeX | 2 | 1 | 2 | 1 | 1 | 1 | 8 |
| Handwriting OCR | 2 | 2 | 0 (needs real data) | 2 | 1 | 1 | 8 |
| Grammar correction / rewriting | 1 | 0 | 1 | 2 | 1 | 0 | 5 |
| Summarisation, chat, code generation, QA | 0 | 0 | 1 | 0 | 1 | 0 | ≤ 2 |

## Recommended first wave

These three tasks share one backbone, need almost no human labelling, and chain into a useful pipeline: **image → text → structured data**.

### 1. `slm-ocr-line`: printed text-line OCR (flagship)
* **Input:** a 32-px-high, ≤384-px-wide grayscale crop of one text line. **Output:** its characters.
* **Data:** render text with many fonts plus augmentation (included in `tasks.py`). Then fine-tune on real crops, for example the SROIE receipt dataset, FUNSD forms, or your own screenshots.
* **Bar to beat:** Tesseract's CER on your real crops. Hold out real data you never train on.
* **Not in scope:** finding the lines on a page. That is a separate detector, which can be a second tiny model or classic image processing.

### 2. `slm-normalize`: text normalisation
* Dates (implemented as the tutorial task), currency, units, phone numbers and addresses go to canonical form. The reverse direction ("$3.50" → "three dollars fifty cents") is useful for TTS.
* Every label comes from code, so this is the fastest way to validate the training stack end to end.

### 3. `slm-extract`: line or block to JSON fields
* For example, `"2 x Milk @ 1.29   2.58"` → `{"qty":2,"item":"Milk","unit":1.29,"total":2.58}`.
* **Labels:** have a large LLM label 50–200k real or synthetic lines once (distillation). Validate the labels with a JSON schema and arithmetic checks such as qty × unit = total, then train the small model on them.

### Second wave, tied to SwarmofHope
The concepts brief has two needs a local 20M model could serve:
* **`slm-redact`.** Open groups warn that "middle nodes can likely reconstruct your prompt". A tiny local PII tagger could scrub prompts *before* they reach an open swarm. Note that it reduces exposure and is not a privacy guarantee.
* **`slm-length`.** The throughput target assumes about 300 output tokens per answer, and reasoning-style answers break it. A small classifier predicting answer length from the prompt could help the batch scheduler pack work. This needs real prompt/answer-length logs first.

## Family design

* **One backbone.** Every member uses the same byte tokenizer and the same pre-norm transformer (RMSNorm, RoPE, SwiGLU). Each is about 18M parameters (`d=384, L=10, H=6`).
* **One layout.** Each task is a prefix LM: `[BOS] input [SEP] output [EOS]`, where the input is read bidirectionally and the output is generated.
* **Pluggable front-ends.** Text tasks embed bytes. Image tasks add a 0.3M-parameter conv stem that turns columns of pixels into prefix tokens.
* **Same trainer, same checkpoint format, same eval harness.** A new member is a new data generator plus a metric, around 50 lines.
* **Later option:** one multi-task model that takes a task tag in the prompt, versus N specialists. Train both and measure. Specialists usually win at this size.
