"""Check that a ChatML model gets the prompt of its own chat template.

Qwen2.5 without its default system prompt ("You are Qwen, created by Alibaba Cloud...")
sometimes says that it is Claude, so the app must not put another one in its place.

    python -m tests.test_chat_prompt
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

from swarmofhope.client import chat_prompt
from swarmofhope.coordinator import load_local_model, render_chat
from swarmofhope.testmodel import make_tiny_model

QWEN = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."
# the part of Qwen2.5's template that runs for a chat without tools
TEMPLATE = """{%- if messages[0]['role'] == 'system' %}
    {{- '<|im_start|>system\\n' + messages[0]['content'] + '<|im_end|>\\n' }}
{%- else %}
    {{- '<|im_start|>system\\n""" + QWEN + """<|im_end|>\\n' }}
{%- endif %}
{%- for message in messages %}
    {%- if message.role != 'system' or not loop.first %}
        {{- '<|im_start|>' + message.role + '\\n' + message.content + '<|im_end|>\\n' }}
    {%- endif %}
{%- endfor %}
{%- if add_generation_prompt %}
    {{- '<|im_start|>assistant\\n' }}
{%- endif %}"""


def chatml(*messages: tuple[str, str]) -> str:
    return "".join(f"<|im_start|>{r}\n{c}<|im_end|>\n" for r, c in messages) + "<|im_start|>assistant\n"


def main() -> int:
    user = [{"role": "user", "content": "Who are you?"}]
    own = [{"role": "system", "content": "You are a pirate."}] + user

    def prompt(m, messages):
        return render_chat(m.chat_format, messages, m.template)

    with tempfile.TemporaryDirectory() as d:
        folder = os.path.join(d, "m")
        make_tiny_model(folder)
        path = os.path.join(folder, "tokenizer_config.json")
        generic = chatml(("system", "You are a helpful assistant."), ("user", "Who are you?"))
        assert prompt(load_local_model(folder, "m"), user) == generic, "no template: the generic prompt"

        with open(path) as f:
            tc = json.load(f)

        def use(template: str):
            with open(path, "w") as f:
                json.dump({**tc, "chat_template": template}, f)
            return load_local_model(folder, "m")

        m = use(TEMPLATE)
        want = chatml(("system", QWEN), ("user", "Who are you?"))
        assert m.chat_format == "chatml" and m.tokenizer.token_to_id("<|im_end|>") in m.stop_ids
        assert prompt(m, user) == want, "the model's own system prompt"
        assert chat_prompt("Who are you?", folder) == want, "the command line client too"
        pirate = chatml(("system", "You are a pirate."), ("user", "Who are you?"))
        assert prompt(m, own) == pirate, "a system prompt from the caller wins"

        m = use("{{ raise_exception('no') }}")
        assert prompt(m, user) == generic, "a template that fails: the generic prompt"
    print("PASS: each model keeps its own default system prompt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
