#!/usr/bin/env python3
"""Stop hook: a reply that recommends named tools nobody scanned for gets one forced retry.

2026-11-30, Refinery: asked how the local model could run Uncle J's tools, the session answered
"run a different agent harness ...: opencode or Goose" from memory. William: "these are top
candidates based on your research?" They weren't; no search had run. The alternatives-scan
skill and its download gate exist, but the skill loads only when a prompt matches, and the gate
fires only on a download. Nothing watched the moment the session itself recommended a tool.
The scan, run afterwards, found a better-fitting backup (Qwen Code) and a setting that fixes
llama.cpp's prompt cache (CLAUDE_CODE_ATTRIBUTION_HEADER=0).

It fires when a sentence both recommends (use / try / switch to / my recommendation ...) and
frames a tool choice (agent / tool / library / harness ...), and names something that is neither
part of this stack nor covered by an alternatives scan recorded in the last SCAN_HOURS hours.
It blocks once; the retry either runs the scan or drops the unvetted names.

Kill switch: TOOL_PICK_GATE=off. Hits are logged (cwd, chars, names) to
~/.claude/state/tool-pick-gate.jsonl. Bench: `just tool-pick-gate-bench` replays transcripts.
"""
import argparse
import glob
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "features" / "prompt-triggers"))
from workaround_scan import _is_prompt, _texts, turn_text  # noqa: E402
import alternatives_scan as scan  # noqa: E402

LOG = Path(os.environ.get("TOOL_PICK_GATE_LOG")
           or Path.home() / ".claude" / "state" / "tool-pick-gate.jsonl")
SCAN_HOURS = 12

# Already part of this stack (or the host): naming them is using them, not picking them.
KNOWN = {
    "claude", "claudecode", "anthropic", "opus", "sonnet", "haiku", "fable", "jcodemunch",
    "jdocmunch", "jdatamunch", "serena", "memweave", "context7", "duckdb", "motherduck", "agy",
    "antigravity", "gemini", "codex", "openai", "chatgpt", "heretic", "ollama", "llamaserver",
    "llamacpp", "qwen", "comfyui", "chatterbox", "whisper", "delegate", "asklocal", "askagy",
    "askcodex", "askheretic", "just", "justfile", "git", "gitea", "github", "gh", "docker", "dcup",
    "uv", "uvx", "pip", "npm", "npx", "node", "python", "python3", "pytest", "bash", "shellcheck",
    "jq", "curl", "systemd", "cron", "telegram", "partikus", "freecad", "lanscout", "spore",
    "autark", "mkosi", "ansible", "klarheit", "tabby", "firefox", "linux", "debian", "nvidia",
    "cuda", "mcp", "skill", "skills", "hooks", "hook", "proxy", "localclaude",
}

# Code blocks, quotes and table rows (a comparison table reports, it doesn't pick).
_MENTION = re.compile(r"```[\s\S]*?```|^[ \t]*>[^\n]*$|^[ \t]*\|[^\n]*$", re.M)
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)")
RECOMMEND = re.compile(
    r"\b(?:i(?:['’]d|\s+would)\s+(?:use|try|pick|go\s+with|start\s+with|recommend|suggest)"
    r"|(?:my\s+)?recommend(?:ation|ed|s)?|i\s+suggest|suggest(?:ed|ion)"
    r"|\btry\b|switch\s+to|move\s+to|go\s+with|consider|candidates?"
    r"|(?:options?|alternatives?|choices?)\s*(?:are|include|:)"
    r"|instead[,:]?\s+(?:use|run|try)|use\s+(?:a\s+|an\s+)?(?:different|another|other)"
    r"|run\s+(?:a\s+|an\s+)?(?:different|another|other)|worth\s+(?:a\s+)?(?:look|trying|testing))\b", re.I)
# Advice against a tool isn't a pick (Codex review 2026-11-30: "I don't recommend **opencode**").
NEGATED = re.compile(r"\b(?:don['’]?t|do\s+not|wouldn['’]?t|would\s+not|never|not)\s+"
                     r"(?:recommend|suggest|use|try|pick|go\s+with|switch\s+to)\b", re.I)
TOOLISH = re.compile(
    r"\b(?:tools?|agents?|harness(?:es)?|clis?|librar(?:y|ies)|frameworks?|engines?|apps?|packages?"
    r"|plugins?|extensions?|servers?|services?|runtimes?|routers?|backends?|ides?|editors?"
    r"|databases?|stores?)\b", re.I)
# Names: **bold** (not a "**Label:**"), or the words on each side of " or ". Code spans are left
# out: the bench (2026-11-30) showed them to be identifiers and commands, not picks.
BOLD = re.compile(r"\*\*([^*\n]{2,40})\*\*(:?)")
OR_PAIR = re.compile(r"\b([A-Za-z][\w.+-]{2,30})\s+or\s+([A-Za-z][\w.+-]{2,30})\b")
_DICT_PATH = Path(os.environ.get("TOOL_PICK_DICT", "/usr/share/dict/words"))
_dict_cache: set[str] | None = None


def _is_word(w: str) -> bool:
    """A plain English word ("router", "switch")? No dictionary on this host: nothing is."""
    global _dict_cache
    if _dict_cache is None:
        try:
            _dict_cache = {ln.strip().lower() for ln in _DICT_PATH.open(errors="replace")}
        except OSError:
            _dict_cache = set()
    return w.lower() in _dict_cache
STOP = {"not", "the", "and", "this", "that", "one", "both", "either", "neither", "use", "run", "local",
        "more", "less", "later", "now", "here", "there", "them", "it", "its", "you", "your", "my", "our",
        "yes", "no", "maybe", "true", "false", "none", "all", "any", "some", "other", "another",
        "first", "second", "next", "before", "after", "test", "tests", "fix", "build", "plan"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _namelike(raw: str) -> str | None:
    s = raw.strip().strip(".,:;()")
    if not s or " " in s.strip() and len(s.split()) > 3:
        return None
    if re.search(r"[/\\=$<>{}]|^\.|^-|\.(?:py|sh|md|json|toml|ya?ml|txt|jsonl)$|^\d|:\d", s):
        return None  # a path, flag, command, port or number: not a product name
    n = _norm(s)
    if len(n) < 3 or n in STOP or n in KNOWN:
        return None
    return s


def picked_names(text: str) -> list[str]:
    """Names this reply recommends that aren't part of the stack."""
    if not isinstance(text, str) or not text:
        return []
    out: list[str] = []
    for sent in _SENTENCES.split(_MENTION.sub(" ", text)):
        if not (RECOMMEND.search(sent) and TOOLISH.search(sent)) or NEGATED.search(sent):
            continue
        cands = []
        for body, colon in BOLD.findall(sent):
            words = [w.strip(".,;!?") for w in body.split()]
            if colon or body.rstrip().endswith(":") or len(words) > 3:
                continue  # a label ("**My recommendation:**"), not a name
            if len(words) > 1 and not all(w[:1].isupper() for w in words):
                continue  # "**Backup worth testing**" is a phrase; "**Qwen Code**" is a name
            if len(words) == 1 and _is_word(words[0]):
                continue  # "**Ignored**", "**why**"; a "Goose" still comes in through " or "
            cands.append(body)
        for a, b in OR_PAIR.findall(sent):
            # a name is capitalised or not a dictionary word: "opencode or Goose", not "router or switch"
            cands += [w for w in (a, b) if w[:1].isupper() or not _is_word(w)]
        for c in cands:
            n = _namelike(c)
            if n and _norm(n) not in {_norm(x) for x in out}:
                out.append(n)
    return out


def unscanned(names: list[str], now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    fresh = [r for r in scan.recent_scans(now) if now - float(r.get("ts", 0)) <= SCAN_HOURS * 3600]
    return [n for n in names if not scan.covering_scan(n, fresh)]


REASON = (
    "This reply recommends tools that no alternatives scan covers: {names}. Naming tools from "
    "memory as the pick is how 2026-11-30's opencode/Goose answer went wrong. Before stopping, "
    "either run the alternatives-scan skill (search, read the top candidates' docs, record the "
    "scan) and answer from its table, or remove the recommendation and say what you'd need to "
    "check first. If these names are already-installed tools you're using rather than picking, "
    "say so in one line and stop."
)


def decide(hook: dict) -> dict | None:
    if hook.get("stop_hook_active") or os.environ.get("TOOL_PICK_GATE") == "off":
        return None
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return None
    text = hook.get("last_assistant_message")
    text = text if isinstance(text, str) else ""
    path = hook.get("transcript_path")
    if not text and isinstance(path, str) and path:
        text = turn_text(Path(path))
    names = unscanned(picked_names(text))
    if not names:
        return None
    return {"decision": "block", "reason": REASON.format(names=", ".join(names[:8]))}


def _log(hook: dict, names: list[str]) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        msg = hook.get("last_assistant_message")
        with LOG.open("a") as f:
            f.write(json.dumps({"ts": round(time.time(), 1), "cwd": hook.get("cwd"),
                                "chars": len(msg) if isinstance(msg, str) else 0, "names": names}) + "\n")
    except OSError:
        pass


def replay(paths) -> dict:
    """Each turn's assistant text before a typed prompt: would the gate fire (ignoring scans)?

    The whole turn, not its last block: a Stop hook's forced retry ("Checked: nothing to correct")
    often ends the turn after the reply the gate would have seen."""
    out = {"turn_ends": 0, "fired": 0, "samples": []}
    for path in paths:
        last = ""
        try:
            lines = open(path, errors="replace").read().splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("isSidechain"):
                continue
            if e.get("type") == "assistant":
                t = "\n".join(_texts((e.get("message") or {}).get("content")))
                if t.strip():
                    last = f"{last}\n\n{t}" if last else t
            elif _is_prompt(e) and last:
                out["turn_ends"] += 1
                names = picked_names(last)
                if names:
                    out["fired"] += 1
                    reply = "\n".join(_texts((e.get("message") or {}).get("content"))).strip()
                    out["samples"].append({"names": names, "reply": reply[:80], "path": os.path.basename(path)})
                last = ""
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", action="store_true", help="bench on real transcripts")
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--samples", type=int, default=25)
    args = ap.parse_args(argv)
    if args.replay:
        cutoff = time.time() - args.days * 86400
        paths = [p for p in glob.glob(str(Path.home() / ".claude/projects/*/*.jsonl"))
                 if os.path.getmtime(p) >= cutoff]
        r = replay(paths)
        n = r["turn_ends"] or 1
        print(f"{len(paths)} transcripts, {r['turn_ends']} turn ends, fired {r['fired']} "
              f"({100 * r['fired'] / n:.2f}%)")
        for s in r["samples"][-args.samples:]:
            print(f"  {s['names']} => {s['reply']!r}".replace("\n", " "))
        return 0
    try:
        hook = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(hook, dict):
        return 0
    verdict = decide(hook)
    if verdict:
        _log(hook, picked_names(hook.get("last_assistant_message") or ""))
        print(json.dumps(verdict))
    return 0


if __name__ == "__main__":
    sys.exit(main())
