#!/usr/bin/env bash
# `just comfy-models`: fetch the ComfyUI models listed in docker/comfyui/models.txt
# into $MODELS_ROOT (default /opt/models) and check each one's sha256.
#
# The expected sha256 comes from the Git LFS pointer at the same pinned commit
# (<url> with /resolve/ → /raw/, line "oid sha256:<hex>"). The commit hash covers the pointer.
# A file already in place is hashed, not re-downloaded. A download goes to <dest>.part
# (resumable with curl -C -) and is renamed only after its hash matches, so a file at
# <dest> is always a verified one. A mismatch leaves <dest>.part.bad and exits 1.
set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MANIFEST="${COMFY_MODELS_MANIFEST:-$PROJ_ROOT/docker/comfyui/models.txt}"
MODELS_ROOT="${MODELS_ROOT:-/opt/models}"
FILTER="${1:-}"   # optional substring: `just comfy-models wan2.2`
FLUX3_REPO="https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy"
SHARED_VAE="flux2-klein/vae/flux2-vae.safetensors"

HF_TOKEN_FILE="${HF_TOKEN_PATH:-${HF_HOME:-$HOME/.cache/huggingface}/token}"

hf_token() {  # $HF_TOKEN, else the file `hf auth login` writes; empty when neither
    if [[ -n "${HF_TOKEN:-}" ]]; then
        printf '%s' "$HF_TOKEN"
    elif [[ -r "$HF_TOKEN_FILE" ]]; then
        tr -d '[:space:]' < "$HF_TOKEN_FILE"
    fi
}

# Read the token via stdin so it is absent from curl's command line.
flux3_curl() {
    local token
    token="$(hf_token)"
    if [[ -n "$token" ]]; then
        curl -fsSL --header @- "$@" <<< "Authorization: Bearer $token"
    else
        curl -fsSL "$@" </dev/null
    fi
}

flux3_error() {
    case "$1" in
        401|403)
            echo "FLUX 3 Klein access denied (HTTP $1). Accept the licence at $FLUX3_REPO then set HF_TOKEN or run \`hf auth login\` (token file $HF_TOKEN_FILE) with a read-access token." >&2
            ;;
        *)
            echo "FLUX 3 Klein request failed (HTTP $1): $2" >&2
            ;;
    esac
    exit 1
}

expected_sha() {  # $1 = resolve URL → sha256 from the LFS pointer, or empty
    curl -fsSL --retry 3 "${1/\/resolve\//\/raw\/}" </dev/null \
        | sed -n 's/^oid sha256:\([0-9a-f]\{64\}\)$/\1/p' | head -n1
}

fail=0
while read -r dest url extra; do
    [[ -z "$dest" || "$dest" == \#* ]] && continue
    if [[ -n "$FILTER" && "$dest" != *"$FILTER"* ]]; then
        [[ "$FILTER" == flux3-klein && "$dest" == "$SHARED_VAE" ]] || continue
    fi
    if [[ -z "$url" || -n "${extra:-}" || "$url" != */resolve/* ]]; then
        echo "bad manifest line: $dest" >&2; fail=1; continue
    fi
    if [[ "$url" == "$FLUX3_REPO"/resolve/* ]]; then
        raw_url="${url/\/resolve\//\/raw\/}"
        if ! response="$(flux3_curl --retry 3 -w $'\n%{http_code}' "$raw_url")"; then
            flux3_error "${response##*$'\n'}" "$raw_url"
        fi
        sha="$(sed -n 's/^oid sha256:\([0-9a-f]\{64\}\)$/\1/p' <<< "$response" | head -n1)"
    else
        sha="$(expected_sha "$url" || true)"
    fi
    if [[ ! "$sha" =~ ^[0-9a-f]{64}$ ]]; then
        echo "NO-HASH  $dest (no LFS pointer at ${url/\/resolve\//\/raw\/})" >&2
        fail=1; continue
    fi
    target="$MODELS_ROOT/$dest"
    if [[ -f "$target" ]]; then
        if [[ "$(sha256sum "$target" | cut -d' ' -f1)" == "$sha" ]]; then
            echo "ok       $dest"; continue
        fi
        echo "MISMATCH $dest (in place; left alone, move it aside to re-fetch)" >&2
        fail=1; continue
    fi
    mkdir -p "$(dirname "$target")"
    echo "fetch    $dest"
    if [[ "$url" == "$FLUX3_REPO"/resolve/* ]]; then
        if ! status="$(flux3_curl --retry 5 --retry-delay 10 -C - -o "$target.part" -w '%{http_code}' "$url")"; then
            flux3_error "$status" "$url"
        fi
    else
        curl -fL --retry 5 --retry-delay 10 -C - -o "$target.part" "$url" </dev/null
    fi
    if [[ "$(sha256sum "$target.part" | cut -d' ' -f1)" == "$sha" ]]; then
        mv "$target.part" "$target"
        echo "ok       $dest"
    else
        mv "$target.part" "$target.part.bad"
        echo "MISMATCH $dest (download kept as $target.part.bad)" >&2
        fail=1
    fi
done < "$MANIFEST"
exit "$fail"
