"""Tests for the ask_local MCP server (scripts/ask_local/server.py).

Every test drives the core functions through an httpx.MockTransport, so no
Ollama is needed. The live smoke test at the bottom runs only when a local
Ollama answers on ASK_LOCAL_URL.
"""
import json
import os
import sys
from pathlib import Path

import httpx
import pytest

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "scripts" / "ask_local"))
# This host's config/ask_local.env would change the defaults the tests assume.
os.environ["ASK_LOCAL_CONFIG"] = ""

import server  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_ask_local_log(tmp_path, monkeypatch):
    """Ensure tests never write to the repo's live state/ask_local.jsonl."""
    test_log = tmp_path / "ask_local.jsonl"
    monkeypatch.setattr(server, "LOG_PATH", test_log)
    monkeypatch.setenv("ASK_LOCAL_LOG", str(test_log))
    return test_log


@pytest.fixture(autouse=True)
def _no_live_ram_gate(monkeypatch):
    """No load probe and no lease in the live store unless a test turns the gate on."""
    monkeypatch.setenv("RAM_GATE_OFF", "1")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    def on(avail_gib):
        monkeypatch.delenv("RAM_GATE_OFF")
        monkeypatch.setenv("RAM_GATE_DIR", str(tmp_path / "store"))
        mem = tmp_path / "meminfo"
        mem.write_text(f"MemAvailable: {int(avail_gib * 1024 * 1024)} kB\n")
        monkeypatch.setenv("RAM_GATE_MEMINFO", str(mem))
    return on


def _ollama(loaded, seen, size=6.14 * 2**30):
    def handler(request):
        p = request.url.path
        if p == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": n} for n in loaded]})
        if p == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:9b", "size": size}]})
        seen.append(server.ram_gate.status()["leases"])
        return httpx.Response(200, json=_chat_reply("ok"))
    return handler


def test_ollama_load_holds_a_lease_of_the_model_size(tmp_path, gate):
    gate(20)
    seen = []
    out = server.ask(_client(_ollama([], seen), tmp_path), "hi")
    assert out["text"] == "ok"
    assert [(x["label"], x["gib"]) for x in seen[0]] == [("ollama qwen3.5:9b", 6.14)]
    assert server.ram_gate.status()["leases"] == []


def test_ollama_model_already_loaded_takes_no_lease(tmp_path, gate):
    gate(1)                                     # would refuse any lease
    seen = []
    assert server.ask(_client(_ollama(["qwen3.5:9b"], seen), tmp_path), "hi")["text"] == "ok"
    assert seen == [[]]


def test_ollama_load_refused_returns_error_and_is_logged(tmp_path, gate):
    gate(10)                                    # 10 - 6.14 < 6
    seen = []
    out = server.ask(_client(_ollama([], seen), tmp_path), "hi")
    assert out["error"] == "ram_gate_refused" and "under the 6 GiB floor" in out["detail"]
    assert seen == []
    assert _log_lines(tmp_path)[-1]["error"] == "ram_gate_refused"


def test_llama_server_wake_leases_only_when_asleep(tmp_path, gate):
    gate(20)
    for asleep, want in ((True, [("heretic wake", server.WAKE_GIB)]), (False, [])):
        seen = []

        def handler(request):
            if request.url.path == "/props":
                return httpx.Response(200, json={"is_sleeping": asleep})
            seen.append([(x["label"], x["gib"]) for x in server.ram_gate.status()["leases"]])
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://llama.test")
        c = server.LocalClient(http=http, model="heretic", log_path=None, backend="openai")
        assert server.ask(c, "hi")["text"] == "ok"
        assert seen == [want]


def test_load_probe_failure_takes_no_lease(tmp_path, gate):
    gate(1)
    seen = []

    def handler(request):
        if request.url.path == "/api/ps":
            raise httpx.ConnectError("down")
        seen.append(1)
        return httpx.Response(200, json=_chat_reply("ok"))
    assert server.ask(_client(handler, tmp_path), "hi")["text"] == "ok"
    assert seen == [1]


def _chat_reply(content, prompt_tokens=40, out_tokens=12):
    return {
        "model": "qwen3.5:9b",
        "message": {"role": "assistant", "content": content},
        "done": True,
        "total_duration": 1_500_000_000,
        "prompt_eval_count": prompt_tokens,
        "eval_count": out_tokens,
    }


def _client(handler, tmp_path):
    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ollama.test")
    return server.LocalClient(http=http, model="qwen3.5:9b", log_path=tmp_path / "ask_local.jsonl")


def _log_lines(tmp_path):
    p = tmp_path / "ask_local.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


# --- ask -------------------------------------------------------------------

def test_ask_returns_text_and_token_counts(tmp_path):
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_reply("Paris"))

    out = server.ask(_client(handler, tmp_path), "Capital of France?", max_tokens=64)

    assert out["text"] == "Paris"
    assert out["model"] == "qwen3.5:9b"
    assert out["tokens_in"] == 40 and out["tokens_out"] == 12
    assert seen["path"] == "/api/chat"
    body = seen["body"]
    assert body["stream"] is False
    assert body["think"] is False
    assert body["options"]["num_predict"] == 64
    assert body["messages"][-1] == {"role": "user", "content": "Capital of France?"}


def test_ask_passes_system_prompt_first(tmp_path):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_reply("ok"))

    server.ask(_client(handler, tmp_path), "hi", system="Be terse.")
    assert seen["body"]["messages"][0] == {"role": "system", "content": "Be terse."}


def test_unreachable_ollama_is_a_structured_error(tmp_path):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    out = server.ask(_client(handler, tmp_path), "hi")
    assert out["error"] == "ollama_unreachable"
    assert "text" not in out


def test_missing_model_is_a_structured_error(tmp_path):
    def handler(request):
        return httpx.Response(404, json={"error": "model 'nope' not found"})

    out = server.ask(_client(handler, tmp_path), "hi", model="nope")
    assert out["error"] == "model_not_found"
    assert "nope" in out["detail"]


def test_timeout_is_a_structured_error(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    out = server.ask(_client(handler, tmp_path), "hi")
    assert out["error"] == "timeout"


# --- summarize -------------------------------------------------------------

def test_summarize_reads_file_server_side(tmp_path):
    doc = tmp_path / "notes.md"
    doc.write_text("The deploy failed because the disk was full.")
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=_chat_reply("Disk full broke the deploy."))

    out = server.summarize(_client(handler, tmp_path), path=str(doc), focus="root cause")

    assert out["text"] == "Disk full broke the deploy."
    assert len(calls) == 1
    assert "chunks" not in out
    prompt = calls[0]["messages"][-1]["content"]
    assert "disk was full" in prompt
    assert "root cause" in prompt
    assert out["input_chars"] == len(doc.read_text())


def test_summarize_chunks_and_combines(tmp_path, monkeypatch):
    monkeypatch.setenv("ASK_LOCAL_CTX_TOKENS", "8192")
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 1024}})
        body = json.loads(request.content)
        prompts.append(body["messages"][-1]["content"])
        assert len(prompts[-1]) + body["max_tokens"] * 3 <= 1024 * 3 // 4 * 3
        if len(prompts) == 5:
            return httpx.Response(200, json=_oai_reply("word " * 40 + "extra"))
        return httpx.Response(200, json=_oai_reply(f"summary {len(prompts)}"))

    prompts = []
    client = _oai_client(handler, tmp_path)
    paragraphs = ["A" * 850, "B" * 850, "C" * 1500]
    content = "\n\n".join(paragraphs)
    out = server.summarize(client, text=content, max_words=40, focus="timeline")

    assert out["chunks"] == 4
    assert out["text"] == " ".join(["word"] * 40)
    assert out["input_chars"] == len(content)
    assert calls == ["/props"] + ["/v1/chat/completions"] * 5
    assert all("Focus on: timeline." in prompt for prompt in prompts)
    documents = [prompt.split("<document>\n")[1].split("\n</document>")[0] for prompt in prompts]
    assert documents[:2] == [p + "\n\n" for p in paragraphs[:2]]
    assert "".join(documents[:4]) == content
    assert documents[4] == "\n\n".join(f"summary {i}" for i in range(1, 5))
    assert client.context_tokens() == 1024
    assert calls.count("/props") == 1


def test_summarize_reports_failing_chunk(tmp_path, monkeypatch):
    monkeypatch.setenv("ASK_LOCAL_CTX_TOKENS", "1024")
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 2:
            return httpx.Response(500, json={"error": "failed"})
        return httpx.Response(200, json=_chat_reply("partial"))

    out = server.summarize(_client(handler, tmp_path), text="a" * 4000, max_words=40)
    assert out["error"] == "ollama_error"
    assert out["chunk"] == 2
    assert "Chunk 2" in out["detail"]
    assert "text" not in out
    assert len(calls) == 2


def test_summarize_refuses_more_than_chunk_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("ASK_LOCAL_CTX_TOKENS", "1024")
    monkeypatch.setenv("ASK_LOCAL_MAX_CHUNKS", "2")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=_chat_reply("unexpected"))

    out = server.summarize(_client(handler, tmp_path), text="a" * 3500, max_words=40)
    assert out["error"] == "too_large"
    assert out["chunks"] == 3
    assert "3 chunks" in out["detail"]
    assert calls == []


def test_summarize_refuses_oversized_combine_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("ASK_LOCAL_CTX_TOKENS", "1024")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=_chat_reply("long summary " * 80))

    out = server.summarize(_client(handler, tmp_path), text="a" * 2500, max_words=40)
    assert out["error"] == "too_large"
    assert "Combined partial summaries" in out["detail"]
    assert len(calls) == 2


@pytest.mark.parametrize("configured, expected", [(None, 8192), ("4096", 4096)])
def test_unreachable_props_uses_the_fallback_until_props_answers(tmp_path, monkeypatch, configured, expected):
    # A fallback taken while Heretic wakes must not stick: ask again, cache only a real answer.
    if configured is None:
        monkeypatch.delenv("ASK_LOCAL_CTX_TOKENS", raising=False)
    else:
        monkeypatch.setenv("ASK_LOCAL_CTX_TOKENS", configured)
    calls, up = [], []

    def handler(request):
        calls.append(request.url.path)
        if not up:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 32768}})

    client = _oai_client(handler, tmp_path)
    assert client.context_tokens() == expected
    assert client.context_tokens() == expected
    up.append(1)
    assert client.context_tokens() == 32768
    assert client.context_tokens() == 32768
    assert calls == ["/props"] * 3


def test_summarize_requires_exactly_one_source(tmp_path):
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("x")), tmp_path)
    assert server.summarize(c)["error"] == "bad_arguments"
    assert server.summarize(c, path="/x", text="y")["error"] == "bad_arguments"


def test_summarize_rejects_missing_file(tmp_path):
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("x")), tmp_path)
    assert server.summarize(c, path=str(tmp_path / "nope.txt"))["error"] == "file_not_found"


def test_summarize_rejects_oversize_file(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "MAX_INPUT_BYTES", 10)
    big = tmp_path / "big.txt"
    big.write_text("x" * 11)
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("x")), tmp_path)
    assert server.summarize(c, path=str(big))["error"] == "input_too_large"


def test_summarize_rejects_binary_file(tmp_path):
    blob = tmp_path / "img.bin"
    blob.write_bytes(b"\x89PNG\x00\x00\x01")
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("x")), tmp_path)
    assert server.summarize(c, path=str(blob))["error"] == "binary_file"


@pytest.mark.parametrize("rel", [
    ".ssh/id_ed25519", ".gnupg/secring.gpg", ".claude.json", ".aws/credentials",
    "proj/app/.env", "proj/app/.env.production", "proj/app/secrets.toml",
    "proj/app/server.pem", "proj/app/tls.key", ".config/gh/hosts.yml", ".netrc",
])
def test_secret_paths_are_refused(tmp_path, rel):
    secret = tmp_path / rel
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("TOKEN=hunter2")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=_chat_reply("x"))

    out = server.summarize(_client(handler, tmp_path), path=str(secret))
    assert out["error"] == "path_refused"
    assert calls == []  # never reached the model


def test_symlink_to_secret_is_refused(tmp_path):
    secret = tmp_path / ".ssh" / "id_rsa"
    secret.parent.mkdir()
    secret.write_text("KEY")
    link = tmp_path / "innocent.txt"
    link.symlink_to(secret)
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("x")), tmp_path)
    assert server.summarize(c, path=str(link))["error"] == "path_refused"


@pytest.mark.parametrize("name", ["environment.md", "collect_token_cost.py", "keys.md"])
def test_ordinary_names_are_allowed(tmp_path, name):
    ok = tmp_path / name
    ok.write_text("notes")
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("fine")), tmp_path)
    assert server.summarize(c, path=str(ok))["text"] == "fine"


# --- extract ---------------------------------------------------------------

SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
    "required": ["name", "age"],
}


def test_extract_refuses_over_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("ASK_LOCAL_CTX_TOKENS", "4096")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=_chat_reply("unexpected"))

    out = server.extract(_client(handler, tmp_path), "Get the person.", SCHEMA, text="a" * 3500)
    assert out["error"] == "too_large"
    assert calls == []


def test_extract_constrains_output_to_schema(tmp_path):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_reply('{"name": "Ada", "age": 36}'))

    out = server.extract(_client(handler, tmp_path), "Get the person.", SCHEMA,
                         text="Ada Lovelace was 36.")
    assert out["data"] == {"name": "Ada", "age": 36}
    assert seen["body"]["format"] == SCHEMA
    assert seen["body"]["options"]["temperature"] == 0


def test_extract_reports_unparseable_output(tmp_path):
    c = _client(lambda r: httpx.Response(200, json=_chat_reply("not json")), tmp_path)
    out = server.extract(c, "Get the person.", SCHEMA, text="Ada")
    assert out["error"] == "invalid_json"
    assert out["raw"] == "not json"


def test_extract_reports_missing_required_keys(tmp_path):
    c = _client(lambda r: httpx.Response(200, json=_chat_reply('{"name": "Ada"}')), tmp_path)
    out = server.extract(c, "Get the person.", SCHEMA, text="Ada")
    assert out["error"] == "schema_mismatch"
    assert out["missing"] == ["age"]


# --- status ----------------------------------------------------------------

def test_status_lists_installed_models(tmp_path):
    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.35.1"})
        return httpx.Response(200, json={"models": [
            {"name": "qwen3.5:9b", "size": 6_600_000_000},
            {"name": "granite4.2:8b", "size": 5_300_000_000},
        ]})

    out = server.status(_client(handler, tmp_path))
    assert out["version"] == "0.35.1"
    assert out["default_model"] == "qwen3.5:9b"
    assert [m["name"] for m in out["models"]] == ["qwen3.5:9b", "granite4.2:8b"]
    assert out["models"][0]["size_gb"] == 6.6


# --- measurement log -------------------------------------------------------

def test_every_call_is_logged_without_content(tmp_path):
    def handler(request):
        return httpx.Response(200, json=_chat_reply("secret answer"))

    server.ask(_client(handler, tmp_path), "secret question")
    lines = _log_lines(tmp_path)
    assert len(lines) == 1
    rec = lines[0]
    assert rec["tool"] == "ask" and rec["ok"] is True
    assert rec["tokens_in"] == 40 and rec["tokens_out"] == 12
    assert "seconds" in rec and "ts" in rec
    assert "secret" not in json.dumps(rec)


def test_failed_calls_are_logged_too(tmp_path):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    server.ask(_client(handler, tmp_path), "hi")
    rec = _log_lines(tmp_path)[0]
    assert rec["ok"] is False and rec["error"] == "ollama_unreachable"


def test_results_strip_null_fields(tmp_path):
    reply = _chat_reply("x")
    del reply["prompt_eval_count"]  # Ollama omits it on a cached prompt
    c = _client(lambda r: httpx.Response(200, json=reply), tmp_path)
    out = server.ask(c, "hi")
    assert "tokens_in" not in out


def test_test_call_never_writes_to_real_log(tmp_path):
    """A test call using default LocalClient must never touch repo's state/ask_local.jsonl."""
    real_log = _REPO / "state" / "ask_local.jsonl"
    mtime_before = real_log.stat().st_mtime_ns if real_log.exists() else None
    size_before = real_log.stat().st_size if real_log.exists() else None

    seen = {}

    def handler(request):
        seen["called"] = True
        return httpx.Response(200, json=_chat_reply("ok"))

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ollama.test")
    client = server.LocalClient(http=http)
    assert client.log_path != real_log, f"LocalClient default log_path points to live log: {real_log}"

    out = server.ask(client, "hi")
    assert out["text"] == "ok"
    assert seen.get("called") is True

    if real_log.exists():
        assert real_log.stat().st_mtime_ns == mtime_before, "real log was touched!"
        assert real_log.stat().st_size == size_before, "real log size changed!"

    lines = [json.loads(line) for line in client.log_path.read_text().splitlines()]
    assert len(lines) == 1
    assert lines[0]["tool"] == "ask"


def test_log_names_the_calling_project(tmp_path, monkeypatch):
    # 11-30: "no one even considers using local llm"; without a project field nobody could say who.
    proj = tmp_path / "some-project"
    proj.mkdir()
    monkeypatch.chdir(proj)
    c = _client(lambda r: httpx.Response(200, json={"message": {"content": "ok"}, "prompt_eval_count": 1,
                                                    "eval_count": 1}), tmp_path)
    server.ask(c, "hi")
    [rec] = [json.loads(line) for line in c.log_path.read_text().splitlines()]
    assert rec["project"] == "some-project"


def test_ask_local_log_env_redirects_default_client(tmp_path, monkeypatch):
    custom = tmp_path / "custom.jsonl"
    monkeypatch.setenv("ASK_LOCAL_LOG", str(custom))
    c = server.LocalClient(http=httpx.Client())
    assert c.log_path == custom


def test_ask_local_log_empty_disables_logging(monkeypatch):
    monkeypatch.setenv("ASK_LOCAL_LOG", "")
    c = server.LocalClient(http=httpx.Client())
    assert c.log_path is None


# --- openai backend (llama-server) -----------------------------------------

def _oai_reply(content, prompt_tokens=40, out_tokens=12):
    return {
        "model": "heretic",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": out_tokens},
    }


def _oai_client(handler, tmp_path):
    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://llama.test")
    return server.LocalClient(http=http, model="heretic", log_path=tmp_path / "ask_local.jsonl",
                              backend="openai")


def test_openai_backend_posts_chat_completions_without_thinking(tmp_path):
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_oai_reply("Paris"))

    out = server.ask(_oai_client(handler, tmp_path), "Capital of France?", system="Be terse.",
                     max_tokens=64)

    assert out["text"] == "Paris"
    assert out["model"] == "heretic"
    assert out["tokens_in"] == 40 and out["tokens_out"] == 12
    assert seen["path"] == "/v1/chat/completions"
    body = seen["body"]
    assert body["stream"] is False
    assert body["max_tokens"] == 64
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["messages"][0] == {"role": "system", "content": "Be terse."}


def test_openai_backend_constrains_extract_with_json_schema(tmp_path):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_oai_reply('{"name": "Ada", "age": 36}'))

    out = server.extract(_oai_client(handler, tmp_path), "Get the person.", SCHEMA,
                         text="Ada Lovelace was 36.")
    assert out["data"] == {"name": "Ada", "age": 36}
    assert seen["body"]["response_format"] == {
        "type": "json_schema", "json_schema": {"name": "extract", "schema": SCHEMA}}
    assert seen["body"]["temperature"] == 0


def test_openai_backend_error_text_is_reported(tmp_path):
    def handler(request):
        return httpx.Response(500, json={"error": {"message": "context overflow"}})

    out = server.ask(_oai_client(handler, tmp_path), "hi")
    assert out["error"] == "backend_error"
    assert "context overflow" in out["detail"]


@pytest.fixture
def fake_time(monkeypatch):
    """A clock that only moves when the code sleeps, so wake waits cost no real time."""
    now = {"t": 0.0}
    monkeypatch.setattr(server, "_clock", lambda: now["t"])
    monkeypatch.setattr(server, "_sleep", lambda s: now.__setitem__("t", now["t"] + s))
    return now


def test_openai_backend_unreachable_is_a_structured_error(tmp_path, fake_time):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    out = server.ask(_oai_client(handler, tmp_path), "hi")
    assert out["error"] == "backend_unreachable"
    assert "waited" in out["detail"]
    assert fake_time["t"] >= server.WAKE_WAIT_S


# llama-server can crash reloading after idle sleep (llama.cpp #30528); Docker restarts it.
# 2026-11-30 lanscout: summarize_local got "Server disconnected" mid-crash, no retry.

def test_openai_wake_crash_waits_for_health_then_retries(tmp_path, fake_time):
    calls = {"chat": 0, "health": 0}

    def handler(request):
        if request.url.path == "/health":
            calls["health"] += 1
            return httpx.Response(200 if calls["health"] >= 3 else 503, json={})
        calls["chat"] += 1
        if calls["chat"] == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.",
                                            request=request)
        return httpx.Response(200, json=_oai_reply("back"))

    out = server.ask(_oai_client(handler, tmp_path), "hi")
    assert out["text"] == "back"
    assert calls == {"chat": 2, "health": 3}


def test_openai_503_loading_is_retried_after_health(tmp_path, fake_time):
    calls = {"chat": 0}

    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={})
        calls["chat"] += 1
        if calls["chat"] == 1:
            return httpx.Response(503, json={"error": {"message": "Loading model"}})
        return httpx.Response(200, json=_oai_reply("ok"))

    out = server.ask(_oai_client(handler, tmp_path), "hi")
    assert out["text"] == "ok" and calls["chat"] == 2


def test_openai_timeout_is_not_retried(tmp_path, fake_time):
    calls = {"chat": 0}

    def handler(request):
        calls["chat"] += 1
        raise httpx.ReadTimeout("slow", request=request)

    out = server.ask(_oai_client(handler, tmp_path), "hi")
    assert out["error"] == "timeout" and calls["chat"] == 1


def test_openai_retry_failure_is_reported_once(tmp_path, fake_time):
    calls = {"chat": 0}

    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={})
        calls["chat"] += 1
        raise httpx.RemoteProtocolError("dropped", request=request)

    out = server.ask(_oai_client(handler, tmp_path), "hi")
    assert out["error"] == "backend_unreachable" and calls["chat"] == 2


def test_openai_backend_status_lists_served_models(tmp_path):
    def handler(request):
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "heretic"}]})

    out = server.status(_oai_client(handler, tmp_path))
    assert out["backend"] == "openai"
    assert out["default_model"] == "heretic"
    assert [m["name"] for m in out["models"]] == ["heretic"]


def test_unknown_backend_is_refused():
    with pytest.raises(ValueError):
        server.LocalClient(http=httpx.Client(), backend="vllm")


# --- host-local config -----------------------------------------------------

def test_host_config_reads_ask_local_keys_only(tmp_path):
    cfg = tmp_path / "ask_local.env"
    cfg.write_text("# heretic on this host\nASK_LOCAL_BACKEND=openai\n"
                   "ASK_LOCAL_URL = \"http://127.0.0.1:8090\"\n"
                   "#ASK_LOCAL_MODEL=commented\nPATH=/evil\nnot a setting\n")
    assert server.read_host_config(cfg) == {
        "ASK_LOCAL_BACKEND": "openai", "ASK_LOCAL_URL": "http://127.0.0.1:8090"}


def test_host_config_missing_or_disabled_is_empty(tmp_path):
    assert server.read_host_config(tmp_path / "nope.env") == {}
    assert server.read_host_config(None) == {}


def test_host_config_sets_defaults_and_env_wins(tmp_path):
    import subprocess
    cfg = tmp_path / "ask_local.env"
    cfg.write_text("ASK_LOCAL_BACKEND=openai\nASK_LOCAL_MODEL=heretic\n")
    probe = "import server; print(server.BACKEND, server.DEFAULT_MODEL)"
    env = {k: v for k, v in os.environ.items() if not k.startswith("ASK_LOCAL_")}
    env["ASK_LOCAL_CONFIG"] = str(cfg)

    def run(e):
        return subprocess.run([sys.executable, "-c", probe], env=e, text=True,
                              capture_output=True, check=True,
                              cwd=_REPO / "scripts" / "ask_local").stdout.split()

    assert run(env) == ["openai", "heretic"]
    assert run({**env, "ASK_LOCAL_MODEL": "qwen3.5:9b"}) == ["openai", "qwen3.5:9b"]


def test_healthcheck_resolves_settings_like_the_server(tmp_path):
    """healthcheck.sh's grep helpers: registration env, then the file (last line wins), then default."""
    import re
    import subprocess
    hc = (_REPO / "healthcheck.sh").read_text(encoding="utf-8")
    helpers = "\n".join(
        re.search(rf"^{name}\(\) {{\n.*?^}}\n", hc, re.S | re.M).group(0)
        for name in ("ask_local_registered_env", "ask_local_file_setting", "ask_local_setting"))
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {"ask_local": {
        "command": "python", "env": {"ASK_LOCAL_MODEL": "from-registration"}}}}, indent=2))
    cfg = tmp_path / "ask_local.env"
    cfg.write_text("ASK_LOCAL_BACKEND = 'stale'\nASK_LOCAL_BACKEND=\"openai\"\nASK_LOCAL_MODEL=from-file\n")
    script = (f'HOME="{tmp_path}"; ASK_LOCAL_CONFIG_FILE="{cfg}"\n{helpers}\n'
              "ask_local_setting ASK_LOCAL_BACKEND ollama; echo\n"
              "ask_local_setting ASK_LOCAL_MODEL qwen3.5:9b; echo\n"
              "ask_local_setting ASK_LOCAL_URL http://127.0.0.1:11434; echo\n")
    out = subprocess.run(["bash", "-c", script], text=True, capture_output=True,
                         check=True).stdout.splitlines()
    assert out == ["openai", "from-registration", "http://127.0.0.1:11434"]


# --- live smoke test -------------------------------------------------------

def _ollama_up():
    try:
        httpx.get(server.OLLAMA_URL + "/api/version", timeout=1.0)
        return True
    except httpx.HTTPError:
        return False


@pytest.mark.skipif(not _ollama_up(), reason="no local Ollama")
def test_live_status_round_trip():
    c = server.LocalClient(http=httpx.Client(base_url=server.OLLAMA_URL, timeout=5.0),
                           model=server.DEFAULT_MODEL, log_path=None)
    out = server.status(c)
    assert "error" not in out
    assert "version" in out


def test_ask_local_fails_fast_while_heretic_is_parked(tmp_path, monkeypatch):
    gpu = server.render_gpu
    monkeypatch.setattr(gpu, "STATE", tmp_path)
    monkeypatch.setattr(gpu, "docker", lambda *args: "")
    monkeypatch.delenv("RAM_GATE_OFF")

    def unexpected_http(request):
        pytest.fail(f"request must fail before HTTP: {request.url}")

    with gpu.lease(), httpx.Client(
            base_url="http://fake-heretic", transport=httpx.MockTransport(unexpected_http)) as http:
        result = server.ask(server.LocalClient(http, backend="openai"), "hello")
    assert result["error"] == "gpu_busy_render"
    assert "Retry after the render" in result["detail"]


@pytest.mark.parametrize("failure", ["timeout", "unreachable", "503"])
def test_ask_local_rechecks_lease_after_post_fails(tmp_path, monkeypatch, failure):
    from contextlib import ExitStack

    gpu = server.render_gpu
    monkeypatch.setattr(gpu, "STATE", tmp_path)
    monkeypatch.setattr(gpu, "docker", lambda *args: "")

    def post(request):
        assert request.url.path == "/v1/chat/completions"
        stack.enter_context(gpu.lease())
        if failure == "timeout":
            raise httpx.ReadTimeout("timed out")
        if failure == "unreachable":
            raise httpx.ConnectError("connection refused")
        return httpx.Response(503)

    with ExitStack() as stack, httpx.Client(
            base_url="http://fake-heretic", transport=httpx.MockTransport(post)) as http:
        result = server.ask(server.LocalClient(http, backend="openai"), "hello")
    assert result["error"] == "gpu_busy_render"
