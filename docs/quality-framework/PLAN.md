# Quality framework: the plan

Status: **approved 2026-12-03 (two rounds of edits). Stage 1 in progress: items 1, 2 and 4 done (item 4's required statuses come with the runner in item 6);
item 3 done except its parked backlog (sandbox layer, more repos, the headless jobs); item 5 next.**
Written 2026-12-03. Supersedes the research synthesis and gap list (kept in the gitignored `review/quality-framework/`).

## The ask

Any project, in any domain, existing or future, built by any agent, is held to its field's
professional bar from idea to retirement, and programs enforce it so William stops being the
enforcer.

Two definitions keep this buildable:

- **"Professional"** means it reliably meets the field's bar, judged against the best existing work in
  that field (its exemplars).
- **"Covers everything"** is a mechanism, not a promise. A field with no pack gets one built
  before work starts, and every significant incident becomes a new check.

## The system

| Part | What it is | Changes per domain? |
|---|---|---|
| **Method** | Exemplars → design doc reviewed by other models → build from a template → independent review of each change → real-use test → iteration → retirement | No |
| **Pack** | The field's exemplars, published standards and concrete checks. Built on demand and reused. Every pack includes a fixed set of experts: the user, the maintainer, whoever pays for slow iteration, security, and the successor. | Yes |
| **Enforcement** | Gitea refuses the merge unless a trusted runner posts passing results. Agents use a bot account, running as a separate Unix user, that can't merge. | No |

Two controls set how much applies:

- **Tier** (`sketch`, `tool`, `critical`) sets how much of the method applies.
- **Stakes tags** add required items and set a minimum tier, so a project can't call itself
  `sketch` to dodge them:

| Tag | Adds |
|---|---|
| `physical` | hazard plan, safe state, stop rule |
| `destructive` | dry run, plus explicit confirmation of the target |
| `legal` | list of the rules that apply; review before any commitment |
| `ip` | no public disclosure before the filing decision |
| `money` | spend caps, reconciliation, record retention |
| `local-only` | no cloud model touches it, builders included; data map; no public mirror |
| `private` | cloud builders allowed; no public mirror; no extra cloud review; data map |
| `public` | reputation review before publishing |
| `people` | who else depends on it (clients, household, players, successor); their notice and recovery path before changes that affect them |

The tier and tags live in `.quality/tier`. The runner reads them from main, never from the PR.
Changing the tier takes its own PR, approved by William.

## Enforcement details

1. **Separate identity.** Agents run as their own Unix user (or in a container) with a Gitea bot
   account. The bot can push branches and open PRs. It can't merge, change protection, or read
   William's credentials or the runner's token. The agent user has **no sudo** and is **never
   given William's password**.
2. **William approves gate changes, all tiers.** Any PR that touches gate code, runner config or
   this plan needs William's approval to merge, whatever the repo's tier.
3. **Break-glass.** One documented manual path lets William merge when the runner is down. The
   nightly audit flags every use, and each use is listed in the weekly digest.
   Route A2's drawback (AT7, 2026-12-10): a Scoped Workflow marked Required is enforced outside branch
   protection, so break-glass can't merge past it while its runner is down. The way out is the owner
   unticking Required, or, as William's own decision, the delete-rule route via `gate_bootstrap.py`
   (BREAK-GLASS.md, "Break-glass can't merge past a Required Scoped Workflow"). Route B: break-glass with the
   runner down is tested by AT7-B.
4. **Forge locks on every governed repo:**
   - protected main, direct push off;
   - required statuses with one exact name per gate (Gitea needs every pattern matched by at least one status, and all
     matching statuses green);
   - `block_admin_merge_override` on;
   - `protected_file_patterns` covering the workflow files, gate config and `.quality/tier`.
   - If the runner is down, merges block.
5. **The trusted runner.** It checks out the PR's exact commit and runs the gates from the Refinery's
   copy, not the repo's. It posts one status per gate. Floor gates never need the internet.
6. **Reviews are produced by the runner**, never handed in by the agent. The runner calls the other
   model and posts the verdict itself:
   - **sketch:** no review gate.
   - **tool:** cloud reviewer when reachable, otherwise the local model.
   - **critical:** cloud reviewer when reachable, otherwise the local model plus William's approval. If neither is available, the merge blocks.
   - **local-only:** local model only, never cloud.
   - **private:** same reviewer as its tier, but no review beyond the tier's.
7. **Waivers** live in the repo. Each is scoped to one check and one change, with a reason, an
   approver and an expiry. The runner checks them at merge.
8. **Local hooks** give early warning only. Claude uses `onFailure: "block"`; Codex and agy count as
   warnings until a test proves their gates fail closed. Nothing that must hold lives in a Stop hook.
9. **Egress:** repos tagged `private` or `local-only` can't be mirrored publicly; `local-only` repos
   are never sent to a cloud model, by builders or reviewers. The runner and the nightly audit both
   check this.

## Build order

Stages are built and trialled in parallel; they pass in order (William, 2026-12-10). Every pass test below
is unchanged, so no evidence is dropped. Overlap only removes the waiting:

- Stage 2's and Stage 3's machinery is built now and trialled on their pilots (qf-voice v2, anatomy-lab)
  while Stage 1's window runs.
- No stage passes before the stages before it. Stage 2 still can't pass before Stage 1 does.
- A stage's machinery reaches repos beyond its pilot only after that stage passes. Stage 4's retrofit of a
  mechanism waits for the pass of the stage that built it.
- Stage 2 and 3 work never touches spore or the shared floor gate code while Stage 1's window runs, so
  Stage 1's measurement stays clean. If Stage 1 misses a threshold and the shared gate code changes, a
  trial that uses that code restarts from the change.

(Before 2026-12-10 each stage had to pass before the next started; the 12-07 exception already let
Stage 2's trial run alongside Stage 1's.)

**Freeze:** no new hooks, skills or guards outside this plan's stages until Stage 4. A stage's own machinery,
on its pilot, isn't covered. If Stage 1 misses its thresholds, fix what was built or roll it back. Never add
gates to make up the difference.

### Stage 1: Foundation (pilot: spore, retrofit path; dma64 first)

In this order:

1. **Baselines**, measured before anything is switched on:
   - spore's time per build attempt;
   - defects reaching main;
   - William's minutes per week on reviews and fixes;
   - William's "why didn't you…" count (`scripts/meta_questions.py`).
2. **Off-machine backup of Gitea, restore tested once**, before anything changes Gitea.
3. **Separate Unix user and Gitea bot account for agents, on dma64 only.** Check that agents can't
   read William's credentials.
4. **Forge locks** on spore and the Refinery, per item 4 of Enforcement. `docs/quality-framework/`
   goes in the Refinery's `protected_file_patterns`. This item also writes the **exact break-glass
   steps** (who, which commands, how the use is recorded) into `docs/quality-framework/BREAK-GLASS.md`.
5. **The guard fixes** (all verified 2026-12-03):
   - CI shell syntax checks that can't fail (`find -exec` exits 0 on errors);
   - the PR-gate command match (too narrow);
   - `retrofit.sh` skipping every Gitea repo;
   - mtw2 worktrees skipping preflight.
   - (Installers not wiring the product-quality and skill-router hooks is deferred to Stage 4: wiring
     hooks counts as adding them under the freeze.)
6. **Floor gates through the trusted runner, offline-capable.**
   - **First, an alternatives check for the runner.** Candidates: Gitea Actions with the workflow
     locked by `protected_file_patterns`, Woodpecker CI, and others the scan finds. Build a custom
     service only if those fail, and write down why.
   - Then the gates:
   - fast tests pass;
   - secret scan clean;
   - time-per-change budget met (spore's figure written in its STANDARDS.md);
   - waivers valid.
   - Built with the runner: the **break-glass check**. It runs nightly and lists every merged PR on a governed
     repo that changed a protected file, or whose head lacked a success status for a required check when it
     merged. This is what "the next audit flags it" means in Stage 1. The full drift audit stays in Stage 4.

**Acceptance tests.** All must pass, and they're automated where possible:

- A missing, failed or stale-commit status blocks the merge.
- Runner down blocks merges.
- A PR that edits its own workflow, gate config or tier can't merge.
- The bot can't push to main, merge, change protection, post a runner status, or read William's token.
- The agent Unix user has no sudo rights (`sudo -l` refused) and William's password appears in
  none of its files or environment.
- A PR touching gate code, runner config or PLAN.md can't merge without William's approval, at
  every tier.
- A break-glass merge works when the runner is down, and the next audit flags it.
- An admin force-merge is refused.
- An invalid or expired waiver is rejected.
- A crashing Claude gate blocks; Codex and agy crash behaviour is measured and recorded.
- The floor gates pass with the network off.

**Pass thresholds**, checked after two weeks or **20 merged PRs on spore**, whichever comes later.
(Why 20: spore merged 34 PRs from 11-19 to 12-03, per Gitea, so two weeks usually covers it. 20 is
enough to see a false-block rate below 1 per week.)

- no merge that skipped a gate;
- false blocks under 1 per week;
- added wait per PR under 10 minutes;
- framework maintenance under 1 hour per week;
- spore's build attempts within budget;
- William's correction count and review minutes no higher than baseline.

**Exit condition: cutover.** Interactive and headless agent sessions for governed repos run as `agent`, not as
William. Until then the forge locks bind only `agent`. A session running as William holds his token and can merge,
relax a rule or run break-glass. On 2026-12-03 a Claude session did exactly that: it merged PRs #471 and #472 with
break-glass as William. That's the gap the cutover closes. Stage 1 doesn't pass until every item below is done:

- interactive agent sessions for governed repos start as `agent`;
- the six headless Claude jobs (Telegram gateway, stack-alerts poll and send, auto-maintain, scout, dreaming) run
  as `agent` or hold their own scoped tokens;
- no write token for William is stored on disk; sessions hold only agent-bot's token (read and fork), which can't
  merge or change protection;
- the `automation` token on William's Gitea account (all permissions, last used 2026-12-03 13:50) is traced to
  what holds it and replaced with a scoped token;
- no agent process runs as William, or NOPASSWD sudo is removed from his account; otherwise the runner's token
  file is readable via sudo.

**Merge credential (proposal, needs William's approval).** After cutover, merging needs a credential that no
session can read:

1. **`sketch` and `tool` tiers: the runner merges.** When every required gate passes on the PR's exact commit,
   the runner merges it. It uses its own Gitea account, the only one besides `bill` on the merge allowlist. Its
   token lives in a file only the runner's own Unix user can read; `agent` can't read it. No click from William.
2. **`critical` tier: William's approval first.** The branch rule requires one approval, allowlisted to `bill`.
   He approves in his own web session, with TOTP two-factor turned on for his account; then the runner merges once
   the gates pass. His click is the credential, and no file holds it.
3. **PRs touching protected files** (workflows, gate config, `.quality/tier`, this plan): Gitea refuses them for
   everyone, the runner included. William merges them with break-glass, which asks for his token with a hidden
   prompt each time (pasted from his password manager, never read from a file).
4. **The runner's status token** is separate from its merge token and can only post statuses (item 6).
5. **Cost:** Claude can't merge its own PRs. Most PRs merge on their own when the gates pass; William's click is
   needed only for `critical` repos and for protected-file changes.

### Stage 2: The method on the next new software project

- One plain template.
- The software pack: researched, challenged, then reviewed by William.
- Gates in order: exemplars named before the design; design doc reviewed (runner-produced) before
  code; adversarial review (runner-produced) before merge; a real-use log before release.
- **Review quota budget (proposed):** at most 3 runner-produced cloud review calls per PR (design,
  adversarial, one retry) and 40 per week across all repos. Over budget, reviews fall back to the
  local model; at the critical tier, a merge with neither available blocks. Calls are counted in
  the existing `state/delegate.jsonl` log.
- **Pass:** measured against the same thresholds, plus a side-by-side comparison with its exemplars.

### Stage 3: One non-software project

- Build a pack on demand.
- Gate on evidence: required artifacts present, a random sample re-checked by someone other than the builder.
- Add approval at the moment of action (spend, send, wipe, lab run): least privilege, approval for
  high-impact actions, authorization enforced outside the model, spend and rate limits, and an action log.

### Stage 4: Rollout and cleanup

- Retrofit every governed repo by tier. Upstream clones are exempt; worktrees follow their parent.
- Inventory the old skills, hooks and notes, then keep, merge or delete each one. William approves deletions.
- Fix the installers so they wire the product-quality and skill-router hooks (deferred from Stage 1).
- Nightly drift audit, weekly digest, and metrics.
- Extend the separate user to the other hosts.
- Lifecycle coverage mapped against ISO/IEC/IEEE 12207: every process is either covered or ruled out in writing.

## Known open items

- Physical results can only be gated on evidence. A program can't check reality.
- Design quality is only as good as the exemplars and the reviewers.
- Codex and agy fail-closed behaviour is untested.
- The software pack and the 12207 mapping are written and manager-accepted (2026-12-05; the mapping uses
  ISO/IEC/IEEE 12207:2026, 30 processes: 5 covered, 22 partial, 3 ruled out). Both still live only in the local
  review folder (`stage2/software-pack.md`, `stage4/12207-mapping.md`), so they aren't part of the tracked plan yet.

## Decisions recorded (William, 2026-12-03)

- All 11 corrections accepted.
- Pilot: spore for Foundation and floor gates. The exemplar/design-review method waits for the next new software project.
- Bot account plus a separate Unix user: yes, on dma64 first.
- Plain template: yes. No Spec Kit or BMAD.
- Offline rule: floor gates never need the internet. Review gates use cloud, then local, then block, by tier.
- Edits approved with the plan: agent user has no sudo and never gets William's password;
  break-glass path with every use audited; William approves gate, runner and plan changes at all
  tiers; alternatives check before building the runner; freeze on new hooks, skills and guards until
  Stage 4; `people` stakes tag; threshold window of two weeks or N PRs; Stage 2 review quota budget.
- N = 20 and the Stage 2 review budget (3 per PR, 40 per week) confirmed as starting figures.
- Second round of edits: Gitea backup moved to Stage 1 item 2; `private` split into `local-only`
  and `private`; break-glass steps written in the forge-locks item; installer hook wiring deferred
  to Stage 4; plan lives at a tracked path under `protected_file_patterns`.
- Item 4 (2026-12-03): required statuses and "runner down blocks merges" move to item 6, since no runner exists
  to post statuses before then. The break-glass check is built with the runner in item 6.
