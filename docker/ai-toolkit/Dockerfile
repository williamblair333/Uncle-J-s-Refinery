# ostris/ai-toolkit (LoRA trainer), built from a pinned upstream commit. CLI only: the
# Node.js web UI is left out, so there's no nodesource repo, no npm tree and no open port.
# No prebuilt third-party image: every byte comes from upstream ai-toolkit, PyPI, the
# PyTorch wheel index and the diffusers commit pinned in requirements_base.txt.
#
# Pins (each at least two weeks old when chosen, 2026-11-29):
#   ai-toolkit d6a18ad (2026-11-13)   ostris/ai-toolkit, MIT; FLUX 3 Klein (arch flux3) since 10-09
#   torch 2.13.0 + torchvision 0.28.0 + torchaudio 2.11.0, CUDA 13.0 wheels: what upstream's
#   docker/Dockerfile pins at that commit (host driver 580 = CUDA 13.0).
# Left out from upstream's image: flash-attn (a third-party prebuilt wheel), NATTEN and
# flash-linear-attention. The FLUX 3 loader imports none of them; models that need them
# (Qwen3.5/3.8 DeltaNet, NATTEN archs) won't train here until they're added.
# Microsoft-owned packages (onnxruntime, DeepSpeed, playwright, azure-*): none among the
# top-level requirements, and the build fails if one arrives as a dependency (check below).
FROM python:3.12-slim-bookworm

ARG AITK_COMMIT=d6a18ad72da9abca3ffb67ea8e42c25764eee61a
ARG TORCH=2.13.0
ARG TORCHVISION=0.28.0
ARG TORCHAUDIO=2.11.0

# git: requirements pull diffusers from a git commit. build-essential: triton JIT-compiles a
# small C helper on first use. ffmpeg/libgl/libglib: opencv, av, torchcodec.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates build-essential \
        ffmpeg libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cu130 \
        torch==${TORCH} torchvision==${TORCHVISION} torchaudio==${TORCHAUDIO}

WORKDIR /opt/ai-toolkit
RUN curl -fsSL https://codeload.github.com/ostris/ai-toolkit/tar.gz/${AITK_COMMIT} \
        | tar -xz --strip-components=1 \
 && pip install --no-cache-dir -r requirements.txt \
        torch==${TORCH} torchvision==${TORCHVISION} torchaudio==${TORCHAUDIO} \
        --extra-index-url https://download.pytorch.org/whl/cu130 \
 && pip install --no-cache-dir setuptools==69.5.1

# Fail the build if a Microsoft-owned package came in as a dependency of a dependency,
# or if the core imports don't load.
RUN ! pip list --format=freeze | grep -iE '^(onnxruntime|deepspeed|playwright|azure)' \
 && python -c "import torch, diffusers, transformers, optimum.quanto; print('torch', torch.__version__, 'diffusers', diffusers.__version__)"

# uid 1000 = bill on this host, so LoRAs and samples land owned by him.
RUN useradd -u 1000 -m aitk && mkdir -p /data/models /data/hf /data/output /data/datasets /data/config \
 && chown -R aitk /data /opt/ai-toolkit
USER aitk

# MODELS_PATH: ai-toolkit's ComfyUI-layout weight folder. Downloads it can't avoid land here
# (the bf16 Qwen3-VL text encoder, once). HF_HOME: config/tokenizer cache. Both are host dirs
# (docker/ai-toolkit/compose.yaml). The HF token is a read-only file at HF_TOKEN_PATH.
ENV MODELS_PATH=/data/models HF_HOME=/data/hf HF_TOKEN_PATH=/run/secrets/hf_token \
    HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "run.py"]
