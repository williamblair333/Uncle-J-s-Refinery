---
name: verifiable-task
description: Use when about to delegate work to another agent or model — a subagent, agy (ask_agy), the local model (ask_local), Codex, a background job — or when about to report delegated work as done.
---

# verifiable-task

An agent's own "DONE" is not evidence: agy has answered "DONE" after its command was
blocked. Models do best where the result can be checked, so decide the check before you
hand the work off, not after it comes back.

## Before delegating, write three lines

1. **Check:** the command, test, count, regex or exact expected output that proves the
   result. It must be something you can run or compare, not "looks right".
   - Rows in = rows out + rows rejected.
   - Every value matches `^\+[1-9]\d{1,14}$`.
   - `pytest tests/test_x.py` passes.
   - The `path:line` hits match your own search.
2. **Where it runs:** you run it on what comes back. Never the helper reporting on itself.
3. **If it fails:** retry once with the failure quoted, or do the work yourself and say so.

Put the check in the delegation prompt too. A helper that knows the bar does better work,
but its claim to have met the bar still counts for nothing.

**For writing (prose, contracts, docs), don't make the check a list of exact phrases.** A helper
told "I'll search for X" writes X, word for word: on 2026-11-06 agy pasted the brief's
"do NOT make the client indemnify the contractor" into three contract drafts. Check prose by
reading it against the source or the requirement instead. `ask_agy_packet` flags 8+ word runs
copied from the brief as `brief_echoes`.

## Pick the route by whether a check exists

| Task | Route |
|---|---|
| Mechanical (convert, dedupe, rename, count) | Have the helper write a **script**, review the script, run it, check the output. Don't have a model transform the data itself. |
| Checkable (code with tests, a search with known hits) | Delegate with the check in the prompt; run the check yourself. |
| Judgment only (a tagline, a summary, a design call) | No check exists, so this is low-yield to delegate. Treat the result as a draft for the user to pick from, or get a second opinion with the `referee` skill. Say which. |
| Decides something with consequences (a contract term, a security call) | The helper may locate; you read the source it points to before answering. |

**Which model:** in William's repos, `just -f /opt/proj/Uncle-J-s-Refinery/justfile delegate-plan --kind code --level 2 FILES`
picks one from measured results and groups the files to fit its window. Kinds: extract, classify,
lookup, code, review, reason.

## Reporting back

Report what the check measured, not what the helper said: "4,012 rows in, 3,640 out,
372 merged, 0 phone values fail E.164", not "agy says it's done". If the check didn't run,
the task isn't done. Say that.

Then record the result. Delegate tools (ask_agy, ask_codex, ask_heretic, ask_openai, the
local backends) return a `call_id`. After your check runs, call
`delegate_verdict(call_id, passed, check)`: `passed` is whether the answer was right, `check`
is a short label such as `pytest tests/x.py`, never the prompt or the answer. The delegate
log's `ok` only says a reply came back. Verdicts say which helper gets things right, and
routing can only improve once they exist. If `delegate_verdict` isn't in your tool list, the
session started before it existed; skip it.
