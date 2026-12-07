# SLM family: 15–20M-parameter specialist models

These are small models, each trained for one narrow job (OCR, normalisation, extraction and so on). All of them share one backbone, one tokenizer and one trainer.

* **[docs/01_target_tasks.md](docs/01_target_tasks.md)**: which tasks suit a 20M model, a scoring rubric, and the recommended first wave.
* **[docs/02_build_and_train.md](docs/02_build_and_train.md)**: a lesson-by-lesson guide to the code, how to train, how to debug, and exercises.

## Quick start

Install the dependencies:

```bash
pip install torch numpy pillow
```

Run the sanity checks for the mask, the init loss and overfitting:

```bash
python test_model.py
```

Train date normalisation on CPU. It reaches 100% exact match in about 2 minutes:

```bash
python train.py --task dates --size tiny --steps 1500 --lr 2e-3
```

Train text-line OCR at the target size, on a GPU:

```bash
python train.py --task ocr --size base --steps 30000 --batch 128 --workers 8 --compile
```

Use a trained checkpoint:

```bash
python predict.py checkpoints/dates-tiny.pt --text "the 3rd of May, 1999"
```

| size | d | layers | heads | params (text / OCR) |
|---|---|---|---|---|
| tiny | 128 | 4 | 4 | 0.84M / 1.00M |
| small | 256 | 6 | 4 | 4.89M / 5.11M |
| **base** | 384 | 10 | 6 | **17.80M / 18.09M** |
