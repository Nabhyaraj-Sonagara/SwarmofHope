# SwarmofHope

Run one language model over many small devices on your own network.

Each device holds some of the model's layers. The device that runs the app sends each token through the devices in turn, like a relay. If a device leaves while it answers, the other devices take its layers and the answer continues. No cloud service is used.

This is the working prototype for the design in [concepts_brief.md](concepts_brief.md). It runs small dense Llama and Qwen2 models today. The MoE, 4-bit and batch goals of the brief come later.

## Install

### macOS: the app

Download `SwarmofHope-<version>-arm64.dmg` from the latest run of the **Mac app (.dmg)** workflow (Actions tab), or from a release. Open the .dmg and drag **SwarmofHope** to **Applications**.

The app is not notarized. The first time, right-click the app in Applications and pick **Open**, then pick **Open** again. macOS asks if the app can find devices on your local network: pick **Allow**.

The .dmg is for Apple silicon (M1 and later). On an Intel Mac, use the command below.

### macOS, Linux and Android (Termux): one command

The repository is private, so the installer needs a GitHub token that can read it. With the GitHub CLI:

```bash
export GITHUB_TOKEN=$(gh auth token)
curl -fsSL -H "Authorization: Bearer $GITHUB_TOKEN" https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.sh | bash
```

The installer puts everything in `~/.swarmofhope` and one `swarmofhope` command in `~/.local/bin`. It does not use sudo. It runs a self test at the end.

- To install a worker only (smaller, no tokenizer), put `SWARMOFHOPE_ROLE=worker` before `bash`.
- On Android, install Termux first, then run `pkg install python python-numpy curl`. Termux installs a worker.

### Windows (not tested yet)

```powershell
$env:GITHUB_TOKEN = (gh auth token)
irm -Headers @{Authorization="Bearer $env:GITHUB_TOKEN"} https://raw.githubusercontent.com/Nabhyaraj-Sonagara/SwarmofHope/main/install.ps1 | iex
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

Workers on the same network also find the app by themselves (UDP broadcast on port 47474). Workers download only their own layers from the app, and keep them in a cache.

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

The interface blends two design systems. IBM Carbon gives the structure: header, side panel, 8px grid, square controls, IBM Plex type and the light Gray 10 theme. Iris gives the identity: the mark, the violet accent, the prism spectrum and Cormorant titles. The tokens are in `design/blend/tokens.json` and `design/iris/`, and `tools/build_web_assets.py` builds them into `swarmofhope/web/tokens.css`. The components are in `swarmofhope/web/ui.css`. One web app serves desktop, tablet and phone:

- Desktop (1056 px and wider): device panel on the left, chat in the main area.
- Tablet (720 to 1055 px): a narrower device panel.
- Phone (below 720 px): the device list is a drawer under the menu button, and dialogs open from the bottom.

The app has a light theme only.

## Security

- v1 is for trusted groups: your own devices and people you vouch for. Any device that holds layers can read the text that passes through it.
- Devices other than this one need the group code. The group link sets it once as a cookie.
- The app refuses requests from other web sites (Origin check) and allows no inline script or style (Content Security Policy).
- Traffic between devices is not encrypted yet. Use it only on a network you trust.

## Tests

```bash
swarmofhope selftest            # 2 devices give the same answer as 1 device
python -m tests.test_app        # 4 devices, weights over HTTP, a device killed mid-answer, OpenAI API, group code
python -m tests.test_reference  # stage 1: same logits as Hugging Face Transformers (needs torch and transformers)
python tools/ui_screens.py out  # screenshots at desktop, tablet and phone sizes (needs playwright and Chrome)
```

GitHub Actions runs the tests on Linux, macOS and Windows, takes the screenshots, and builds the Mac .dmg.

## Limits

- Weights are held as float32 in memory, so a model needs about 4 bytes per parameter in total over all devices (Qwen2.5-0.5B: about 2 GB).
- Speed depends on Wi-Fi. Each token makes one trip through every device.
- The Mac app is not notarized, and there is no Intel .dmg.
- iPhone and iPad can use the app but cannot lend layers.
- Windows install and Termux workers are not tested yet.
