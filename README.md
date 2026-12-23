# Covalent

<img src="swarmofhope/web/icons/app-icon-512.png" width="96" height="96" alt="The Covalent mark: the crystal structure of diamond, atoms locked together by bonds">

Run one language model over many small devices on your own network.

Each device holds some of the model's layers. The device that runs the app sends each token through the devices in turn, like a relay. If a device leaves while it answers, the other devices take its layers and the answer continues. No cloud service is used.

The name comes from the covalent bond: atoms hold together by sharing electrons, and here devices hold together by sharing memory. The mark is the crystal structure of diamond, which those bonds make. Covalent was called Swarm of Hope before; the command, the Python package, the data folders and this repository keep the short name `swarmofhope`.

This is the working prototype for the design in [concepts_brief.md](concepts_brief.md). It runs small dense Llama, Mistral, Qwen2, Qwen3, Gemma (1, 2 and 3) and Phi-3 models today, with float32 or int8 weights on a CPU, and with bfloat16 or 4-bit weights on the GPU of an Apple silicon Mac. The MoE, 4-bit and batch goals of the brief come later.

## Install

### macOS: the app

Download `Covalent-<version>-arm64.dmg` from the latest successful run of the [Mac app (.dmg) workflow](https://github.com/Nabhyaraj-Sonagara/SwarmofHope/actions/workflows/macos-dmg.yml) (under Artifacts; you must be signed in to GitHub), or from a release. Open the .dmg and drag **Covalent** to **Applications**. If you have the older **SwarmofHope** app there, delete it: Covalent replaces it and keeps your models.

The app is not notarized. The first time, right-click the app in Applications and pick **Open**, then pick **Open** again. macOS asks if the app can find devices on your local network: pick **Allow**.

The .dmg is for Apple silicon (M1 and later). On an Intel Mac, use the command below.

### macOS, Linux and Android (Termux): one command

```bash
curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | bash
```

The installer puts everything in `~/.swarmofhope` and one `swarmofhope` command in `~/.local/bin`. On Linux it also adds Covalent to the app menu. It does not use sudo. It runs a self test at the end.

- To install a worker only (smaller, no tokenizer):
  `curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | SWARMOFHOPE_ROLE=worker bash`
- On Android, install Termux first, then run `pkg install python python-numpy curl`. Termux installs a worker.

### Windows (not tested yet)

```powershell
irm https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.ps1 | iex
```

The installer adds Covalent to the Start menu.

### From source

```bash
pip install ".[desktop,mlx]"    # mlx: the GPU on an Apple silicon Mac. Or ".[app]" with no native window (the app then opens in a browser)
swarmofhope selftest
```

## Uninstall

One line removes the app, every model it downloaded, the chats and the settings. It asks nothing, and it cannot be undone.

macOS (also the .dmg app), Linux and Android (Termux):

```bash
curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/uninstall.sh | bash
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/uninstall.ps1 | iex
```

Run it on each device that has the app or a worker. It leaves a copy of the source that you cloned yourself, a models folder that you set with `SWARMOFHOPE_MODELS`, and chats in a normal browser (clear that browser's site data).

## Use

1. Start the app: open Covalent from the app menu or the Start menu, open the Mac app, or run `swarmofhope`. It opens in its own window. The start list on the first screen shows the three steps: get a model, add your other devices (optional), ask a question.
   - `swarmofhope --browser` opens it in the default browser. `swarmofhope --no-window` opens nothing (for a server; Ctrl+C stops it).
   - Open it again while it runs, and you get a second window on the same app.
   - On Linux, the native window needs GTK or Qt for pywebview. Without them, the app opens in Chrome, Chromium or Edge as an app window, or else in the default browser. In a browser, the app stops a minute after you close its last page.
   - The app opens to a new chat each time. Past chats (the last 50) are listed under **Chats** at the top of the side panel: click one to open it again. They are kept in that window or browser only.
   - On a wide screen, the menu button (top left) hides or shows the side panel.
2. Get a model: click **Choose a model** in the app, or run `swarmofhope download Qwen/Qwen2.5-0.5B-Instruct`. Supported: dense models of the Llama (also Llama 3.x and SmolLM2), Mistral, Qwen2, Qwen3, Gemma, Gemma 2, Gemma 3 (text) and Phi-3 (also Phi-3.5 and Phi-4-mini) families, in safetensors. For example SmolLM2-360M-Instruct, Qwen2.5 0.5B to 3B Instruct, Qwen3-0.6B, Llama-3.2-1B-Instruct, gemma-3-1b-it and Phi-3.5-mini-instruct. The chat format comes from the model (Gemma and Phi-3 are built in; others use the chat template in the model's files). Notes: Phi-3.5 and Phi-4-mini use their short-context rotary positions, so a chat is right up to 4096 tokens; mixture-of-experts models (Mixtral, Qwen3-MoE) and the image models of Gemma 3 (4B and up as "gemma3") are not supported yet.
3. Ask a question. With no room, the model runs on this device only.
4. To use the memory of more devices, start a **room** (below). The **Devices** dialog shows how the model is split: which device holds which layers and how long each step takes.

To use the app on a phone or tablet, click **Use on a phone** (at the bottom of the side panel) and open its link on the phone or tablet. On a phone, use **Add to Home Screen** to keep it as an app. (Phones and tablets use the app. They do not hold layers.)

### Rooms

A room lets other devices on the same network lend their memory to one device, the **room host**. The host downloads the model and splits it over the devices in the room. Each device gets only its own layers from the host. Every device in the room can chat with the room's model.

1. **Create a room** on the host: `swarmofhope app --new-room`, or the API `POST /api/room/create`. You get a 6-character code, for example `K7Q2PM` (no 0, O, 1 or I).
2. **Join the room** on each other device, with that code:
   - another computer that runs the app: `swarmofhope app --room K7Q2PM`, or open `http://127.0.0.1:8470/join?code=K7Q2PM` on that device and press **Join room**, or the API `POST /api/room/join {"code": "K7Q2PM"}`;
   - a computer or Android phone (Termux) with no app: `swarmofhope worker --room K7Q2PM`.
3. In a few seconds the host lists the device, and the next answer uses it.
4. **Leave the room**: `swarmofhope app --leave-room` or `POST /api/room/leave`. The device then runs models alone again.

Chat in a room:
- Each member has its own chat with the room's model. The member's app sends each question to the host, and the host sends the answer back only to that member. The host chooses the model.
- The host answers one question at a time. Questions from the host, its phones and the members wait in one queue, in the order they arrive at the host. A waiting question shows how many questions are before it. At most 20 questions can wait.
- Each chat shows only on the device that asked: it is kept in that app window or browser. The host keeps no question or answer text. But the devices in the room compute each answer, so a device that holds layers could read the token ids of a question. Use rooms only with people you trust.
- Everything between the devices of a room is encrypted, and each device first proves that it knows the room code (see [Security](#security)).
- Every device in the room needs version 0.4.0 or later. Older versions do not encrypt, so they cannot join; the app says which device to update.

Rules:
- Only the host splits a model over other devices. A member lends its device to the host, if lending is on.
- Another app uses a device only when that device is free, or idle for 2 minutes. When the member's own OpenAI API (`/v1`) runs a model on the member, the member takes its device back.
- The room stays after a restart, until you leave it.
- Only a page or program on the device itself can create, join or leave a room on that device.
- `/api/status` gives `room` (code, role, host, members; on a member also `host_model` and `host_connected`), `queue` (`answering`, `waiting`) and `join.room_link` for the UI.

### How devices find each other

- Discovery uses **IPv4 UDP broadcast on port 47474** (to 255.255.255.255 and to x.y.z.255 of each LAN address). There is no IPv6 or mDNS discovery yet.
- A room host says "room host here" every 2 seconds. Members and workers with the room code that hear it join over HTTPS (port 8470).
- Members and workers say "worker here" every 2 seconds. The host connects to them on TCP port 7100 (an app uses the next free port up to 7119). The host lists only devices that have its room code.
- Run `swarmofhope doctor` on each device to see what it can find and what blocks it.
- If discovery does not work, join by address: `swarmofhope worker --join <host-address>:8470 --code <group code>`. The link under **Use on a phone** in the app has the address and the group code (after `?code=`).

Common blocks:
- **macOS:** System Settings > Privacy & Security > Local Network must allow the app you started Covalent from (Terminal or Covalent). If the firewall is on, allow incoming connections for it.
- **Windows:** allow Python through Windows Defender Firewall on private networks.
- **Wi-Fi with client isolation** (many school, office and hotel networks, and some phone hotspots) blocks devices from seeing each other. Use `--join`, or a home router or hotspot that allows it.

### Where models come from

- The app downloads models from Hugging Face (`https://huggingface.co/<repo>`): the config, the tokenizer and the `.safetensors` weight files only. Set `HF_TOKEN` for gated models.
- If a download fails with `CERTIFICATE_VERIFY_FAILED` on a Mac, the install is from before certifi came with it: run the installer again. If it still fails, a VPN, antivirus or filtered Wi-Fi is probably opening secure connections: try another network. For a network that has its own root certificate, set `SSL_CERT_FILE` to a file that has it.
- The app keeps them in its data folder: `~/Library/Application Support/SwarmofHope/models` on macOS, `~/.local/share/swarmofhope/models` on Linux, `%LOCALAPPDATA%\SwarmofHope\models` on Windows (or `$SWARMOFHOPE_HOME/models`).
- Workers do not go to Hugging Face. Each worker downloads only its own layers from the app over HTTPS, and keeps them in a cache in its data folder.

### Which device does what

| Device | Runs the app | Uses the app | Lends layers |
|---|---|---|---|
| Mac (dmg or command) | Yes | Yes | Yes |
| Linux, Windows | Yes | Yes | Yes |
| Android (Termux) | No | Yes (browser) | Yes (worker) |
| iPhone, iPad | No | Yes (browser) | No |

### Faster answers: guess ahead

Each token makes one trip through every device, so Wi-Fi time is often the slow part. With **Guess ahead** on (Devices dialog, on by default), the app guesses the next tokens and the devices check all the guesses in one trip:

- **Prompt lookup** (no extra model): the app copies the next tokens from earlier text in the chat. This helps most when the answer repeats parts of the question or of earlier answers (code, lists, names).
- **A small draft model**: if a small model with the same tokenizer is in the models folder (for example Qwen2.5-0.5B-Instruct for a bigger Qwen2.5), the app runs it on this device to make the guesses. Pick it in the API with `"draft": "<folder>"`.
- The answer is the same as without guesses: the devices keep a guess only when the big model agrees. With sampling (temperature above 0), the app uses accept-or-resample, so the answers follow the same distribution.
- When the guesses keep missing, the app stops guessing for some tokens and then tries again, so bad guesses cost little.

`POST /api/settings` with `{"speculative": "auto" | "lookup" | "model" | "off", "draft": "<folder>", "draft_k": 4}` sets this from a script.

### The engine: CPU and Mac GPU

Each device runs its layers with one of two engines. Devices with different engines can share one model.

- **numpy, on the CPU** (Linux, Windows, Android, Intel Macs): Covalent's own code, in plain numpy. It runs anywhere, but slowly: it reads every weight as 32 bits for each token.
- **MLX, on the GPU** (Macs with M1 or later): [Apple's MLX](https://github.com/ml-explore/mlx). At full size it keeps the weights as bfloat16 (half the memory of float32). Compact keeps them in 4 bits, as Ollama and LM Studio do: an eighth of the memory, and the fastest answers. The Mac app and the one-command installer include MLX (the installer needs an arm64 Python; it says at the end whether the Mac runs the model on the GPU). With pip, add the `mlx` extra: `pip install ".[desktop,mlx]"`. MLX needs macOS 13 or later; on macOS 12 the Mac runs numpy.
- The **Devices** dialog shows the engine of each device under **Runs the model on**.
- `SWARMOFHOPE_ENGINE=numpy` turns MLX off on a Mac. `SWARMOFHOPE_ENGINE=mlx` uses MLX on any device that has the `mlx` package (on Linux, `pip install "mlx[cpu]"`; that is only for tests, it is slower than numpy).

### Bigger models: compact weights

The devices can keep the model **compact**: each weight matrix as int8 (one byte a number, with one scale for each row) instead of float32. A compact model needs about a quarter of the memory, so a room can run a bigger model, or the same model on fewer devices. Qwen2.5-0.5B-Instruct needs about 2.4 GB at full size and about 0.5 GB compact.

- **Automatic** (the default, in the Devices dialog): full size when the model fits on the devices, compact when only compact fits.
- **Full size**: always float32. The fastest answers, and the exact model.
- **Compact**: always int8 (4 bits on a Mac GPU).
- On a CPU, compact costs speed: each device turns its int8 rows back into float32 for every token, so the devices compute each token about 3 to 4 times more slowly (on one computer with Qwen2.5-0.5B: 13 tokens a second full size, 3.3 compact). Answers are close to the full-size ones, but can differ in the words.
- The weight files stay the same: each device makes its compact copy when it loads its layers.
- Every device in the room must have this version. If one device has an older version, the app keeps the model at full size.

`POST /api/settings` with `{"weights": "auto" | "float32" | "int8"}` sets this from a script. `/api/status` gives `weights` (`setting`, and `in_use` for the current split).

### Battery, heat and other work

Each device sends its battery level, if it is charging, how busy its CPU is with other work, and if it is too hot. The app gives fewer layers to a device on a low battery that is not charging, to a busy device and to a hot device. A device below about 10% battery that is not charging leaves the chain when the other devices can hold the model. A desktop with no battery gets layers by its free memory and its load.

When this changes, the app moves layers between devices **while an answer runs**: the new owner loads the layers next to its old ones, and at one token the app moves the keys and values of the chat to the new owner. The answer goes on with no restart. To try it, start a worker with `--pretend-battery 15`. Turn it off in the Devices dialog (**Memory only**) or with `{"balance": false}`.

### OpenAI-compatible API

The app also answers the OpenAI chat API at `http://<address>:8470/v1`:

```bash
curl http://127.0.0.1:8470/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Hello"}],"stream":false}'
```

From another device, send the group code as `Authorization: Bearer <code>`. The room code does not open `/v1`. On a room member, `/v1` uses the member's own model; the chat in the app uses the room's model.

## Design

The interface uses the IBM Carbon Design System: the Carbon theme tokens and components are in `swarmofhope/web/carbon.css`, with no build step (see `design/carbon/SOURCE.md`). The display type is Cormorant Garamond, with the system sans and monospace for the rest. One web app serves desktop, tablet and phone:

- Desktop and tablet (720 px and wider): the Carbon header with labeled buttons (Model, Devices, New chat), a side nav with your devices, the room and the phone link, and the chat in the main pane. Settings open as dialogs.
- The first screen is a start list (a Carbon progress indicator), so a new user needs no tour. Errors show as Carbon toast notifications.
- The plan and its EGM review are in `docs/designs/`.
- Phone (below 720 px): the side nav opens from the menu button, and dialogs fill the screen.

It follows the system light and dark settings (Carbon white and g100 themes) and the increased-contrast setting.

## Security

- v1 is for trusted groups: your own devices and people you vouch for. Any device that holds layers can read the text that passes through it.
- Devices other than this one need the group code. The group link sets it once as a cookie.
- The app refuses requests from other web sites (Origin check) and allows no inline script (Content Security Policy).
- Only a page on the same device can create, join or leave a room. The app checks the Host header too, so a web site cannot use DNS rebinding to reach it.
- **Traffic between devices is encrypted** (TLS 1.2 or 1.3): questions, answers, the numbers that go from layer to layer, and the weights. Other people on the same Wi-Fi cannot read it.
- **The room code proves who is at the other end.** Each device makes its own certificate. When two devices connect, they check that both know the room code, with a password-authenticated key exchange (SPEKE, the idea behind CPace) that is tied to the certificate. So a device in the middle cannot pass itself off as the host or a worker, and nobody can work out the code from recorded traffic. The details are at the top of `swarmofhope/secure.py`. This is our own code for a known method, and no outside expert has reviewed it.
- A room code is short (about 1 billion codes). After 10 wrong codes in a minute, a device refuses that address for 2 minutes. A room code opens only the room's chat, room info, joins and weights on the host.
- **Phones and tablets that use the app in a browser** have two links under **Use on a phone**. The first (`http://`) opens with no warning but is **not encrypted**. The second (`https://`) is encrypted; the browser warns once, because it does not know your device's certificate. Use the second on shared Wi-Fi: someone who records the first also gets the group code in it, and can then use the app as that phone can. (The room code never goes to a phone page.) The browser cannot check the room code, so this link stops people who listen, not a device in the middle. The same goes for the OpenAI API from another device: use `https://` (with `curl`, add `-k`).
- A worker that was started with no code (added by its address) is encrypted but not checked. The app says so. Start it with `--room` or `--code`. The stage 1 tools (`node`, `client`) are the same: encrypted, not checked.
- Not hidden: that Covalent runs, device names, addresses and ports (the discovery broadcasts), and how much data goes where.

## Tests

```bash
swarmofhope selftest            # 2 devices give the same answer as 1 device
python -m tests.test_app        # 4 devices, weights over HTTP, a device killed mid-answer, OpenAI API, group code, rooms, room chat and its queue
python -m tests.test_secure     # encryption: what a recorder on the network sees, a device in the middle, wrong codes, older versions
python -m tests.test_desktop     # the desktop launcher: window choice, one app per device, the app's name and icon
python -m tests.test_chat_prompt # each model keeps its own default system prompt
python -m tests.test_speculative_balance  # guesses give the same answers, a live move during an answer
python -m tests.test_int8       # compact (int8) weights: close to float32, a quarter of the memory, picked when only they fit
python -m tests.test_families   # Llama 3, Mistral, Qwen3, Gemma 1/2/3, Phi-3 vs Transformers (needs torch, transformers)
python -m tests.test_mlx        # the MLX engine: same tokens as numpy, 4-bit, a swarm of MLX and numpy devices
python tools/bench_speculative.py         # tokens per second with and without guesses (random weights, simulated Wi-Fi)
python -m tests.test_reference  # stage 1: same logits as Hugging Face Transformers (needs torch and transformers)
swarmofhope doctor              # can this device find others on this network?
python tools/ui_screens.py out  # screenshots at desktop, tablet and phone sizes (needs playwright and Chrome)
```

GitHub Actions runs the tests on Linux, macOS and Windows, takes the screenshots, and builds the Mac .dmg.

## Limits

- At full size, weights are held as float32 in memory, so a model needs about 4 bytes per parameter in total over all devices (Qwen2.5-0.5B: about 2.4 GB). Compact (int8) weights need about 1 byte per parameter, but on a CPU each token takes longer to compute. A Mac GPU needs about 2 bytes per parameter at full size and about half a byte compact, but the app plans the split as if it held float32 or int8, so a Mac keeps spare memory.
- Speed depends on Wi-Fi. Each trip goes through every device; guesses make more than one token per trip only when they are right.
- The speed numbers in the design doc use random weights. A random model cannot show how many guesses a real model keeps, so they show the speed for a set share of right guesses.
- The Mac app is not notarized, and there is no Intel .dmg.
- iPhone and iPad can use the app but cannot lend layers.
- Windows install and Termux workers are not tested yet.
