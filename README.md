# SwarmofHope

Run one language model over many small devices on your own network.

Each device holds some of the model's layers. The device that runs the app sends each token through the devices in turn, like a relay. If a device leaves while it answers, the other devices take its layers and the answer continues. No cloud service is used.

This is the working prototype for the design in [concepts_brief.md](concepts_brief.md). It runs small dense Llama and Qwen2 models today. The MoE, 4-bit and batch goals of the brief come later.

## Install

### macOS: the app

Download `SwarmofHope-<version>-arm64.dmg` from the latest successful run of the [Mac app (.dmg) workflow](https://github.com/Nabhyaraj-Sonagara/SwarmofHope/actions/workflows/macos-dmg.yml) (under Artifacts; you must be signed in to GitHub), or from a release. Open the .dmg and drag **SwarmofHope** to **Applications**.

The app is not notarized. The first time, right-click the app in Applications and pick **Open**, then pick **Open** again. macOS asks if the app can find devices on your local network: pick **Allow**.

The .dmg is for Apple silicon (M1 and later). On an Intel Mac, use the command below.

### macOS, Linux and Android (Termux): one command

```bash
curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | bash
```

The installer puts everything in `~/.swarmofhope` and one `swarmofhope` command in `~/.local/bin`. It does not use sudo. It runs a self test at the end.

- To install a worker only (smaller, no tokenizer):
  `curl -fsSL https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | SWARMOFHOPE_ROLE=worker bash`
- On Android, install Termux first, then run `pkg install python python-numpy curl`. Termux installs a worker.

### Windows (not tested yet)

```powershell
irm https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.ps1 | iex
```

### From source

```bash
pip install ".[app]"        # add [desktop] for the native window
swarmofhope selftest
```

## Use

1. Start the app: `swarmofhope` (or open the Mac app). It opens in your browser at http://127.0.0.1:8470.
2. Get a model: open **Models** in the app, or run `swarmofhope download Qwen/Qwen2.5-0.5B-Instruct`. Supported: Llama and Qwen2 family models in safetensors (for example SmolLM2-360M-Instruct and Qwen2.5 0.5B, 1.5B and 3B Instruct).
3. Add devices: open **Add Device…**. It shows:
   - a **group link** with a code. Open it on a phone, tablet or other computer on the same Wi-Fi to use the app there. On a phone, use **Add to Home Screen** to keep it as an app.
   - a **worker command**. Run it on another computer (or in Termux on Android) to lend that device's memory and processor:
     `swarmofhope worker --join <address>:8470 --code <code>`
4. Ask a question. The swarm map shows which device holds which layers and how long each step takes.

### How devices find each other

- Discovery uses **IPv4 UDP broadcast on port 47474** (to 255.255.255.255 and to x.y.z.255 of each LAN address). There is no IPv6 or mDNS discovery yet.
- Workers say "worker here" every 2 seconds, and the app connects to them on TCP port 7100.
- The app says "app here" every 2 seconds. A worker started with `--code` that hears it joins the app over HTTP (port 8470).
- The app also lends its own device, on TCP port 7100 (or the next free port up to 7119). Turn this off with `swarmofhope app --no-lend`.
- Run `swarmofhope doctor` on each device to see what it can find and what blocks it.
- If discovery does not work, join by address: `swarmofhope worker --join <app-address>:8470 --code <code>`. The app shows its address and code under **Add Device…**.

### Two apps that pool (for example two Macs with the .dmg)

Two apps use each other's devices only when they have the **same group code**. Each app makes its own code, so pair them one time:

1. Get the **pair link** of app A: `http://127.0.0.1:8470/pair?code=<code of app A>`. The code is in **Add Device…** on app A. The `swarmofhope app` command prints the full link, and `/api/status` gives it as `join.pair`.
2. On device B, open that link in a browser while app B runs, and press **Use This Code**. App B now has the code of app A. Only a page on device B itself can change its code.
3. In a few seconds each app shows the other device in its device list, and an answer can use the memory of both.

Who gets a device:
- The app on a device always comes first on its own device. When you ask app B a question, app B takes its device back.
- Another app uses a device only when that device is free, or when its owner has not used it for 2 minutes. A device that another app uses shows the name of that app.
- If a device gets busy during a plan, the app plans again without it.

Common blocks:
- **macOS:** System Settings > Privacy & Security > Local Network must allow the app you started SwarmofHope from (Terminal or SwarmofHope). If the firewall is on, allow incoming connections for it.
- **Windows:** allow Python through Windows Defender Firewall on private networks.
- **Wi-Fi with client isolation** (many school, office and hotel networks, and some phone hotspots) blocks devices from seeing each other. Use `--join`, or a home router or hotspot that allows it.

### Where models come from

- The app downloads models from Hugging Face (`https://huggingface.co/<repo>`): the config, the tokenizer and the `.safetensors` weight files only. Set `HF_TOKEN` for gated models.
- The app keeps them in its data folder: `~/Library/Application Support/SwarmofHope/models` on macOS, `~/.local/share/swarmofhope/models` on Linux, `%LOCALAPPDATA%\SwarmofHope\models` on Windows (or `$SWARMOFHOPE_HOME/models`).
- Workers do not go to Hugging Face. Each worker downloads only its own layers from the app over HTTP (with the group code), and keeps them in a cache in its data folder.

### Which device does what

| Device | Runs the app | Uses the app | Lends layers |
|---|---|---|---|
| Mac (dmg or command) | Yes | Yes | Yes |
| Linux, Windows | Yes | Yes | Yes |
| Android (Termux) | No | Yes (browser) | Yes (worker) |
| iPhone, iPad | No | Yes (browser) | No |

### OpenAI-compatible API

The app also answers the OpenAI chat API at `http://<address>:8470/v1`:

```bash
curl http://127.0.0.1:8470/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Hello"}],"stream":false}'
```

From another device, send the group code as `Authorization: Bearer <code>`.

## Design

The interface uses the Iris design system (tokens and components in `design/iris/`, built into `swarmofhope/web/` by `tools/build_web_assets.py`). One web app serves desktop, tablet and phone:

- Desktop (1024 px and wider): sidebar with devices, chat in the main pane.
- Tablet (720 to 1023 px): narrower sidebar, sheets for settings.
- Phone (below 720 px): the device list is a drawer, and settings open as bottom sheets.

It follows the system light, dark and increased-contrast settings.

## Security

- v1 is for trusted groups: your own devices and people you vouch for. Any device that holds layers can read the text that passes through it.
- Devices other than this one need the group code. The group link sets it once as a cookie.
- The app refuses requests from other web sites (Origin check) and allows no inline script (Content Security Policy).
- Only a page on the same device can change the group code (pair link). The app checks the Host header too, so a web site cannot use DNS rebinding to reach it.
- Traffic between devices is not encrypted yet. Use it only on a network you trust.

## Tests

```bash
swarmofhope selftest            # 2 devices give the same answer as 1 device
python -m tests.test_app        # 4 devices, weights over HTTP, a device killed mid-answer, OpenAI API, group code, two apps that pool
python -m tests.test_reference  # stage 1: same logits as Hugging Face Transformers (needs torch and transformers)
swarmofhope doctor              # can this device find others on this network?
python tools/ui_screens.py out  # screenshots at desktop, tablet and phone sizes (needs playwright and Chrome)
```

GitHub Actions runs the tests on Linux, macOS and Windows, takes the screenshots, and builds the Mac .dmg.

## Limits

- Weights are held as float32 in memory, so a model needs about 4 bytes per parameter in total over all devices (Qwen2.5-0.5B: about 2 GB).
- Speed depends on Wi-Fi. Each token makes one trip through every device.
- The Mac app is not notarized, and there is no Intel .dmg.
- iPhone and iPad can use the app but cannot lend layers.
- Windows install and Termux workers are not tested yet.
