"""Tests for scripts/delegate/server.py. No network, agy, GPU or quota is used."""
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent


def load():
    spec = importlib.util.spec_from_file_location("delegate_server", REPO / "scripts/delegate/server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


d = load()

AGY_ONLY = {"default": "code", "tiers": {
    "light": ["gemini-3.8-flash-low", "gpt-oss-120b-medium"],
    "code": ["gemini-3.8-flash-medium"], "hard": ["claude-opus-5-5-high"]}}


@pytest.fixture(autouse=True)
def routing(tmp_path, monkeypatch):
    """Tests own the routing file, and no test reaches a real local model."""
    f = tmp_path / "routing.json"
    f.write_text(json.dumps(AGY_ONLY))
    monkeypatch.setattr(d, "ROUTING_FILE", f)
    monkeypatch.setenv("ASK_LOCAL_LOG", str(tmp_path / "ask_local.jsonl"))

    def no_network(prompt):
        raise AssertionError("real local backend called")
    monkeypatch.setattr(d, "_heretic_raw", no_network)
    monkeypatch.setattr(d, "run_ask_local", no_network)
    return f


@pytest.fixture(autouse=True)
def pace_state(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "PACE_PATH", tmp_path / "agy-pace.json")
    for name in ("OFF", "MAX_WAIT_S", "PER_HOUR", "MAX_HOPS"):
        monkeypatch.delenv(f"AGY_PACE_{name}", raising=False)
    monkeypatch.setenv("AGY_PACE_MIN_GAP_S", "0")


@pytest.fixture
def pace(tmp_path, monkeypatch):
    now = 1700000000
    sleeps = []
    calls = []

    def sleep(seconds):
        nonlocal now
        sleeps.append(seconds)
        now += seconds

    def run(ask=None, **kwargs):
        def fake(prompt, **options):
            calls.append(options["model"])
            return ask() if ask else {"ok": True}

        return d.run_agy("hi", cwd=str(tmp_path), ask=fake, **kwargs)

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(d, "_pace_sleep", sleep)
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "delegate.jsonl")
    monkeypatch.delenv("AGY_PACE_MIN_GAP_S")
    return run, calls, sleeps


def test_a_worktree_counts_agy_starts_in_the_main_checkout(tmp_path):
    main, tree, apart, plain = (tmp_path / n for n in ("main", "tree", "apart", "plain"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "DELEGATE_"))}
    for args in (["init", "-q", str(main)],
                 ["-C", str(main), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null",
                  "commit", "-q", "--allow-empty", "-m", "x"],
                 ["-C", str(main), "worktree", "add", "-q", str(tree)],
                 ["init", "-q", "--separate-git-dir", str(tmp_path / "elsewhere"), str(apart)]):
        subprocess.run(["git", *args], check=True, env=env)
    # The real server, loaded from each place: what counts is the path it ends up using.
    # apart: its git folder says nothing about where the checkout is. plain: git can't answer.
    show = "import runpy, sys; print(runpy.run_path(sys.argv[1])['PACE_PATH'])"
    for repo, home in ((main, main), (tree, main), (apart, apart), (plain, plain)):
        shutil.copytree(REPO / "scripts", repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        run = subprocess.run([sys.executable, "-c", show, str(repo / "scripts/delegate/server.py")],
                             capture_output=True, text=True, env=env)
        assert run.stdout.strip() == str(home / "state" / "agy-pace.json"), (repo.name, run.stderr)


def test_pace_waits_then_runs(pace):
    run, calls, sleeps = pace
    assert run()["ok"]
    assert run()["ok"]
    assert sleeps == [60]
    assert len(calls) == 2


def test_pace_rejects_gap_beyond_wait_budget(pace, monkeypatch):
    run, calls, sleeps = pace
    assert run()["ok"]
    monkeypatch.setenv("AGY_PACE_MAX_WAIT_S", "59")
    out = run()
    assert re.fullmatch(r"[0-9a-f]{12}", out.pop("call_id"))
    assert out == {"ok": False, "error": "agy_paced", "retry_after": 60,
                   "reason": "agy minimum start gap exceeds remaining wait budget",
                   "hint": "use ask_codex, or retry after retry_after"}
    assert len(calls) == 1
    assert sleeps == []
    assert json.loads(d.LOG_PATH.read_text().splitlines()[-1])["error"] == "agy_paced"


def test_pace_hourly_cap(pace, monkeypatch):
    run, calls, sleeps = pace
    monkeypatch.setenv("AGY_PACE_PER_HOUR", "2")
    assert run()["ok"]
    assert run()["ok"]
    out = run()
    assert out["error"] == "agy_paced"
    assert out["retry_after"] == 3540
    assert len(calls) == 2
    assert sleeps == [60]
    d._pace_sleep(3540)
    assert run()["ok"]


def test_pace_limits_quota_hops(pace, routing):
    run, calls, sleeps = pace
    routing.write_text(json.dumps({"default": "code", "tiers": {"code": ["one", "two", "three"]}}))

    def exhausted():
        return {"ok": False, "error": "status ERROR", "response": "Resource exhausted. Resets in 1h"}

    out = run(ask=exhausted)
    assert out["error"] == "agy_paced"
    assert "hop limit" in out["reason"]
    assert calls == ["one", "two"]
    assert sleeps == [60]


@pytest.mark.parametrize("field, message", [
    ("detail", "UNAVAILABLE (code 503): No capacity available for model"),
    ("error", "unAVAILABLE"),
    ("detail", "CoDe 503"),
    ("error", "NO CAPACITY AVAILABLE"),
    ("detail", "High Traffic"),
])
def test_capacity_falls_through_without_writing_quota(pace, field, message):
    run, calls, _ = pace

    def ask():
        if len(calls) == 1:
            return {"ok": False, "error": "status ERROR", field: message}
        return {"ok": True, "response": "answer"}

    out = run(task="light", ask=ask)
    assert out["ok"] and out["response"] == "answer"
    assert calls == AGY_ONLY["tiers"]["light"]
    assert out["skipped"] == [{"model": calls[0], "reason": "no capacity"}]
    assert not d.QUOTA_PATH.exists()


def test_explicit_model_returns_capacity_result(pace):
    run, calls, _ = pace
    failure = {"ok": False, "error": "status ERROR", "detail": "No capacity available"}
    out = run(model="one", ask=lambda: failure)
    assert re.fullmatch(r"[0-9a-f]{12}", out.pop("call_id"))
    assert out == {**failure, "model": "one", "hint": d._STATUS_ERROR_HINT}
    assert calls == ["one"]
    assert not d.QUOTA_PATH.exists()


def test_capacity_counts_as_a_hop(pace, routing):
    run, calls, sleeps = pace
    routing.write_text(json.dumps({"default": "code", "tiers": {"code": ["one", "two", "three"]}}))
    out = run(ask=lambda: {"ok": False, "error": "status ERROR", "detail": "High traffic"})
    assert out["error"] == "agy_paced"
    assert "hop limit" in out["reason"]
    assert calls == ["one", "two"]
    assert sleeps == [60]
    assert not d.QUOTA_PATH.exists()


def test_all_models_skipped_for_capacity(pace):
    run, calls, _ = pace
    out = run(task="light", ask=lambda: {"ok": False, "error": "code 503"})
    assert out["error"] == "all models in tier light exhausted"
    assert out["skipped"] == [{"model": model, "reason": "no capacity"} for model in calls]
    assert calls == AGY_ONLY["tiers"]["light"]


def test_success_with_capacity_text_keeps_result(pace):
    run, calls, _ = pace
    out = run(task="light", ask=lambda: {"ok": True, "detail": "No capacity available"})
    assert out["ok"] and "skipped" not in out
    assert calls == AGY_ONLY["tiers"]["light"][:1]


def test_pace_does_not_count_light_local_answer(pace, routing):
    run, calls, _ = pace
    routing.write_text(json.dumps({"default": "light", "tiers": {"light": ["local:heretic", "agy"]}}))
    assert run(local={"local:heretic": lambda _: {"ok": True, "response": "local"}})["ok"]
    assert calls == []
    assert d._agy_pace_status()["starts_last_hour"] == 0


def test_pace_serializes_concurrent_starts(pace, monkeypatch):
    run, _, sleeps = pace
    monkeypatch.setenv("AGY_PACE_MAX_WAIT_S", "0")
    ready = Barrier(2)

    def caller():
        ready.wait(timeout=5)
        return run()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (pool.submit(caller) for _ in range(2))
        results = [first.result(timeout=5), second.result(timeout=5)]

    assert sorted(out["ok"] for out in results) == [False, True]
    assert next(out for out in results if not out["ok"])["retry_after"] == 60
    assert d._agy_pace_status()["starts_last_hour"] == 1
    assert sleeps == []


def test_pace_escape_hatch(pace, routing, monkeypatch):
    run, calls, sleeps = pace
    assert run()["ok"]
    routing.write_text(json.dumps({"default": "code", "tiers": {"code": ["one", "two"]}}))
    monkeypatch.setenv("AGY_PACE_OFF", "1")
    monkeypatch.setenv("AGY_PACE_PER_HOUR", "1")
    monkeypatch.setenv("AGY_PACE_MAX_WAIT_S", "0")
    monkeypatch.setenv("AGY_PACE_MAX_HOPS", "0")

    def fake():
        if calls[-1] == "one":
            return {"ok": False, "error": "status ERROR", "response": "Resource exhausted"}
        return {"ok": True}

    assert run(ask=fake)["ok"]
    assert calls[-2:] == ["one", "two"]
    assert sleeps == []
    assert d._agy_pace_status() == {"starts_last_hour": 1, "per_hour": 1, "next_start_ok_in": 0}


def test_status_shows_agy_pace(pace, monkeypatch):
    monkeypatch.setattr(d, "local_chat", lambda: SimpleNamespace(LLAMA_URL="http://localhost"))

    def offline(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(d.urllib.request, "urlopen", offline)
    run, _, _ = pace
    assert run()["ok"]
    assert d.status()["agy_pace"] == {"starts_last_hour": 1, "per_hour": 12, "next_start_ok_in": 60}


def test_pace_does_not_count_unavailable_jail(pace, tmp_path, monkeypatch):
    monkeypatch.setattr(d.ask_agy.shutil, "which", lambda *args, **kwargs: "/fake/agy")
    monkeypatch.setattr(d.ask_agy, "_sync_policy", lambda: None)
    monkeypatch.setattr(d.ask_agy, "jailed", lambda *args: None)
    out = d.run_agy("hi", cwd=str(tmp_path))
    assert out["error"] == "agy_jail_unavailable"
    assert d._agy_pace_status()["starts_last_hour"] == 0


def test_roots_file_and_env(tmp_path):
    f = tmp_path / "lo.txt"
    f.write_text("# comment\n/opt/secret   # trailing\n\n")
    roots = d.local_only_roots(f, env=f"{tmp_path}/a:")
    assert roots == [Path("/opt/secret").resolve(), (tmp_path / "a").resolve()]


def test_block_on_cwd_and_children(tmp_path):
    roots = [tmp_path / "priv"]
    assert d.local_only_block(str(tmp_path / "priv"), roots=roots)
    assert d.local_only_block(str(tmp_path / "priv/sub"), roots=roots)
    assert d.local_only_block(str(tmp_path / "private2"), roots=roots) is None


def test_block_on_path_in_prompt(tmp_path):
    roots = [tmp_path / "priv"]
    prompt = f"summarize `{tmp_path}/priv/fig1.step`, please"
    assert d.local_only_block(str(tmp_path), prompt, roots=roots) == str(roots[0])
    assert d.local_only_block(str(tmp_path), f"read {tmp_path}/pub/x", roots=roots) is None
    assert d.local_only_block(str(tmp_path), f"what is in {tmp_path}/priv?", roots=roots)
    assert d.local_only_block(str(tmp_path), f"look at {tmp_path}/priv.", roots=roots)


@pytest.mark.parametrize("prompt,refused", [
    ("summarize priv/fig1.step, please", True),
    ("summarize `./priv/fig1.step`", True),
    ("look in priv/", True),
    ("see (priv/fig1.step:12).", True),
    ("file=priv/fig1.step", True),
    ("read ../job/priv/fig1.step", True),
    ("what does link.step hold?", True),  # a bare name, and a link into the private folder
    ("see **priv/fig1.step**", True),
    ("see _priv/fig1.step_ and ~~priv/fig1.step:12~~", True),
    ("#priv/fig1.step", True),
    ("read priv/notes.md~ and priv/x", True),  # an editor backup: the mark is part of the name
    ("read priv/odd_.", True),
    ("see _priv/fig1.step", False),  # another folder, whose name starts with _
    ("and so on...priv/fig1.step", False),  # glued to a word: not a path anyone wrote
    ("...priv/fig1.step", True),
    ("see:priv/fig1.step:12", True),
    ("**link.step**", True),
    ("keep the **priv** folder out of it", False),
    ("keep the priv folder out of it", False),  # an ordinary word that is also a folder
    ("read pub/x.txt", False),
    ("read priv/nothing-here.txt", False),
    ("x" * 5000 + "/y", False),
])
def test_block_on_relative_path_in_prompt(tmp_path, prompt, refused):
    job = tmp_path / "job"
    (job / "priv").mkdir(parents=True)
    for name in ("fig1.step", "notes.md~", "odd_"):
        (job / "priv" / name).write_text("x")
    (job / "pub").mkdir()
    (job / "pub/x.txt").write_text("x")
    (job / "link.step").symlink_to(job / "priv/fig1.step")
    assert bool(d.local_only_block(str(job), prompt, roots=[job / "priv"])) is refused


def test_block_on_marked_absolute_path(tmp_path):
    roots = [tmp_path / "priv"]
    assert d.local_only_block(str(tmp_path), f"look in **{tmp_path}/priv**", roots=roots)


def test_refusal_says_how_to_get_a_brief_through(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "local_only_roots", lambda: [tmp_path])
    assert "take its path out" in d._refused(str(tmp_path), "hi")["detail"]


def test_agy_refuses_local_only_without_calling(tmp_path, monkeypatch):
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", str(tmp_path))
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    called = []
    out = d.run_agy("hi", cwd=str(tmp_path), ask=lambda *a, **k: called.append(1))
    assert out["error"] == "local_only" and not called


def test_agy_passes_model_and_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    seen = {}

    def fake(prompt, **kw):
        seen.update(kw)
        return {"ok": False, "response": "", "tool_errors": [], "denied": [], "error": "status ERROR"}

    out = d.run_agy("hi", cwd=str(tmp_path), model=d.AGY_MODEL, ask=fake)
    assert seen["model"] == d.AGY_MODEL and seen["cwd"] == str(tmp_path)
    assert out["ok"] is False and "quota" in out["hint"] and "response" not in out
    rec = json.loads((tmp_path / "log.jsonl").read_text())
    assert rec["backend"] == "agy" and rec["ok"] is False and "hi" not in json.dumps(rec)
    assert re.fullmatch(r"[0-9a-f]{12}", out["call_id"])
    assert rec["call_id"] == out["call_id"]


def test_delegate_verdict(tmp_path, monkeypatch):
    path = tmp_path / "state" / "verdicts.jsonl"
    monkeypatch.setenv("DELEGATE_VERDICT_LOG", str(path))
    server = load()
    call_id = "012345abcdef"
    for bad in ("short", call_id.upper(), call_id + "\n", "g" * 12):
        assert server.delegate_verdict(bad, True) == {"ok": False, "error": "bad call_id"}
    assert not path.exists()
    for passed, check in ((True, "pytest tests/x.py"), (False, "x" * 201)):
        assert server.delegate_verdict(call_id, passed, check) == {"ok": True, "call_id": call_id}
    first, second = map(json.loads, path.read_text().splitlines())
    assert first.pop("ts") > 0 and second.pop("ts") > 0
    assert first == {"call_id": call_id, "passed": True, "check": "pytest tests/x.py"}
    assert second == {"call_id": call_id, "passed": False, "check": "x" * 200}


def test_delegate_verdict_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("DELEGATE_VERDICT_LOG", "")
    monkeypatch.chdir(tmp_path)
    before = set(tmp_path.iterdir())
    server = load()
    assert server.VERDICT_LOG_PATH is None
    assert server.delegate_verdict("012345abcdef", True)["ok"]
    assert set(tmp_path.iterdir()) == before


def test_openai_not_configured(monkeypatch):
    monkeypatch.delenv(d.OPENAI_KEY_ENV, raising=False)
    assert d.run_openai("hi", model="m")["error"] == "not_configured"


def test_openai_success(tmp_path, monkeypatch):
    monkeypatch.setenv(d.OPENAI_KEY_ENV, "k")
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    monkeypatch.setattr(d, "LOG_PATH", None)
    sent = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        sent["auth"] = req.headers["Authorization"]
        sent["body"] = json.loads(req.data)
        return Resp(json.dumps({"choices": [{"message": {"content": " yes "}}]}).encode())

    out = d.run_openai("hi", system="s", model="m", cwd=str(tmp_path), opener=opener)
    assert re.fullmatch(r"[0-9a-f]{12}", out.pop("call_id"))
    assert out == {"ok": True, "text": "yes", "usage": None, "model": "m"}
    assert sent["auth"] == "Bearer k" and sent["body"]["messages"][0]["role"] == "system"


def test_local_chat_loaded_lazily():
    assert d._local_chat is None


def test_tier_walk_order(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    calls = []

    def fake(prompt, **kw):
        m = kw.get("model")
        calls.append(m)
        if m == "gemini-3.8-flash-low":
            return {"ok": False, "error": "status ERROR", "response": "quota exhausted"}
        return {"ok": True, "response": "done"}

    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=fake)
    assert calls == ["gemini-3.8-flash-low", "gpt-oss-120b-medium"]
    assert out["ok"] is True
    assert out["model"] == "gpt-oss-120b-medium"
    assert out["skipped"] == [{"model": "gemini-3.8-flash-low", "reason": "quota exhausted"}]


def test_skips_model_marked_exhausted(tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    quota_file.write_text(json.dumps({"gemini-3.8-flash-low": time.time() + 3600}))
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    calls = []

    def fake(prompt, **kw):
        calls.append(kw.get("model"))
        return {"ok": True, "response": "done"}

    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=fake)
    assert calls == ["gpt-oss-120b-medium"]
    assert out["ok"] is True
    assert out["model"] == "gpt-oss-120b-medium"
    assert len(out["skipped"]) == 1
    assert out["skipped"][0]["model"] == "gemini-3.8-flash-low"
    assert "exhausted until" in out["skipped"][0]["reason"]


def test_exhaustion_recorded_with_parsed_reset_time(tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    now = 1700000000.0
    monkeypatch.setattr(time, "time", lambda: now)

    def fake(prompt, **kw):
        m = kw.get("model")
        if m == "gemini-3.8-flash-low":
            return {"ok": False, "error": "status ERROR", "response": "Resource exhausted. Resets in 2h30m15s"}
        return {"ok": True, "response": "done"}

    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=fake)
    assert out["ok"] is True
    quota = json.loads(quota_file.read_text())
    # 2h (7200) + 30m (1800) + 15s (15) = 9015
    assert quota["gemini-3.8-flash-low"] == now + 9015


def test_explicit_model_bypasses_tiers(tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    quota_file.write_text(json.dumps({"custom-model": time.time() + 3600}))
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    calls = []

    def fake(prompt, **kw):
        calls.append(kw.get("model"))
        return {"ok": True, "response": "done"}

    out = d.run_agy("hi", model="custom-model", task="light", cwd=str(tmp_path), ask=fake)
    assert calls == ["custom-model"]
    assert out["ok"] is True
    assert out["model"] == "custom-model"
    assert "skipped" not in out


def test_all_exhausted_error(tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)

    def fake(prompt, **kw):
        return {"ok": False, "error": "status ERROR", "response": "quota exhausted"}

    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=fake)
    assert out["ok"] is False
    assert out["error"] == "all models in tier light exhausted"
    assert len(out["skipped"]) == 2
    assert "hint" in out


def test_status_reports_the_commit_the_server_loaded():
    # Sessions check a reconnect picked up a fix by comparing this to the merge commit.
    want = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    branch = subprocess.run(["git", "-C", str(REPO), "branch", "--show-current"],
                            capture_output=True, text=True).stdout.strip() or None
    assert want and d.status()["server_commit"] == want
    assert d.status()["server_branch"] == branch


def test_an_inherited_git_dir_cant_make_status_name_another_checkout(tmp_path, monkeypatch):
    # Codex review 11-30: GIT_DIR set by a caller made git answer for the main checkout.
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", "-b", "elsewhere", str(other)], check=True)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert d._git_at_load("rev-parse", "--show-toplevel") == str(REPO.resolve())


def test_status_shows_agy_models(tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    now = 1700000000.0
    monkeypatch.setattr(time, "time", lambda: now)
    quota_file.write_text(json.dumps({"gemini-3.8-flash-low": now + 3600}))
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)

    st = d.status()
    assert "agy_models" in st
    assert "tiers" in st["agy_models"]
    assert "exhausted" in st["agy_models"]
    assert st["agy_models"]["tiers"]["light"] == "gpt-oss-120b-medium"
    assert "gemini-3.8-flash-low" in st["agy_models"]["exhausted"]


# ── light tier: free local models first ──────────────────────────────────────

def with_locals(routing, monkeypatch, tmp_path):
    cfg = json.loads(routing.read_text())
    cfg["tiers"]["light"] = ["local:heretic", "local:ask_local"] + cfg["tiers"]["light"]
    routing.write_text(json.dumps(cfg))
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    monkeypatch.setattr(d, "LOG_PATH", None)
    calls = []

    def agy(prompt, **kw):
        calls.append(kw["model"])
        return {"ok": True, "response": "agy"}
    return calls, agy


def locals_(heretic, ask_local):
    return {"local:heretic": lambda p: heretic, "local:ask_local": lambda p: ask_local}


def test_light_tries_heretic_first(routing, monkeypatch, tmp_path):
    calls, agy = with_locals(routing, monkeypatch, tmp_path)
    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=agy,
                    local=locals_({"ok": True, "text": " yes "}, {"text": "no"}))
    assert re.fullmatch(r"[0-9a-f]{12}", out.pop("call_id"))
    assert out == {"ok": True, "response": "yes", "model": "local:heretic"} and not calls


@pytest.mark.parametrize("prompt,edits", [("summarize /opt/proj/x.py", False), ("hi", True)])
def test_light_skips_locals_for_files_and_edits(routing, monkeypatch, tmp_path, prompt, edits):
    calls, agy = with_locals(routing, monkeypatch, tmp_path)
    out = d.run_agy(prompt, task="light", cwd=str(tmp_path), ask=agy, edits=edits,
                    local=locals_({"ok": True, "text": "x"}, {"text": "x"}))
    assert calls == ["gemini-3.8-flash-low"] and out["model"] == "gemini-3.8-flash-low"
    assert [s["model"] for s in out["skipped"]] == ["local:heretic", "local:ask_local"]
    assert all(s["reason"] == d._LOCAL_CANNOT for s in out["skipped"])


def test_light_skips_locals_for_a_bare_file_name(routing, monkeypatch, tmp_path):
    """The local models can't open files, so their answer about one would be made up."""
    (tmp_path / "NOTES.md").write_text("x")
    calls, agy = with_locals(routing, monkeypatch, tmp_path)
    both = locals_({"ok": True, "text": "x"}, {"text": "x"})
    d.run_agy("summarize NOTES.md", task="light", cwd=str(tmp_path), ask=agy, local=both)
    assert calls == ["gemini-3.8-flash-low"]
    d.run_agy("what is a NOTES.txt file for?", task="light", cwd=str(tmp_path), ask=agy, local=both)
    assert calls == ["gemini-3.8-flash-low"]


def test_light_falls_through_failed_locals(routing, monkeypatch, tmp_path):
    calls, agy = with_locals(routing, monkeypatch, tmp_path)
    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=agy,
                    local=locals_({"ok": False, "error": "heretic unreachable"}, {"text": "ok"}))
    assert out["model"] == "local:ask_local" and not calls
    assert out["skipped"] == [{"model": "local:heretic", "reason": "heretic unreachable"}]
    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=agy,
                    local=locals_({"ok": True, "text": "  "}, {"error": "ollama_unreachable"}))
    assert calls == ["gemini-3.8-flash-low"] and out["response"] == "agy"
    assert out["skipped"][0]["reason"] == "empty response"


def test_local_only_runs_locals_never_agy(routing, monkeypatch, tmp_path):
    calls, agy = with_locals(routing, monkeypatch, tmp_path)
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", str(tmp_path))
    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=agy,
                    local=locals_({"ok": True, "text": "private"}, {}))
    assert out["model"] == "local:heretic" and not calls
    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=agy,
                    local=locals_({"ok": False, "error": "down"}, {"error": "down"}))
    assert out["error"] == "local_only" and not calls
    assert d.run_agy("hi", task="code", cwd=str(tmp_path), ask=agy)["error"] == "local_only"
    assert not calls


def test_is_exhausted_cases():
    assert d._is_exhausted({"ok": False, "error": "status ERROR", "detail": "RESOURCE_EXHAUSTED (code 429)"}) is True
    assert d._is_exhausted({"ok": False, "error": "status ERROR", "detail": "Individual quota reached. Resets in 2h"}) is True
    assert d._is_exhausted({"ok": False, "error": "status ERROR", "response": "", "usage": {"total_tokens": 0}}) is True
    assert d._is_exhausted({"ok": False, "error": "status ERROR", "response": "", "usage": {"total_tokens": 15}}) is False
    assert d._is_exhausted({"ok": True, "response": "quota"}) is False
    # 11-29 spore: Sonnet-in-agy hit "Third-party quota" after 26 edits (tokens > 0) and wasn't marked
    tp = "Third-party quota reached. Please switch to Gemini models or upgrade your subscription. Resets in 3h48m13s."
    assert d._is_exhausted({"ok": False, "error": "status ERROR", "detail": tp, "usage": {"total_tokens": 9000}}) is True
    # only agy's own failure status counts; a tool's text that mentions it does not
    assert d._is_exhausted({"ok": False, "error": "a tool call failed (deny rule or tool error)", "detail": tp}) is False
    # An expired login is not quota, even as a zero-token status ERROR (2026-11-29).
    assert d._is_exhausted({"ok": False, "error": "status ERROR", "detail": "authentication failed or timed out",
                            "usage": {"total_tokens": 0}}) is False


def test_auth_failure_sets_no_skip_and_says_log_in(monkeypatch, tmp_path):
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    calls = []

    def fake(prompt, **kw):
        calls.append(kw["model"])
        return {"ok": False, "response": "", "tool_errors": [], "denied": [], "error": "status ERROR",
                "detail": "authentication failed or timed out", "usage": {"total_tokens": 0}}

    out = d.run_agy("hi", task="code", cwd=str(tmp_path), ask=fake)
    assert out["error"] == "agy_login_expired" and "just agy-login" in out["hint"]
    assert len(calls) == 1                      # no fallback: every model shares the login
    assert d.read_quota() == {}                 # and no hour-long skip of any model


def test_exhaustion_individual_quota_with_detail_records_7200s(tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    now = 1700000000.0
    monkeypatch.setattr(time, "time", lambda: now)

    def fake(prompt, **kw):
        m = kw.get("model")
        if m == "gemini-3.8-flash-low":
            return {"ok": False, "error": "status ERROR", "detail": "Individual quota reached. Resets in 2h0m0s", "response": ""}
        return {"ok": True, "response": "done"}

    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=fake)
    assert out["ok"] is True
    quota = json.loads(quota_file.read_text())
    assert quota["gemini-3.8-flash-low"] == now + 7200


def test_log_records_tools_counts_when_present(tmp_path, monkeypatch):
    log_file = tmp_path / "log.jsonl"
    monkeypatch.setattr(d, "LOG_PATH", log_file)
    d._log("agy", "gemini-3.8-flash-low", time.time() - 1,
           {"ok": True, "response": "done", "tools": {"run_command": 2, "mcp:jcodemunch": 1}})
    lines = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert len(lines) == 1
    assert lines[0]["tools"] == {"run_command": 2, "mcp:jcodemunch": 1}
    assert lines[0]["project"] == os.path.basename(os.getcwd())


def test_log_records_project_from_callers(tmp_path, monkeypatch):
    log_file = tmp_path / "log.jsonl"
    monkeypatch.setattr(d, "LOG_PATH", log_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")

    custom_cwd = tmp_path / "sample_project"
    custom_cwd.mkdir()

    # 1. Direct _log with cwd
    d._log("test_backend", "m", time.time() - 1, {"ok": True}, cwd=str(custom_cwd))

    # 2. run_agy passing cwd
    d.run_agy("hi", cwd=str(custom_cwd), model="gemini-3.8-flash-low",
              ask=lambda *a, **k: {"ok": True, "response": "ok"})

    # 3. run_heretic passing cwd
    monkeypatch.setattr(d, "_heretic_raw", lambda *a, **k: {"ok": True, "text": "heretic ok"})
    d.run_heretic("hi", cwd=str(custom_cwd))

    # 4. run_openai passing cwd
    monkeypatch.setenv(d.OPENAI_KEY_ENV, "k")
    monkeypatch.setattr(d, "OPENAI_MODEL", "m")

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    d.run_openai("hi", model="m", cwd=str(custom_cwd),
                 opener=lambda req, timeout: Resp(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()))

    lines = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert len(lines) == 4
    for line in lines:
        assert line["project"] == "sample_project"


def test_agy_log_copy_and_pruning(tmp_path, monkeypatch):
    src_dir = tmp_path / "src_logs"
    src_dir.mkdir()
    dest_dir = tmp_path / "dest_logs"
    dest_dir.mkdir()
    monkeypatch.setenv("DELEGATE_AGY_LOG_SRC", str(src_dir))
    monkeypatch.setenv("DELEGATE_AGY_LOG_DIR", str(dest_dir))
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)

    # Pre-populate dest_dir with 52 logs to test pruning to 50
    for i in range(52):
        old_log = dest_dir / f"20261025-0000{i:02d}-old.log"
        old_log.write_text(f"old log {i}")
        t = 1000.0 + i
        os.utime(old_log, (t, t))

    assert len(list(dest_dir.glob("*.log"))) == 52

    t0 = time.time()
    old_src = src_dir / "cli-20261025_000000.log"
    old_src.write_text("before call")
    os.utime(old_src, (t0 - 100, t0 - 100))

    src_log1 = src_dir / "cli-20261026_120000.log"
    src_log1.write_text("first new")
    os.utime(src_log1, (t0 + 10, t0 + 10))

    src_log2 = src_dir / "cli-20261026_120001.log"
    src_log2.write_text("second newest")
    os.utime(src_log2, (t0 + 20, t0 + 20))

    def fake_fail(prompt, **kw):
        return {"ok": False, "error": "status ERROR", "response": ""}

    out = d.run_agy("hi", model="gemini-3.8-flash-low", cwd=str(tmp_path), ask=fake_fail)
    assert not out["ok"]
    assert "log" in out
    log_path = Path(out["log"])
    assert log_path.exists()
    assert log_path.read_text() == "second newest"

    # Verify pruned to 50
    dest_files = list(dest_dir.glob("*.log"))
    assert len(dest_files) == 50
    assert log_path in dest_files


def test_agy_log_copy_prefers_matching_conversation_id(tmp_path, monkeypatch):
    src_dir = tmp_path / "src_logs"
    src_dir.mkdir()
    dest_dir = tmp_path / "dest_logs"
    dest_dir.mkdir()
    monkeypatch.setenv("DELEGATE_AGY_LOG_SRC", str(src_dir))
    monkeypatch.setenv("DELEGATE_AGY_LOG_DIR", str(dest_dir))
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)

    t0 = time.time()
    src_log1 = src_dir / "cli-20261026_120000.log"
    src_log1.write_text("session 1 conv-aaa-111 content")
    os.utime(src_log1, (t0 + 10, t0 + 10))

    src_log2 = src_dir / "cli-20261026_120001.log"
    src_log2.write_text("session 2 conv-bbb-222 content")
    os.utime(src_log2, (t0 + 20, t0 + 20))

    # Match older candidate by conversation_id
    def fake_fail_matching(prompt, **kw):
        return {"ok": False, "error": "status ERROR", "response": "", "conversation_id": "conv-aaa-111"}

    out = d.run_agy("hi", model="gemini-3.8-flash-low", cwd=str(tmp_path), ask=fake_fail_matching)
    assert not out["ok"]
    assert "log" in out
    assert Path(out["log"]).read_text() == "session 1 conv-aaa-111 content"

    # Fall back to newest when conversation_id doesn't match
    def fake_fail_unmatched(prompt, **kw):
        return {"ok": False, "error": "status ERROR", "response": "", "conversation_id": "conv-unknown"}

    out2 = d.run_agy("hi", model="gemini-3.8-flash-low", cwd=str(tmp_path), ask=fake_fail_unmatched)
    assert not out2["ok"]
    assert "log" in out2
    assert Path(out2["log"]).read_text() == "session 2 conv-bbb-222 content"


def test_local_result_preserves_usage_and_hint():
    raw_ok = {"ok": True, "text": "answer", "usage": {"total_tokens": 42}, "hint": "useful hint"}
    res_ok = d._local_result("local:heretic", raw_ok)
    assert res_ok["ok"] is True
    assert res_ok["response"] == "answer"
    assert res_ok["usage"] == {"total_tokens": 42}
    assert res_ok["hint"] == "useful hint"

    raw_err = {"ok": False, "error": "failed", "detail": "more info", "usage": {"total_tokens": 5}, "hint": "boot it"}
    res_err = d._local_result("local:heretic", raw_err)
    assert res_err["ok"] is False
    assert res_err["error"] == "failed: more info"
    assert res_err["usage"] == {"total_tokens": 5}
    assert res_err["hint"] == "boot it"


def test_response_mentioning_quota_is_not_exhaustion():
    out = {"ok": False, "error": "a tool call failed", "response": "F2: quota was the cause",
           "usage": {"total_tokens": 900}}
    assert d._is_exhausted(out) is False


def test_quota_pools_opus_exhausted_skips_sonnet_same_and_next_call(routing, tmp_path, monkeypatch):
    cfg = {
        "default": "hard",
        "tiers": {
            "hard": ["claude-opus-5-5-high", "claude-sonnet-5-5-high", "gemini-3.8-flash-high"]
        },
        "quota_pools": [["claude-opus-5-5-high", "claude-sonnet-5-5-high"]]
    }
    routing.write_text(json.dumps(cfg))
    quota_file = tmp_path / "quota.json"
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    now = 1700000000.0
    monkeypatch.setattr(time, "time", lambda: now)

    calls = []

    def fake(prompt, **kw):
        m = kw.get("model")
        calls.append(m)
        if m == "claude-opus-5-5-high":
            return {"ok": False, "error": "status ERROR", "response": "Resource exhausted. Resets in 2h"}
        return {"ok": True, "response": "done from flash"}

    out1 = d.run_agy("hi", task="hard", cwd=str(tmp_path), ask=fake)
    assert calls == ["claude-opus-5-5-high", "gemini-3.8-flash-high"]
    assert out1["ok"] is True
    assert out1["model"] == "gemini-3.8-flash-high"
    skipped_models = [s["model"] for s in out1["skipped"]]
    assert skipped_models == ["claude-opus-5-5-high", "claude-sonnet-5-5-high"]
    assert out1["skipped"][0]["reason"] == "quota exhausted"
    assert "exhausted until" in out1["skipped"][1]["reason"]

    quota = json.loads(quota_file.read_text())
    assert quota["claude-opus-5-5-high"] == now + 7200
    assert quota["claude-sonnet-5-5-high"] == now + 7200

    calls.clear()
    out2 = d.run_agy("hi second time", task="hard", cwd=str(tmp_path), ask=fake)
    assert calls == ["gemini-3.8-flash-high"]
    assert out2["ok"] is True
    assert out2["model"] == "gemini-3.8-flash-high"
    assert [s["model"] for s in out2["skipped"]] == ["claude-opus-5-5-high", "claude-sonnet-5-5-high"]
    assert all("exhausted until" in s["reason"] for s in out2["skipped"])


def test_model_in_no_pool_behaves_as_before(routing, tmp_path, monkeypatch):
    cfg = {
        "default": "hard",
        "tiers": {
            "hard": ["gemini-4-argon-high", "claude-opus-5-5-high"]
        },
        "quota_pools": [["claude-opus-5-5-high", "claude-sonnet-5-5-high"]]
    }
    routing.write_text(json.dumps(cfg))
    quota_file = tmp_path / "quota.json"
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)

    calls = []

    def fake(prompt, **kw):
        m = kw.get("model")
        calls.append(m)
        if m == "gemini-4-argon-high":
            return {"ok": False, "error": "status ERROR", "response": "Resource exhausted. Resets in 1h"}
        return {"ok": True, "response": "done from opus"}

    out = d.run_agy("hi", task="hard", cwd=str(tmp_path), ask=fake)
    assert calls == ["gemini-4-argon-high", "claude-opus-5-5-high"]
    assert out["ok"] is True
    assert out["model"] == "claude-opus-5-5-high"
    quota = json.loads(quota_file.read_text())
    assert "gemini-4-argon-high" in quota
    assert "claude-opus-5-5-high" not in quota
    assert "claude-sonnet-5-5-high" not in quota


def test_missing_quota_pools_key_works(routing, tmp_path, monkeypatch):
    quota_file = tmp_path / "quota.json"
    monkeypatch.setattr(d, "QUOTA_PATH", quota_file)
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)

    r = d.load_routing()
    assert r.get("quota_pools") == []

    calls = []

    def fake(prompt, **kw):
        m = kw.get("model")
        calls.append(m)
        if m == "gemini-3.8-flash-low":
            return {"ok": False, "error": "status ERROR", "response": "Resource exhausted. Resets in 1h"}
        return {"ok": True, "response": "done"}

    out = d.run_agy("hi", task="light", cwd=str(tmp_path), ask=fake)
    assert calls == ["gemini-3.8-flash-low", "gpt-oss-120b-medium"]
    assert out["ok"] is True
    assert out["model"] == "gpt-oss-120b-medium"
    quota = json.loads(quota_file.read_text())
    assert "gemini-3.8-flash-low" in quota
    assert "gpt-oss-120b-medium" not in quota


# ── make_image extras ─────────────────────────────────────────────────────
def test_media_args_builds_flags_and_needs_absolute_ref():
    assert d.media_args() == []
    assert d.media_args(width=1344, height=768, seed=5, denoise=0.5) == [
        "--width", "1344", "--height", "768", "--seed", "5", "--denoise", "0.5"]
    assert d.media_args(ref_image="/x/a.png") == ["--ref", "/x/a.png"]
    assert "absolute" in d.media_args(ref_image="a.png")["error"]
    assert d.media_args(ref_image="/x/a.png", last_image="/x/b.png", frames=49) == [
        "--frames", "49", "--ref", "/x/a.png", "--last", "/x/b.png"]
    for bad in ("b.png", ""):
        assert "last_image" in d.media_args(ref_image="/x/a.png", last_image=bad)["error"]
    assert d.media_args(ref_image=["/x/a.png", "/x/b.png"], model="klein") == [
        "--model", "klein", "--ref", "/x/a.png", "--ref", "/x/b.png"]
    assert "absolute" in d.media_args(ref_image=["/x/a.png", "b.png"])["error"]


def test_run_media_passes_extras_before_prompt_and_returns_seed(monkeypatch, tmp_path):
    seen = {}

    class LC:
        OUTPUTS = tmp_path
        JOB_TIMEOUT = {"image": 9}

        @staticmethod
        def _run(cmd, timeout):
            seen["cmd"] = cmd
            return {"ok": True, "output": f"{tmp_path}/image_1.png\nimage: 50 s, seed 42"}

        @staticmethod
        def media_kind(p):
            return "image"
    monkeypatch.setattr(d, "local_chat", lambda: LC)
    monkeypatch.setattr(d, "_log", lambda *a, **k: None)
    out = d.run_media("image", "-dash prompt", extra=["--seed", "42"])
    assert out == {"ok": True, "files": [f"{tmp_path}/image_1.png"], "seed": 42}
    assert seen["cmd"][-4:] == ["--seed", "42", "--", "-dash prompt"]


# --- keep-alive: Claude Code aborts a call silent for 1800 s (mtw2, 2026-11-20) ---

class FakeCtx:
    """Stands in for FastMCP's Context: a progress token or none, and a report_progress log."""
    def __init__(self, token="tok", fail=False):
        self.calls, self.fail = [], fail
        meta = type("Meta", (), {"progressToken": token})() if token is not None else None
        self.request_context = type("RC", (), {"meta": meta})()

    async def report_progress(self, progress, total=None, message=None):
        if self.fail:
            raise RuntimeError("stream closed")
        self.calls.append((progress, message))


def test_clamp_timeout_only_without_progress():
    cap = d.CLIENT_IDLE_S - d.IDLE_MARGIN_S
    assert d.clamp_timeout(1800, pinging=True) == (1800, None)
    assert d.clamp_timeout(1800, pinging=False) == (cap, 1800)
    assert d.clamp_timeout(600, pinging=False) == (600, None)
    assert d.clamp_timeout(None, pinging=False) == (d.AGY_TIMEOUT, None)


def test_has_progress_token():
    assert d.has_progress_token(FakeCtx("t")) is True
    assert d.has_progress_token(FakeCtx(None)) is False
    assert d.has_progress_token(object()) is False


def test_keep_alive_pings_while_the_job_runs(monkeypatch):
    import asyncio
    monkeypatch.setattr(d, "PING_S", 0.05)
    ctx = FakeCtx()
    out = asyncio.run(d.keep_alive(ctx, True, lambda: (time.sleep(0.3), {"ok": True})[1]))
    assert out == {"ok": True}
    assert len(ctx.calls) >= 3 and ctx.calls[0][0] == 1


def test_keep_alive_no_token_no_pings(monkeypatch):
    import asyncio
    monkeypatch.setattr(d, "PING_S", 0.05)
    ctx = FakeCtx(None)
    assert asyncio.run(d.keep_alive(ctx, False, lambda: (time.sleep(0.2), 7)[1])) == 7
    assert ctx.calls == []


def test_keep_alive_failed_ping_keeps_the_result(monkeypatch):
    import asyncio
    monkeypatch.setattr(d, "PING_S", 0.05)
    out = asyncio.run(d.keep_alive(FakeCtx(fail=True), True, lambda: (time.sleep(0.2), "done")[1]))
    assert out == "done"


def test_keep_alive_job_error_propagates(monkeypatch):
    import asyncio
    monkeypatch.setattr(d, "PING_S", 0.05)

    def boom():
        time.sleep(0.1)
        raise ValueError("agy wrapper bug")
    with pytest.raises(ValueError):
        asyncio.run(d.keep_alive(FakeCtx(), True, boom))


def test_agy_tool_marks_clamp_and_missing_token():
    import asyncio
    seen = {}

    def run(prompt, cwd, model, timeout=None, edits=False, task=None):
        seen["timeout"] = timeout
        return {"ok": True}
    out = asyncio.run(d._agy_tool(FakeCtx(None), run, 1800, "p", "/tmp", None, edits=True, task="code"))
    assert seen["timeout"] == d.CLIENT_IDLE_S - d.IDLE_MARGIN_S
    assert out["no_progress_token"] is True
    assert out["timeout_clamped"] == {"asked": 1800, "used": seen["timeout"], "client_idle_s": d.CLIENT_IDLE_S}
    out = asyncio.run(d._agy_tool(FakeCtx("t"), run, 1800, "p", "/tmp", None))
    assert seen["timeout"] == 1800 and "timeout_clamped" not in out and "no_progress_token" not in out


def test_agy_tools_hide_ctx_from_the_schema():
    import asyncio
    tools = {t.name: t for t in asyncio.run(d.build_server().list_tools())}
    assert set(tools["delegate_verdict"].inputSchema["properties"]) == {"call_id", "passed", "check"}
    for name in ("ask_agy", "ask_agy_packet", "ask_codex"):
        props = tools[name].inputSchema["properties"]
        assert "ctx" not in props and "prompt" in props and "timeout" in props
    assert "branch" in tools["ask_codex"].inputSchema["properties"]


@pytest.mark.parametrize("task, timeout, review_default, expected", [
    ("review", None, 600, 600),
    ("review", 45, 600, 45),
    ("review", None, 2000, 1680),
    ("code", None, 600, 300),
])
def test_ask_agy_timeout_selection(monkeypatch, task, timeout, review_default, expected):
    import asyncio

    async def fake_tool(ctx, run, timeout, *args, **kwargs):
        return {"ok": True, "timeout": timeout}

    monkeypatch.setattr(d, "_agy_tool", fake_tool)
    monkeypatch.setattr(d, "AGY_TIMEOUT", 300)
    monkeypatch.setattr(d, "AGY_REVIEW_TIMEOUT", review_default)
    monkeypatch.setattr(d, "CLIENT_IDLE_S", 1800)
    out = asyncio.run(d.build_server().call_tool(
        "ask_agy", {"prompt": "review this", "task": task, "timeout": timeout}))
    assert json.loads(out[0].text)["timeout"] == expected


# --- ask_codex ---------------------------------------------------------------------------------

CODEX_OK = "\n".join(json.dumps(e) for e in [
    {"type": "thread.started", "thread_id": "t-1"},
    {"type": "error", "message": "Reconnecting... 1/5 (stream disconnected)"},
    {"type": "item.completed", "item": {"id": "i0", "type": "command_execution", "command": "ls"}},
    {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "first"}},
    {"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": " answer "}},
    {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 3}},
]) + "\nnot json\n"


class Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


@pytest.fixture
def codex(tmp_path, monkeypatch):
    """A codex that exists and is logged in, jailed as a plain prefix; calls recorded."""
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", "")
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    monkeypatch.setattr(d, "codex_bin", lambda: "/bin/codex")
    monkeypatch.setattr(d, "codex_logged_in", lambda: True)
    monkeypatch.setattr(d.ask_agy, "jailed", lambda cmd, cwd=None: ["JAIL", cwd, *cmd])
    calls = []

    def runner(result):
        def run(cmd, **kw):
            calls.append((cmd, kw))
            if isinstance(result, BaseException):
                raise result
            return result
        return run
    return calls, runner


def test_parse_codex_events_takes_last_message_and_usage():
    ev = d.parse_codex_events(CODEX_OK)
    assert ev["messages"][-1] == "answer" and ev["thread_id"] == "t-1"
    assert ev["usage"]["output_tokens"] == 3 and ev["commands"] == 1 and not ev["errors"]


def test_codex_thinks_at_high_effort_except_for_light_work(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(d, "codex_bin", lambda: "/bin/codex")
    monkeypatch.setattr(d, "codex_logged_in", lambda: True)
    monkeypatch.setattr(d, "read_quota", dict)
    monkeypatch.setattr(d, "_refused", lambda *a: None)
    monkeypatch.setattr(d.ask_agy, "jailed", lambda cmd, cwd: seen.append(cmd))  # None: stops before a launch
    for task, effort in ((None, "high"), ("review", "high"), ("light", None), ("code", "high")):
        assert d.run_codex("x", cwd=str(tmp_path), task=task)["error"] == "no jail"
        want = [] if effort is None else ["-c", f'model_reasoning_effort="{effort}"']
        assert [a for a in seen[-1] if a == "-c" or "effort" in a] == want
        assert seen[-1][-1] == "-"


def test_codex_cmd_read_only_by_default_prompt_on_stdin():
    cmd = d.codex_cmd("/bin/codex", "/w", None, False)
    assert cmd[:2] == ["/bin/codex", "exec"] and cmd[-1] == "-"
    assert cmd[cmd.index("--sandbox") + 1] == "read-only" and "--ephemeral" in cmd and "-m" not in cmd
    cmd = d.codex_cmd("/bin/codex", "/w", "gpt-x", True)
    assert cmd[cmd.index("--sandbox") + 1] == "workspace-write" and cmd[cmd.index("-m") + 1] == "gpt-x"


@pytest.mark.parametrize("edits,wrote,error", [(True, False, "missing_output"), (True, True, None),
                                               (False, False, None)])
def test_codex_edit_job_must_leave_the_file_it_was_asked_for(tmp_path, codex, edits, wrote, error):
    _, runner = codex
    if wrote:
        (tmp_path / "report.md").write_text("x")
    out = d.run_codex("Write your report to report.md.", cwd=str(tmp_path), edits=edits, run=runner(Proc(CODEX_OK)))
    assert out.get("error") == error and out["ok"] is (error is None)
    assert out["response"] == "answer"


def test_codex_success_runs_jailed_and_logs_no_content(tmp_path, codex):
    calls, runner = codex
    out = d.run_codex("secret prompt", cwd=str(tmp_path), run=runner(Proc(CODEX_OK)))
    assert out["ok"] and out["response"] == "answer" and out["usage"]["input_tokens"] == 10
    cmd, kw = calls[0]
    assert cmd[0] == "JAIL" and kw["input"].endswith("\n\nsecret prompt") and "secret prompt" not in cmd
    rec = json.loads((tmp_path / "log.jsonl").read_text())
    assert rec["backend"] == "codex" and rec["ok"] and "secret" not in json.dumps(rec)


@pytest.mark.parametrize("steps, error", [
    ([("check-ref-format --branch topic", "", "fatal: invalid branch", 128)], "bad_branch"),
    ([("check-ref-format --branch topic", "topic\n", "", 0),
      ("symbolic-ref --quiet HEAD", "refs/heads/topic\n", "", 0)], None),
    ([("check-ref-format --branch topic", "topic\n", "", 0),
      ("symbolic-ref --quiet HEAD", "refs/heads/main\n", "", 0),
      ("status --porcelain", " M work.txt\n", "", 0)], "dirty_worktree"),
    ([("check-ref-format --branch topic", "topic\n", "", 0),
      ("symbolic-ref --quiet HEAD", "refs/heads/main\n", "", 0),
      ("status --porcelain", "", "", 0),
      ("show-ref --verify --quiet refs/heads/topic", "", "", 0),
      ("switch topic", "", "", 0)], None),
    ([("check-ref-format --branch topic", "topic\n", "", 0),
      ("symbolic-ref --quiet HEAD", "", "", 1),
      ("status --porcelain", "", "", 0),
      ("show-ref --verify --quiet refs/heads/topic", "", "", 1),
      ("switch -c topic", "", "", 0)], None),
    ([("check-ref-format --branch topic", "topic\n", "", 0),
      ("symbolic-ref --quiet HEAD", "refs/heads/main\n", "", 0),
      ("status --porcelain", "", "", 0),
      ("show-ref --verify --quiet refs/heads/topic", "", "", 0),
      ("switch topic", "", "x" * 900 + "checked out elsewhere", 128)], "branch_failed"),
])
def test_codex_selects_branch_before_launch(tmp_path, codex, steps, error):
    calls, _ = codex
    git_steps = iter(steps)

    def run(cmd, **kwargs):
        calls.append(cmd)
        assert kwargs["cwd"] == str(tmp_path) and kwargs["timeout"] > 0
        if cmd[0] == "JAIL":
            assert not error
            return Proc(CODEX_OK)
        args, stdout, stderr, code = next(git_steps)
        assert cmd == ["git", *args.split()]
        return Proc(stdout, stderr, code)

    out = d.run_codex("hi", cwd=str(tmp_path), branch="topic", run=run)
    assert out["branch"] == "topic" and out["ok"] is (error is None)
    assert next(git_steps, None) is None
    assert len(calls) == len(steps) + (error is None)
    if error:
        assert out["error"] == error
        assert out["detail"] == (steps[-1][2] or steps[-1][1]).rstrip()[-800:]


@pytest.mark.parametrize("answer, expected", [
    ("I couldn't create `feat/repair-tasks`. The sandbox mounts `.git` read-only, and the "
     "escalation request failed before Git could run. Since you asked me to create the branch "
     "first, I left the working tree unchanged. No VMs were touched and no tests were run.",
     {".git read-only", "escalation failed"}),
    ("`bats tests/` — 366 tests, exit 1. All 59 practice tests passed. Other tests reported "
     "`uv` missing from `PATH`, PyYAML unavailable to the test Python, and "
     "`PermissionError: [Errno 1] Operation not permitted` when creating loopback sockets. "
     "The approval request for an unrestricted rerun failed.",
     {"tool missing from PATH", "operation not permitted", "approval failed"}),
    ("The final `bats tests/` run, using an existing PyYAML installation, recorded "
     "**326 passed, 45 failed, and 2 skipped**. The failures were 39 Anki tests with "
     "`uv` unavailable on `PATH` and six exam-paper tests blocked from opening localhost sockets. "
     "Approval requests to download dependencies and run the socket tests outside the sandbox "
     "were rejected.", {"tool missing from PATH", "socket access blocked", "approval failed"}),
    ("The full `bats tests/` run reported **187 passed, 185 failed, and 2 skipped**. "
     "I blocked Git-writing commands, including those used to create test fixtures. "
     "Missing `uv` and sandbox socket restrictions also affected the run.", {"Git writes blocked"}),
    ("Added the test; `pytest -q` passed: 12 passed.", set()),
])
def test_codex_reports_sandbox_blocks_from_answer(tmp_path, codex, answer, expected):
    _, runner = codex
    stdout = CODEX_OK.replace(json.dumps(" answer "), json.dumps(answer))
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(stdout)))
    assert out["ok"] and out["response"] == answer
    if expected:
        assert set(out["sandbox_blocked"]) == expected
        assert out["hint"] == ("Codex reported sandbox blocks; its test counts don't reflect "
                               "the real suite. Run the checks yourself.")
    else:
        assert "sandbox_blocked" not in out and "hint" not in out


def test_codex_reports_failed_command_sandbox_output(tmp_path, codex):
    _, runner = codex
    blocked = {"type": "item.completed", "item": {
        "type": "command_execution", "command": "touch .git/test", "exit_code": 1,
        "status": "failed", "aggregated_output": "touch: .git/test: Read-only file system"}}
    stdout = json.dumps(blocked) + "\n" + CODEX_OK
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(stdout)))
    assert out["ok"] and out["commands_run"] == 2
    assert out["sandbox_blocked"] == ["command permission denied"]


def test_codex_refuses_local_only_without_running(tmp_path, codex, monkeypatch):
    calls, runner = codex
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", str(tmp_path))
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(CODEX_OK)))
    assert out["error"] == "local_only" and not calls


def test_codex_refuses_without_jail(tmp_path, codex, monkeypatch):
    calls, runner = codex
    monkeypatch.setattr(d.ask_agy, "jailed", lambda cmd, cwd=None: None)
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(CODEX_OK)))
    assert out["error"] == "no jail" and not calls


@pytest.mark.parametrize("stdout,code", [("", 0), ('{"type": "renamed.event", "text": "x"}', 0),
                                         (CODEX_OK, 1)])
def test_codex_fails_closed_without_clean_answer(tmp_path, codex, stdout, code):
    calls, runner = codex
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(stdout, "boom", code)))
    assert out["ok"] is False and out["error"] and out["stderr"] == "boom"


def test_codex_usage_limit_marks_quota_and_skips_next(tmp_path, codex):
    calls, runner = codex
    limit = json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit."}})
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(limit, "", 1)))
    assert out["ok"] is False and "usage limit" in out["hint"]
    assert d.CODEX_QUOTA_KEY in d.read_quota()
    again = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(CODEX_OK)))
    assert again["error"] == "quota exhausted" and len(calls) == 1


def _local(y, mo, dd, h, mi):
    import datetime
    return datetime.datetime(y, mo, dd, h, mi).timestamp()


def test_codex_try_again_at_clock_time_is_the_reset():
    # 2026-11-29: limit hit 08:59 local, "try again at 10:10 AM"; the old code skipped 1 h.
    msg = "You've hit your usage limit. Upgrade to Pro ... or try again at 10:10 AM."
    assert d.reset_seconds(msg, _local(2026, 11, 29, 8, 59)) == 71 * 60
    assert d.reset_seconds(msg.replace("10:10 AM", "9:05 pm"), _local(2026, 11, 29, 8, 59)) \
        == (12 * 60 + 6) * 60


def test_codex_try_again_at_passed_time_means_tomorrow():
    msg = "try again at 8:00 AM"
    assert d.reset_seconds(msg, _local(2026, 11, 29, 9, 0)) == 23 * 3600


def test_codex_try_again_at_dated_weekly_reset():
    msg = "usage limit ... try again at Dec 2nd, 2026 9:00 PM."
    assert d.reset_seconds(msg, _local(2026, 11, 29, 9, 0)) == (3 * 24 + 12) * 3600


def test_codex_try_again_at_far_or_bad_falls_back_to_default():
    now = _local(2026, 11, 29, 9, 0)
    # 2026-12-26: the plan had fallen back to free, with a 30-day window; ask again daily, not hourly.
    assert d.reset_seconds("Upgrade to Plus to continue using Codex, or try again at Jan 23rd, 2027 8:53 PM.", now) == 86400
    assert d.reset_seconds("try again at Feb 31st, 2027 9:00 PM", now) == d.DEFAULT_QUOTA_SECONDS
    assert d.reset_seconds("Resets in 2h try again at 10:10 AM", now) == 7200


def test_codex_limit_with_clock_time_marks_until_then(tmp_path, codex, monkeypatch):
    calls, runner = codex
    now = _local(2026, 11, 29, 8, 59)
    monkeypatch.setattr(d.time, "time", lambda: now)
    limit = json.dumps({"type": "turn.failed",
                        "error": {"message": "You've hit your usage limit. try again at 10:10 AM."}})
    d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(limit, "", 1)))
    assert d.read_quota(now)[d.CODEX_QUOTA_KEY] == now + 71 * 60


def test_codex_timeout_and_missing_login(tmp_path, codex, monkeypatch):
    import subprocess
    calls, runner = codex
    out = d.run_codex("hi", cwd=str(tmp_path), timeout=5,
                      run=runner(subprocess.TimeoutExpired("codex", 5)))
    assert out["ok"] is False and "timeout" in out["error"]
    monkeypatch.setattr(d, "codex_logged_in", lambda: False)
    assert d.run_codex("hi", cwd=str(tmp_path))["error"] == "not_logged_in"


def test_codex_needs_a_finished_turn(tmp_path, codex):
    calls, runner = codex
    cut = "\n".join(l for l in CODEX_OK.splitlines() if "turn.completed" not in l)
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(Proc(cut)))
    assert out["ok"] is False and "Reconnecting" in out["error"]


def test_codex_bad_argument_and_deep_json_dont_escape(tmp_path, codex):
    calls, runner = codex
    out = d.run_codex("hi", cwd=str(tmp_path), run=runner(ValueError("embedded null byte")))
    assert out["ok"] is False and "null byte" in out["error"]
    deep = "[" * 100_000 + "]" * 100_000
    assert d.parse_codex_events(deep + "\n" + CODEX_OK)["messages"][-1] == "answer"


def test_codex_model_named_quota_is_not_a_usage_limit(tmp_path, codex):
    calls, runner = codex
    d.run_codex("hi", cwd=str(tmp_path), model="quota-test",
                run=runner(Proc("", "error: invalid model 'quota-test'", 2)))
    assert d.CODEX_QUOTA_KEY not in d.read_quota()


def test_codex_bin_must_be_named_codex(tmp_path, monkeypatch):
    wrapper = tmp_path / "codex-wrapper"
    wrapper.write_text("#!/bin/sh\n")
    wrapper.chmod(0o755)
    monkeypatch.setenv("CODEX_BIN", str(wrapper))
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert d.codex_bin() is None


def test_status_reports_codex(tmp_path, codex):
    s = d.status()["codex"]
    assert s["installed"] and s["logged_in"] and s["exhausted_until"] is None


def test_codex_tool_uses_its_own_lock(monkeypatch):
    import asyncio
    seen = {}

    async def fake_keep_alive(ctx, pinging, fn, *a, lock=None, label="agy", **kw):
        seen.update(lock=lock, label=label)
        return {"ok": True}
    monkeypatch.setattr(d, "keep_alive", fake_keep_alive)
    asyncio.run(d._agy_tool(FakeCtx(), d.run_codex, None, "hi", None, None,
                            lock=d._CODEX_LOCK, label="codex"))
    assert seen == {"lock": d._CODEX_LOCK, "label": "codex"} and d._CODEX_LOCK is not d._AGY_LOCK


# --- 11-29: task=review must read every file the brief names ---

REVIEW = {"default": "code", "tiers": {"review": ["gpt-oss-120b-medium"], "code": ["gemini-3.8-flash-medium"]}}


@pytest.fixture
def review_env(tmp_path, monkeypatch, routing):
    routing.write_text(json.dumps(REVIEW))
    monkeypatch.setattr(d, "QUOTA_PATH", tmp_path / "quota.json")
    monkeypatch.setattr(d, "LOCAL_ONLY_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(d, "LOG_PATH", None)
    monkeypatch.setattr(d, "_copy_agy_log", lambda *a, **k: None)
    diff, report = tmp_path / "task.diff", tmp_path / "report.md"
    diff.write_text("+x\n")
    report.write_text("done\n")
    return diff, report


def test_review_that_skips_a_named_file_fails(tmp_path, review_env):
    diff, report = review_env

    def fake(prompt, **kw):
        return {"ok": True, "response": "Critical: ci.yml missing", "read_paths": [str(report)]}

    out = d.run_agy(f"Review {diff} against {report}.", task="review", cwd=str(tmp_path), ask=fake)
    assert out["ok"] is False
    assert out["error"] == "review_skipped_files"
    assert out["unread"] == [str(diff)]
    assert out["response"]  # kept, so the caller can see what was claimed


def test_review_that_reads_every_named_file_passes(tmp_path, review_env):
    diff, report = review_env

    def fake(prompt, **kw):
        return {"ok": True, "response": "fine", "read_paths": [str(diff), str(report)]}

    out = d.run_agy(f"Review {diff} against {report}.", task="review", cwd=str(tmp_path), ask=fake)
    assert out["ok"] is True


def test_review_ignores_paths_that_are_not_files(tmp_path, review_env):
    def fake(prompt, **kw):
        return {"ok": True, "response": "fine"}

    out = d.run_agy(f"Review the change in {tmp_path} (see /no/such/file.md).", task="review",
                    cwd=str(tmp_path), ask=fake)
    assert out["ok"] is True


def test_code_task_is_not_checked_for_reads(tmp_path, review_env):
    diff, _ = review_env

    def fake(prompt, **kw):
        return {"ok": True, "response": "done"}

    out = d.run_agy(f"Fix {diff}.", task="code", cwd=str(tmp_path), ask=fake)
    assert out["ok"] is True


def test_review_unread_matches_home_and_absolute_forms(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    f = tmp_path / ".cache" / "sim" / "tasks.yml"
    f.parent.mkdir(parents=True)
    f.write_text("x")
    assert d.review_unread("Review ~/.cache/sim/tasks.yml.", str(tmp_path), [str(f)]) == []
    assert d.review_unread(f"Review {f}:", str(tmp_path), []) == [str(f)]
    assert d.review_unread(f"See {f}:42 and {f}:7:3.", str(tmp_path), []) == [str(f)]


def test_review_unread_ignores_the_tail_of_a_relative_path(tmp_path, monkeypatch):
    # "src/app.py" must not be read as "/app.py" (Codex review, 11-29)
    monkeypatch.setattr(d.os.path, "isfile", lambda p: True)
    assert d.review_unread("Review src/app.py now", str(tmp_path), []) == []


def test_cancelled_call_finishing_late_does_not_kill_server(monkeypatch):
    """2026-11-30: a cancelled ask_codex/ask_agy whose worker thread finished later made the SDK
    reply twice; its `assert not self._completed` took the whole server down."""
    import anyio
    from mcp import types
    from mcp.shared.memory import create_connected_server_and_client_session

    calls = []

    def slow_codex(prompt, cwd=None, model=None, edits=False, **kw):
        calls.append(prompt)
        if prompt == "slow":
            time.sleep(1.0)
        return {"ok": True, "response": prompt}

    monkeypatch.setattr(d, "run_codex", slow_codex)
    server = d.build_server()

    async def scenario():
        async with create_connected_server_and_client_session(server._mcp_server) as client:
            first = {}

            async def call_slow():
                try:
                    first["result"] = await client.call_tool("ask_codex", {"prompt": "slow"})
                except Exception as e:  # the cancelled call may surface as an error
                    first["error"] = e

            async with anyio.create_task_group() as tg:
                tg.start_soon(call_slow)
                await anyio.sleep(0.3)
                await client.send_notification(types.ClientNotification(types.CancelledNotification(
                    params=types.CancelledNotificationParams(requestId=1, reason="test"))))
            await anyio.sleep(1.5)  # the orphaned worker thread finishes in here
            with anyio.fail_after(10):
                after = await client.call_tool("ask_codex", {"prompt": "fast"})
            return after

    after = anyio.run(scenario)
    assert calls == ["slow", "fast"]
    assert not after.isError and "fast" in after.content[0].text



@pytest.mark.parametrize("task", ["review", "code", None])
def test_agy_tool_limit_review_only(tmp_path, monkeypatch, task):
    options = {}

    def fake(prompt, **kwargs):
        options.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(d, "AGY_REVIEW_MAX_STEPS", 7)
    out = d.run_agy("hi", cwd=str(tmp_path), model=d.AGY_MODEL, task=task, ask=fake)
    assert out["ok"] and options
    if task == "review":
        assert options["max_tool_steps"] == 7
    else:
        assert "max_tool_steps" not in options


def test_agy_review_step_cap_defaults_to_45():
    env = {k: v for k, v in os.environ.items() if k != "DELEGATE_AGY_REVIEW_MAX_STEPS"}
    code = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('s', sys.argv[1]); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); print(m.AGY_REVIEW_MAX_STEPS)")
    out = subprocess.run([sys.executable, "-c", code, d.__file__], env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "45", out.stderr


@pytest.mark.parametrize("task", ["light", "code", "hard", "review", None])
def test_agy_log_records_the_task(tmp_path, monkeypatch, task):
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    d.run_agy("hi", cwd=str(tmp_path), model=d.AGY_MODEL, task=task, ask=lambda *a, **k: {"ok": True})
    [rec] = [json.loads(line) for line in d.LOG_PATH.read_text().splitlines()]
    assert "task" in rec and rec["task"] == task


def test_agy_log_never_records_free_text_as_the_task(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    monkeypatch.setattr(d.brief_lint, "lint", lambda prompt, cwd, **_: ["bad"])
    d.run_agy("hi", cwd=str(tmp_path), task="review this private thing")
    d.run_agy("hi", cwd=str(tmp_path), task="review")
    text = d.LOG_PATH.read_text()
    assert [json.loads(line)["task"] for line in text.splitlines()] == [None, "review"]
    assert "private" not in text


@pytest.mark.parametrize("task, logged", [("light", "light"), ("code", "code"), ("hard", "hard"),
                                          ("review", "review"), (None, None),
                                          ("review this private thing", None)])
def test_codex_log_records_only_known_tasks(tmp_path, codex, task, logged):
    _, runner = codex
    out = d.run_codex("hi", cwd=str(tmp_path), task=task, run=runner(Proc(CODEX_OK)))
    assert out["ok"]
    text = (tmp_path / "log.jsonl").read_text()
    assert json.loads(text)["task"] == logged and "private" not in text


def test_codex_tool_passes_the_task(monkeypatch):
    import asyncio
    seen = {}

    async def tool(ctx, run, timeout, *args, **kw):
        seen.update(kw)
        return {"ok": True}
    monkeypatch.setattr(d, "_agy_tool", tool)
    fn = d.build_server()._tool_manager.get_tool("ask_codex").fn
    asyncio.run(fn(None, "hi", task="review"))
    assert seen["task"] == "review"


def test_other_backends_log_no_task(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    d._log("openai", "m", time.time(), {"ok": True})
    assert "task" not in json.loads(d.LOG_PATH.read_text())


def test_codex_edits_job_gets_its_own_surface_clearance_and_cleans_it(tmp_path, codex, monkeypatch):
    """BACKLOG 2b (12-16): ask_codex(edits=True) clears surfaces the way ask_agy does."""
    import time
    from pathlib import Path
    monkeypatch.setenv("AGY_SURFACE_CLEAR", "/tmp/caller-injected-clear.json")
    monkeypatch.setattr(d.ask_agy, "snapshot_uncommitted", lambda cwd, dest, errors: [])
    seen = {}

    def run(cmd, **kw):
        path = kw["env"].get("AGY_SURFACE_CLEAR")
        seen["path"] = path
        seen["data"] = json.loads(Path(path).read_text())
        seen["mode"] = Path(path).stat().st_mode & 0o777
        return Proc(CODEX_OK)

    out = d.run_codex("edit", cwd=str(tmp_path), edits=True, run=run)
    assert out["ok"]
    assert seen["path"] != "/tmp/caller-injected-clear.json"
    assert seen["data"]["status"] == "CALLER-CLEARED" and seen["mode"] == 0o400
    assert seen["data"]["root"] and abs(seen["data"]["ts"] - time.time()) < 60
    assert not Path(seen["path"]).exists()


def test_codex_read_only_job_gets_no_clearance(tmp_path, codex, monkeypatch):
    calls, runner = codex
    monkeypatch.setenv("AGY_SURFACE_CLEAR", "/tmp/caller-injected-clear.json")
    d.run_codex("look", cwd=str(tmp_path), run=runner(Proc(CODEX_OK)))
    assert "AGY_SURFACE_CLEAR" not in calls[0][1]["env"]


def test_codex_edits_note_prefixes_only_edits_jobs(tmp_path, codex, monkeypatch):
    calls, runner = codex
    monkeypatch.setattr(d.ask_agy, "snapshot_uncommitted", lambda cwd, dest, errors: [])
    d.run_codex("task", cwd=str(tmp_path), edits=True, run=runner(Proc(CODEX_OK)))
    d.run_codex("task", cwd=str(tmp_path), run=runner(Proc(CODEX_OK)))
    assert calls[0][1]["input"] == f"{d.CODEX_READ_NOTE}\n\n{d.CODEX_EDITS_NOTE}\n\ntask"
    assert calls[1][1]["input"] == f"{d.CODEX_READ_NOTE}\n\ntask"
