# Build and train an SLM from scratch

This guide walks through the code in `slm/` in the order you would write it. Each lesson ends with something you can run.

```
slm/
  tokenizer.py   bytes <-> ids                                 (Lesson 1)
  model.py       the transformer, about 200 lines              (Lessons 2-4)
  tasks.py       synthetic data, token layout, metrics         (Lesson 5)
  train.py       the training loop                             (Lesson 6)
  predict.py     load a checkpoint and run it                  (Lesson 8)
```

Setup (Python 3.10+):

```bash
pip install torch numpy pillow
```

```bash
cd slm
```

---

## Lesson 0: the parameter budget

Before writing code, work out where the parameters go. For a transformer with width `d`, `L` layers, feed-forward width `f` and vocabulary `V`:

| Part | Formula | `base` (d=384, L=10, f=1024, V=260) |
|---|---|---|
| Attention per layer (Q, K, V, out) | 4·d² | 0.59M |
| SwiGLU feed-forward per layer (gate, up, down) | 3·d·f | 1.18M |
| ×L layers | | 17.70M |
| Token embedding (tied with output) | V·d | 0.10M |
| Image conv stem (OCR only) | | 0.29M |
| **Total** | | **17.8M text / 18.1M OCR** |

Three things follow from this:

1. **The vocabulary is a budget decision.** A 32k-token BPE vocabulary at d=384 costs 12.3M parameters, about 70% of the model. Byte-level tokens cost 0.1M. That is the main reason this family uses bytes.
2. **Depth vs width.** At this size, 8–12 layers of width 256–512 is the usual sweet spot. Below about 6 layers, multi-step transforms suffer. Above 16 thin layers, training becomes finicky.
3. **Head dimension 64** (`d / n_heads`) is the standard. Keep it.

Check the counts yourself:

```bash
python -c "from model import *; print(SLM(SLMConfig(**SIZES['base'])).num_params())"
```

---

## Lesson 1: the tokenizer (`tokenizer.py`)

A tokenizer maps text to integers. Ours maps each UTF-8 byte to 0–255 and adds four special ids:

| id | name | meaning |
|---|---|---|
| 256 | `PAD` | filler so a batch is rectangular; never attended to |
| 257 | `BOS` | beginning of sequence |
| 258 | `EOS` | stop generating |
| 259 | `SEP` | end of input, start of output |

There is no training step and nothing is out of vocabulary. Every language and every symbol works. The cost is longer sequences: about 1 token per English character and about 3 per Devanagari or Gujarati character. That is fine for short outputs.

---

## Lesson 2: one transformer block (`model.py`)

A model is an embedding, then `L` identical blocks, then a projection back to the vocabulary. Each block does:

```
x = x + Attention(RMSNorm(x))     # tokens exchange information
x = x + SwiGLU(RMSNorm(x))        # each token is transformed on its own
```

Read `Block`, `Attention`, `SwiGLU` and `RMSNorm` in `model.py` alongside this.

**Residual stream.** `x` has shape `(batch, seq, d)`. Each sub-layer *adds* to it and never overwrites it. That gives gradients a straight path to early layers, which is why deep stacks train at all.

**Pre-norm.** The input to each sub-layer is normalised, but the residual is not. This version is far more stable than the original post-norm design. `RMSNorm` divides by the root-mean-square and scales by a learned gain. It drops LayerNorm's mean and bias, is cheaper, and works as well.

**Attention**, with shapes for `base`:

```
x            (B, T, 384)
qkv(x)       (B, T, 1152)  -> split into q, k, v, each (B, 6 heads, T, 64)
RoPE         rotate q, k by position
scores       q @ k^T / sqrt(64)          (B, 6, T, T)
mask         set disallowed (query, key) pairs to -inf
softmax      over keys
out          scores @ v  -> (B, T, 384)  -> proj
```

`F.scaled_dot_product_attention` does the scores, mask, softmax and weighted sum in one fused, memory-efficient kernel.

**RoPE (rotary position embeddings).** Attention by itself has no notion of order. RoPE rotates each (q, k) pair of dimensions by an angle proportional to the token's position. The dot product q·k then depends only on the *distance* between two tokens. There is no position table to learn, and relative positions are what text needs. See `rope_tables` and `apply_rope`. They are 10 lines.

**SwiGLU.** This is the feed-forward network. It computes `down( silu(gate(x)) * up(x) )`. The gating gives a small, consistent improvement over a plain `GELU` MLP. With three matrices instead of two, the hidden width is set to about 8/3·d so the parameter count matches a 4·d plain MLP.

**Initialisation.** All weights start from N(0, 0.02). The two projections that write into the residual stream (`attn.proj`, `ffn.down`) are scaled down by `1/sqrt(2L)` so the stream's variance does not grow with depth. A good sanity check: **the loss at step 0 should be about ln(V) = ln(260) ≈ 5.56.** If it is much higher, the initialisation is wrong.

**Tied embeddings.** The output projection reuses the input embedding matrix. It saves parameters and helps small models.

---

## Lesson 3: masks, the one trick that makes this a family

All of the tasks have the form *read an input, then write an output*. Two classic designs fit that:

* **Encoder-decoder** (T5, TrOCR). This needs two stacks and cross-attention, which means more code.
* **Decoder-only** (GPT). The input is read left to right, so early input tokens never see later ones. That wastes capacity on the reading half.

We use a **prefix LM**, which has one stack and a smarter mask:

```
              keys →   BOS  M  a  y  SEP | 2  0  2  4
queries ↓    BOS        ■   ■  ■  ■  ■   |
             M          ■   ■  ■  ■  ■   |              prefix: full (bidirectional)
             a          ■   ■  ■  ■  ■   |
             y          ■   ■  ■  ■  ■   |
             SEP        ■   ■  ■  ■  ■   |
             ---------------------------------
             2          ■   ■  ■  ■  ■   | ■            output: causal
             0          ■   ■  ■  ■  ■   | ■  ■
             2          ■   ■  ■  ■  ■   | ■  ■  ■
```

In `SLM.forward` this is three lines:

```python
causal    = pos[None, :] <= pos[:, None]          # key j at or before query i
in_prefix = pos[None, :] < plen[:, None]          # key j is in the prefix
mask      = (causal | in_prefix) & key_is_not_pad
```

Two tests in `test_model.py` verify the mask (run `python test_model.py`):

1. Changing the *answer* must not change the model's outputs at *prefix* positions. If it does, the model can see the future and training is cheating.
2. Adding left padding must not change the prediction. RoPE is relative and padding is masked, so this holds. It is what makes batched generation with different prompt lengths correct.

One subtle line: `mask | eye(T)` lets every token attend to itself. Without it, a padding row has *no* allowed keys, softmax returns NaN, and the NaN leaks into the batch.

---

## Lesson 4: reading images with the same model

For OCR, `ConvStem` turns a `(1, 32, 384)` grayscale line into 96 tokens. Three strided 3×3 convolutions shrink height ÷8 and width ÷4. Each remaining column, a 4-pixel strip of the line, is flattened and projected to `d`. These 96 tokens are placed *in front of* the text tokens and are part of the bidirectional prefix. The transformer never knows they came from pixels.

The 4-pixel stride is chosen so that there are about 2–3 tokens per character at typical font sizes. With fewer tokens per character, accuracy drops on narrow glyphs such as `i`, `l`, `1` and `.`.

To add audio later, write a stem that turns a log-mel spectrogram into tokens. Nothing else changes.

---

## Lesson 5: data (`tasks.py`)

Every task produces `{"image", "prompt", "answer"}`. `collate` turns a list of those into:

```
idx       [BOS] p r o m p t [SEP] a n s w e r          (inputs)
targets     -    -  -  -  - ... a  n  s  w  e  r [EOS] (next token; '-' = -100, no loss)
```

* **Loss masking.** We only train on predicting the answer and `EOS`. Training on the prompt too wastes capacity on modelling inputs, which you never need to generate.
* **Synthetic data, streamed.** `StreamDataset` draws a fresh example every time, so you never see the same example twice and overfitting the training set is impossible. The validation set comes from a separate seed.
* **Synthetic data has to be harder than real data in the right ways.** The OCR generator mixes real receipt words with *random character strings*. With only real words, the model learns to guess a plausible word from its first letters, which is a language-model prior, instead of reading every glyph. Augmentation (fonts, sizes, blur, noise, rotation, contrast, inverted colours) covers the variation real crops will have.
* **Look at your data.** Before any long run, render 20 samples and check that each label matches its image exactly. Most "the model won't learn" bugs are label bugs. One example is a trailing space that is invisible in the image, which is why `sample()` strips labels.

---

## Lesson 6: the training loop (`train.py`)

The core of it, without logging:

```python
for step, batch in enumerate(loader):
    set lr = lr_at(step)                    # warmup then cosine decay
    with autocast:                          # bf16 on GPU
        _, loss = model(idx, image, prefix_len, targets)
    loss.backward()
    clip_grad_norm_(model.parameters(), 1.0)
    opt.step(); opt.zero_grad()
```

Each piece, and why it is there:

| Piece | Setting | Why |
|---|---|---|
| Optimizer | AdamW, β=(0.9, 0.95) | Standard for transformers; β₂=0.95 is more stable than 0.999 |
| Weight decay | 0.1 on matrices only | Norm gains are 1-D and should not be pulled to zero |
| Peak LR | 1e-3 (up to 2e-3 for `tiny`) | Small models tolerate, and need, higher LR than big ones |
| Warmup | 200 steps | Adam's statistics are noisy at the start |
| Decay | cosine to 10% of peak | Most of the final gain arrives as LR drops |
| Grad clipping | 1.0 | Absorbs occasional spikes |
| Precision | bf16 autocast on GPU, fp32 on CPU | About 2× faster, and unlike fp16 it needs no loss scaling |
| Batch | 64–256 sequences | Small models do not need huge batches |

**Reading the log.** These are measured numbers for `--task dates --size tiny` on a 4-core CPU:

```
step      0  loss 5.4994          <- ~ln(260): init is right
step    500  loss 0.0378          eval exact=0.92
step   1000  loss 0.0088          eval exact=1.00
```

**OCR learns in two phases. Watch for them.** These are measured numbers for `--task ocr --size small` (5.1M), batch 32, on CPU:

| step | val CER | a prediction for the image of `Register EUR 4170.83` |
|---|---|---|
| 500 | 1.16 | `10 x Coffee @ 95.99` |
| 1000 | 0.91 | `1 x Ship @ 11.11` |
| 1500 | 0.83 | `Register EUR 9999.66` |
| 2000 | 0.64 | `Manager EUR 7767.85` |
| 2450 | 0.49 | `Receipt EUR 4100.83` |

* **Phase 1, guessing.** The model learns the *shape* of the label distribution, such as "N x Word @ 12.34" or a date, from the decoder alone, and ignores the pixels. A CER above 1.0 means it writes more wrong characters than the label has.
* **Phase 2, reading.** The image tokens start to matter: first the line type, then the digits, then the words. Random-string lines are the last to come right, which is exactly why they are in the training mix.

This run saw only 80k images and stopped while the loss was still falling steeply. A real run (`base`, batch 128, 30k steps, about 4M images) is about 50× longer. If your CER stays in phase 1 for a long time, the image path is the suspect: check normalisation and the stem, and check that the image is actually passed in.

How to read problems in the log:
* **Loss flat at about 5.5.** The model is not learning. Check the LR, check that targets aren't all -100, and check the mask.
* **Loss drops, then val stalls high.** The task is ambiguous or the labels are noisy. Look at the wrong predictions, which `train.py` prints.
* **`gnorm` spikes and the loss jumps.** Lower the LR or lengthen the warmup.
* **Loss falls to about 0 but real-world accuracy is bad.** Your synthetic data does not match reality. See Lesson 7.

**Debugging ritual, before any long run.** Train on a *single fixed batch* for 200 steps. The loss must go to about 0. If it can't memorise one batch, there is a bug. `test_can_overfit_one_batch` in `test_model.py` does exactly this.

**Compute estimate.** Training FLOPs ≈ 6 × params × tokens. For OCR with `base`: 18M params × 140 tokens × batch 128 × 30k steps gives about 6×10¹⁶ FLOPs. That is under an hour on one modern GPU at realistic utilisation. At that speed, rendering images on the CPU is usually the bottleneck, so raise `--workers` until the GPU stays busy.

---

## Lesson 7: from synthetic to real

Synthetic data gets you to "works on clean renders". The rest of the work is closing the gap to real inputs:

1. **Build a real test set first.** Collect 500–2,000 hand-checked real examples, such as line crops from your actual receipts or screenshots. Never train on them. This is your scoreboard.
2. **Measure the baseline**, for example Tesseract's CER on that set.
3. **Pretrain on synthetic** until synthetic val stops improving.
4. **Fine-tune on a real training set.** Even 5–20k real examples help a lot. Mix them in at 20–50% *with* the synthetic stream so the model does not forget. Use a lower LR (about 3e-4) for a few thousand steps.
5. **Error analysis loop.** Sort real-test failures by type, such as a font family, light-on-dark text, the `0`/`O` confusion, or long lines. Add generator features that cover them and repeat.

For extraction and redaction tasks, the "real" labels can come from a large LLM labelling your real data once (distillation). Validate those labels with code before trusting them, using JSON schema and arithmetic checks.

---

## Lesson 8: ship it

```bash
python predict.py checkpoints/ocr-base.pt --image some_line.png
```

```bash
python predict.py checkpoints/dates-base.pt --text "3rd of May 1999"
```

* **int8.** `torch.ao.quantization.quantize_dynamic(model, {torch.nn.Linear}, dtype=torch.qint8)` shrinks the model about 4× and speeds up CPU inference. Re-check accuracy afterwards.
* **ONNX.** `torch.onnx.export` runs the model in onnxruntime, in the browser (onnxruntime-web) or on mobile.
* **KV cache.** `generate()` recomputes the whole sequence per token. Caching each layer's K and V for the prefix and past tokens makes each step O(T) instead of O(T²). This is the first exercise below.

---

## Exercises, in order

1. **Run lesson 6.** `python train.py --task dates --size tiny --steps 1500 --lr 2e-3`. It reaches 100% exact match in about 2 minutes on CPU.
2. **Break it on purpose.** Remove `& key_ok` or `| eye` from the mask, set the LR to 1e-1, or drop the `tgt[i, :p-1] = -100` line. Watch what each does to the log.
3. **Add a task.** Write `MoneyTask`: `"$1,234.5"`, `"1.234,50 €"`, `"Rs. 1,23,450"` → `{"cur":"USD","amount":"1234.50"}`. Register it in `TASKS`. You only touch `tasks.py`.
4. **OCR on a GPU.** `python train.py --task ocr --size base --steps 30000 --batch 128 --workers 8 --compile`. Aim for synthetic CER under 1%.
5. **Real data.** Fine-tune on SROIE or your own crops and beat Tesseract on a held-out real set.
6. **KV cache.** Add `past_kv` to `Attention` and `generate`. Check that outputs are identical and measure the speedup.
7. **Ablations.** Make one change at a time and compare at equal steps: bytes vs a 4k BPE vocab; prefix-LM vs pure causal mask; conv stem vs a plain linear patch embedding; `base` vs `small`. Keep a table. This is how you learn what matters at 20M.
8. **Quantise and export.** int8 plus ONNX, then measure latency per line on a laptop CPU.
