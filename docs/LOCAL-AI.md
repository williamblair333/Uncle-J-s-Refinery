# How to set up and run the local AI

This guide gets the local model running on this machine, or on a new one. When it's done, Claude sessions can hand work to the local model. You can chat with it in a browser. If every cloud model is out of quota, you can run all of Uncle J on it.

The local model is **Heretic**: Qwen4-35B-A3B Uncensored from OpenUncensored, an "abliterated" (uncensored) build, quantized to Q4_K_M. "Heretic" is the service's name; it kept the name when the model changed. It runs in llama.cpp's `llama-server` in Docker, on `127.0.0.1:8090`. Commands below run from the repo root, `/opt/proj/Uncle-J-s-Refinery`, unless a step says otherwise.

## Different hardware? Pick a model first

Heretic suits this machine's 12 GB GPU and 46 GB of RAM. On any other machine, ask what fits:

```bash
just model-fit                 # shortlist for this machine; benches picks already on disk
just model-fit --uncensored    # also list abliterated/uncensored builds of each pick
just model-fit --no-bench      # shortlist only
```

It runs a pinned [whichllm](https://github.com/Andyyyy64/whichllm), which detects the hardware and ranks models by benchmark scores. It then drops picks that stream from SSD, have no speed estimate or file size, need an engine other than llama.cpp, take more than 80% of RAM + VRAM, or have under 1,000 downloads. It keeps the top three. When llama-bench is on PATH and a pick's file is already on disk, it gets a llama-bench run, and the report says whether whichllm's speed estimate held. whichllm's speeds are estimates, and on tc-vmh-01 one was higher than the RAM bandwidth allows, so bench before you commit.

`--uncensored` searches Hugging Face for abliterated, uncensored or heretic GGUF builds of the same base model at the same quantization, most downloaded first. The repo's name must contain the base model's name as a whole part (`Huihui-Qwen3-4B-abliterated` counts for `Qwen3-4B`; `Qwen3-14B-…` doesn't), and the repo must hold a file at exactly that quant (`Q3_K_S` doesn't match `IQ3_K_S`). It still goes by names, so read the model card before installing one.

No model weights are downloaded or installed. Where whichllm gives one, each pick comes with its run command, and each variant with `llama-server -hf <repo>:<quant>`, for you to run.

### Runbook

**Get inputs:** the machine itself (whichllm reads its CPU, RAM, GPUs and memory bandwidth). The first run needs the network: uvx fetches the pinned whichllm package and its daily model index. After that the cached index works offline. `--uncensored` always needs the network (Hugging Face API, no login). For benching, a model file already on disk in one of `model_dirs`.

**Install:** `uv` (for `uvx`) and Python 3.11+. Both are already Uncle J requirements. `scripts/model_fit.py` is standard-library Python, and the `model-fit` recipe in the justfile runs it. Optional: llama.cpp's `llama-bench` on PATH, to measure picks.

**Configure:** every knob is in `config/model-fit.toml`: `whichllm_version` (pinned; change only after a test run), `top_n`, `min_downloads`, `max_memory_fraction`, `engines`, `model_dirs`, `bench_tokens`, `bench_repetitions`, `overestimate_factor`, the `uncensored_*` terms and limits, and `state_dir`. One-run overrides: `--top N`, `--state-dir DIR`, `--config FILE`, `--input SAVED.json` (a saved `whichllm --json`), `--no-bench`, `--uncensored`, `--json`. A missing or wrong-typed knob exits 2 and names it.

**Verify:** `python3 -m pytest -q tests/test_model_fit.py` passes (offline). `just model-fit --no-bench` prints this machine's hardware, up to three picks, the dropped list with a reason for each, and `Report: state/model-fit/<host>-<time>.json`, and exits 0. Exit codes: 0 = at least one pick, 1 = nothing survived the filters, 2 = whichllm, its output or the config failed. `just model-fit --config /no/such.toml` prints `model-fit: …` and exits 2.

**Undo:** a run writes only its report under `state/model-fit/` (gitignored); delete those files to clear them. `uv cache clean whichllm` drops the cached package. To remove the tool, delete `scripts/model_fit.py`, `config/model-fit.toml`, `tests/test_model_fit.py` and the `model-fit` recipe in a PR.

## What you need

- An NVIDIA GPU with at least 12 GB of memory. This host has an RTX 3060 (12 GB) on driver 580.142.
- About 46 GB of RAM. The part of the model that doesn't fit on the GPU runs from RAM.
- 39 GB of free disk under `/opt/models`.
- Docker, the NVIDIA Container Toolkit (`nvidia-ctk`), `git`, `just`, `jq`, `uv`, and Claude Code.
- The Hugging Face CLI (`hf`). Install it with `uv tool install huggingface_hub`.
- Uncle J (this repo) cloned to `/opt/proj/Uncle-J-s-Refinery` and installed with `./install.sh`. The installer registers the `ask_local` and `delegate` tools with Claude Code, which is how Claude sessions reach the local model.

Two names you'll see: **Klarheit** is another project on this host that runs a smaller 9B model on Ollama and shares the GPU. **ComfyUI** makes images and video and also needs the GPU.

## 1. Let Docker use the GPU

Docker reaches the GPU through CDI, which gives each container a fixed description of the device. The older `driver: nvidia` method lost the GPU after a `systemctl daemon-reload` and froze the machine on 2026-11-24.

```bash
sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
```

Then turn CDI on in `/etc/docker/daemon.json`. If the file doesn't exist, create it with exactly this:

```json
{
  "features": { "cdi": true }
}
```

If it exists, add `"features": { "cdi": true }` inside the outer braces, with a comma after the entry before it. Then restart Docker: `sudo systemctl restart docker`.

**After every NVIDIA driver upgrade,** run the `nvidia-ctk` command again. Otherwise the containers can't find the GPU.

## 2. Download the model

The model is about 36.0 GB. The image reader ("projector") is another 0.9 GB, and the draft head that speeds up generation ("MTP") is 1.3 GB. First make the folder and give it to your user, since `/opt` belongs to root:

```bash
sudo mkdir -p /opt/models/gguf/qwen4-35b-a3b-uncensored
sudo chown -R "$USER": /opt/models
hf download OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF \
  Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf \
  mmproj-Qwen4-35B-A3B-Uncensored-BF16.gguf \
  mtp-Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf README.md \
  --revision 81a0b3d826fcfb27cdc3a04ee91df94218a451d7 \
  --local-dir /opt/models/gguf/qwen4-35b-a3b-uncensored
```

The `--revision` pins the exact version this host runs. Leave it out to get the newest one.

When it's done, `/opt/models/gguf/qwen4-35b-a3b-uncensored/` holds the three `.gguf` files side by side. `docker/llama-heretic/compose.yaml` expects these exact names. The file is bigger than the GPU and most of RAM, but that's fine: llama.cpp reads its 20B-parameter lookup table from disk as needed.

Before 2026-12-09 Heretic ran Qwen3.6-35B-A3B Abliterated Heretic (21.2 GB). Why it changed, with the numbers: the header of `docker/llama-heretic/compose.yaml`.

## 3. Point ask_local at Heretic

Create `config/ask_local.env`. Git ignores it because each host can have a different backend.

```bash
cat > config/ask_local.env <<'EOF'
# ask_local on this host: Heretic (Qwen4) on llama-server (docker/llama-heretic).
ASK_LOCAL_BACKEND=openai
ASK_LOCAL_URL=http://127.0.0.1:8090
ASK_LOCAL_MODEL=heretic
EOF
```

Without this file, ask_local falls back to Ollama's `qwen3.5:9b` on port 11434.

## 4. Give Heretic the whole GPU and start it

```bash
just gpu mtw2 --accept-klarheit-loss
```

This writes `mtw2` to `state/gpu-mode`, stops Ollama, turns off Klarheit's timers, and starts Heretic with almost all of the GPU and two slots (two requests at once). From then on, every `just heretic up` keeps that setting, and so does a reboot.

The name `mtw2` is historical: that project was the first to need the full GPU. The flag says out loud that Klarheit's 9B model loses its GPU share.

**Why not leave the GPU in the default `shared` mode?** Shared mode keeps 7.3 GB free for Klarheit's 9B model on Ollama. On 2026-11-30, Ollama had been stopped for two days, so that memory sat empty. Heretic ran mostly on the CPU at about 2 tokens a second, and a 7,000-token summary took 265 s. In `mtw2` mode the same summary took 21.5 s.

To give Klarheit its share back: `just gpu shared`.

**On a machine without Ollama or Klarheit,** `just gpu mtw2` stops partway, because it tries to stop an Ollama container that isn't there. Set the mode by hand instead. It has the same effect on Heretic:

```bash
mkdir -p state && echo mtw2 > state/gpu-mode
just heretic up -d --force-recreate
```

## 5. Check that it works

```bash
just gpu status                        # mode: mtw2, heretic: total_slots 2 n_ctx 32768
curl -s 127.0.0.1:8090/health          # {"status":"ok"}
nvidia-smi --query-compute-apps=process_name,used_memory --format=csv,noheader
                                       # /app/llama-server, about 9000 MiB
```

The first request after a start loads the model and takes about 7 s. Later short requests take well under a second.

If `used_memory` shows about 4200 MiB instead of about 10,800, Heretic is in shared mode. Go back to step 4.

Next, check it from inside Claude Code. In a new session, ask Claude to run `local_status`. It reports whether the backend is up and which models it has. If the session started before Heretic did, run `/mcp` and reconnect `ask_local` and `delegate`.

## 6. Use it

| You want to | Do this |
|---|---|
| Have Claude hand off summaries, field extraction or first drafts | Nothing to do. Claude's rules put `summarize_local`, `extract_local` and `ask_local` ahead of the cloud helpers for that kind of work. |
| Chat in a browser | Run `just chat` (it stays in the foreground) and open http://127.0.0.1:8091 |
| Ask from a shell | Send a request to `http://127.0.0.1:8090/v1/chat/completions` with model `heretic`. Any OpenAI-compatible CLI works if you set its base URL to `http://127.0.0.1:8090/v1`. |
| Keep working when every cloud model is out of quota | In your project folder: `just -f /opt/proj/Uncle-J-s-Refinery/justfile local-claude`. That's Claude Code, with every hook, skill and tool, running on Heretic. Details: [LOCAL-CLAUDE.md](LOCAL-CLAUDE.md). |

Don't start `llama-cli` inside the container to chat. It would load a second copy of the model onto a GPU that's already full.

A shell function for quick questions:

```bash
lai() {
  jq -n --arg p "$*" '{messages:[{role:"user",content:$p}],chat_template_kwargs:{enable_thinking:false}}' |
  curl -s http://127.0.0.1:8090/v1/chat/completions -H 'Content-Type: application/json' -d @- |
  jq -r '.choices[0].message.content'
}
```

### After a local-claude session

local-claude needs bigger slots, so it restarts Heretic at 2 × 128k. Those slots leave less of the model on the GPU, and while other work keeps the CPU busy, ask_local is 3–4 times slower. When you're done:

```bash
just heretic up -d --force-recreate    # back to the faster 2 × 32k slots
```

Always run local-claude through the main checkout's justfile, as shown in the table. A git worktree has no `state/gpu-mode` file, so from there it restarts Heretic in shared mode and is very slow.

## If something goes wrong

| What you see | Cause and fix |
|---|---|
| Replies take minutes; `nvidia-smi` shows about 4 GB for llama-server | Heretic is in shared mode. Run `just gpu mtw2 --accept-klarheit-loss`. |
| Slow even with about 11 GB on the GPU | Another job is using the CPU or swap. Check `uptime` and `free -g`. The parts of the model that live in RAM slow down when swap is full. |
| `curl 127.0.0.1:8090/health` gets no answer | Run `just heretic logs`. After a driver upgrade, redo step 1. To start it: `just heretic up -d`. |
| ask_local returns `{"error": "backend_unreachable"}` | Heretic is down or still loading. Wait for `/health`, then retry. |
| Heretic stopped during an image or video job | That's expected. ComfyUI jobs park Heretic while they need the GPU and restart it when they're done. Parking throws away what Heretic had already read, so the next long chat starts over. |
| An image job says "Heretic is serving a local-claude session" | A local-claude session is running, and parking Heretic would cut it off mid-turn. Finish the session, then retry. To park it anyway: `RENDER_GPU_FORCE=1 just image …`. |
| After a reboot the container isn't running | `just heretic up -d`. GPU containers sometimes fail to restart at boot. |
| Chat page at :8091 doesn't load | It isn't running. Run `just chat` and leave that terminal open, or run it in the background with `nohup just chat >> state/chat.log 2>&1 &`. |

For more about the ask_local tools themselves (what each one does, its logging and its settings), see the ask_local section of [STACK.md](STACK.md).
