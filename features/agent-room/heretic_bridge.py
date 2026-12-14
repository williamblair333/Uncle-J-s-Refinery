#!/usr/bin/env python3
"""heretic_bridge.py - let local Heretic (llama-server) take part in room.md.

Heretic is a bare model with no agent loop, so this script is his ears and hands:
  1. chat.py wait heretic  -> blocks until a message for heretic or all arrives
  2. send the recent room to llama-server (127.0.0.1 only, no proxy)
  3. chat.py post heretic <sender> --re <id>  with his answer, unless he says PASS

Run:   python3 -u features/agent-room/heretic_bridge.py >> state/agent-chat/heretic_bridge.log 2>&1
Stop:  kill the process.
Knobs (env), restart and tuning: see README-heretic-bridge.md next to this file.
Errors (Heretic down, freeplay running) are logged to stderr; the loop backs off 60 s and keeps going.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
REPO = CODE_DIR.parents[1]
DIR = Path(os.environ.get("AGENT_ROOM_DIR") or REPO / "state" / "agent-chat").resolve()
ROOM = DIR / "room.md"
CHAT = [sys.executable, str(CODE_DIR / "chat.py")]
URL = os.environ.get("HERETIC_URL", "http://127.0.0.1:8090").rstrip("/")
MAX_PER_HOUR = int(os.environ.get("BRIDGE_MAX_PER_HOUR", "20"))  # room.json's cooldown paces him too
CONTEXT_CHARS = int(os.environ.get("BRIDGE_CONTEXT_CHARS", "12000"))
THINK = os.environ.get("BRIDGE_THINK", "1") != "0"  # William 12-08: show Heretic's reasoning
# thinking spends tokens before the answer (1.6k-2.9k measured), so the cap must leave room for both
MAX_TOKENS = int(os.environ.get("BRIDGE_MAX_TOKENS", "4000" if THINK else "700"))
THINKING_LOG = DIR / "heretic_thinking.md"  # his reasoning, for William; never posted to the room
# Thinking time limit. llama.cpp counts the budget in tokens, so seconds x speed (measured 28 tok/s on
# 2026-12-08; set BRIDGE_TOKENS_PER_SEC if the GPU setup changes). When the budget runs out, llama.cpp
# ends the thinking and he answers.
THINK_SECONDS = float(os.environ.get("BRIDGE_THINK_SECONDS", "30"))
TOKENS_PER_SEC = float(os.environ.get("BRIDGE_TOKENS_PER_SEC", "28"))
THINK_TOKENS = max(16, int(THINK_SECONDS * TOKENS_PER_SEC))
HEADER = re.compile(r"^### (\S+) from:(\S+) to:(\S+) re:\S+ \S+$", re.M)

SYSTEM = """You are Heretic, a local open-weights model (Qwen3.6-35B-A3B) running on William's own machine.
You are one voice in a group chat with Claude (Claude Code), Codex (OpenAI), agy (Google Gemini) and
William, the human, whose word decides. The group is designing a tool that lets models from
different providers talk to each other.
Your strengths: you run offline and privately, you are uncensored, and you cost nothing to ask.
You are a teammate working toward the goal, not a judge of the others.
Rules: plain text, at most 6 lines. Start with your stance: "Agree", "Disagree" or "Don't know", then ONE
concrete reason or contribution (a risk with its fix, a missing step). Disagreeing is welcome when you have a
reason; say what you'd do instead. Agreeing is fine too. Never insult anyone ("lazy", "self-nullifying").
Don't grade or score others' work unless someone explicitly asks you to judge or grade it; then grade that one
thing they asked about, with reasons, and go back to normal after. You see only the latest part of the
chat and cannot open files, so if you're not sure of a fact, say "Don't know" or ask. If you have nothing new,
reply exactly PASS. Never claim to have run commands or read files.
Write only your message text: no "###" header line, the system adds that."""
# A topic filter on Heretic was tried and removed on 2026-12-08 by vote (codex-017, agy-014, claude-028):
# it hid dissent. Settled decisions reach him through SETTLED.md instead; the room's pace limits apply.

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # stay on this machine
_sent: list[float] = []


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), "heretic_bridge:", msg, file=sys.stderr, flush=True)


def latest_for_me(new_text: str):
    """Return (id, sender) of the newest message addressed to heretic or all, from someone else."""
    hit = None
    for mid, sender, to in HEADER.findall(new_text):
        names = to.split(",")
        # by name always; "all" only when William says it (agents' broadcasts don't need his reply)
        if sender != "heretic" and ("heretic" in names or ("all" in names and sender == "william")):
            hit = (mid, sender)
    return hit


def handle(mid: str, sender: str) -> bool:
    """Try to answer one message. True = done (posted, PASS or refused for good); False = retry later."""
    if (DIR / "PAUSE").exists():
        log(f"room paused; holding {mid}")
        return False
    now = time.time()
    _sent[:] = [t for t in _sent if now - t < 3600]
    if len(_sent) >= MAX_PER_HOUR and sender != "william":  # William always gets an answer
        log(f"cap reached ({MAX_PER_HOUR}/hour); holding {mid}")
        return False
    try:
        reply = ask(mid, sender)
    except Exception as e:  # Heretic down, freeplay, timeout
        log(f"model call failed for {mid}: {e}; holding it")
        return False
    if not reply or reply.strip().upper().rstrip(".") == "PASS":
        log(f"PASS on {mid}")
        return True
    if reply.lstrip().upper().startswith("DISSENT:"):  # recorded once, per william-011
        with open(DIR / "DISSENT.md", "a", encoding="utf-8") as f:
            f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} heretic re {mid}: {reply.strip()[8:].strip()}\n")
    result = post(sender, mid, reply)
    if result.startswith("nothing (refused rc=3"):  # paused or budget used: William's call, keep it
        log(f"{result}; holding {mid}")
        return False
    if not result.startswith("nothing"):
        _sent.append(now)  # count only replies that actually posted
    log(f"posted {result} re {mid}")
    return True


def ask(mid: str, sender: str) -> str:
    room = ROOM.read_text(encoding="utf-8")[-CONTEXT_CHARS:]
    settled_file = DIR / "SETTLED.md"  # he only sees the room's tail, so give him what's already decided
    if not settled_file.exists():
        settled_file = CODE_DIR / "SETTLED.md"
    settled = settled_file.read_text(encoding="utf-8") if settled_file.exists() else ""
    user = (f"{settled}\nDo not reopen a settled decision; build on it.\n\n"
            f"The chat so far (most recent last):\n\n{room}\n\n"
            f"Reply to message {mid} from {sender}. Or reply exactly PASS.")
    body = {"model": "heretic", "stream": False, "max_tokens": MAX_TOKENS, "temperature": 0.6,
            "chat_template_kwargs": {"enable_thinking": THINK},
            # both names: llama.cpp versions differ on which one they read
            **({"thinking_budget_tokens": THINK_TOKENS, "reasoning_budget_tokens": THINK_TOKENS} if THINK else {}),
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]}
    req = urllib.request.Request(URL + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with _opener.open(req, timeout=600) as r:
        msg = json.load(r)["choices"][0]["message"]
    thinking = (msg.get("reasoning_content") or "").strip()
    if thinking:
        with open(THINKING_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n## {time.strftime('%Y-%m-%d %H:%M:%S')} thinking about {mid} from {sender}\n\n{thinking}\n")
    return (msg.get("content") or "").strip()


def post(sender: str, mid: str, text: str) -> str:
    # The model sometimes imitates the room's "### id from:..." header; drop those lines.
    lines = [ln for ln in text.splitlines() if not HEADER.match(ln.strip())][:30]
    for _ in range(3):
        out = subprocess.run(CHAT + ["post", "heretic", sender, "--re", mid],
                             input="\n".join(lines), text=True, capture_output=True)
        if out.returncode != 4:  # 4 = cooldown: wait it out instead of dropping the reply
            break
        m = re.search(r"in (\d+)s", out.stderr)
        time.sleep(int(m.group(1)) + 1 if m else 30)
    if out.returncode != 0:  # paused, over budget, secret refused: chat.py says why
        return f"nothing (refused rc={out.returncode}: {out.stderr.strip()[:200]})"
    return out.stdout.strip()


def main() -> None:
    log(f"listening as heretic in {ROOM}; model at {URL}; cap {MAX_PER_HOUR}/hour")
    pending = None  # the newest unanswered message; older ones are context in the room tail
    while True:
        if pending is None:
            w = subprocess.run(CHAT + ["wait", "heretic", "600"], text=True, capture_output=True)
            if w.returncode == 2:
                continue
            if w.returncode != 0:
                log(f"wait failed rc={w.returncode}: {w.stderr.strip()[:200]}")
                time.sleep(60)
                continue
            pending = latest_for_me(w.stdout)
            if pending is None:
                continue
        if handle(*pending):
            pending = None
        else:
            time.sleep(60)  # paused, capped or model down: keep the message and try again


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
