#!/usr/bin/env bash
# `just lora …` for docker/ai-toolkit (ostris/ai-toolkit, CLI only).
#   just lora build                 build uncle-j/ai-toolkit:d6a18ad
#   just lora train <config.yaml>   one training run (foreground; Ctrl-C stops it)
#   just lora check                 GPU + import smoke test in the image
# Training needs the whole 12 GB card: it refuses while comfyui, llama-heretic or ollama is
# up (stop them with `just comfy down` etc.), unless LORA_FORCE=1.
set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE="$PROJ_ROOT/docker/ai-toolkit/compose.yaml"
export LORA_DATASETS="${LORA_DATASETS:-/opt/datasets/lora}"
export LORA_OUTPUTS="${LORA_OUTPUTS:-/opt/outputs/ai-toolkit}"
MODELS=/opt/models/ai-toolkit
GPU_USERS=(comfyui llama-heretic ollama)

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

# Docker would create missing bind sources as root; make them as the user first.
make_dirs() {
    mkdir -p "$LORA_DATASETS" "$LORA_OUTPUTS" "$MODELS/hf"
    [[ -f "$HOME/.cache/huggingface/token" ]] || {
        echo "lora: no HF token at ~/.cache/huggingface/token (needed for the gated FLUX 3 config)" >&2
        exit 1
    }
}

gpu_busy() {
    local busy=() name
    for name in "${GPU_USERS[@]}"; do
        [[ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" == true ]] && busy+=("$name")
    done
    if ((${#busy[@]})); then
        if [[ "${LORA_FORCE:-0}" == 1 ]]; then
            echo "lora: warning: GPU shared with ${busy[*]} (LORA_FORCE=1)" >&2
        else
            echo "lora: GPU in use by: ${busy[*]}. Stop them first, or set LORA_FORCE=1." >&2
            exit 2
        fi
    fi
}

cmd="${1:-}"; shift || true
case "$cmd" in
    build)
        exec docker compose -f "$COMPOSE" build "$@" ;;
    check)
        make_dirs
        exec docker compose -f "$COMPOSE" run --rm --entrypoint python ai-toolkit -c \
            "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '-')" ;;
    train)
        [[ $# -ge 1 && -f "$1" ]] || { echo "lora: train needs an existing config file" >&2; usage 1; }
        config="$(realpath "$1")"; shift
        make_dirs
        gpu_busy
        echo "lora: training with $config → $LORA_OUTPUTS" >&2
        exec docker compose -f "$COMPOSE" run --rm \
            -v "$config:/data/config/job.yaml:ro" ai-toolkit /data/config/job.yaml "$@" ;;
    ""|-h|--help|help) usage ;;
    *) echo "lora: unknown command: $cmd" >&2; usage 1 ;;
esac
