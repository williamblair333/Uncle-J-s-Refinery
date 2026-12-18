#!/usr/bin/env python3
"""Which local LLM suits this machine: shortlist with whichllm, filter, bench what's on disk.

Usage:
    just model-fit                 # run whichllm, filter, bench picks already on disk
    just model-fit --no-bench      # shortlist only
    just model-fit --input F.json  # use a saved `whichllm --json` output instead of running it

Steps, each mechanical:
  1. Run the pinned whichllm (`uvx whichllm@<version> --json`). It detects the hardware and
     ranks models by benchmark scores. Its index is cached after the first online run, so later
     runs work offline.
  2. Drop picks Uncle J shouldn't install: ones that stream from SSD (pack tier "ssd"), have
     no speed estimate, use an engine not in `engines`, are bigger than
     `max_memory_fraction` of RAM + VRAM, or have fewer than `min_downloads` downloads.
  3. Keep the top `top_n`. For each one whose file is already on disk, run llama-bench and
     compare the measured speed with whichllm's estimate. whichllm's speeds are estimates;
     on tc-vmh-01 one exceeded what the RAM bandwidth allows.
  4. Print a table and save the full report as JSON under `state_dir`.

With --uncensored, each pick also gets the abliterated/uncensored GGUF builds of the same
base model at the same quant (Hugging Face search; name rules in the config, so read the
model card before installing one).

Nothing is downloaded or installed. Each pick's llama.cpp command is in the report for a
person to run.

Knobs: config/model-fit.toml. Exit codes: 0 = at least one pick, 1 = no pick survived the
filters, 2 = whichllm or the config failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO / "config" / "model-fit.toml"
GIB = 1024**3


def load_config(path: Path) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def run_whichllm(version: str, timeout: int = 600) -> dict:
    """Run the pinned whichllm and return its JSON. uvx's own progress goes to stderr live."""
    uvx = shutil.which("uvx")
    if not uvx:
        raise RuntimeError("uvx not found on PATH (install uv)")
    proc = subprocess.run(
        [uvx, f"whichllm@{version}", "--json"],
        stdout=subprocess.PIPE, stderr=None, text=True, timeout=timeout, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"whichllm exited {proc.returncode}")
    return json.loads(proc.stdout)


CONFIG_TYPES = {
    "whichllm_version": str, "top_n": int, "min_downloads": int,
    "max_memory_fraction": (int, float), "engines": list, "model_dirs": list,
    "bench_tokens": int, "bench_repetitions": int, "overestimate_factor": (int, float),
    "state_dir": str,
}


def validate_config(cfg: dict) -> None:
    """Raise ValueError naming the first missing or wrong-typed knob."""
    for key, typ in CONFIG_TYPES.items():
        val = cfg.get(key)
        if val is None or isinstance(val, bool) or not isinstance(val, typ):
            raise ValueError(f"config: {key} missing or not {typ}")
    for key in ("top_n", "bench_tokens", "bench_repetitions"):
        if cfg[key] < 1:
            raise ValueError(f"config: {key} must be at least 1")
    if not 0 < cfg["max_memory_fraction"] <= 1:
        raise ValueError("config: max_memory_fraction must be in (0, 1]")
    if cfg["overestimate_factor"] < 1:
        raise ValueError("config: overestimate_factor must be at least 1")


def validate_data(data: object) -> dict:
    """whichllm output must be an object with a models list of objects; else ValueError."""
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError("whichllm output has no models list")
    if any(not isinstance(r, dict) for r in data["models"]):
        raise ValueError("whichllm output has a model entry that isn't an object")
    hw = data.get("hardware")
    if hw is not None and not isinstance(hw, dict):
        raise ValueError("whichllm output hardware isn't an object")
    return data


def memory_bytes(hw: dict) -> int:
    vram = sum(int(g.get("vram_bytes") or 0) for g in hw.get("gpus") or []
               if isinstance(g, dict) and not g.get("shared_memory"))
    return int(hw.get("ram_bytes") or 0) + vram


def drop_reason(row: dict, cfg: dict, mem: int) -> str | None:
    """Why a pick is dropped, or None to keep it. First failing rule wins."""
    if not base_name(row.get("model_id")):
        return "no model id"
    pack = row.get("pack") or {}
    if pack.get("tier") == "ssd":
        return "streams from SSD"
    est = row.get("estimated_tok_per_sec")
    if not isinstance(est, (int, float)) or isinstance(est, bool) or not est > 0:
        return "no speed estimate"
    engines = cfg.get("engines") or []
    if engines and row.get("engine") not in engines:
        return f"engine {row.get('engine')} not in {engines}"
    size = row.get("file_size_bytes")
    if not isinstance(size, (int, float)) or size <= 0:
        return "file size unknown"
    if mem <= 0:
        return "machine memory unknown"
    if size > cfg["max_memory_fraction"] * mem:
        return f"file {size / GIB:.1f} GiB > {cfg['max_memory_fraction']:.0%} of RAM+VRAM"
    if (row.get("downloads") or 0) < cfg["min_downloads"]:
        return f"{row.get('downloads') or 0} downloads < {cfg['min_downloads']}"
    if row.get("can_run") is False:
        return "whichllm says it can't run"
    return None


def shortlist(data: dict, cfg: dict) -> tuple[list[dict], list[dict]]:
    mem = memory_bytes(data.get("hardware") or {})
    kept, dropped = [], []
    for row in data.get("models") or []:
        reason = drop_reason(row, cfg, mem)
        if reason:
            dropped.append({"model_id": row.get("model_id"), "reason": reason})
        else:
            kept.append(row)
    return kept[: cfg["top_n"]], dropped


def find_local(row: dict, model_dirs: list[str]) -> Path | None:
    """The pick's file if it's already on disk: whichllm's own match, else by file name."""
    if row.get("local_path") and Path(row["local_path"]).is_file():
        return Path(row["local_path"])
    name = Path(row.get("artifact_filename") or "").name
    if not name.endswith(".gguf"):
        return None
    for d in model_dirs:
        root = Path(os.path.expanduser(d))
        if root.is_dir():
            for hit in root.rglob(name):
                if hit.is_file():
                    return hit
    return None


def bench(path: Path, cfg: dict) -> dict:
    """Measured generation speed from llama-bench, or why there is none."""
    exe = shutil.which("llama-bench")
    if not exe:
        return {"status": "skipped", "why": "llama-bench not on PATH"}
    cmd = [exe, "-m", str(path), "-p", "0", "-n", str(cfg["bench_tokens"]),
           "-r", str(cfg["bench_repetitions"]), "-o", "json"]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=None, text=True,
                              timeout=1800, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"status": "failed", "why": f"llama-bench did not finish: {e}"}
    if proc.returncode != 0:
        return {"status": "failed", "why": f"llama-bench exited {proc.returncode}"}
    try:
        runs = json.loads(proc.stdout)
        tps = [r["avg_ts"] for r in runs
               if isinstance(r, dict) and r.get("n_gen")
               and isinstance(r.get("avg_ts"), (int, float)) and r["avg_ts"] > 0]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        return {"status": "failed", "why": f"unreadable llama-bench output: {e}"}
    if not tps:
        return {"status": "failed", "why": "llama-bench reported no generation run"}
    return {"status": "measured", "tok_per_sec": round(tps[0], 2)}


def base_name(model_id: str | None) -> str:
    """'unsloth/gemma-4-12b-it-GGUF' -> 'gemma-4-12b-it'."""
    name = str(model_id or "").strip().split("/")[-1]
    return name[:-5] if name.lower().endswith("-gguf") else name


def names_base(repo_id: str, base: str) -> bool:
    """The repo's own name holds the base as a whole part: 'Huihui-Qwen3-4B-abliterated'
    names 'Qwen3-4B', 'MyQwen3-4B-x' and 'Qwen3-14B-x' don't."""
    name = repo_id.split("/")[-1].lower()
    return re.search(rf"(?:^|[-_.]){re.escape(base.lower())}(?:$|[-_.])", name) is not None


def has_quant(filename: str, quant: str) -> bool:
    """The file is exactly this quant: 'Q3_K_S' matches 'x.i1-Q3_K_S.gguf' but not
    'x-IQ3_K_S.gguf'; 'Q4_K' doesn't match 'x-Q4_K_M.gguf'."""
    return re.search(rf"(?<![a-z0-9]){re.escape(quant.lower())}(?![a-z0-9_])",
                     filename.lower()) is not None


def hf_get(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "model-fit/1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def find_uncensored(model_id: str, quant: str | None, cfg: dict, fetch=hf_get) -> dict:
    """Abliterated/uncensored GGUF builds of exactly this model at the same quant.

    Name rules, not proof: a person still reads the model card before installing one.
    """
    base = base_name(model_id)
    if not base or not quant:
        return {"status": "none found", "why": "pick has no model id or quant", "variants": []}
    terms = [t.lower() for t in cfg.get("uncensored_terms") or []]
    exclude = [t.lower() for t in cfg.get("uncensored_exclude") or []]
    api = cfg.get("hf_api", "https://huggingface.co/api").rstrip("/")
    seen: dict[str, int] = {}
    try:
        for term in terms:
            q = urllib.parse.quote(f"{base}-{term}")
            for m in fetch(f"{api}/models?search={q}&filter=gguf&sort=downloads&limit=30"):
                if not isinstance(m, dict) or not isinstance(m.get("id"), str):
                    continue
                rid = m["id"]
                low = rid.split("/")[-1].lower()
                if not names_base(rid, base) or not any(t in low for t in terms):
                    continue
                if any(x in low for x in exclude):
                    continue
                seen[rid] = max(seen.get(rid, 0), int(m.get("downloads") or 0))
        found = []
        for rid in sorted(seen, key=seen.get, reverse=True)[: cfg.get("uncensored_check", 8)]:
            info = fetch(f"{api}/models/{urllib.parse.quote(rid, safe='/')}")
            sibs = info.get("siblings") if isinstance(info, dict) else None
            files = [s.get("rfilename") for s in sibs or [] if isinstance(s, dict)]
            ggufs = [f for f in files if isinstance(f, str) and f.lower().endswith(".gguf")]
            same = [f for f in ggufs if has_quant(f, quant)]
            if same:
                found.append({"repo": rid, "downloads": seen[rid], "file": sorted(same)[0],
                              "llama_cpp": f"llama-server -hf {rid}:{quant}"})
            if len(found) >= cfg.get("uncensored_max", 3):
                break
    except (OSError, ValueError, urllib.error.URLError) as e:
        return {"status": "lookup failed", "why": str(e), "variants": []}
    return {"status": "ok" if found else "none found", "variants": found}


def verdict(estimate: float | None, measured: dict, factor: float) -> str:
    if measured.get("status") != "measured" or estimate is None:
        return "estimate only"
    if measured["tok_per_sec"] * factor < estimate:
        return "estimate too high"
    return "estimate holds"


def build_report(data: dict, cfg: dict, do_bench: bool, uncensored: bool = False,
                 fetch=hf_get) -> dict:
    picks, dropped = shortlist(data, cfg)
    out = []
    for row in picks:
        local = find_local(row, cfg.get("model_dirs") or [])
        if not do_bench:
            measured = {"status": "skipped", "why": "--no-bench"}
        elif local is None:
            measured = {"status": "skipped", "why": "file not on disk"}
        else:
            measured = bench(local, cfg)
        est = row.get("estimated_tok_per_sec")
        recipe = row.get("recipe") or {}
        out.append({
            "rank": row.get("rank"),
            "model_id": row.get("model_id"),
            "quant": row.get("quant_type"),
            "file_gib": round(row["file_size_bytes"] / GIB, 1),
            "fit": row.get("fit_type"),
            "quality_score": row.get("quality_score"),
            "estimated_tok_per_sec": round(est, 1),
            "local_file": str(local) if local else None,
            "measured": measured,
            "verdict": verdict(est, measured, cfg["overestimate_factor"]),
            "llama_cpp": recipe.get("llama_cpp") or recipe.get("command"),
        })
        if uncensored:
            out[-1]["uncensored"] = find_uncensored(
                row.get("model_id"), row.get("quant_type"), cfg, fetch=fetch)
    hw = data.get("hardware") or {}
    return {
        "host": socket.gethostname(),
        "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "whichllm_version": cfg["whichllm_version"],
        "index": {k: (data.get("data") or {}).get(k) for k in ("source", "built_at")},
        "hardware": {
            "cpu": hw.get("cpu"),
            "ram_gib": round((hw.get("ram_bytes") or 0) / GIB, 1),
            "ram_bandwidth_gbps": hw.get("ram_bandwidth_gbps"),
            "gpus": [f"{g.get('name')} ({(g.get('vram_bytes') or 0) / GIB:.1f} GiB)"
                     for g in hw.get("gpus") or [] if isinstance(g, dict)],
        },
        "picks": out,
        "dropped": dropped,
    }


def print_table(rep: dict) -> None:
    hw = rep["hardware"]
    print(f"{rep['host']}: {hw['cpu']}, {hw['ram_gib']} GiB RAM "
          f"({hw['ram_bandwidth_gbps']} GB/s), GPUs: {', '.join(hw['gpus']) or 'none'}")
    print(f"whichllm {rep['whichllm_version']}, scores from {rep['index'].get('source')} "
          f"(built {rep['index'].get('built_at')})\n")
    if not rep["picks"]:
        print("No pick survived the filters.")
    for p in rep["picks"]:
        m = p["measured"]
        meas = f"{m['tok_per_sec']} tok/s measured" if m["status"] == "measured" \
            else f"not benched ({m.get('why')})"
        print(f"#{p['rank']} {p['model_id']} {p['quant']} {p['file_gib']} GiB, "
              f"quality {p['quality_score']}, est {p['estimated_tok_per_sec']} tok/s, "
              f"{meas} -> {p['verdict']}")
        if p["llama_cpp"]:
            print(f"    run: {p['llama_cpp']}")
        unc = p.get("uncensored")
        if unc is not None:
            if not unc["variants"]:
                print(f"    uncensored: {unc['status']}" + (f" ({unc['why']})" if unc.get("why") else ""))
            for v in unc["variants"]:
                print(f"    uncensored: {v['repo']} ({v['downloads']} downloads), "
                      f"file {v['file']}\n        run: {v['llama_cpp']}")
    print(f"\nDropped {len(rep['dropped'])}:")
    for d in rep["dropped"]:
        print(f"  {d['model_id']}: {d['reason']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--input", type=Path, help="saved `whichllm --json` output to use")
    ap.add_argument("--no-bench", action="store_true", help="shortlist only, no llama-bench")
    ap.add_argument("--top", type=int, help="override top_n")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--state-dir", type=Path, help="override state_dir")
    ap.add_argument("--uncensored", action="store_true",
                    help="also list abliterated/uncensored builds of each pick (needs network)")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
        if args.top is not None:
            cfg["top_n"] = args.top
        if args.state_dir is not None:
            cfg["state_dir"] = str(args.state_dir)
        validate_config(cfg)
        data = validate_data(json.loads(args.input.read_text()) if args.input
                             else run_whichllm(cfg["whichllm_version"]))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError,
            subprocess.TimeoutExpired, tomllib.TOMLDecodeError) as e:
        print(f"model-fit: {e}", file=sys.stderr)
        return 2

    rep = build_report(data, cfg, do_bench=not args.no_bench, uncensored=args.uncensored)
    state = REPO / cfg["state_dir"]  # an absolute state_dir stays absolute
    state.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = state / f"{rep['host']}-{stamp}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rep, indent=2) + "\n")
    tmp.replace(path)

    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print_table(rep)
        print(f"\nReport: {path}")
    return 0 if rep["picks"] else 1


if __name__ == "__main__":
    sys.exit(main())
