"""Byte-level tokenizer.

Why bytes and not BPE? At 15-20M parameters the embedding table matters.
A 32k BPE vocab at d_model=384 costs 12.3M parameters -- most of the budget --
while 256 bytes + 4 specials costs 0.1M. Byte sequences are longer, but our
tasks have short outputs (a text line, a date, a JSON field), so that is cheap.
Any language works: UTF-8 just turns a Gujarati or Chinese char into 3 bytes.
"""

PAD, BOS, EOS, SEP = 256, 257, 258, 259
VOCAB_SIZE = 260


def encode(text: str) -> list[int]:
    return list(text.encode("utf-8"))


def decode(ids) -> str:
    out = []
    for i in ids:
        i = int(i)
        if i == EOS:
            break
        if i < 256:
            out.append(i)
    return bytes(out).decode("utf-8", errors="replace")
