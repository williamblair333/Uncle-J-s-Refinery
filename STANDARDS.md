# Standards — Uncle J's Refinery

The bar is set from the seats of a platform/SRE engineer, an LLM-evaluation engineer, a release
engineer and a security engineer. Each would already have these in place for a personal agent
platform that one person runs unattended across three hosts.
**Goal** (PRODUCT.md): agents in any repo get structured retrieval instead of brute-force
reading, and the person supervising them gets work that is checked before it's called done.
That has to hold offline, at low token cost, without William having to notice things.
Items are ranked by their impact on that goal, highest first. Written 2026-10-31 with
`expert-bar` + `think-wider`.

## How this bar was widened (think-wider, 2026-10-31)

- **Shape:** one owner runs a fleet of semi-reliable automated workers. Their output has to
  be trusted without the owner watching, and they should raise what's missing before he asks.
- **Aviation FOQA** (routine flight-data monitoring) flags exceedances in normal flights
  before they become incidents. Here: mine every transcript for exceedances on a schedule (meta-questions,
  workarounds, takeovers). Don't wait for William to notice.
- **Manufacturing SPC** puts control limits on a rate, and a point outside the limits triggers
  action. Here: `just offload`, `workaround-bench` and `check-bench` print numbers, but nothing
  alerts when one drifts.
- **Financial audit** samples closed transactions at random, and the sampling is done by someone other than the preparer. Here:
  a weekly random sample of "done" claims gets re-checked by a different model.
- **Medicine M&M:** every case ends in a control, not a lesson. This is partly in place already (bench-not-watch).
- **First principles:** William's attention is the scarce resource, and it only reaches problems
  through pushes (Telegram) and session-start notices. Anything that needs him to go and look will be missed.
- **Outside view:** DORA's 2019 and 2021 State of DevOps reports put elite teams' change-failure rate in the
  0–15% band. Here, 30 of 154 merges in October (19%) were `fix` PRs. That's a loose proxy, since
  not every fix repairs a recent change, but it points to the gates ranked first below.

```yaml
phase: trustworthy unattended — behaviour measured, regressions caught first
standards:
  - id: full-suite-in-ci
    area: release
    bar: Every push runs the whole pytest suite (`just test`), not only skill frontmatter and shell lint
    why: a release engineer never merges on tests that only ran on the author's machine
    status: done
    evidence: .github/workflows/ci.yml (test-suite job runs all of tests/, on the GitHub mirror). Red on main from at least 11-04 until #315 with no alert, because merges happen on Gitea, which shows no CI result; the alert belongs to rate-control-limits; locally, the push-runs-tests preflight gate (.claude/preflight.toml → scripts/preflight_push_tests.py; tests/test_preflight_push_tests.py) runs the tests touching the changed files before every git push and blocks on failure (added after two failing pushes on 2026-12-05)
  - id: meta-question-rate
    area: evaluation
    bar: William's meta-questions ("why didn't you…", "why did I have to ask") are counted per session every week from transcripts, with a trend in the Monday report
    why: it's the outcome metric for anticipation; the expert bar and think-wider have no score without it
    status: done
    evidence: scripts/meta_questions.py (just meta-questions; line in features/focus-check/focus-check.sh, Monday 08:00; precision 23/27 measured 10-31; recall estimated at 29/~34)
  - id: no-permission-asks
    area: evaluation
    bar: A turn that ends asking permission for reversible, agreed work is caught by a program at that moment, with its fire rate and refusals benched on real transcripts
    why: William's attention is the scarce resource; about 9% of answered turn ends asked him something, and just-do-it only loads when a prompt triggers it, never when a session writes the question
    status: done
    evidence: scripts/ask_gate.py (Stop hook via install-reliability.sh; just ask-gate-bench; tests/test_ask_gate.py); complaint detection in features/prompt-triggers/meta_trigger.py (tests/test_meta_trigger.py)
  - id: alternatives-before-adoption
    area: evaluation
    bar: Nothing new is downloaded, cloned or installed (and no tool is judged) until a recorded scan from the last 14 days lists what else does the same job, judged against William's goal
    why: a technology lead surveys the field before committing a team-day; 2026-11-02 benched Strata for a day while Avalon was one GitHub search away
    status: done
    evidence: features/prompt-triggers/alternatives_gate.py (PreToolUse Bash; tests/test_alternatives_scan.py), alternatives-scan route in features/prompt-triggers/skill_router.py, global-skills/alternatives-scan/SKILL.md
  - id: tools-served-not-shared-edited
    area: platform
    bar: Other projects use the Refinery's tools freely but change them only through a PR from their own worktree or a request to Uncle J; no outside session edits the main checkout
    why: a platform team owns its tools and reviews outside changes (inner-source OWNERS); 11-28 write-well upgraded ComfyUI straight in the main checkout beside other sessions' work, then three permission round trips followed
    status: done
    evidence: scripts/session_edit_guard.py tool_owner_reason + .claude/tool-owner (tests/test_session_edit_guard.py test_tool_owner_*); inbox notice at session start via features/product-quality/hooks/product-md-check.sh; rule in CLAUDE.md "Another project's tools"
  - id: behaviour-bench-per-hook
    area: evaluation
    bar: Every hook or skill that changes agent behaviour has a replay bench on real transcripts that reports its fire rate and false hits
    why: an LLM-eval engineer ships no prompt change without a regression set
    status: done
    evidence: "just hook-bench (scripts/hook_bench.py; replays PreToolUse/PostToolUse/UserPromptSubmit/Stop through every settings.json hook in a sandbox, PostToolUse opt-in via post_tool_replay; counts output the harness drops as 'ignored'; labels in bench/hook-labels.jsonl). Use just hook-bench --hook NAME --against REF to check which past events a working tree change newly blocks or allows. Skills since 2026-11-01: each call is keyed with the prompt that led to it and labelled (404 of 408 calls in 30 days; pre-mortem 2/140 false, 9 false overall). SessionStart replay since 2026-12-06 (hook_bench.py --event SessionStart; one startup event per session plus one per compaction, 14 days) - 259 sessions, product-md-check fires on 88 percent (median 1026 bytes injected, 110 ms), tool-recipes 10.8 percent (238 bytes), 0 errors. The 361 SessionStart outputs of the 14 days to 2026-12-26 are 36 different ones, read for their wording - 6 of the 361 said 'false claim' for evidence that names no file, fixed that day. The open counts were recounted for every project under /opt/proj without the YAML reader and agree; three files couldn't be read, and the message now gives the line. Since 2027-01-01 a resume is counted too (the transcript records it when a hook prints something), and the report lists what every SessionStart hook really printed, so the ones that aren't replayed are measured as well. 14 days, each different text read - 139 health messages, 17 of which hid the failing check behind an unrelated OK (fixed); 137 finish-plan messages; 34 jcodemunch snapshots, 26 of them another session's (that hook is taken out by refinery-doctor); skill-manager and review-check never printed. Stop hooks benched 2026-12-05 on 14 days with rules written before labelling (review/quality-framework/stage4/stop-hook-benches.md) - ui-steps-scan 9 of 12 true, tool-pick-gate 1 of 2, ask-gate 0 of 3 (fixed in #513), self-check 45 percent correction yield (scripts/self_check_yield.py). Real-fire benches 2026-12-06 for the three busiest guards (scripts/guard_fire_bench.py; 14 days; 25 fires each with the log join verified, blind labels, rule written first) - fire rate grep-guard 4.6 percent of Bash calls with 32 percent false hits, surface-write-guard 2.1 percent with 72 percent, edit-surface-guard 3.6 percent of Edit and Write calls with 5 percent. Fire rates over the 14 days to 2026-12-26, rotated logs included - grep-guard 2.9 percent, surface-write-guard 1.8, edit-surface-guard 1.8, stall-guard 0.7, credential-guard 0.3 (the 3-day rates given here before were too low, since the bench read only the live log, which had rotated); an old-against-new replay of 1,786 real commands removed 26 of 220 grep-guard refusals, all prose or data reads. Same day, all 39 replayable hooks over 2 days - 0 errors. A file name inside sed's own search text no longer counts as a write target in surface-write-guard - of 1,125 real sed -i commands in 6 days, 38 of 195 refusals went away, each an edit of a note or a scratch file; the 157 left were read, and nearly all are real script edits, about 20 are scratch files. offload-check, 14 days of transcripts - 53 refusals of a subagent (a copied transcript counts twice), 17 then went to another model and 29 came back with a reason, mostly that the other quotas were used up. stall-guard, the 33 refusals from 2026-12-25 14:07 to 12-26 read (138 in 14 days) - two kinds were false and are gone (a fixed short wait, a job whose status is printed first); on 76,849 real calls of 45 days, 78 distinct commands are no longer refused and none is newly refused. credential-guard, 100 refusals of 14 days joined to their calls and labelled by one reader, rule written first, not blind - 46 would have touched a credential file, 54 only named one (a search pattern, a log note). Left as it is on purpose - a false refusal costs one retry, and an earlier try at telling the two apart let real reads through. delete-guard, 48 refusals of the same 14 days labelled the same way - 34 would have deleted something that isn't temporary, 8 not, 6 unclear. answer-first, 21 refused mid-turn messages read by one reader - 15 were refused rightly, 6 had answered already, and all 6 are older than its fix of 2026-12-22; 9 more turns were unclear. 2026-12-26 - pipe-to-shell-guard's 8 refusals were false, 6 now pass; the read guard (grep-guard) guessed a search's size, and measuring it lets 102 of 376 refused commands through (tests/test_grep_guard_small_reads.py). 2026-12-27, 30 days, one reader, rule written first, not blind - workaround-scan stopped 82 different replies and 23 were real workarounds, 6 more took the route the guard itself names; it now stops 26 of them with 20 of the 23 kept, and on 3,569 older replies it stops 24 instead of 97. skill-router named skills on 50 different prompts, 25 wrongly (pasted blocks and worker start-up briefs were 18), 3 unclear; it now names them on 29 with every right one kept. session-edit-guard, invention-guard and the inline rm guard refused 15 events in a 4-day replay, but only the 4 by invention-guard had happened live, and 1 of those was false; session-edit-guard also refuses a session's own worktree in a project with another live session, which the rules allow, though never live in those days, so it is left as it is. self-check over 14 days - 995 live checks, 566 answered with nothing to correct and 429 otherwise; of 30 of those read at random, 27 were real corrections, so it stays. preflight-gate, 83 refusals from 2026-12-13 to 12-25 joined to their commands and sorted by the reason it gave - 78 were pushes (53 with other commands in front, which it wants run first; 21 whose tests need more than its 90 s; 4 with a failing test) and 5 were other projects' gates. None since, because branches now leave through agent. self-work-budget, 14 days - after 11.8 percent of 296 reminders the session delegated within 5 calls, against 7.7 percent of 4,342 like moments without one (same sessions, 20 to 100 calls since the last delegation); a small gain, and calls in one session are not independent. handoff-watch-check, 133 stops from 2026-12-16 to 12-27, rule written first - 84 false (60 had a live watch on the log, 24 approval requests, judged from the text around them, mostly already said what merges the PR); 82 of the 133 now pass. verify-before-delegate refuses a session's first hand-off whatever it says - in 73 sessions 63 then opened the skill, and in 39 of the 71 that went on, the brief had changed or a file was written first. sudo-handoff-check has stopped 4 replies in all, too few to judge. 2027-01-01, live refusals of 30 days read for the hooks that had no bench yet, one reader, rule written first, not blind - alternatives-gate 18, of which 12 were clones of a local folder, 3 pulls of a newer version of an image in use and 1 a new tool; the local ones pass now. commit-doc-guard 13, of which 2 were its own crash on quotes, one still there and fixed the same day. approval-gate 29, all in the Refinery's own sessions - 6 were a test series, the other 23 came from 7 freezes, mostly set off by the manager's own notes; it is left as it is, since it is a security guard. token-guard 5 and publish-guard 1 are too few to judge. Replays of 500 events over 14 days - scan-commit, push-guard, exfil-guard, bypass-flag-guard, action-guard, ram-gate and scan-secrets did not fire, 0 errors. Read on 2027-01-01 - skill-gate, 56 refusals, nearly all from pasted text, notices and worker briefs, fixed since 12-27, and 3 from a handoff pickup, fixed in #1094; dcup-guard, 7 different ones, all right; meta-trigger, 29 fires, 3 wrong, left as it is; skill-name-trigger, 33 fires, 11 of them one test prompt and most others pastes and briefs, fixed in #1094 (12,607 real prompts, old against new, 21 changed, all rightly). alternatives-gate, 18 refusals in 30 days, 12 of them clones of a local folder, fixed in #1091. delegate-trouble, 85 messages in 14 days, 30 of them telling the session to report a broken backend, 9 of those wrongly (the caller's own mistake), fixed the same day. chance-check was benched twice and never wired in, and unpushed-warn only shows a line to the person, so neither steers a session. The bench's skip list, read on 2027-01-01 against 14 days of transcripts, held hooks that do steer. The three standing reminders printed on all 5,285 prompts, 2,792 of them automated notices; refinery-doctor's standing-reminders check silences them there, and the bench replays them now. jcodemunch's subagent briefing printed 36 times, 24 with the right project, 12 with only its tool list, never another project; its task report never printed. Its 166 hints in front of grep, find and Read were all read - of the 154 on a shell command, 71 searched code, 73 notes, logs or settings, where it names the wrong tool, and 10 both or neither; the session's next calls used jcodemunch after 27 of the 166, no more often for code (6 of 71) than for notes (13 of 73). It doesn't steer, costs 90 KB in 14 days and stays; grep-guard is the hook that stops big searches. Two Stop hooks that talk to the person, 30 days - pr-check, a leftover no installer writes, asked for a GitHub PR 1,260 times and couldn't see a Gitea one, and refinery-doctor's pr-check-hook check takes it out; unpushed-warn spoke 622 times about 132 different session, branch and count combinations, and now speaks once per session and commit (tests/test_unpushed_warn.py). session-end-check's stop message last went out on 2026-11-30, and pr-gate-guard has had nothing to judge in 30 days, since no session ran gh pr create; PRs leave through agit_handoff.py, which has its own gate. prompt-injection-defender warned 36 times in 30 days, 33 times on our own notes, code and tool output and 3 times on product documentation, never on an attack; it blocks nothing and costs one line, so it stays. The context line (context-pct-prompt) asked 9,172 times in 30 days for a reply that starts with the percentage, and 6,161 did. pretool-guard only starts the guards named above. tests/test_hooks_have_evidence.py fails when a hook script in hooks/ isn't named here"
  - id: skills-red-green
    area: evaluation
    bar: Every global skill a session can start by itself has a recorded baseline (without the skill) and a passing run with it
    why: an untested skill is untested code; most skills here were written without a baseline
    status: done
    evidence: scripts/skill_red_green.py (bench/skill-red-green, tests/test_skill_red_green.py). 2026-12-05 - the three most invoked skills (pre-mortem 222, session-end-checklist 114, just-do-it 93 calls in 30 days) recorded on 2 pressure prompts each - 5 of 6 red fail and green pass, 1 had no pressure, 0 green failures. think-wider (10-31) also has RED/GREEN. 2026-12-26 - 40 of the 94 global skills have a case, and every skill the model can start by itself is among them. The other 54 are switched off for the model (disable-model-invocation), three of them since that day because sessions used them 0 or 1 times in three months (manager-merge-and-handoff-loop, review-queue-triage, stack-not-at-head-remediation). Rounds 5 and 6 ran 11 skills - 10 are needed and work, and cross-session-request-triage shows no difference, because the global rules already make a session refuse a relayed approval. Round 7 ran two more - post-upgrade-mcp-integration is needed and works, and writing-for-agents shows no difference in either of its two cases. 2027-01-01 - all 39 skills the model can start have both runs stored, and tests/test_skill_red_green.py fails when one doesn't. Skills only a person can start (55, disable-model-invocation) are left out of the bar since 2027-01-02, William's decision - 1,605 transcripts on the main PC show three of them used, once each. One that is switched on for the model again needs both runs, or the same test fails
  - id: clean-machine-gate
    area: release
    bar: A clean-container install passes before any PR that touches install, hooks or settings merges
    why: PRODUCT.md promises a 900 s clone-to-working install on a fresh machine
    status: done
    evidence: scripts/clean-install-gate.sh (just install-gate) runs the real installer in a fresh container and records a pass for HEAD in state/clean-install-gate.json. scripts/agit_handoff.py, the way every PR leaves this account since 2026-12-19, and scripts/gitea_pr.py open refuse a branch that changes install, hook or settings files without a pass for its commit (tests/test_agit_handoff.py, tests/test_gitea_pr.py, tests/test_clean_install_gate_verdict.py). From 2026-12-19 to 2026-12-26 the hand-off didn't ask, and gitea_pr.py accepted the first-run gate's report, which doesn't run the installer. Since 2026-12-31 the CI job Clean install runs the same gate on every PR that changes those files, and the merge bot waits for every CI status, so a PR opened another way is stopped too. Its first full run was #1093 on 2027-01-01, 426 s of the 900 s allowed, passed. The container leaves out what it can't have - a Context7 key, MotherDuck and ask_local (--skip-optional), and the jcodemunch watch service, which needs systemd
  - id: installers-idempotent
    area: release
    bar: Re-running any installer leaves tracked files byte-identical
    why: features/skill-manager/install.sh rewrote .claude/settings.json on 10-31, reordering hooks and dropping the cross-platform guard
    status: done
    evidence: "scripts/idempotence-gate.sh (just idempotence-gate; runs install.sh, install-reliability.sh and the feature installers install.sh calls twice in a clean container and compares snapshots; tests/test_idempotence_gate.py). Merged in #509. First container run 2026-12-05 passed (77 s) with 117 files under ~/.claude, 36 hook commands in 9 events and 14 crontab lines identical across both runs, clean tree. Since 2026-12-26 it runs all 18 feature installers (fake secrets, and gh, journalctl, systemctl and curl shims inside the container) and also compares what they write outside ~/.claude (Codex's config, user services, .env); a test compares its list with features/*/install.sh. focus-check has no installer"
  - id: rate-control-limits
    area: operations
    bar: Delegate status ERROR streaks and silent guards page William via Telegram. Delegation success drops, guard block spikes and self-check correction increases go to the weekly digest and backlog.
    why: a rate nobody is alerted on is a rate nobody reads; only what William must act on pages (his alert rule, QF manager ruling 2026-12-05), the rest is read weekly
    status: done
    evidence: scripts/qf_rate_limits.py, scripts/self_check_outcomes.py, scripts/qf_weekly_digest.py and tests/test_qf_rate_limits.py, tests/test_self_check_outcomes.py, tests/test_qf_weekly_digest.py. Merged in #508; cron installed 2026-12-05 (daily 06:20, tag qf-rate-limits). L5's correction classifier is unvalidated, so it reports in the digest but never pages
  - id: health-daily
    area: operations
    bar: Servers, indexes and crons are checked daily and failures reach Telegram
    why: William shouldn't find a broken retrieval path mid-task
    status: done
    evidence: scripts/healthcheck-notify.sh
  - id: retrieval-recall-bench
    area: evaluation
    bar: Code, docs and memory retrieval have fixed probe sets and recall@5 scores, re-run after every stack upgrade
    why: retrieval is the core job; mempalace's was 0.18 and nobody has measured memweave's
    status: done
    evidence: scripts/recall_bench.py and tests/test_recall_bench.py cover known-item recall@5 for jcodemunch, jdocmunch and Memweave (just recall-bench; a drop of more than 10 points fails). First baseline 2026-12-05, 40 probes each - code 10 percent, docs 27.5 percent, memory 27.5 percent (bench/recall-baseline.json; memory probes stay in private state). Code was held down by duplicate trees under council/ (a council copy ranked first for 33 of 40 probes); with them excluded via .jcodemunch.jsonc, code recall is 55 percent (re-baselined). Both first scores (code 10, docs 27.5) were measured on polluted corpora - the council/ copies, and the bench's own probe files, which the docs index ranked first for their own phrases. With the docs index rebuilt without them (3649 to 310 docs, matching the tracked doc files), docs recall is 57.5 percent (re-baselined). Embeddings were tried for docs on 2026-12-26 with the MiniLM copy jcodemunch keeps - 18 of 40 probes against 15 for words alone on the same tracked files, 6 gained, 3 lost, the first hit right less often - and not adopted on that alone, because the probes are exact phrases. The same day a second docs track, docs-paraphrase, was added - 29 natural questions that avoid the page's own wording, first score 44.8 percent. On it embeddings find 19 against 12 for words alone, none lost (weight 0.35), and the change that turns them on merged on 2026-12-27 (#1016, #1017, #1019); it took effect in the nightly run of 2026-12-28. Measured on the live index right after, docs-paraphrase went from 41.4 to 62.1 percent (12 to 18 of 29) and exact phrases stayed at 47.5 percent (19 of 40). The docs-paraphrase baseline is now 62.1, so losing the embeddings fails the bench. The probe files are excluded from both indexes. Memory was 27.5 percent because memweave's default blend (vector 0.7, text 0.3, min_score 0.35) drops a keyword-only hit; scripts/memweave/mw_search.py now uses 0.6, 0.4 and min_score 0.2, giving memory 77.5 percent on exact phrases and 53.3 percent on 15 hand-written paraphrases (a second track, memory-paraphrase, so a weight change can't trade one for the other unseen). Re-runs are logged in bench/recall-history.jsonl with the stack versions; 2026-12-06 after jcodemunch-mcp 1.108.532 - code 55, docs 57.5, memory 75 (down 2.5, nightly corpus growth), paraphrase 53.3. scripts/auto-maintain.sh runs it after each upgrade. That job moved to the agent account on 2026-12-17; scripts/venv_sync.py (nightly, tests/test_venv_sync.py, 2026-12-25) installs the merged lock on the main PC and runs the bench there. Its cron line first did so on 2026-12-27 at 00:20 - 14 packages changed, all five tracks scored, no regression. The memory score had seemed to slide from 75 to 67.5 percent; 4 of its 40 probes, and 2 of the 15 paraphrases, pointed at sessions the nightly export had since removed as private. Since 2026-12-27 such probes are left out and named, and the bench fails when more than a quarter are gone - memory 75, paraphrase 61.5
  - id: host-drift
    area: operations
    bar: Every host (main, pi, tc-vmh-03) reports its Refinery commit, and health warns when one is behind main
    why: William syncs the hosts by hand and dislikes it; work on a host that isn't pushed is invisible
    status: partial
    evidence: scripts/host_report.py --fetch --collect saves local and parallel SSH reports in state/host-reports/<host>.json. Healthcheck warns on behind >5, unpushed, dirty or stale reports, and since 2026-12-25 on a host listed in config/hosts.txt that has never reported (state/host-collect.json). The cron runs on the main PC. Since 2026-12-26 it also warns when two listed names reach one machine - tc-vmh-03's name led to tc-vmh-02, and both had counted as reached. Since 2027-01-01 that warning stays while the machine is off; one night off had cleared it. lvo-330 reports too now, and the health check names it as behind. Partial because the Pi isn't in config/hosts.txt, and tc-vmh-03 isn't really checked until its SSH address is fixed.
  - id: deps-locked-and-committed
    area: release
    bar: uv.lock is committed whenever the venv changes; the stack never runs unlocked versions
    why: an upgrade nobody can reproduce can't be rolled back
    status: done
    evidence: "uv.lock, tests/test_install_pins.py. scripts/lock_drift.py (just lock-drift, health step, tests/test_lock_drift.py, 2026-12-06) compares the venv with uv.lock by an exact dry-run sync and warns on any package outside both the lock and config/venv-extras.txt, and on locked packages at another version. Since 2026-12-26 the Langfuse SDK is locked too, in the group tracing; before, its installer took the newest version each time, and three packages in the main PC's venv had versions that others there don't accept. The nightly job installed the new lock on the main PC on 2026-12-28 and lock_drift.py is clean. The unused leftovers are gone - on 2027-01-01 config/venv-extras.txt held only pysqlite3, which install.sh puts there on purpose, and after the upgrade to jcodemunch-mcp 1.108.572 the venv matched the lock again. Since the nightly upgrade moved to the agent account (2026-12-17) nothing brought the main PC's venv up to the merged lock (on 2026-12-25 it had jcodemunch-mcp 1.108.544, the lock 1.108.560); scripts/venv_sync.py does that every night from 2026-12-25"
  - id: offline-smoke
    area: operations
    bar: A smoke test with the network off proves search, memory and ask_local still answer
    why: offline-capable is one of William's four goals; nothing proves it today
    status: done
    evidence: scripts/offline_smoke.py and tests/test_offline_smoke.py (just offline-smoke; runs in a fresh network namespace via unshare -rn). First real run 2026-12-05 passed 3 of 3 with no network attempts - jcodemunch 0.8 s (90 tools), jdocmunch 0.5 s (64), memweave 2.7 s (2). ask_local is checked too, against a stub OpenAI-style backend on the namespace's own loopback, which proves its server path offline (the real model isn't loaded in the smoke)
  - id: secrets-out-of-tree
    area: security
    bar: No credential is tracked in git, and a scan of tracked files runs in CI
    why: the repo is mirrored to GitHub
    status: done
    evidence: just leak-scan runs scripts/tracked_leak_scan.py over every tracked file, CI runs it in the jscrub-audit job, and tests/test_tracked_leak_scan.py requires the real tree to scan clean
  - id: kill-switch-per-feature
    area: operations
    bar: Every hook and cron can be switched off with one documented line, and health reports what's off
    why: a misfiring hook has to be stoppable mid-session without editing settings
    status: done
    evidence: healthcheck.sh, scripts/qf_switch.py, tests/test_qf_switch.py, tests/test_old_cron_switches.py. Since 2026-12-25 every Refinery job in the main PC's crontab honours state/disabled-features (docs/RUNBOOKS.md, QF off switches). docs/discipline-hooks.md lists every discipline hook's switch (tests/test_hook_switches.py keeps it complete); the guards' switch files are out of a session's reach. The healthcheck names every hook that is switched off and where (scripts/hook_switches.py, tests/test_hook_switch_report.py). Until 2026-12-27 four health checks still called a job's result stale after the job was switched off (code index, docs index, memory index, repo scout); each now says the job is disabled. Since 2026-12-29 eight more hooks have a setting, and the report also reads the settings of the projects next to this one. pipe-to-shell-guard was the last one without a switch; since 2026-12-29 it has a switch file like the other blocking guards, and install-guardrails.sh puts it in place of upstream's inline rule, which had none (tests/test_hooks_fail_closed.py, tests/test_repoint_pipe_guard.py). The four hooks from the upstream guardrails package have switch files too (scripts/upstream_guard_switches.py, tests/test_upstream_guard_switches.py)
  - id: docs-match-code
    area: release
    bar: README, SKILLS.md and CLAUDE.md claims are checked against the code by a script, not by memory
    why: four boot-loaded routing claims once said the opposite of the code
    status: done
    evidence: "scripts/gen-skills-reference.py builds docs/SKILLS.md; tests/test_skills_md_fresh.py fails when it is stale (2026-12-06; it had drifted a week). scripts/doc_claims.py checks every path and just recipe named in README.md, CLAUDE.md and AGENTS.md; tests/test_doc_claims.py fails on a new miss (74 known misses sit in bench/doc-claims-baseline.txt, each with a reason). scripts/tool_claims.py (2026-12-26) checks every tool parameter and snake_case name in CLAUDE.md, AGENTS.md and docs/ROUTING-REFERENCE.md against the installed munch packages, and ties 106 sentences about defaults, caps and verdicts to the code behind them (bench/tool-claims.toml); tests/test_tool_claims.py runs it, so an upgrade that makes one wrong fails CI. Its first run found five wrong claims. Since 2027-01-01 14 sentences in CLAUDE.md about this repo's own scripts (refusal codes, logs, off switches, the nightly run) are tied the same way. So are 116 sentences in README.md. agy compared the whole file with the code in two rounds and each mismatch was read in the source; among the wrong claims corrected were a Quick start step that copied a deleted file and three failure names the health check never reports (a test compares that table with healthcheck.sh now). No script checks the token savings README.md quotes (measured by others), what third-party installers do, advice, or when to pick serena, duckdb or context7. A new sentence about behaviour is not forced to have an entry"
  - id: incident-to-control
    area: operations
    bar: Every incident in HANDOFF ends in a regression test or a gate, linked from the entry
    why: medicine's M&M rule — an incident is closed by a control, not a lesson
    status: partial
    evidence: tests/test_check_bench.py, tests/test_crontab_guard.py, tests/test_post_merge_worktree.py, tests/test_rotate_state.py, tests/test_gitea_pr.py (the empty-PR and false-MERGED incidents of 2026-12-05), tests/test_ask_gate.py own-pick cases (2026-12-20, a reply asked William to confirm its own recommendation after he'd said to follow them; scripts/ask_gate.py::own_pick_ask now blocks it once). bench/incident-controls.md audits every HANDOFF and CHANGELOG incident before 2026-12-05 (2026-12-06) - 188 incidents, rechecked 2027-01-01 - 165 with a regression test or gate, 19 about something since retired, 4 with only a proposed control, and tests/test_incident_controls.py keeps those totals and links true; tests/test_incident_regressions.py adds 2 (both pass; the brief_lint bug that one of them waited for was fixed by #563). The 2026-12-27 incident (a session ran gitea-infra scripts with --help and they did their work) ended in a fix and a test there, tests/test-runner-scripts.py. Since 2027-01-01 each of the 184 incidents that came from a HANDOFF entry is named in that entry with its control, or as retired or without one, and the same test fails when one isn't. Partial because 4 incidents still need a control
  - id: state-rotation
    area: operations
    bar: Every state/*.jsonl and log is rotated or capped
    why: unbounded logs fill the disk on the Pi first
    status: done
    evidence: scripts/rotate_state.py, config/state-rotation.txt (every state log since 2026-12-06), tests/test_rotate_state.py, just rotate-state, cron daily 04:50 logging to state/qf-state-rotation.log. Since 2026-12-06 the jsonl feeds that window readers use (delegate, ask_local, workaround-scan, offload-check) rotate by rename at 5M keeping 6, and their readers (digest, rate limits, offload report) read the .gz archives and a mid-rotation .rotating file (tests/test_rotated_feeds.py). Since 2026-12-25 every log and feed the code names has a rule or a written reason not to, and tests/test_state_jsonl_coverage.py fails when a new one has neither. Since 2026-12-26 the healthcheck also looks at the disk (rotate_state.py --uncovered) and warns about any file over 1 MB or folder over 50 MB that no rule or written exemption covers, so a name built at run time is seen too (tests/test_rotate_state_uncovered.py)
  - id: qf-critical-path
    area: operations
    bar: Every QF manager session works from a dated critical-path plan (review/quality-framework/FINISH-PLAN.md) that puts William's steps first, and a program says when the plan is missing, stale or late
    why: a project manager runs to a schedule with the owner's dated steps on the critical path; on 2026-12-16 the manager ran a reactive queue with no finish dates and William asked why there was no plan to finish
    status: partial
    evidence: scripts/qf_finish_check.py (tests/test_qf_finish_check.py; just qf-finish-check) prints MISSING/STALE (over 24 h), OVERDUE undone rows and today's William step; a SessionStart hook in .claude/settings.json runs it in the main checkout (silent where review/quality-framework/ is absent, so worktree sessions and clean clones see nothing), and the QF heartbeat runs the recipe. From 2026-12-22 to 2027-01-01 the plan said finished with its goal unproven, and no session wrote the next one; the notice now asks for the next dated steps. A new plan is live since 2027-01-01. Partial until a week of sessions has kept it current
  - id: goal-proven-before-finished
    area: operations
    bar: A plan is called finished only when its goal is shown to be met by measured results, not when its steps are done
    why: a project manager closes on the owner's acceptance of the outcome; on 2026-12-22 the quality framework was called finished with its steps signed off, while most projects had never been scored against the engineering bar of the time, and William had to point it out on 12-24
    status: done
    evidence: scripts/qf_finish_check.py prints GOAL NOT PROVEN at every session start until the plan names a results file (tests/test_qf_finish_check.py). Since 2027-01-01 that file has to hold a dated MEASURED line with N of N for each part of the goal, so 7 of 8 or a text without numbers stays unproven. The QF plan is the only plan of this kind found on 2027-01-01 in the other projects' top, docs and review folders (anatomy-lab was not searched). Whether the numbers are true is still for William to judge
  - id: reuse-across-projects
    area: architecture
    bar: A useful piece lives in one place with its own tests and version, other projects pull in just that piece, and an agent searches the owner's tools and then outside ones before writing a new one
    why: a platform team owns shared parts and hunts duplicates; the old engineering bar scored one repo at a time, so it can't see the same code written twice, and William had to raise it on 2026-12-24
    status: partial
    evidence: docs/TOOLS-STANDARD.md sets the rule; both halves were measured on 2026-12-26. Duplicates - a scan of the Python functions of 8 lines or more in 75 repositories found four small sets copied by hand; every other copy is the quality framework's own installed files or an outside skill. Shell scripts were scanned on 2026-12-27 - 1,142 tracked scripts in 103 repositories, outside clones included and three private projects left out. Comparing functions of 8 lines or more and whole files, the only copy, exact or near (same name, 70 percent of the lines alike), is an outside skill taken in whole (global-skills/wizard). A planted copy was found. The same job under another name was not scanned. Catalog - of 92 new scripts written in 30 days, 1 came after a search of the tool catalog (just -g tools), while 73 came after a code search in a repository; the rule stood only on that page, so CLAUDE.md now says it too. Partial until a recount shows sessions look there
ideas:
  - id: nightly-chance-sweep
    idea: Run the local-model chance check (scripts/chance_check.py) overnight on the day's turn ends and send the flags, instead of blocking each stop; at a Stop hook it failed (about 4 of 12 flags real, 32 of 120 calls timed out with the GPU busy)
    from: aviation FOQA, applied to the failed Stop hook
    test: run it on 14 days of turn ends with the GPU free and read every flag
    kill: fewer than 1 in 2 flags is a gap William would want forced
    status: dropped
    evidence: Tested 2026-12-26 with the GPU free on 120 random turn ends out of 4,111 (seed 24). No errors and no flags at all, median 11.8 s a call, so a nightly message would have had nothing to say
  - id: foqa-transcript-sweep
    idea: A nightly sweep scores every transcript for exceedances (meta-questions, workarounds, Claude takeovers of delegated jobs) and sends the top three
    from: aviation FOQA
    test: run it over the last 14 days and check the top three against what William actually complained about
    kill: fewer than 1 in 3 of the flagged sessions is one William would call a problem
    status: dropped
    evidence: Tested 2026-12-26 on 81 sessions from 14 days, 23 with a complaint by word match. The nightly top three by workarounds, blocked commands, errors and interruptions held a complaint 13 times in 36, but the three sessions with the most prompts did so 19 times, and the same signals per tool call only 7. The score mostly finds long sessions
  - id: spc-limits
    idea: Treat each weekly rate as a control chart, with a limit at the mean plus 3 sigma over the last 8 weeks
    from: manufacturing SPC
    test: backfill 8 weeks of offload and workaround rates and see whether the limits flag the known bad weeks (10-26 agy failures)
    kill: the limits miss 10-26, or flag more than one normal week in four
    status: dropped
    evidence: Tested 2026-12-26 on state/delegate.jsonl, which starts in the week of 10-19, so 8 weeks before 10-26 don't exist. agy's weekly failures ran from 34 to 67 percent (10-26 was 60), too wide a spread for a 3-sigma limit to flag any of them. Daily limits over the last 14 active days flagged 4 days for agy, three of them full of "status ERROR" (quota or login), which delegate-trouble already reports live
  - id: audit-sample
    idea: Each week, five random "done" claims are re-checked by a different model (referee) from the original task alone
    from: financial audit sampling
    test: run it on five PRs merged in October
    kill: none of the five finds anything William would act on
    status: dropped
    evidence: Run on 2026-12-26 by Codex over five random October merges (fixed seed, 104 candidates), each finding reproduced before it counted. The main claim held in all five. One gave a real fault - a private file named by a relative path was not refused, so the helper answered without having seen it (today's jail hides it); 29 of 1,527 real briefs held such a path. Reading the code around it showed a second - the light tier's local models could get a brief about a file they can't open. One reported finding was wrong. Second run the same day, five of 539 merges from November to 25 December - the main claims held in all five, one finding was wrong (the fix it asked for was in the merge) and one was true but harmless (a lock wait set to nan never ends). One fault worth fixing in ten merges, so no weekly run
  - id: forecast-next-questions
    idea: Before ending a long turn, write the three questions William is most likely to ask next, and answer them
    from: first principles (attention is the scarce resource)
    test: score the forecasts against William's actual next messages over 10 sessions
    kill: the hit rate is under 1 in 3
    status: dropped
    evidence: Tested 2026-12-26 with the local Heretic model on 23 real points in past sessions, three guesses each, scored by reading. 3 clear hits, all of them answers to something the agent had just asked; no question William raised himself was foreseen. The bar was 1 in 3. A larger model with the whole session in view was not tried
  - id: forget-at-will
    idea: "Forget a topic in memweave: tag transcript segments by topic, encrypt them under a per-topic key only William holds, purge every derived note via source IDs, and fail the nightly rebuild if a paraphrase probe still finds it; un-forget = hand the key back"
    from: intelligence compartments + food-recall lot tracing + court sealing (think-wider build, 10-31)
    test: plant 50 distinctive facts across 10 topics in a copy of the store, forget 2 topics, rebuild, probe with paraphrases; then restore the key and rebuild
    kill: paraphrase probes still find a forgotten topic after purge, or the restore doesn't bring it back identical
    status: testing
    evidence: Passed on an invented store on 2026-12-27 - 50 facts in 10 topics, two topics sealed with a key each and removed. The 40 searches for them (paraphrased question, a derived note's wording, the original wording, the answer itself) all found them before and none did after, the 160 for the other topics didn't change, and handing the keys back restored the files and the search results exactly. The words stayed in the index's bytes until it was compacted (FTS optimize, then VACUUM) or rebuilt. Topic tagging was tried apart from it - Heretic found all 24 lines about the two topics, passing mentions included, and flagged 4 that weren't, so a person has to confirm the list. Not covered - the raw session transcripts, which the nightly export reads again, and backups. Not built, because on the real store it removes memory, which is William's call
```
