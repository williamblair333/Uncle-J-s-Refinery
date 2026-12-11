## 2026-12-10 — Stage 2 review gate script (gates b and c), offline-tested

- **Added:** `docs/quality-framework/stage2/review/` — `review.py` (runner-produced design and adversarial
  review), `bench.py` (N-run verdict bench), prompts, `review.example.toml`, README with the
  ERROR-versus-FAIL table. Stdlib only; separate from the Stage 1 floor gates (no shared code).
- Reviewer is a config knob, `reviewer = "local" | "cloud"`, default local (Heretic over a unix socket);
  cloud refuses without a credential file and needs https. No fallback between them.
- Verdict computed by the script from strict JSON findings: any critical/high finding → FAIL; gate b also
  FAILs on an unanswered design section. Malformed JSON gets one retry, then ERROR.
- Busy reviewer (429/503, timeout, no free `/slots` slot within `max_wait`) → bounded retry with backoff,
  then ERROR `reviewer_busy`; Heretic down → ERROR `reviewer_unavailable`, no retry. Neither is ever a PASS.
- Hardening from an agy security review: duplicate JSON keys and unknown top-level keys rejected,
  chat-template control tokens and hidden Unicode defused, per-run nonce data markers, response size cap
  and wall-clock deadline, credential redaction (also when split by whitespace), exit codes only 0/1/2.
- Runner-owned quota ledger: every call (retries included) is written under `flock` before it is made;
  caps `per_pr` and `per_week` (rolling 7 days); unparseable lines count against both caps.
- 69 offline tests (`python3 -m pytest -q docs/quality-framework/stage2/review`), fake reviewer servers,
  no network.
- **Changed (runner PR):** caps now apply to cloud calls only, as PLAN.md says (`cloud_per_pr` 3,
  `cloud_per_week` 40; the old `per_pr`/`per_week` keys are refused). Local calls are still logged and
  get a runaway guard instead: `local_per_head` = 3 calls per head SHA, retries included. The result logs
  `calls_this_head` and `cloud_calls_this_pr`; a quota error names any unreadable ledger lines. 84 tests.
- `.gitignore`: an exception so the `review/` ignore rule doesn't hide this folder.
- **Added (runner PR):** `stage2/review/deploy/` — `qf-review.yml` (qf-voice workflow template: BASE-commit
  judge, diff as data, `--network none --read-only --cap-drop ALL` container, design job passes when
  `docs/design.md` is unchanged), `qf-review-bridge.service` (socat as `ci-qfgate`, system unit, hardened,
  max 2 connections to Heretic), `test_deploy.py` (12 lint tests). README "Deploy on the host" with by-hand
  install and undo. 96 tests.
