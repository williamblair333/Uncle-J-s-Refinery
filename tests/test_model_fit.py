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


# Regressions from the 2026-12-18 review (Codex): each one broke the code before the fix.

def test_has_quant_is_exact() -> None:
    assert mf.has_quant("x.i1-Q3_K_S.gguf", "Q3_K_S")
    assert mf.has_quant("x-Q3_K_S-00001-of-00002.gguf", "Q3_K_S")
    assert not mf.has_quant("x-IQ3_K_S.gguf", "Q3_K_S")
    assert not mf.has_quant("x-Q4_K_M.gguf", "Q4_K")


def test_names_base_needs_whole_part() -> None:
    assert mf.names_base("huihui-ai/Huihui-Qwen3-4B-abliterated-GGUF", "Qwen3-4B")
    assert not mf.names_base("user/MyQwen3-4B-abliterated-GGUF", "Qwen3-4B")
    assert not mf.names_base("user/Qwen3-14B-abliterated-GGUF", "4B")
    assert not mf.names_base("Qwen3-4B-abliterated/Other-GGUF", "Qwen3-4B")


def test_find_uncensored_without_base_or_quant_searches_nothing() -> None:
    cfg = mf.load_config(CONFIG_PATH)
    def boom(url: str) -> object:
        raise AssertionError(f"fetched {url}")
    assert mf.find_uncensored(None, "Q4_K_M", cfg, fetch=boom)["variants"] == []
    assert mf.find_uncensored("a/b", None, cfg, fetch=boom)["variants"] == []


def test_find_uncensored_skips_null_filenames() -> None:
    cfg = mf.load_config(CONFIG_PATH)
    def fetch(url: str) -> object:
        if "search=" in url:
            return [{"id": "u/gemma-4-12b-it-abliterated-GGUF", "downloads": 9}]
        return {"siblings": [{"rfilename": None}, None,
                             {"rfilename": "gemma-4-12b-it-abliterated.Q4_K_M.gguf"}]}
    out = mf.find_uncensored("unsloth/gemma-4-12b-it-GGUF", "Q4_K_M", cfg, fetch=fetch)
    assert [v["repo"] for v in out["variants"]] == ["u/gemma-4-12b-it-abliterated-GGUF"]


def test_unknown_size_memory_or_speed_is_dropped() -> None:
    cfg = mf.load_config(CONFIG_PATH)
    assert mf.drop_reason(_row(file_size_bytes=None), cfg, 64 * mf.GIB) == "file size unknown"
    assert mf.drop_reason(_row(), cfg, 0) == "machine memory unknown"
    assert mf.drop_reason(_row(estimated_tok_per_sec=0), cfg, 64 * mf.GIB) == "no speed estimate"
    assert mf.drop_reason(_row(estimated_tok_per_sec=-3), cfg, 64 * mf.GIB) == "no speed estimate"
    assert mf.drop_reason(_row(model_id=None), cfg, 64 * mf.GIB) == "no model id"


def _main(tmp_path: Path, data: object, *extra: str, config: str | None = None) -> int:
    f = tmp_path / "in.json"
    f.write_text(json.dumps(data))
    args = ["--input", str(f), "--no-bench", "--state-dir", str(tmp_path / "s"), *extra]
    if config is not None:
        c = tmp_path / "c.toml"
        c.write_text(config)
        args += ["--config", str(c)]
    return mf.main(args)


def test_bad_whichllm_output_exits_2(tmp_path: Path) -> None:
    for bad in (None, {}, {"models": [None]}, {"hardware": 3, "models": []}):
        assert _main(tmp_path, bad) == 2, bad


def test_bad_config_and_top_exit_2(tmp_path: Path) -> None:
    good = _whichllm_data([_row()])
    base = CONFIG_PATH.read_text()
    assert _main(tmp_path, good, "--top", "0") == 2
    assert _main(tmp_path, good, "--top", "-1") == 2
    assert _main(tmp_path, good, config=base.replace("top_n = 3", 'top_n = "3"')) == 2
    assert _main(tmp_path, good, config=base.replace("overestimate_factor = 1.5", "")) == 2
    assert _main(tmp_path, good, config="not = [valid") == 2
    assert _main(tmp_path, good) == 0


def test_bench_failures_become_status(tmp_path: Path, monkeypatch) -> None:
    cfg = mf.load_config(CONFIG_PATH)
    monkeypatch.setattr(mf.shutil, "which", lambda name: "/bin/llama-bench")
    def timeout(*a, **k):
        raise mf.subprocess.TimeoutExpired("llama-bench", 1)
    monkeypatch.setattr(mf.subprocess, "run", timeout)
    assert mf.bench(tmp_path / "m.gguf", cfg)["status"] == "failed"
    class P:
        returncode = 0
        stdout = '[{"n_gen": 64, "avg_ts": null}, null]'
    monkeypatch.setattr(mf.subprocess, "run", lambda *a, **k: P())
    assert mf.bench(tmp_path / "m.gguf", cfg)["status"] == "failed"
