from __future__ import annotations

import importlib.util
import json
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO / "config" / "model-fit.toml"
SPEC = importlib.util.spec_from_file_location("model_fit", REPO / "scripts" / "model_fit.py")
assert SPEC is not None and SPEC.loader is not None
mf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mf)


def _row(**overrides: object) -> dict:
    row: dict = {
        "rank": 1,
        "model_id": "unsloth/gemma-4-12b-it-GGUF",
        "quant_type": "Q4_K_M",
        "file_size_bytes": 8 * mf.GIB,
        "estimated_tok_per_sec": 25.0,
        "downloads": 5000,
        "engine": "llama.cpp",
        "engine_alternatives": [],
        "pack": {"tier": "ram"},
        "can_run": True,
        "artifact_filename": "gemma-4-12b-it-Q4_K_M.gguf",
        "local_path": None,
        "recipe": {"llama_cpp": "llama-server -hf unsloth/gemma-4-12b-it-GGUF:Q4_K_M"},
        "quality_score": 75.0,
        "fit_type": "ram",
    }
    row.update(overrides)
    return row


def _whichllm_data(models: list[dict], gpus: list[dict] | None = None, ram_gib: int = 64) -> dict:
    return {
        "hardware": {
            "ram_bytes": ram_gib * mf.GIB,
            "gpus": gpus if gpus is not None else [
                {"name": "Test GPU", "vram_bytes": 16 * mf.GIB, "shared_memory": False},
            ],
            "cpu": "Test CPU",
            "ram_bandwidth_gbps": 100.0,
        },
        "models": models,
        "data": {"source": "test-index", "built_at": "2026-12-18T00:00:00Z"},
    }


def test_drop_reason() -> None:
    cfg = mf.load_config(CONFIG_PATH)
    mem = 64 * mf.GIB

    assert mf.drop_reason(_row(pack={"tier": "ssd"}), cfg, mem) == "streams from SSD"
    assert mf.drop_reason(_row(estimated_tok_per_sec=None), cfg, mem) == "no speed estimate"

    colibri_reason = mf.drop_reason(
        _row(engine="colibri", engine_alternatives=[]), cfg, mem
    )
    assert colibri_reason is not None and "colibri" in colibri_reason

    oversized_reason = mf.drop_reason(_row(file_size_bytes=60 * mf.GIB), cfg, mem)
    assert oversized_reason is not None and "RAM+VRAM" in oversized_reason

    zero_dl_reason = mf.drop_reason(_row(downloads=0), cfg, mem)
    assert zero_dl_reason is not None and "downloads" in zero_dl_reason

    assert mf.drop_reason(_row(), cfg, mem) is None


def test_memory_bytes_ignores_shared_memory_gpus() -> None:
    hw = {
        "ram_bytes": 32 * mf.GIB,
        "gpus": [
            {"name": "Integrated", "vram_bytes": 16 * mf.GIB, "shared_memory": True},
            {"name": "Discrete", "vram_bytes": 8 * mf.GIB, "shared_memory": False},
        ],
        "cpu": "Test CPU",
        "ram_bandwidth_gbps": 80.0,
    }
    assert mf.memory_bytes(hw) == (32 + 8) * mf.GIB


def test_shortlist_keeps_top_n_in_order_and_records_dropped() -> None:
    cfg = mf.load_config(CONFIG_PATH)
    data = _whichllm_data([
        _row(rank=1, model_id="org/model-1-GGUF"),
        _row(rank=2, model_id="org/bad-ssd-GGUF", pack={"tier": "ssd"}),
        _row(rank=3, model_id="org/model-2-GGUF"),
        _row(rank=4, model_id="org/bad-dl-GGUF", downloads=0),
        _row(rank=5, model_id="org/model-3-GGUF"),
        _row(rank=6, model_id="org/model-4-GGUF"),
    ])

    kept, dropped = mf.shortlist(data, cfg)

    assert len(kept) == cfg["top_n"] == 3
    assert [r["model_id"] for r in kept] == [
        "org/model-1-GGUF",
        "org/model-2-GGUF",
        "org/model-3-GGUF",
    ]
    assert dropped == [
        {"model_id": "org/bad-ssd-GGUF", "reason": "streams from SSD"},
        {"model_id": "org/bad-dl-GGUF", "reason": f"0 downloads < {cfg['min_downloads']}"},
    ]


def test_base_name() -> None:
    assert mf.base_name("unsloth/gemma-4-12b-it-GGUF") == "gemma-4-12b-it"
    assert mf.base_name("Qwen/Qwen3.6-35B-A3B") == "Qwen3.6-35B-A3B"


def test_find_uncensored_filters_and_sorts_by_downloads() -> None:
    cfg = mf.load_config(CONFIG_PATH)
    quant = "Q4_K_M"

    search_results = [
        {"id": "userA/gemma-4-12b-it-abliterated-GGUF", "downloads": 1200},
        {"id": "userB/gemma-4-12b-it-uncensored-GGUF", "downloads": 3500},
        {"id": "userC/gemma-4-12b-it-abliterated-Claude-4.7-Opus-GGUF", "downloads": 9000},
        {"id": "userD/other-model-abliterated-GGUF", "downloads": 8000},
        {"id": "userE/gemma-4-12b-it-heretic-GGUF", "downloads": 5000},
    ]
    repo_files = {
        "userA/gemma-4-12b-it-abliterated-GGUF": {
            "siblings": [
                {"rfilename": "README.md"},
                {"rfilename": "gemma-4-12b-it-abliterated-Q4_K_M.gguf"},
            ]
        },
        "userB/gemma-4-12b-it-uncensored-GGUF": {
            "siblings": [
                {"rfilename": "gemma-4-12b-it-uncensored-Q4_K_M.gguf"},
                {"rfilename": "gemma-4-12b-it-uncensored-Q8_0.gguf"},
            ]
        },
        "userE/gemma-4-12b-it-heretic-GGUF": {
            "siblings": [
                {"rfilename": "gemma-4-12b-it-heretic-Q8_0.gguf"},
            ]
        },
    }

    def fake_fetch(url: str) -> object:
        if "/models?search=" in url:
            return search_results
        for rid, payload in repo_files.items():
            if url.endswith(f"/models/{rid}"):
                return payload
        raise AssertionError(f"unexpected fetch url: {url}")

    res = mf.find_uncensored("unsloth/gemma-4-12b-it-GGUF", quant, cfg, fetch=fake_fetch)

    assert res["status"] == "ok"
    assert res["variants"] == [
        {
            "repo": "userB/gemma-4-12b-it-uncensored-GGUF",
            "downloads": 3500,
            "file": "gemma-4-12b-it-uncensored-Q4_K_M.gguf",
            "llama_cpp": "llama-server -hf userB/gemma-4-12b-it-uncensored-GGUF:Q4_K_M",
        },
        {
            "repo": "userA/gemma-4-12b-it-abliterated-GGUF",
            "downloads": 1200,
            "file": "gemma-4-12b-it-abliterated-Q4_K_M.gguf",
            "llama_cpp": "llama-server -hf userA/gemma-4-12b-it-abliterated-GGUF:Q4_K_M",
        },
    ]


def test_find_uncensored_url_error_returns_lookup_failed() -> None:
    cfg = mf.load_config(CONFIG_PATH)

    def failing_fetch(_url: str) -> object:
        raise urllib.error.URLError("network disabled")

    res = mf.find_uncensored("unsloth/gemma-4-12b-it-GGUF", "Q4_K_M", cfg, fetch=failing_fetch)
    assert res["status"] == "lookup failed"
    assert res["variants"] == []


def test_verdict() -> None:
    assert mf.verdict(10, {"status": "measured", "tok_per_sec": 5}, 1.5) == "estimate too high"
    assert mf.verdict(10, {"status": "measured", "tok_per_sec": 9}, 1.5) == "estimate holds"
    assert mf.verdict(10, {"status": "skipped", "why": "--no-bench"}, 1.5) == "estimate only"


def test_main_end_to_end(tmp_path: Path) -> None:
    good_fixture = tmp_path / "good.json"
    good_fixture.write_text(json.dumps(_whichllm_data([_row()])))
    state_dir = tmp_path / "s"

    rc = mf.main(["--input", str(good_fixture), "--no-bench", "--state-dir", str(state_dir)])
    assert rc == 0
    reports = list(state_dir.glob("*.json"))
    assert len(reports) == 1
    report = json.loads(reports[0].read_text())
    assert len(report["picks"]) > 0

    all_dropped_fixture = tmp_path / "empty.json"
    all_dropped_fixture.write_text(json.dumps(_whichllm_data([_row(pack={"tier": "ssd"})])))
    rc_empty = mf.main([
        "--input", str(all_dropped_fixture),
        "--no-bench",
        "--state-dir", str(tmp_path / "s_empty"),
    ])
    assert rc_empty == 1


def test_main_missing_input_returns_2(tmp_path: Path) -> None:
    rc = mf.main([
        "--input", str(tmp_path / "missing.json"),
        "--no-bench",
        "--state-dir", str(tmp_path / "s"),
    ])
    assert rc == 2
