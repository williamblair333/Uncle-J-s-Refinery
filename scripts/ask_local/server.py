"""ask_local — MCP server that hands bounded subtasks to a local model.

Claude stays the orchestrator. This server only answers prompts, summarizes
and extracts; it has no shell, writes no files, and reads a file only when a
tool is given its path (so a large input never enters Claude's context).

Every call appends one line to the measurement log (tool, model, token counts,
latency, ok/error) and never the prompt or the answer, so whether offloading
pays for itself can be measured rather than assumed.

Settings: ASK_LOCAL_BACKEND (ollama | openai, default ollama), ASK_LOCAL_URL
(default http://127.0.0.1:11434), ASK_LOCAL_MODEL (default qwen3.5:9b),
ASK_LOCAL_TIMEOUT seconds (default 300), ASK_LOCAL_WAKE_GIB (RAM-gate lease for a
llama-server wake, default 2.5; a call that would load a model leases RAM through
scripts/ram_gate.py first, RAM_GATE_OFF=1 skips it), ASK_LOCAL_LOG (default
<repo>/state/ask_local.jsonl; empty string disables).
ASK_LOCAL_CTX_TOKENS (fallback context size, default 8192),
ASK_LOCAL_MAX_CHUNKS (summarization limit, default 12).

Each is read from the process env first, then from the host-local file
<repo>/config/ask_local.env (KEY=VALUE lines, gitignored; ASK_LOCAL_CONFIG
moves it, empty string disables). Keep host choices in that file, not in the
`claude mcp add -e` registration: install.sh re-registers without env, and a
reinstall would silently fall back to the defaults.

`openai` speaks llama-server's /v1/chat/completions, for models Ollama runs
badly (MoE with experts in RAM: docker/llama-heretic/compose.yaml). A host
opts in with config/ask_local.env:
  ASK_LOCAL_BACKEND=openai
  ASK_LOCAL_URL=http://127.0.0.1:8090
  ASK_LOCAL_MODEL=heretic
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

import httpx

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "scripts"))
import render_gpu  # noqa: E402


def _load_ram_gate():
    """scripts/ram_gate.py, loaded by path (this dir's server.py would shadow a sys.path
    import); None if it can't load, and then calls run ungated."""
    try:
        spec = importlib.util.spec_from_file_location("ram_gate", _REPO / "scripts" / "ram_gate.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # noqa: BLE001
        return None


ram_gate = _load_ram_gate()
_Refused = getattr(ram_gate, "Refused", ())


def read_host_config(path: Path | None) -> dict[str, str]:
    """ASK_LOCAL_* KEY=VALUE lines from the host-local file; a missing file is {}."""
    if path is None:
        return {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {}
    out = {}
    for line in lines:
        key, sep, value = line.strip().partition("=")
        key = key.strip()
        if sep and key.startswith("ASK_LOCAL_"):
            out[key] = value.strip().strip("\"'")
    return out


_config_env = os.environ.get("ASK_LOCAL_CONFIG")
CONFIG_PATH = None if _config_env == "" else Path(_config_env or _REPO / "config" / "ask_local.env")
_HOST_CONFIG = read_host_config(CONFIG_PATH)


def _setting(key: str, default: str | None = None) -> str | None:
    return os.environ.get(key, _HOST_CONFIG.get(key, default))


def _positive_setting(key: str, default: int) -> int:
    try:
        value = int(_setting(key, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


BACKEND = _setting("ASK_LOCAL_BACKEND", "ollama")
BACKENDS = ("ollama", "openai")
OLLAMA_URL = _setting("ASK_LOCAL_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_MODEL = _setting("ASK_LOCAL_MODEL", "qwen3.5:9b")
TIMEOUT_S = float(_setting("ASK_LOCAL_TIMEOUT", "300"))
# RAM-gate lease for a llama-server wake from sleep. Measured 2026-11-25 on Heretic: 2.1 GiB
# over a 107 s wake. Lease windows: Ollama loaded the 9B in 29 s; Heretic woke in 107 s.
WAKE_GIB = float(_setting("ASK_LOCAL_WAKE_GIB", "2.5"))
LOAD_TTL_S = {"ollama": 120, "openai": 240}
# llama-server can abort its reload on wake from sleep (llama.cpp #30528, closed unmerged)
# and Docker restarts it. A dropped connection or a 503 then means "wait for /health and
# retry once", like local_chat._ask_heretic. 2026-11-30: Docker restarted it 2 s after the crash; reload time unmeasured.
WAKE_WAIT_S = 240
WAKE_POLL_S = 2
_sleep = time.sleep
_clock = time.monotonic
_log_env = _setting("ASK_LOCAL_LOG")
LOG_PATH = None if _log_env == "" else Path(_log_env or _REPO / "state" / "ask_local.jsonl")
_DEFAULT_LOG = object()


def _resolve_log_path() -> Path | None:
    env = os.environ.get("ASK_LOCAL_LOG")
    if env is not None:
        return None if env == "" else Path(env)
    return LOG_PATH


MAX_INPUT_BYTES = 256_000  # Limit how much input the server reads or processes.


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None and v != [] and v != {}}


class LocalClient:
    """Ollama or llama-server HTTP client plus the measurement log. `http` is injectable for tests."""

    def __init__(self, http: httpx.Client, model: str = DEFAULT_MODEL,
                 log_path: Path | None | object = _DEFAULT_LOG, backend: str = BACKEND):
        if backend not in BACKENDS:
            raise ValueError(f"ASK_LOCAL_BACKEND must be one of {BACKENDS}, not {backend!r}")
        self.http = http
        self.model = model
        self.log_path = _resolve_log_path() if log_path is _DEFAULT_LOG else log_path
        self.backend = backend
        self._context_tokens: int | None = None
        self._context_lock = Lock()

    def context_tokens(self) -> int:
        with self._context_lock:
            if self._context_tokens is None:
                # Only the backend's own answer is cached: a fallback taken while Heretic was
                # waking would otherwise stick for the server's life and over-chunk every file.
                self._context_tokens = self._discover_context_tokens()
            return self._context_tokens or _positive_setting("ASK_LOCAL_CTX_TOKENS", 8192)

    def _discover_context_tokens(self) -> int | None:
        if self.backend == "openai":
            try:
                response = self.http.get("/props", timeout=3)
                if response.status_code == 200:
                    n_ctx = response.json()["default_generation_settings"]["n_ctx"]
                    if type(n_ctx) is int and n_ctx > 0:
                        return n_ctx
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
        return None

    def _log(self, rec: dict) -> None:
        if self.log_path is None:
            return
        # The server runs in the calling session's folder, so its name says which project used it.
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "project": os.path.basename(os.getcwd()), **rec}
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as f:
                f.write(json.dumps(_clean(rec), separators=(",", ":")) + "\n")
        except OSError:
            pass  # measurement must never break the tool

    def chat(self, tool: str, prompt: str, *, system: str | None = None,
             model: str | None = None, max_tokens: int = 1024,
             fmt: dict | None = None, temperature: float | None = None,
             input_chars: int | None = None) -> dict:
        if self.backend == "openai" and render_gpu.busy():
            return render_gpu.busy_error()
        model = model or self.model
        messages = ([{"role": "system", "content": system}] if system else [])
        messages.append({"role": "user", "content": prompt})
        if self.backend == "openai":
            body = {"model": model, "messages": messages, "stream": False,
                    "max_tokens": max_tokens,
                    "chat_template_kwargs": {"enable_thinking": False}}
            if temperature is not None:
                body["temperature"] = temperature
            if fmt is not None:
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": tool, "schema": fmt}}
        else:
            options = {"num_predict": max_tokens}
            if temperature is not None:
                options["temperature"] = temperature
            body = {"model": model, "messages": messages, "stream": False,
                    "think": False, "options": options}
            if fmt is not None:
                body["format"] = fmt

        start = time.monotonic()
        gib = self._load_gib(model) if ram_gate and ram_gate.enabled() else 0.0
        # One label per model, shared with local_chat ("heretic wake"), so two callers waking
        # the same model replace one lease instead of stacking two.
        label = f"{model} wake" if self.backend == "openai" else f"ollama {model}"
        gate = (ram_gate.lease(gib, label, LOAD_TTL_S[self.backend])
                if ram_gate else contextlib.nullcontext())
        try:
            with gate:
                result = (self._post_openai(body, model) if self.backend == "openai"
                          else self._post_chat(body, model))
        except _Refused as e:
            result = {"error": "ram_gate_refused", "detail": str(e)}
        seconds = round(time.monotonic() - start, 2)
        result.update(seconds=seconds, input_chars=input_chars)
        self._log({"tool": tool, "model": model, "ok": "error" not in result,
                   "error": result.get("error"), "tokens_in": result.get("tokens_in"),
                   "tokens_out": result.get("tokens_out"), "input_chars": input_chars,
                   "seconds": seconds})
        return _clean(result)

    def _load_gib(self, model: str) -> float:
        """RAM (GiB) this call would load: 0 when the model is already loaded, or when the
        backend can't say (the probe must never stop a call). Ollama: the model's file size,
        its whole footprint if it lands on CPU (the 11-24 freeze); on GPU a 9B took 2.2 GiB
        (11-25). llama-server: WAKE_GIB when /props says it's asleep."""
        try:
            if self.backend == "openai":
                r = self.http.get("/props", timeout=3)
                asleep = r.status_code == 200 and r.json().get("is_sleeping") is True
                return WAKE_GIB if asleep else 0.0
            r = self.http.get("/api/ps", timeout=3)
            loaded = r.json().get("models") if r.status_code == 200 else None
            if not isinstance(loaded, list) or any(
                    model in (m.get("name"), m.get("model")) for m in loaded):
                return 0.0
            r = self.http.get("/api/tags", timeout=3)
            for m in r.json().get("models") or []:
                if model in (m.get("name"), m.get("model")):
                    return round(float(m["size"]) / 2**30, 2)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return 0.0

    def _post_chat(self, body: dict, model: str) -> dict:
        try:
            r = self.http.post("/api/chat", json=body, timeout=TIMEOUT_S)
        except httpx.TimeoutException as e:
            return {"error": "timeout", "detail": f"no reply within {TIMEOUT_S:.0f}s ({e})"}
        except httpx.HTTPError as e:
            return {"error": "ollama_unreachable", "detail": f"{OLLAMA_URL}: {e}"}
        if r.status_code == 404:
            return {"error": "model_not_found", "detail": _err_text(r) or model}
        if r.status_code >= 400:
            return {"error": "ollama_error", "detail": f"HTTP {r.status_code}: {_err_text(r)}"}
        data = r.json()
        return {"model": data.get("model", model),
                "text": (data.get("message") or {}).get("content", ""),
                "tokens_in": data.get("prompt_eval_count"),
                "tokens_out": data.get("eval_count")}

    def _wait_for_health(self) -> bool:
        t0 = _clock()
        while not render_gpu.busy():
            try:
                if self.http.get("/health", timeout=5).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            if _clock() - t0 >= WAKE_WAIT_S:
                return False
            _sleep(WAKE_POLL_S)
        return False

    def _post_openai(self, body: dict, model: str) -> dict:
        for attempt in (1, 2):
            if render_gpu.busy():
                return render_gpu.busy_error()
            try:
                r = self.http.post("/v1/chat/completions", json=body, timeout=TIMEOUT_S)
            except httpx.TimeoutException as e:
                if render_gpu.busy():
                    return render_gpu.busy_error()
                return {"error": "timeout", "detail": f"no reply within {TIMEOUT_S:.0f}s ({e})"}
            except httpx.HTTPError as e:
                if render_gpu.busy():
                    return render_gpu.busy_error()
                if attempt == 1 and self._wait_for_health():
                    continue
                if render_gpu.busy():
                    return render_gpu.busy_error()
                waited = f" (waited {WAKE_WAIT_S}s for /health)" if attempt == 1 else ""
                return {"error": "backend_unreachable", "detail": f"{OLLAMA_URL}: {e}{waited}"}
            if r.status_code == 503:
                if render_gpu.busy():
                    return render_gpu.busy_error()
                if attempt == 1 and self._wait_for_health():
                    continue
                if render_gpu.busy():
                    return render_gpu.busy_error()
            break
        if r.status_code >= 400:
            return {"error": "backend_error", "detail": f"HTTP {r.status_code}: {_err_text(r)}"}
        data = r.json()
        usage = data.get("usage") or {}
        choice = (data.get("choices") or [{}])[0]
        return {"model": data.get("model", model),
                "text": (choice.get("message") or {}).get("content", ""),
                "tokens_in": usage.get("prompt_tokens"),
                "tokens_out": usage.get("completion_tokens")}


def _err_text(r: httpx.Response) -> str:
    try:
        err = r.json().get("error", "")
    except ValueError:
        return r.text[:200]
    return str(err.get("message", err) if isinstance(err, dict) else err)


# This server reads files outside Claude Code's permission rules, so it refuses
# credential stores itself. Checked against the symlink-resolved path.
_SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".kube", ".docker", ".password-store"}
_SECRET_NAMES = {".claude.json", ".netrc", ".pgpass", "credentials", "hosts.yml",
                 "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
_SECRET_STEMS = ("secret", "credential")  # not "token": collect_token_cost.py is code
_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist", ".defaults")


def _is_secret_path(p: Path) -> bool:
    parts = set(p.parts)
    name = p.name.lower()
    return bool(
        parts & _SECRET_DIRS
        or name in _SECRET_NAMES
        or name.startswith(".env.")
        or name.endswith(".env")
        # a copy such as prod.env.bak; prod.env.example holds no values
        or (".env." in name and not name.endswith(_TEMPLATE_SUFFIXES))
        or (name.startswith(".") and "token" in name)
        or name.endswith(_SECRET_SUFFIXES)
        or any(s in name for s in _SECRET_STEMS)
    )


def _read_input(path: str | None, text: str | None) -> tuple[str | None, dict | None]:
    if (path is None) == (text is None):
        return None, {"error": "bad_arguments", "detail": "pass exactly one of path or text"}
    if text is not None:
        if len(text.encode()) > MAX_INPUT_BYTES:
            return None, {"error": "input_too_large", "detail": f"limit {MAX_INPUT_BYTES} bytes"}
        return text, None
    p = Path(path).expanduser().resolve()
    if _is_secret_path(p):
        return None, {"error": "path_refused", "detail": "credential-like path"}
    if not p.is_file():
        return None, {"error": "file_not_found", "detail": str(p)}
    if p.stat().st_size > MAX_INPUT_BYTES:
        return None, {"error": "input_too_large",
                      "detail": f"{p.stat().st_size} bytes > limit {MAX_INPUT_BYTES}"}
    raw = p.read_bytes()
    if b"\x00" in raw[:8192]:
        return None, {"error": "binary_file", "detail": str(p)}
    return raw.decode("utf-8", errors="replace"), None


# --- tool bodies (plain functions so tests can call them directly) ----------

def ask(client: LocalClient, prompt: str, system: str | None = None,
        model: str | None = None, max_tokens: int = 1024) -> dict:
    return client.chat("ask", prompt, system=system, model=model, max_tokens=max_tokens,
                       input_chars=len(prompt))


def _prompt_char_limit(client: LocalClient, max_tokens: int) -> int:
    return (client.context_tokens() * 3 // 4 - max_tokens) * 3


def _document_chunks(content: str, limit: int) -> list[str]:
    # Keep blank-line separators in the source slices, including CRLF.
    chunks = []
    start = paragraph_start = 0
    ends = [match.end() for match in re.finditer(r"\r?\n(?:[^\S\r\n]*\r?\n)+", content)]
    for end in [*ends, len(content)]:
        if end - start > limit and paragraph_start > start:
            chunks.append(content[start:paragraph_start])
            start = paragraph_start
        while end - start > limit:
            chunks.append(content[start:start + limit])
            start += limit
        paragraph_start = end
    if start < len(content):
        chunks.append(content[start:])
    return chunks


def summarize(client: LocalClient, path: str | None = None, text: str | None = None,
              focus: str | None = None, max_words: int = 200,
              model: str | None = None) -> dict:
    try:
        return _summarize(client, path, text, focus, max_words, model)
    except Exception as exc:
        return {"error": "summarize_failed", "detail": str(exc)}


def _summarize(client: LocalClient, path: str | None, text: str | None,
               focus: str | None, max_words: int, model: str | None) -> dict:
    content, err = _read_input(path, text)
    if err:
        return err
    ask_for = f"Summarize the document below in at most {max_words} words."
    if focus:
        ask_for += f" Focus on: {focus}."
    ask_for += " Report only what the document says; do not add facts."
    max_tokens = max(256, max_words * 3)
    char_limit = _prompt_char_limit(client, max_tokens)

    def prompt_for(document: str) -> str:
        return f"{ask_for}\n\n<document>\n{document}\n</document>"

    def summarize_document(prompt: str, input_chars: int) -> dict:
        try:
            return client.chat("summarize", prompt, model=model, max_tokens=max_tokens,
                               temperature=0.2, input_chars=input_chars)
        except Exception as exc:
            return {"error": "summarize_failed", "detail": str(exc)}

    prompt = prompt_for(content)
    if len(prompt) <= char_limit:
        return summarize_document(prompt, len(content))

    chunk_limit = char_limit - len(prompt_for(""))
    if chunk_limit <= 0:
        return {"error": "too_large", "detail": "Summary instructions and output exceed the context budget."}
    chunks = _document_chunks(content, chunk_limit)
    max_chunks = _positive_setting("ASK_LOCAL_MAX_CHUNKS", 12)
    if len(chunks) > max_chunks:
        return {"error": "too_large", "chunks": len(chunks),
                "detail": f"Input would take {len(chunks)} chunks (limit {max_chunks})."}

    partials = []
    for index, chunk in enumerate(chunks, start=1):
        result = summarize_document(prompt_for(chunk), len(chunk))
        if "error" in result:
            return {**result, "chunk": index,
                    "detail": f"Chunk {index} of {len(chunks)}: {result.get('detail') or result['error']}"}
        partials.append(result["text"])

    combine_prompt = "Combine these partial summaries into one final summary.\n\n"
    combine_prompt += prompt_for("\n\n".join(partials))
    if len(combine_prompt) > char_limit:
        return {"error": "too_large", "detail": "Combined partial summaries exceed the context budget."}
    result = summarize_document(combine_prompt, len(content))
    if "error" in result:
        return result
    word_limit = max(0, max_words)
    words = result["text"].split(maxsplit=word_limit)
    if len(words) > word_limit:
        result["text"] = result["text"][:-len(words[-1])].rstrip()
    return {**result, "chunks": len(chunks)}


def extract(client: LocalClient, instruction: str, schema: dict, path: str | None = None,
            text: str | None = None, model: str | None = None) -> dict:
    content, err = _read_input(path, text)
    if err:
        return err
    prompt = (f"{instruction}\nAnswer with JSON matching the given schema, using only "
              f"information in the document.\n\n<document>\n{content}\n</document>")
    if len(prompt) > _prompt_char_limit(client, 2048):
        return {"error": "too_large", "detail": "Extraction prompt and output exceed the context budget."}
    out = client.chat("extract", prompt, model=model, max_tokens=2048, fmt=schema,
                      temperature=0, input_chars=len(content))
    if "error" in out:
        return out
    raw = out.pop("text", "")
    try:
        data = json.loads(raw)
    except ValueError:
        return _clean({**out, "error": "invalid_json", "raw": raw[:2000]})
    missing = [k for k in schema.get("required", []) if not (isinstance(data, dict) and k in data)]
    if missing:
        return _clean({**out, "error": "schema_mismatch", "missing": missing, "data": data})
    return {**out, "data": data}


def status(client: LocalClient) -> dict:
    if client.backend == "openai":
        try:
            served = client.http.get("/v1/models", timeout=5).json().get("data", [])
        except (httpx.HTTPError, ValueError) as e:
            return {"error": "backend_unreachable", "detail": f"{OLLAMA_URL}: {e}"}
        return _clean({"backend": "openai", "url": OLLAMA_URL, "default_model": client.model,
                       "models": [{"name": m.get("id")} for m in served]})
    try:
        version = client.http.get("/api/version", timeout=5).json().get("version")
        tags = client.http.get("/api/tags", timeout=5).json().get("models", [])
    except httpx.HTTPError as e:
        return {"error": "ollama_unreachable", "detail": f"{OLLAMA_URL}: {e}"}
    models = [{"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1)} for m in tags]
    return _clean({"version": version, "url": OLLAMA_URL, "default_model": client.model,
                   "models": models})


# --- MCP wiring -------------------------------------------------------------

def build_server():
    import logging

    from mcp.server.fastmcp import FastMCP

    logging.getLogger("httpx").setLevel(logging.WARNING)
    client = LocalClient(http=httpx.Client(base_url=OLLAMA_URL))
    mcp = FastMCP("ask_local", log_level="WARNING", instructions=(
        "Hand bounded, low-stakes subtasks to a local model on this machine: bulk "
        "summarizing, first drafts, classification, structured extraction. Results are "
        "from a small local model — verify anything that matters. Prefer path= over pasting "
        "large text, so the content stays out of your context."))

    @mcp.tool(name="local_status")
    def _status() -> dict:
        """Is the local model backend up, and which models it has."""
        return status(client)

    @mcp.tool(name="ask_local")
    def _ask(prompt: str, system: str | None = None, model: str | None = None,
             max_tokens: int = 1024) -> dict:
        """Send one prompt to the local model and return its answer with token counts."""
        return ask(client, prompt, system, model, max_tokens)

    @mcp.tool(name="summarize_local")
    def _summarize(path: str | None = None, text: str | None = None,
                   focus: str | None = None, max_words: int = 200,
                   model: str | None = None) -> dict:
        """Summarize a text file (read server-side, ≤256 KB) or a text block. Pass exactly one of path/text."""
        return summarize(client, path, text, focus, max_words, model)

    @mcp.tool(name="extract_local")
    def _extract(instruction: str, schema: dict, path: str | None = None,
                 text: str | None = None, model: str | None = None) -> dict:
        """Extract JSON matching a JSON Schema from a file or text block. Output is schema-constrained and checked for required keys."""
        return extract(client, instruction, schema, path, text, model)

    return mcp


if __name__ == "__main__":
    build_server().run()
