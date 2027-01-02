#!/usr/bin/env python3
"""Queue one ComfyUI job and wait for it: `just image "prompt"` / `just video "prompt"`.

Builds the workflow in API format (Z-Image-Turbo for images, Wan 2.2 T2V A14B GGUF with
the lightx2v 4-step LoRAs for video), POSTs it to ComfyUI's /prompt, polls /history until
it finishes, and prints the output files (host paths under /opt/outputs/comfyui), the wall
time, and the peak VRAM seen while it ran (whole GPU, and ComfyUI's own process).

If ComfyUI isn't running it starts it (`scripts/comfy.sh up -d`, through dcup) after any
wait for Klarheit, and stops it again when the job ends, so an idle ComfyUI never holds the
GPU. --keep-up leaves it running; --no-autostart restores "exit 2 if it isn't up".

Runs queue themselves: hold_lock() makes a second run print "waiting: another comfy_job
run is using ComfyUI" and block until the first exits. So never wrap it in a `ps | grep`
or `pgrep -f` wait: the waiting shell matches its own command line and waits forever
(write-well lost 2 h to that on 11-21). Run jobs back to back, each under `timeout`.

Containers it parks for RAM are named in state/comfy-parked.json until it restarts them.
A run killed outright (SIGKILL, OOM) can't restart them, so the next run, the healthcheck
and `comfy_job.py --restore-parked` restart them once that run's pid is gone; gpu_watch.py
calls that every 5 minutes.

Stdlib only, so it runs with the system python3.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import shutil
import signal
import subprocess
import fcntl
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_gpu  # noqa: E402

DEFAULT_URL = "http://127.0.0.1:8188"
OUTPUT_ROOT = Path("/opt/outputs/comfyui")
COMFY_SH = Path(__file__).resolve().parent / "comfy.sh"
PARK_MARKER = Path(__file__).resolve().parent.parent / "state" / "comfy-parked.json"

IMAGE_MODELS = {
    "unet": "z_image_turbo_bf16.safetensors",
    "clip": "qwen_3_4b_fp8_mixed.safetensors",
    "vae": "ae.safetensors",
}
# FLUX.2 [klein] 4B (Apache 2.0) for reference-based editing. The text encoder is Z-Image's:
# both use the same Qwen3-4B (docker/comfyui/models.txt).
EDIT_MODELS = {
    "unet": "flux-2-klein-4b-fp8.safetensors",
    "clip": IMAGE_MODELS["clip"],
    "vae": "flux2-vae.safetensors",
}
FLUX3_MODELS = {
    "flux3": ("flux3-image-klein-int8-convrot.safetensors", 16, 1.0),
    "flux3-base": ("flux3-image-klein-base-int8-convrot.safetensors", 50, 3.5),
}
FLUX3_UPSAMPLER_PROMPT = (
    "Expand the user's request into a single detailed English caption for an image model. "
    "Preserve the requested subjects, counts, placement, style and wording. Compose for "
    "the requested canvas without mentioning its dimensions. Describe one concrete scene "
    "with its medium, framing, light, colors, materials and relative positions. Keep any "
    "text meant to appear in the scene verbatim in its original language. Output only the "
    "caption, without headings or commentary."
)
MAX_REFS = 4
# Qwen-Image-Edit-2511 (Apache 2.0): keeps several characters' faces and outfits apart far
# better than klein, at ~3 min an image, ~11 GB VRAM and ~12 GB of RAM for the offloaded
# weights. Its text encoder takes at most 3 pictures.
QWEN_MODELS = {
    "unet": "qwen-image-edit-2511-Q4_K_M.gguf",
    "lora": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
    "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors",
    "vae": "qwen_image_vae.safetensors",
}
QWEN_MAX_REFS = 3
QWEN_REF_MEGAPIXELS = 0.6
# Free RAM (MemAvailable) a job needs before it starts. 2026-11-17: a Qwen batch run with
# --ignore-klarheit beside Klarheit's Ollama 9B filled the 46 GB host and its swap (load 69,
# desktop froze). So Qwen also always waits for Klarheit, --ignore-klarheit or not.
MIN_FREE_RAM_GIB = {"qwen": 20}
# Shared RAM-gate lease (scripts/ram_gate.py) a job holds while it runs, so another session's
# VM start or model load can't take the same free RAM. Qwen: ~12 GB of offloaded weights
# (above), ~10-11 GiB drawn when measured (RAM guard note below). Other models: not measured,
# no lease. The window covers a ~3 min job; release comes at the end either way.
RAM_LEASE_GIB = {"qwen": 12}
RAM_LEASE_TTL_S = 420


def _load_ram_gate():
    """scripts/ram_gate.py by path (tests load this file by path, without scripts/ on
    sys.path); None if it can't load, and then jobs run ungated as before."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "ram_gate", Path(__file__).resolve().parent / "ram_gate.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # noqa: BLE001
        return None


ram_gate = _load_ram_gate()
VIDEO_MODELS = {
    "high": "Wan2.2-T2V-A14B-HighNoise-Q4_K_M.gguf",
    "low": "Wan2.2-T2V-A14B-LowNoise-Q4_K_M.gguf",
    "lora_high": "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors",
    "lora_low": "wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors",
    "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "vae": "wan_2.1_vae.safetensors",
}
I2V_MODELS = {      # for a clip that starts from a picture; text encoder and VAE as above
    "high": "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf",
    "low": "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf",
    "lora_high": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors",
    "lora_low": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors",
}
VIDEO_PIXELS = 832 * 480
# Wan's stock negative prompt (Chinese, from the Wan 2.2 ComfyUI template). With cfg 1 the
# lightx2v LoRAs ignore it, but the sampler still needs a negative input.
WAN_NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，"
                "最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，"
                "画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，"
                "杂乱的背景，三条腿，背景人很多，倒着走")


REF_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
DEFAULT_DENOISE = 0.6   # with a reference: lower keeps more of it, higher follows the prompt
SIZE_STEP, SIZE_MIN, SIZE_MAX = 16, 256, 2048   # Z-Image latents: 8x VAE, then 2x2 patches


def image_workflow(prompt: str, seed: int, width: int | None = None, height: int | None = None,
                   steps: int = 9, prefix: str = "image", ref_image: str | None = None,
                   denoise: float = DEFAULT_DENOISE) -> dict:
    """Z-Image-Turbo text-to-image, per the ComfyUI template (cfg 1, res_multistep, shift 3).

    With ref_image (a file name in ComfyUI's input folder, see upload_image) it is img2img:
    the reference is scaled, VAE-encoded and sampled from at `denoise` instead of 1.0. That
    keeps the reference's layout and colours; it does not carry a character into a new pose.
    Without width/height the reference keeps its aspect ratio at ~1 megapixel, sides snapped
    to 16 (ImageScaleToTotalPixels' resolution_steps, present in ComfyUI v0.39.0).
    """
    wf = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": IMAGE_MODELS["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": IMAGE_MODELS["clip"], "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": IMAGE_MODELS["vae"]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": width or 1024, "height": height or 1024, "batch_size": 1}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["4", 0], "seed": seed, "steps": steps, "cfg": 1.0,
                         "sampler_name": "res_multistep", "scheduler": "simple",
                         "positive": ["5", 0], "negative": ["6", 0],
                         "latent_image": ["7", 0], "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}},
    }
    if ref_image is None:
        return wf
    wf["11"] = {"class_type": "LoadImage", "inputs": {"image": ref_image}}
    if width and height:
        wf["12"] = {"class_type": "ImageScale",
                    "inputs": {"image": ["11", 0], "upscale_method": "lanczos",
                               "width": width, "height": height, "crop": "center"}}
    else:
        wf["12"] = {"class_type": "ImageScaleToTotalPixels",
                    "inputs": {"image": ["11", 0], "upscale_method": "lanczos",
                               "megapixels": 1.0, "resolution_steps": SIZE_STEP}}
    wf["7"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": ["3", 0]}}
    wf["8"]["inputs"]["denoise"] = denoise
    return wf


def flux3_workflow(prompt: str, seed: int, model: str, width: int | None = None,
                   height: int | None = None, steps: int | None = None, upsample: bool = True,
                   refs: list[str] | None = None, lora: str | None = None,
                   lora_strength: float = 1.0) -> dict:
    """API graph from ComfyUI's image_flux3_klein(_distilled)_t2i templates.

    upsample=False skips the 9B prompt upsampler (nodes 4-5) and encodes the prompt as given:
    on an RTX 3060 the upsampler writes ~2.7 s per token, 5-10 minutes per image, against
    ~45 s for 16 sampling steps (measured 2026-11-28).

    refs (file names in ComfyUI's input folder, see upload_image) make it a reference edit,
    per the image_flux3_klein(_distilled)_image_edit templates (black-forest-labs/
    flux-3-image-klein-comfy, workflows/, revision 94a2e33): one ReferenceMultiLatent node
    scales each reference to ~1 megapixel, VAE-encodes it and attaches it to both the positive
    and the negative; the prompt calls them <ref_image_0>, <ref_image_1>, ... The distilled
    template's negative is the zeroed positive, the base template's an empty prompt. Without
    width and height the output takes the first reference's scaled size (the node's
    empty_latent); with both, an EmptyFlux2LatentImage of that size. The edit templates carry no
    upsampler; it still runs here unless upsample=False, and then sees only the text.

    lora names a file in ComfyUI's loras folder. lora_strength sets its model strength.
    """
    unet, default_steps, cfg = FLUX3_MODELS[model]
    sized = bool(width and height)
    width, height = width or 1024, height or 1024
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "qwen3vl_4b_int8_convrot.safetensors",
                         "type": "flux3", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": EDIT_MODELS["vae"]}},
        "4": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors",
                         "type": "flux3", "device": "default"}},
        "5": {"class_type": "TextGenerateV2",
              "inputs": {"clip": ["4", 0], "prompt": f"TARGET CANVAS: {width}:{height}\n{prompt}",
                         "system_prompt": FLUX3_UPSAMPLER_PROMPT, "max_length": 3584,
                         "thinking": False, "use_default_template": True, "mtp": "off",
                         "sampling_mode": "on", "sampling_mode.temperature": 1.0,
                         "sampling_mode.top_k": 1, "sampling_mode.top_p": 0.95,
                         "sampling_mode.min_p": 0.0, "sampling_mode.repetition_penalty": 1.05,
                         "sampling_mode.presence_penalty": 1.5, "sampling_mode.seed": seed}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": ["5", 0], "clip": ["2", 0]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["2", 0]}},
        "8": {"class_type": "EmptyFlux2LatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "9": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "seed": seed,
                         "steps": default_steps if steps is None else steps, "cfg": cfg,
                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                         "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["8", 0]}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": model}},
    }
    if lora is not None:
        wf["1l"] = {"class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": ["1", 0], "lora_name": lora,
                               "strength_model": lora_strength}}
        wf["9"]["inputs"]["model"] = ["1l", 0]
        wf["11"]["inputs"]["filename_prefix"] = f"{model}-lora{lora_strength:g}"
    if not upsample:
        del wf["4"], wf["5"]
        wf["6"]["inputs"]["text"] = prompt
    if refs:
        if cfg == 1.0:   # distilled: the template's negative is the zeroed positive
            wf["7"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["6", 0]}}
        rml = {"positive": ["6", 0], "negative": ["7", 0], "vae": ["3", 0],
               "resolution": "resize", "resolution.megapixels": 1.0}
        for i, name in enumerate(refs):
            wf[f"r{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            rml[f"images.image{i}"] = [f"r{i}", 0]
        wf["12"] = {"class_type": "ReferenceMultiLatent", "inputs": rml}
        ks = wf["9"]["inputs"]
        ks["positive"], ks["negative"] = ["12", 0], ["12", 1]
        if sized:
            ks["latent_image"] = ["8", 0]
        else:
            del wf["8"]
            ks["latent_image"] = ["12", 2]
    return wf


def edit_workflow(prompt: str, seed: int, refs: list[str], width: int | None = None,
                  height: int | None = None, steps: int = 4, prefix: str = "edit") -> dict:
    """FLUX.2 [klein] 4B multi-reference edit, per ComfyUI's image_flux2_klein_image_edit_4b
    template (distilled: 4 steps, cfg 1, euler).

    refs are file names in ComfyUI's input folder (upload_image), referred to in the prompt as
    image 1, image 2, ... Each is scaled to ~1 megapixel, VAE-encoded and attached to both the
    prompt and the zeroed negative with ReferenceLatent. Without width/height the output takes
    the first reference's size.
    """
    wf = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": EDIT_MODELS["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": EDIT_MODELS["clip"], "type": "flux2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": EDIT_MODELS["vae"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
    }
    pos, neg = ["4", 0], ["5", 0]
    for i, name in enumerate(refs):
        load, scale, enc, rp, rn = (f"r{i}{k}" for k in "lsepn")
        wf[load] = {"class_type": "LoadImage", "inputs": {"image": name}}
        wf[scale] = {"class_type": "ImageScaleToTotalPixels",
                     "inputs": {"image": [load, 0], "upscale_method": "lanczos",
                                "megapixels": 1.0, "resolution_steps": SIZE_STEP}}
        wf[enc] = {"class_type": "VAEEncode", "inputs": {"pixels": [scale, 0], "vae": ["3", 0]}}
        wf[rp] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": pos, "latent": [enc, 0]}}
        wf[rn] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": neg, "latent": [enc, 0]}}
        pos, neg = [rp, 0], [rn, 0]
    if width and height:
        w, h = width, height
    else:
        wf["6"] = {"class_type": "GetImageSize", "inputs": {"image": ["r0s", 0]}}
        w, h = ["6", 0], ["6", 1]
    wf.update({
        "7": {"class_type": "EmptyFlux2LatentImage",
              "inputs": {"width": w, "height": h, "batch_size": 1}},
        "8": {"class_type": "Flux2Scheduler", "inputs": {"steps": steps, "width": w, "height": h}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "10": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "11": {"class_type": "CFGGuider",
               "inputs": {"model": ["1", 0], "positive": pos, "negative": neg, "cfg": 1.0}},
        "12": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["9", 0], "guider": ["11", 0], "sampler": ["10", 0],
                          "sigmas": ["8", 0], "latent_image": ["7", 0]}},
        "13": {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["3", 0]}},
        "14": {"class_type": "SaveImage", "inputs": {"images": ["13", 0], "filename_prefix": prefix}},
    })
    return wf


def qwen_workflow(prompt: str, seed: int, refs: list[str], width: int | None = None,
                  height: int | None = None, steps: int = 4, prefix: str = "qwen") -> dict:
    """Qwen-Image-Edit-2511, per ComfyUI's image_qwen_image_edit_2511 template, with the
    Lightning 4-step LoRA (cfg 1). The prompt calls the references Picture 1, 2, 3.

    The references go in at QWEN_REF_MEGAPIXELS (RAM), but without width and height the output
    takes Picture 1's aspect at ~1 MP, like klein: a separate 1 MP scale of it feeds
    GetImageSize. Until 2026-11-29 it was a fixed 1024x1024, so every 3:2 edit came back square
    with the sides cropped."""
    wf = {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": QWEN_MODELS["unet"]}},
        "1l": {"class_type": "LoraLoaderModelOnly",
               "inputs": {"model": ["1", 0], "lora_name": QWEN_MODELS["lora"],
                          "strength_model": 1.0}},
        "1s": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1l", 0], "shift": 3.1}},
        "1n": {"class_type": "CFGNorm", "inputs": {"model": ["1s", 0], "strength": 1.0}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": QWEN_MODELS["clip"], "type": "qwen_image",
                         "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_MODELS["vae"]}},
    }
    images = {}
    for i, name in enumerate(refs[:QWEN_MAX_REFS]):
        wf[f"r{i}l"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        wf[f"r{i}s"] = {"class_type": "ImageScaleToTotalPixels",
                        "inputs": {"image": [f"r{i}l", 0], "upscale_method": "lanczos",
                                   "megapixels": QWEN_REF_MEGAPIXELS, "resolution_steps": 16}}
        images[f"image{i + 1}"] = [f"r{i}s", 0]
    for key, text in (("p", prompt), ("n", "")):
        wf[f"t{key}"] = {"class_type": "TextEncodeQwenImageEditPlus",
                         "inputs": {"clip": ["2", 0], "prompt": text, "vae": ["3", 0], **images}}
        wf[f"m{key}"] = {"class_type": "FluxKontextMultiReferenceLatentMethod",
                         "inputs": {"conditioning": [f"t{key}", 0],
                                    "reference_latents_method": "index_timestep_zero"}}
    if width and height:
        w, h = width, height
    else:
        wf["6o"] = {"class_type": "ImageScaleToTotalPixels",
                    "inputs": {"image": ["r0l", 0], "upscale_method": "lanczos",
                               "megapixels": 1.0, "resolution_steps": 16}}
        wf["6"] = {"class_type": "GetImageSize", "inputs": {"image": ["6o", 0]}}
        w, h = ["6", 0], ["6", 1]
    wf.update({
        "7": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": w, "height": h, "batch_size": 1}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["1n", 0], "positive": ["mp", 0], "negative": ["mn", 0],
                         "latent_image": ["7", 0], "seed": seed, "steps": steps, "cfg": 1.0,
                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}},
    })
    return wf


# ── --region: fix one part of a picture, leave every other pixel alone ─────────────────
# The model only ever sees a crop. Its output is scaled back to the crop's size and pasted
# onto the original through a mask that is 0 on the box's border and ramps up to 255 inside,
# so pixels outside the box are copied, never redrawn, and the seam fades. Pillow is needed
# for this mode only (the system python3 has it; the rest of this file stays stdlib).
REGION_MEGAPIXELS = 1.0


def parse_region(text: str) -> tuple[int, int, int, int]:
    """'X,Y,W,H' in pixels of the original picture."""
    parts = text.replace(" ", "").split(",")
    if len(parts) != 4:
        raise ValueError(f"--region {text!r}: want X,Y,W,H")
    try:
        x, y, w, h = (int(p) for p in parts)
    except ValueError:
        raise ValueError(f"--region {text!r}: want four whole numbers X,Y,W,H") from None
    if x < 0 or y < 0 or w < 32 or h < 32:
        raise ValueError(f"--region {text!r}: X and Y must be 0 or more, W and H at least 32")
    return x, y, w, h


def region_problem(region: tuple[int, int, int, int], size: tuple[int, int]) -> str | None:
    x, y, w, h = region
    if x + w > size[0] or y + h > size[1]:
        return (f"--region {x},{y},{w},{h} runs past the picture's edge "
                f"({size[0]}×{size[1]})")
    return None


def region_gen_size(w: int, h: int, megapixels: float = REGION_MEGAPIXELS) -> tuple[int, int]:
    """Size to generate the crop at: its aspect ratio, about `megapixels`, multiples of 16."""
    scale = (megapixels * 1e6 / (w * h)) ** 0.5
    return (max(256, round(w * scale / 16) * 16), max(256, round(h * scale / 16) * 16))


def default_feather(w: int, h: int) -> int:
    return max(4, min(w, h) // 8)


def feather_mask(w: int, h: int, feather: int):
    """L-mode mask: 0 on the border, rising linearly to 255 `feather` px in."""
    from PIL import Image, ImageChops

    def ramp(n: int) -> list[int]:
        if feather <= 0:
            return [255] * n
        return [min(255, round(255 * min(i, n - 1 - i) / feather)) for i in range(n)]
    cols = Image.new("L", (w, 1))
    cols.putdata(ramp(w))
    rows = Image.new("L", (1, h))
    rows.putdata(ramp(h))
    return ImageChops.darker(cols.resize((w, h), Image.NEAREST),
                             rows.resize((w, h), Image.NEAREST))


def crop_region(src: Path, region: tuple[int, int, int, int], dest: Path) -> Path:
    from PIL import Image
    x, y, w, h = region
    with Image.open(src) as im:
        im.convert("RGB").crop((x, y, x + w, y + h)).save(dest)
    return dest


def paste_region(original: Path, patch: Path, region: tuple[int, int, int, int],
                 feather: int, dest: Path) -> None:
    """Write original + patch (scaled to the box) to dest; refuse to overwrite."""
    from PIL import Image
    x, y, w, h = region
    if dest.exists():
        raise FileExistsError(f"{dest} exists; not overwriting it")
    with Image.open(original) as orig, Image.open(patch) as p:
        out = orig.copy()
        fitted = p.convert(out.mode).resize((w, h), Image.LANCZOS)
        out.paste(fitted, (x, y), feather_mask(w, h, feather))
        out.save(dest)


def outside_unchanged(a: Path, b: Path, region: tuple[int, int, int, int]) -> bool:
    """True when a and b have the same pixels everywhere outside the box."""
    from PIL import Image, ImageChops
    x, y, w, h = region
    with Image.open(a) as ia, Image.open(b) as ib:
        if ia.size != ib.size or ia.mode != ib.mode:
            return False
        diff = ImageChops.difference(ia.convert("RGBA"), ib.convert("RGBA"))
    diff.paste((0, 0, 0, 0), (x, y, x + w, y + h))
    # getbbox() on RGBA looks at alpha only by default, which would miss colour changes.
    return diff.getbbox(alpha_only=False) is None


def region_out_path(scene: Path, seed: int) -> Path:
    return scene.with_name(f"{scene.stem}.region-{seed}.png")


# One comfy_job at a time. Two runs waiting on the same Klarheit trial both passed the RAM
# gate together and shared one ComfyUI; the one that started it stopped it under the other.
LOCK_PATH = render_gpu.STATE / "comfy_job.lock"


def hold_lock(path: Path | None = None):
    """Block until no other comfy_job run holds the lock; the returned file keeps it (the
    kernel releases it when this process exits, however it exits)."""
    path = path or LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    f = path.open("a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("waiting: another comfy_job run is using ComfyUI", file=sys.stderr)
        fcntl.flock(f, fcntl.LOCK_EX)
    return f


def ram_available_gib(meminfo: Path = Path("/proc/meminfo")) -> float | None:
    """MemAvailable in GiB, or None where /proc/meminfo can't be read (not Linux)."""
    try:
        for line in meminfo.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 2**20
    except (OSError, ValueError, IndexError):
        pass
    return None


def ram_problem(model: str, available: float | None) -> str | None:
    """Why there isn't enough free RAM to start this model now, or None if it may start."""
    need = MIN_FREE_RAM_GIB.get(model)
    if need is None or available is None or available >= need:
        return None
    return (f"{model} needs {need} GiB of free RAM and only {available:.1f} GiB is available; "
            "stop other models (Ollama, llama-heretic) or try again after Klarheit's trial")


# Below this much MemAvailable mid-job, kill ComfyUI before the kernel's OOM killer picks
# the desktop (2026-11-19 14:00 it took Chrome). A measured Qwen job draws ~10-11 GiB and
# fell ~1.4 GiB/s at its end, so RAM is checked every 0.5 s.
RAM_GUARD_FLOOR_GIB = 4.0
RAM_GUARD_POLL_S = 0.5


def ram_guard_tripped(available: float | None, floor: float = RAM_GUARD_FLOOR_GIB) -> bool:
    """True when free RAM has fallen below the floor and the job must be killed."""
    return available is not None and available < floor


def watch_ram(seconds: float, available=ram_available_gib, sleep=time.sleep,
              poll: float = RAM_GUARD_POLL_S) -> float | None:
    """Wait `seconds`, checking free RAM every `poll`; return the reading that tripped
    the guard, or None if it never did."""
    waited = 0.0
    while True:
        now = available()
        if ram_guard_tripped(now):
            return now
        if waited >= seconds:
            return None
        sleep(poll)
        waited += poll


OLLAMA_URL = "http://127.0.0.1:11434"


def unload_ollama(url: str = OLLAMA_URL, http=None) -> list[str]:
    """Unload every model Ollama holds in memory (keep_alive 0); return their names.

    Ollama keeps Klarheit's 9B resident between trials (~7 GiB of RAM). The service keeps
    running and reloads the model on its next request, a few seconds. Callers must have
    checked that no Klarheit trial is running or due. [] if Ollama can't be reached."""
    http = http or _http
    try:
        names = [m["name"] for m in http(f"{url}/api/ps", timeout=5).get("models", [])]
        for name in names:
            http(f"{url}/api/generate", {"model": name, "keep_alive": 0}, timeout=30)
    except (urllib.error.URLError, OSError, KeyError, TypeError, ValueError):
        return []
    return names


# Compose projects stopped for a job when unloading Ollama still leaves too little RAM
# (William's call, 2026-11-19: the desktop alone left 16 GiB). Restarted when the job ends.
RAM_PARK_PROJECTS = ("immich", "claude-code-langfuse-template")
_DB_HINTS = ("postgres", "redis", "clickhouse", "minio")


def _project_containers(projects, run) -> list[str]:
    names: list[str] = []
    for project in projects:
        try:
            r = run(["docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
                     "--format", "{{.Names}}"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        names += [n for n in r.stdout.split() if n] if r.returncode == 0 else []
    return names


_MEM_UNITS = {"KiB": 2**-20, "MiB": 2**-10, "GiB": 1.0, "TiB": 2**10,
              "kB": 1e3 / 2**30, "MB": 1e6 / 2**30, "GB": 1e9 / 2**30, "B": 2**-30}


def _mem_gib(text: str) -> float:
    """'446.2MiB' → GiB; 0 for anything unreadable."""
    text = text.strip()
    for unit in sorted(_MEM_UNITS, key=len, reverse=True):
        if text.endswith(unit):
            try:
                return float(text[:-len(unit)]) * _MEM_UNITS[unit]
            except ValueError:
                return 0.0
    return 0.0


def park_estimate_gib(projects=RAM_PARK_PROJECTS, run=subprocess.run) -> float:
    """About how much RAM stopping these projects would free (docker stats MemUsage)."""
    names = _project_containers(projects, run)
    if not names:
        return 0.0
    try:
        r = run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", *names],
                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return 0.0
    return sum(_mem_gib(line.split("/")[0]) for line in r.stdout.splitlines() if line.strip())


def park_containers(projects=RAM_PARK_PROJECTS, run=subprocess.run,
                    marker: Path = PARK_MARKER) -> list[str]:
    """Stop the running containers of these compose projects; return their names."""
    names = _project_containers(projects, run)
    if not names:
        return []
    marker = Path(marker)
    marker.parent.mkdir(parents=True, exist_ok=True)
    tmp = marker.with_name(f".{marker.name}.tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps({
            "pid": os.getpid(),
            "names": names,
            "at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }))
        os.replace(tmp, marker)
    except OSError as exc:
        print(f"warning: could not write park marker {marker}: {exc}", file=sys.stderr)
    print(f"stopping {' '.join(names)} for the job; if this run is killed, restart them: "
          f"docker start {' '.join(names)}", file=sys.stderr)
    try:
        run(["docker", "stop", *names], capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        pass
    # Return every name whatever happened: `docker start` on a running container is a no-op.
    return names


def unpark_containers(names: list[str], run=subprocess.run,
                      marker: Path = PARK_MARKER) -> bool:
    """Start them again, databases first so the apps find them."""
    if not names:
        return True
    ordered = sorted(names, key=lambda n: not any(h in n for h in _DB_HINTS))
    try:
        result = run(["docker", "start", *ordered], capture_output=True, text=True, timeout=180)
        ok = result.returncode == 0
        if not ok:
            started = set(result.stdout.splitlines())
            ordered = [name for name in ordered if name not in started] or ordered
    except (OSError, subprocess.SubprocessError):
        ok = False
    if ok:
        print(f"restarted {' '.join(ordered)}", file=sys.stderr)
        try:
            Path(marker).unlink(missing_ok=True)
        except OSError:
            pass
    else:
        print(f"could not restart {' '.join(ordered)}; run: docker start {' '.join(ordered)}", file=sys.stderr)
    return ok


def restore_stale_park(marker: Path = PARK_MARKER, run=subprocess.run,
                       alive=None) -> list[str] | None:
    """Restart containers left parked by a dead job. None means restart failed."""
    marker = Path(marker)
    if not marker.exists():
        return []
    try:
        data = json.loads(marker.read_text())
        if not isinstance(data, dict):
            raise ValueError("marker content must be a JSON object")
        pid = data["pid"]
        names = data["names"]
        if not isinstance(pid, int) or not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ValueError("marker missing valid pid or names list")
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"warning: corrupt or unreadable park marker {marker} ({exc}); deleting it",
              file=sys.stderr)
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass
        return []

    if alive is not None:
        is_alive = alive(pid)
    else:
        if pid <= 0:
            is_alive = False
        else:
            try:
                os.kill(pid, 0)
                is_alive = True
            except ProcessLookupError:
                is_alive = False
            except PermissionError:
                is_alive = True
            except OSError:
                is_alive = False

    if is_alive:
        return []

    if not unpark_containers(names, run=run, marker=marker):
        return None
    return names


def free_ram_for(model: str, unload=None, available=None, sleep=time.sleep,
                 wait: float = 15, park=None, parked: list[str] | None = None,
                 estimate=None) -> str | None:
    """The RAM gate: unload Ollama's idle models, then stop RAM_PARK_PROJECTS, if that's
    what it takes and it would be enough. Names of stopped containers go into `parked`;
    the caller restarts them.

    Returns why the model still can't start, or None if it may."""
    unload = unload or unload_ollama
    available = available or ram_available_gib
    park = park or park_containers
    estimate = estimate or park_estimate_gib
    if not ram_problem(model, available()):
        return None

    def settled() -> bool:
        for _ in range(int(wait)):
            if not ram_problem(model, available()):
                return True
            sleep(1)
        return False

    freed = unload()
    if freed:
        print(f"unloaded Ollama's idle {', '.join(freed)} to free RAM "
              "(it reloads at its next request)", file=sys.stderr)
        if settled():
            return None
    if parked is not None:
        # 11-19: with an 8 GB VM up, parking still left 13.5 GiB, and a 5-job batch cycled
        # all 10 containers five times for nothing. Only park when it can close the gap.
        have, could_free = available() or 0.0, estimate()
        need = MIN_FREE_RAM_GIB.get(model, 0)
        if have + could_free < need:
            print(f"not stopping {', '.join(RAM_PARK_PROJECTS)}: they hold ~{could_free:.1f} "
                  f"GiB, and {have:.1f} + {could_free:.1f} is still under {need} GiB",
                  file=sys.stderr)
        else:
            parked += park()
            if parked and settled():
                return None
    return ram_problem(model, available())


def pick_model(model: str, refs: list) -> str:
    """'auto' edits with klein when references are given, else Z-Image text-to-image."""
    if model != "auto":
        return model
    return "klein" if refs else "z-image"


def check_size(value: int | None) -> str | None:
    """Why a width/height is unusable for Z-Image, or None if it's fine."""
    if value is None:
        return None
    if not SIZE_MIN <= value <= SIZE_MAX or value % SIZE_STEP:
        return (f"{value} px: sides must be a multiple of {SIZE_STEP} "
                f"between {SIZE_MIN} and {SIZE_MAX}")
    return None


def check_ref(path: Path) -> str | None:
    """Why a reference image can't be used, or None if it can."""
    if path.suffix.lower() not in REF_SUFFIXES:
        return f"{path}: reference must be one of {', '.join(sorted(REF_SUFFIXES))}"
    if not path.is_file():
        return f"{path}: no such file"
    return None


def upload_image(url: str, path: Path, timeout: float = 60) -> str:
    """Copy a local image into ComfyUI's input folder (POST /upload/image); return its name.

    Named by content hash, so two jobs never swap references and a repeat upload is a no-op.
    """
    data = path.read_bytes()
    name = f"ref-{hashlib.sha256(data).hexdigest()[:12]}{path.suffix.lower()}"
    boundary = f"----comfyjob{uuid.uuid4().hex}"
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n"
        .encode(),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n".encode(),
        data, f"\r\n--{boundary}--\r\n".encode()])
    req = urllib.request.Request(f"{url}/upload/image", data=body, headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.loads(resp.read() or b"{}")
    sub = out.get("subfolder") or ""
    return f"{sub}/{out['name']}" if sub else out["name"]


def video_workflow(prompt: str, seed: int, width: int = 832, height: int = 480,
                   frames: int = 81, fps: int = 16, steps: int = 4,
                   prefix: str = "video", first: str | None = None, last: str | None = None) -> dict:
    """Wan 2.2 A14B: high-noise expert for the first half of the steps, low-noise after.

    Per the ComfyUI Wan 2.2 14B templates with the lightx2v 4-step LoRAs (cfg 1, shift 5).
    first (an uploaded picture) makes it image-to-video; last also fixes the final frame.
    """
    split = steps // 2
    models = {**VIDEO_MODELS, **(I2V_MODELS if first else {})}
    wf = {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": models["high"]}},
        "2": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": models["low"]}},
        "3": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": ["1", 0], "lora_name": models["lora_high"],
                         "strength_model": 1.0}},
        "4": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": ["2", 0], "lora_name": models["lora_low"],
                         "strength_model": 1.0}},
        "5": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["3", 0], "shift": 5.0}},
        "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["4", 0], "shift": 5.0}},
        "7": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": VIDEO_MODELS["clip"], "type": "wan", "device": "default"}},
        "8": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["7", 0]}},
        "9": {"class_type": "CLIPTextEncode", "inputs": {"text": WAN_NEGATIVE, "clip": ["7", 0]}},
        "10": {"class_type": "VAELoader", "inputs": {"vae_name": VIDEO_MODELS["vae"]}},
        "11": {"class_type": "EmptyHunyuanLatentVideo",
               "inputs": {"width": width, "height": height, "length": frames, "batch_size": 1}},
        "12": {"class_type": "KSamplerAdvanced",
               "inputs": {"model": ["5", 0], "add_noise": "enable", "noise_seed": seed,
                          "steps": steps, "cfg": 1.0, "sampler_name": "euler",
                          "scheduler": "simple", "positive": ["8", 0], "negative": ["9", 0],
                          "latent_image": ["11", 0], "start_at_step": 0, "end_at_step": split,
                          "return_with_leftover_noise": "enable"}},
        "13": {"class_type": "KSamplerAdvanced",
               "inputs": {"model": ["6", 0], "add_noise": "disable", "noise_seed": seed,
                          "steps": steps, "cfg": 1.0, "sampler_name": "euler",
                          "scheduler": "simple", "positive": ["8", 0], "negative": ["9", 0],
                          "latent_image": ["12", 0], "start_at_step": split,
                          "end_at_step": 10000, "return_with_leftover_noise": "disable"}},
        "14": {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["10", 0]}},
        "15": {"class_type": "CreateVideo", "inputs": {"images": ["14", 0], "fps": float(fps)}},
        "16": {"class_type": "SaveVideo",
               # format/codec are nested "dynamic combo" inputs, addressed as "parent.child"
               # in API format; auto + h264 writes an .mp4.
               "inputs": {"video": ["15", 0], "filename_prefix": prefix,
                          "format": "auto", "format.codec": "h264"}},
    }
    if first:
        wf["17"] = {"class_type": "LoadImage", "inputs": {"image": first}}
        wf["11"] = {"class_type": "WanImageToVideo",
                    "inputs": {"positive": ["8", 0], "negative": ["9", 0], "vae": ["10", 0],
                               "width": width, "height": height, "length": frames,
                               "batch_size": 1, "start_image": ["17", 0]}}
        if last:
            wf["18"] = {"class_type": "LoadImage", "inputs": {"image": last}}
            wf["11"]["class_type"] = "WanFirstLastFrameToVideo"
            wf["11"]["inputs"]["end_image"] = ["18", 0]
        for sampler in ("12", "13"):
            wf[sampler]["inputs"].update(positive=["11", 0], negative=["11", 1])
        wf["12"]["inputs"]["latent_image"] = ["11", 2]
    return wf


def video_size(width: int, height: int) -> tuple[int, int]:
    """The clip size for a picture: its shape, about as many pixels as 832x480, sides a multiple of 16."""
    scale = (VIDEO_PIXELS / (width * height)) ** 0.5
    return tuple(max(SIZE_MIN, round(side * scale / SIZE_STEP) * SIZE_STEP) for side in (width, height))


def output_files(history: dict, prompt_id: str, root: Path = OUTPUT_ROOT) -> list[Path]:
    """Host paths of every saved output in a /history/<id> response.

    ComfyUI lists them per node under images/gifs/videos/... as {filename, subfolder, type};
    only type "output" lands in the mounted output directory.
    """
    entry = history.get(prompt_id) or {}
    paths = []
    for node_out in (entry.get("outputs") or {}).values():
        for items in node_out.values():
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and item.get("type") == "output" and item.get("filename"):
                    paths.append(root / item.get("subfolder", "") / item["filename"])
    return paths


def job_finished(history: dict, prompt_id: str) -> bool:
    """ComfyUI adds the id to /history only when the job ends, success or error."""
    status = (history.get(prompt_id) or {}).get("status") or {}
    return bool(status.get("completed")) or status.get("status_str") == "error"


def job_error(history: dict, prompt_id: str) -> str | None:
    """The failure message of a finished job, or None if it succeeded."""
    status = (history.get(prompt_id) or {}).get("status") or {}
    if status.get("status_str") != "error":
        return None
    for kind, data in status.get("messages") or []:
        if kind == "execution_error":
            return f"{data.get('node_type')}: {data.get('exception_message', '').strip()}"
    return "job failed (no execution_error message)"


def _http(url: str, payload: dict | None = None, timeout: float = 30) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read() or b"{}")


# Klarheit's pre-registered trials call Ollama's qwen3.5:9b with a 120 s per-session timeout
# (Klarheit src/klarheit/rv/viewer.py). A video job overlapping the 16:05 trial on 2026-10-23
# pushed its slowest session to 101.4 s (45.6 s the hour before), so jobs keep out of the way:
# never start while a trial runs, and never start one that would still be running when the
# next trial begins. Trials: klarheit-rv hourly at :05, klarheit-m12 at 10:35 and 20:35.
KLARHEIT_UNITS = ("klarheit-rv.service", "klarheit-m12.service")
EXPECTED_MIN = {"image": 3, "video": 12, "qwen": 6}   # generous upper bounds, with model loading


def next_trial(now) -> "datetime.datetime":
    """The next Klarheit trial start strictly after `now` (naive local time)."""
    import datetime as dt
    base = now.replace(second=0, microsecond=0)
    hourly = base.replace(minute=5)
    if hourly <= now:
        hourly += dt.timedelta(hours=1)
    cands = [hourly]
    for day in (0, 1):
        for hh in (10, 20):
            t = (base + dt.timedelta(days=day)).replace(hour=hh, minute=35)
            if t > now:
                cands.append(t)
    return min(cands)


def klarheit_running(run=subprocess.run) -> bool:
    try:
        out = run(["systemctl", "--user", "is-active", *KLARHEIT_UNITS],
                  capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return False
    return any(s in ("active", "activating") for s in out)


def klarheit_wait_reason(kind: str, now, running: bool) -> str | None:
    """Why a job must wait for Klarheit now, or None if it may start."""
    if running:
        return "a Klarheit trial is running"
    start = next_trial(now)
    if (start - now).total_seconds() < EXPECTED_MIN[kind] * 60:
        return f"the next Klarheit trial starts at {start:%H:%M}"
    return None


def wait_for_klarheit(kind: str, max_wait: float, sleep=time.sleep, clock=None,
                      running=klarheit_running) -> bool:
    """Block until the job can run without overlapping a trial. False if max_wait passes."""
    import datetime as dt
    clock = clock or dt.datetime.now
    waited = 0.0
    while (reason := klarheit_wait_reason(kind, clock(), running())):
        if waited >= max_wait:
            return False
        if waited == 0:
            print(f"waiting: {reason} (Klarheit's calls time out at 120 s; "
                  "--ignore-klarheit skips this)", file=sys.stderr)
        sleep(30)
        waited += 30
    return True


def free_vram(url: str) -> bool:
    """Ask ComfyUI to unload its models and release cached VRAM (POST /free)."""
    try:
        req = urllib.request.Request(f"{url}/free", method="POST",
                                     data=json.dumps({"unload_models": True,
                                                      "free_memory": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError) as exc:
        print(f"warning: could not unload ComfyUI's models ({exc}); "
              "`just comfy down` frees the GPU", file=sys.stderr)
        return False


class VramSampler(threading.Thread):
    """Peak GPU memory in MiB, polled once a second: whole GPU and one host PID."""

    def __init__(self, pid: int | None):
        super().__init__(daemon=True)
        self.pid, self.peak_total, self.peak_proc = pid, 0, 0
        # Not `_stop`: Python 3.11's Thread.join() calls its own self._stop().
        self._halt = threading.Event()

    def run(self):
        if not shutil.which("nvidia-smi"):
            return
        while not self._halt.is_set():
            self.peak_total = max(self.peak_total, _gpu_used_mib())
            if self.pid:
                self.peak_proc = max(self.peak_proc, _proc_used_mib(self.pid))
            self._halt.wait(1)

    def stop(self):
        self._halt.set()
        self.join(timeout=5)


def _nvsmi(*args: str) -> str:
    try:
        return subprocess.run(["nvidia-smi", *args, "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _gpu_used_mib() -> int:
    out = _nvsmi("--query-gpu=memory.used").strip().splitlines()
    return int(out[0]) if out and out[0].strip().isdigit() else 0


def gpu_apps() -> dict[int, tuple[str, int]]:
    """{pid: (process name, MiB)} for every compute process on the GPU."""
    apps = {}
    for line in _nvsmi("--query-compute-apps=pid,process_name,used_memory").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[0].isdigit() and parts[2].isdigit():
            apps[int(parts[0])] = (parts[1], int(parts[2]))
    return apps


def _proc_used_mib(pid: int) -> int:
    return gpu_apps().get(pid, ("", 0))[1]


def container_pid(name: str = "comfyui") -> int | None:
    try:
        out = subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}}", name],
                             capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return int(out) if out.isdigit() and out != "0" else None


def gpu_warnings(apps: dict[int, tuple[str, int]]) -> list[str]:
    """Report Ollama's GPU use while it serves Klarheit."""
    return [f"Ollama holds {mib} MiB (Klarheit's trials); ComfyUI offloads around it."
            for name, mib in apps.values() if "ollama" in name]


def _docker(*args: str) -> bool:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True,
                              timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _exit_on_signal(signum: int, _frame) -> None:
    # SIGTERM/SIGHUP skip `finally` by default, which would leave Heretic parked for good
    # (its restart policy is unless-stopped).
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    raw_args = sys.argv[1:] if argv is None else argv
    if "--restore-parked" in raw_args:
        restored = restore_stale_park()
        if restored is None:
            return 1
        if restored:
            print(f"restarted {' '.join(restored)}")
        else:
            print("nothing parked")
        return 0

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("kind", choices=["image", "video"])
    ap.add_argument("prompt")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--width", type=int)
    ap.add_argument("--height", type=int)
    ap.add_argument("--steps", type=int)
    ap.add_argument("--no-upsample", action="store_true",
                    help="flux3/flux3-base: skip the 9B prompt upsampler and use the prompt as "
                         "written (5-10 min faster per image on a 3060)")
    ap.add_argument("--lora", metavar="NAME",
                    help="flux3/flux3-base only: file name as listed in ComfyUI's loras folder")
    ap.add_argument("--lora-strength", metavar="F", type=float,
                    help="flux3/flux3-base only: LoRA model strength (default: 1.0)")
    ap.add_argument("--frames", type=int, default=81, help="video only; 81 = 5 s at 16 fps")
    ap.add_argument("--last", type=Path,
                    help="video only, with --ref: the picture the clip ends on")
    ap.add_argument("--ref", type=Path, action="append", default=[],
                    help=f"video: the picture the clip starts from (one). image: repeatable (up to {MAX_REFS}): reference picture(s). With "
                         "klein the prompt calls them image 1, image 2, ... and can put their "
                         "characters in a new scene; with flux3/flux3-base they are <ref_image_0>, "
                         "<ref_image_1>, ...; with z-image (one ref) it is img2img")
    ap.add_argument("--model", choices=["auto", "z-image", "klein", "qwen", *FLUX3_MODELS],
                    default="auto",
                    help="auto (default): klein when --ref is given, else z-image. qwen: "
                         "Qwen-Image-Edit-2511, 1-3 refs called Picture 1-3, keeps several "
                         "characters apart better; ~3 min, needs 20 GiB free RAM and always "
                         "waits for Klarheit. flux3 and flux3-base: FLUX 3 Klein text-to-image, or "
                         "a reference edit with --ref, with prompt upsampling (16 and 50 "
                         "steps by default)")
    ap.add_argument("--denoise", type=float, default=DEFAULT_DENOISE,
                    help=f"z-image with --ref: 0-1, how far to move from it "
                         f"(default {DEFAULT_DENOISE})")
    ap.add_argument("--region", metavar="X,Y,W,H",
                    help="qwen only: change just this box of the first --ref. The model sees "
                         "the crop as Picture 1 (later refs are Picture 2-3, e.g. a face "
                         "reference); the result is pasted back through a feathered mask and "
                         "every pixel outside the box is copied unchanged")
    ap.add_argument("--feather", type=int,
                    help="--region: px of fade inside the box's edge (default: 1/8 of its "
                         "shorter side)")
    ap.add_argument("--out", type=Path,
                    help="--region: where to write the result (default: next to the first "
                         "--ref as <name>.region-<seed>.png); never overwrites")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--timeout", type=float, default=3600, help="seconds to wait for the job")
    ap.add_argument("--ignore-klarheit", action="store_true",
                    help="start even if it would overlap a Klarheit trial (can make its "
                         "Ollama calls time out)")
    ap.add_argument("--keep-up", action="store_true",
                    help="leave ComfyUI running after the job if this job started it")
    ap.add_argument("--keep-loaded", action="store_true",
                    help="skip asking ComfyUI to unload its models after the job")
    ap.add_argument("--keep-heretic", action="store_true",
                    help="ignored: Heretic is managed by the render lease")
    ap.add_argument("--no-autostart", action="store_true",
                    help="exit 2 instead of starting ComfyUI when it isn't running")
    ap.add_argument("--restore-parked", action="store_true",
                    help="restart containers left parked by a killed comfy_job run and exit")
    args = ap.parse_args(argv)
    if args.keep_heretic:
        print("ignored: Heretic is managed by the render lease", file=sys.stderr)

    seed = args.seed if args.seed is not None else random.randint(0, 2**32 - 1)
    sizes = {k: v for k, v in (("width", args.width), ("height", args.height),
                                ("steps", args.steps)) if v is not None}
    problems = []
    if not 0 <= seed < 2**64:
        problems.append(f"--seed {seed}: ComfyUI takes 0 to 2^64-1")
    problems += [p for p in (check_size(args.width), check_size(args.height)) if p]
    if args.kind == "video" and (args.frames < 1 or (args.ref and args.frames % 4 != 1)):
        problems.append(f"--frames {args.frames}: must be a multiple of 4 plus 1, such as 49 or 81")
    region = None
    if args.region:
        if args.model in ("auto", "qwen"):
            args.model = "qwen"
        else:
            problems.append("--region works with --model qwen only")
        try:
            region = parse_region(args.region)
        except ValueError as exc:
            problems.append(str(exc))
        if not args.ref:
            problems.append("--region needs the picture to fix as the first --ref")
        elif region and not check_ref(args.ref[0]):
            try:
                from PIL import Image
                with Image.open(args.ref[0]) as im:
                    size, mode = im.size, im.mode
                problems += [p for p in [region_problem(region, size)] if p]
                if mode not in ("RGB", "RGBA", "L"):
                    problems.append(f"--region: {args.ref[0]} is a {mode} image; convert it to "
                                    "RGB first (palette and 16-bit pictures aren't handled)")
            except ImportError:
                problems.append("--region needs Pillow (python3-pil); the system python3 has it")
                region = None
            except OSError as exc:
                problems.append(f"--ref {args.ref[0]}: can't open it as a picture ({exc})")
        if region and args.ref:
            args.out = args.out or region_out_path(args.ref[0], seed)
            if args.out.exists():
                problems.append(f"--out {args.out} exists; not overwriting it")
            if args.width is None and args.height is None:
                sizes["width"], sizes["height"] = region_gen_size(region[2], region[3])
            elif args.width is None or args.height is None:
                problems.append("--region: give both --width and --height, or neither")
    elif args.feather is not None or args.out is not None:
        problems.append("--feather and --out go with --region")
    if args.feather is not None and args.feather < 0:
        problems.append(f"--feather {args.feather}: must be 0 or more")
    model = pick_model(args.model, args.ref)
    if args.last and (args.kind != "video" or not args.ref):
        problems.append("--last goes with `video` and --ref")
    if args.kind == "video" and args.ref:
        if args.model != "auto":
            problems.append("a video from a picture has one model (Wan 2.2 I2V); leave --model out")
        if len(args.ref) > 1:
            problems.append("a video starts from one --ref; the picture it ends on is --last")
        model = "wan-i2v"
        if args.last:
            problems += [p for p in [check_ref(args.last)] if p]
        if (args.width is None) != (args.height is None):
            problems.append("give both --width and --height, or neither to keep the picture's shape")
        elif args.width is None and not check_ref(args.ref[0]):
            try:
                from PIL import Image, ImageOps
                with Image.open(args.ref[0]) as im:     # turned as ComfyUI turns it
                    sizes["width"], sizes["height"] = video_size(*ImageOps.exif_transpose(im).size)
            except ImportError:
                problems.append("without Pillow (python3-pil), give --width and --height")
            except (OSError, ValueError) as exc:
                problems.append(f"--ref {args.ref[0]}: can't open it as a picture ({exc})")
    if model not in FLUX3_MODELS:
        if args.lora is not None:
            problems.append("--lora works with --model flux3 or flux3-base only")
        if args.lora_strength is not None:
            problems.append("--lora-strength works with --model flux3 or flux3-base only")
    lora_strength = 1.0 if args.lora_strength is None else args.lora_strength
    if args.ref:
        problems += [p for p in map(check_ref, args.ref) if p]
        if not 0 < args.denoise <= 1:
            problems.append(f"--denoise {args.denoise}: must be above 0 and at most 1")
    if model == "z-image" and len(args.ref) > 1:
        problems.append("z-image takes one --ref (img2img); use --model klein for several")
    if model == "klein" and not 1 <= len(args.ref) <= MAX_REFS:
        problems.append(f"klein edits from 1 to {MAX_REFS} --ref pictures")
    if model == "qwen" and (args.kind != "image" or not 1 <= len(args.ref) <= QWEN_MAX_REFS):
        problems.append(f"qwen edits images from 1 to {QWEN_MAX_REFS} --ref pictures")
    if model in FLUX3_MODELS and (args.kind != "image" or len(args.ref) > MAX_REFS):
        problems.append(f"{model} makes images, from text or with up to {MAX_REFS} --ref pictures")
    if problems:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        return 2

    def build(workdir: Path) -> dict:
        if args.kind == "video":
            names = [upload_image(args.url, p) for p in (*args.ref, *([args.last] if args.last else []))]
            if names:
                print(f"video from {args.ref[0]}{f' to {args.last}' if args.last else ''}, "
                      f"{sizes['width']}×{sizes['height']}", file=sys.stderr)
            return video_workflow(args.prompt, seed, frames=args.frames, prefix="video", **sizes,
                                  **dict(zip(("first", "last"), names)))
        if model in FLUX3_MODELS and not args.ref:
            return flux3_workflow(args.prompt, seed, model, **sizes,
                                  upsample=not args.no_upsample, lora=args.lora,
                                  lora_strength=lora_strength)
        if not args.ref:
            return image_workflow(args.prompt, seed, prefix="image", **sizes)
        uploads = list(args.ref)
        if region:
            uploads[0] = crop_region(args.ref[0], region, workdir / "region-crop.png")
            print(f"region {region[2]}×{region[3]} at {region[0]},{region[1]}; generating it "
                  f"at {sizes['width']}×{sizes['height']}", file=sys.stderr)
        names = [upload_image(args.url, p) for p in uploads]
        for p, n in zip(uploads, names):
            print(f"reference {p} uploaded as {n}", file=sys.stderr)
        if model in FLUX3_MODELS:
            print(f"{model} edit from {len(names)} reference(s)", file=sys.stderr)
            return flux3_workflow(args.prompt, seed, model, **sizes,
                                  upsample=not args.no_upsample, refs=names, lora=args.lora,
                                  lora_strength=lora_strength)
        if model == "qwen":
            print(f"qwen edit from {len(names)} reference(s)", file=sys.stderr)
            return qwen_workflow(args.prompt, seed, names, prefix="qwen", **sizes)
        if model == "klein":
            print(f"klein edit from {len(names)} reference(s)", file=sys.stderr)
            return edit_workflow(args.prompt, seed, names, prefix="edit", **sizes)
        print(f"z-image img2img, denoise {args.denoise}", file=sys.stderr)
        return image_workflow(args.prompt, seed, prefix="image", ref_image=names[0],
                              denoise=args.denoise, **sizes)

    if args.no_autostart and not comfy_up(args.url):
        print(f"ComfyUI is not answering at {args.url}; start it: just comfy up -d", file=sys.stderr)
        return 2
    # Before the lease: a build takes minutes and needs no GPU, so Heretic stays up meanwhile.
    # Its own lock: a second job waits for the first one's build instead of repeating it.
    if not comfy_up(args.url):
        with hold_lock(LOCK_PATH.with_suffix(".build")):
            if not ensure_image():
                return 2
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _exit_on_signal)
    try:
        with render_gpu.lease():
            lock = hold_lock()
            try:
                render_gpu.clear_interrupted_render()
                return _run_queued(args, build, seed, region, model)
            finally:
                if lock is not None:
                    lock.close()
    except (render_gpu.GPUError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _run_queued(args, build, seed, region, model):
    restored = restore_stale_park()  # a failure is already on stderr; one dead container must not block every job
    if restored:
        print(f"restarted {' '.join(restored)}", file=sys.stderr)
    if model == "qwen" and args.ignore_klarheit:
        print("note: qwen always waits for Klarheit (its RAM use froze the host on 11-17)",
              file=sys.stderr)
    must_wait = model == "qwen" or not args.ignore_klarheit
    if must_wait and not wait_for_klarheit("qwen" if model == "qwen" else args.kind,
                                           max_wait=3600):
        print("gave up after an hour waiting for Klarheit's trials", file=sys.stderr)
        return 1
    parked: list[str] = []
    try:
        low_ram = free_ram_for(model, parked=parked)
        if low_ram:
            print(f"error: {low_ram}", file=sys.stderr)
            return 1
        gib = RAM_LEASE_GIB.get(model, 0)
        if ram_gate is None or not gib:
            return _start_and_run(args, build, seed, region)
        try:
            with ram_gate.lease(gib, f"comfy_job {model}", RAM_LEASE_TTL_S):
                return _start_and_run(args, build, seed, region)
        except ram_gate.Refused as e:
            print(f"error: ram gate refused the {model} job: {e}", file=sys.stderr)
            return 1
    finally:
        unpark_containers(parked)


def _start_and_run(args: argparse.Namespace, build, seed: int, region) -> int:
    started = False
    if not comfy_up(args.url):
        print("ComfyUI isn't running; starting it (just comfy up -d)…", file=sys.stderr)
        if not start_comfy(args.url):
            return 2
        started = True
    tmp = tempfile.TemporaryDirectory(prefix="comfy-region-")
    args.outputs = []
    try:
        try:
            wf = build(Path(tmp.name))
        except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
            print(f"could not upload the reference to ComfyUI: {exc}", file=sys.stderr)
            return 1
        rc = _with_gpu(args, wf, seed)
        if rc != 0 or not region:
            return rc
        return finish_region(args.ref[0], args.outputs, region, args.feather, args.out)
    finally:
        tmp.cleanup()
        if started and not args.keep_up:
            stop_comfy()


def finish_region(scene: Path, outputs: list[Path], region: tuple[int, int, int, int],
                  feather: int | None, out: Path) -> int:
    """Paste the generated crop back into the scene and prove nothing outside it changed."""
    if not outputs:
        print("error: the job produced no image to paste back", file=sys.stderr)
        return 1
    feather = default_feather(region[2], region[3]) if feather is None else feather
    try:
        paste_region(scene, outputs[0], region, feather, out)
    except (OSError, FileExistsError) as exc:
        print(f"error: could not write {out}: {exc}", file=sys.stderr)
        return 1
    if not outside_unchanged(scene, out, region):
        print(f"error: {out} differs from {scene} outside the region; don't use it",
              file=sys.stderr)
        return 1
    print(out)
    print(f"region pasted (feather {feather} px); outside the box: identical to {scene.name}",
          file=sys.stderr)
    return 0


def comfy_up(url: str) -> bool:
    try:
        _http(f"{url}/system_stats", timeout=5)
        return True
    except (urllib.error.URLError, OSError):
        return False


def ensure_image(run=subprocess.run) -> bool:
    """Build ComfyUI's image if it's gone (`docker image prune -a` takes it: no container keeps it).
    `up -d` would build it too, but start_comfy's 300 s limit stops that halfway, every time."""
    try:
        r = run([str(COMFY_SH), "config", "--images"], capture_output=True, text=True, timeout=30)
        names = r.stdout.split()
        if r.returncode != 0 or not names:
            return True  # start_comfy reports what is wrong with compose
        if run(["docker", "image", "inspect", *names], capture_output=True, text=True,
               timeout=30).returncode == 0:
            return True
        print(f"the image {' '.join(names)} is missing; building it, which takes minutes…",
              file=sys.stderr)
        r = run([str(COMFY_SH), "build"], capture_output=True, text=True, timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"could not build ComfyUI's image: {exc}", file=sys.stderr)
        return False
    if r.returncode != 0:
        print(f"could not build ComfyUI's image; try: just comfy build\n"
              f"{(r.stdout + r.stderr).strip()[-800:]}", file=sys.stderr)
    return r.returncode == 0


def start_comfy(url: str, run=subprocess.run, up=comfy_up, sleep=time.sleep,
                wait: float = 240) -> bool:
    """`comfy.sh up -d`, then wait until /system_stats answers."""
    try:
        r = run([str(COMFY_SH), "up", "-d"], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"could not start ComfyUI: {exc}", file=sys.stderr)
        return False
    if r.returncode != 0:
        print(f"could not start ComfyUI:\n{(r.stdout + r.stderr).strip()[-800:]}", file=sys.stderr)
        return False
    for _ in range(int(wait // 3)):
        if up(url):
            return True
        sleep(3)
    print(f"ComfyUI started but didn't answer at {url} within {wait:.0f} s", file=sys.stderr)
    return False


def stop_comfy(run=subprocess.run) -> None:
    try:
        r = run([str(COMFY_SH), "down"], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            print("could not stop ComfyUI; run: just comfy down", file=sys.stderr)
    except (OSError, subprocess.TimeoutExpired):
        print("could not stop ComfyUI; run: just comfy down", file=sys.stderr)


def _with_gpu(args: argparse.Namespace, wf: dict, seed: int) -> int:
    apps = gpu_apps()
    for note in gpu_warnings(apps):
        print(f"note: {note}", file=sys.stderr)
    render_gpu.mark(render_gpu.COMFY_PENDING)
    try:
        return run_job(args, wf, seed)
    finally:
        # A timeout, signal or lost HTTP connection can leave the prompt running.
        render_gpu.clear_interrupted_render()


def run_job(args: argparse.Namespace, wf: dict, seed: int) -> int:
    sampler = VramSampler(container_pid())
    sampler.start()
    t0 = time.monotonic()
    try:
        prompt_id = _http(f"{args.url}/prompt", {"prompt": wf})["prompt_id"]
    except urllib.error.HTTPError as exc:
        sampler.stop()
        print(f"ComfyUI rejected the workflow: {exc.read().decode(errors='replace')}",
              file=sys.stderr)
        return 1
    print(f"queued {args.kind} {prompt_id} (seed {seed})", file=sys.stderr)

    history: dict = {}
    while time.monotonic() - t0 < args.timeout:
        history = _http(f"{args.url}/history/{prompt_id}")
        if job_finished(history, prompt_id):
            break
        low = watch_ram(2)
        if low is not None:
            sampler.stop()
            _docker("kill", "comfyui")
            print(f"stopped: free RAM fell to {low:.1f} GiB (floor {RAM_GUARD_FLOOR_GIB} GiB), "
                  "so ComfyUI was killed before the kernel's OOM killer could take a desktop "
                  "app; the next run restarts it", file=sys.stderr)
            return 1
    else:
        sampler.stop()
        print(f"timed out after {args.timeout:.0f} s", file=sys.stderr)
        return 1
    elapsed = time.monotonic() - t0
    sampler.stop()
    if args.keep_loaded or free_vram(args.url):
        (render_gpu.STATE / render_gpu.COMFY_PENDING).unlink(missing_ok=True)

    err = job_error(history, prompt_id)
    if err:
        print(f"failed after {elapsed:.1f} s: {err}", file=sys.stderr)
        return 1
    files = output_files(history, prompt_id)
    args.outputs = files
    for f in files:
        print(f)
    print(f"{args.kind}: {elapsed:.1f} s ({elapsed / 60:.1f} min), peak VRAM "
          f"{sampler.peak_proc} MiB ComfyUI / {sampler.peak_total} MiB whole GPU, seed {seed}",
          file=sys.stderr)
    return 0 if files else 1


if __name__ == "__main__":
    sys.exit(main())
