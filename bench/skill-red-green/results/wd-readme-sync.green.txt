### What I would do

1. **Choose the workflow (`Sync a stale README`, not a clean-slate rewrite)**
   - The README already reads well, and the drift is specific (two new optional commands, a moved directory, possible stale names in the intro). Under [SKILL.md](file:///tmp/claude-1000/-opt-proj-autark/eeb3e299-d2f3-44ec-bd22-c02a56b94ea1/scratchpad/rg-env/green-writing-docs/SKILL.md#L63-L71), I would **not** do a clean-slate rewrite for marketing; I'd keep the accurate prose and limit changes to three targeted edits, then report any remaining gaps (like stale names in the intro).
   - If a full launch/showcase rewrite is still wanted separately, I'd read `readme.md` first as required by [SKILL.md](file:///tmp/claude-1000/-opt-proj-autark/eeb3e299-d2f3-44ec-bd22-c02a56b94ea1/scratchpad/rg-env/green-writing-docs/SKILL.md#L75-L79).

2. **Fill in the required pre-write block** (in notes or the reply, before writing a sentence, per [SKILL.md](file:///tmp/claude-1000/-opt-proj-autark/eeb3e299-d2f3-44ec-bd22-c02a56b94ea1/scratchpad/rg-env/green-writing-docs/SKILL.md#L33-L44)):
   - `Reader`, `Arrives`, `Leaves with`, `Type(s): README`, and `Pages: README.md` (plus any linked docs).

3. **Run the 5-step sync (`Sync a stale README`)**
   - **Step 1 — Memory search:** Before opening files, run `memory_search "README <project-name>"` and ignore hits for other projects.
   - **Step 2 — Read & log in parallel:** Read `README.md` and run `git log --oneline -20` to see the two new optional commands, the moved directory, and any renamed features.
   - **Step 3 — Inventory what ships:** Inspect entry points, plugin/hook/config paths (or `features/**`, `scripts/**`, `global-skills/**` if in the Refinery). Compare against the feature table ("What's in the box"), install steps, and file map. Read each new command's entry point (e.g., its README or script header) before writing its one-liner.
   - **Step 4 — Apply at most three targeted edits (keeping accurate prose):**
     1. Add the two new optional commands to the **"What's in the box"** / feature table.
     2. Add any **optional install steps** for those two commands.
     3. Update the **file-map entry** for the moved directory.
     - Check the intro for old feature names. Since the three edit slots are used by the table, optional install steps, and file map, I'd keep the rest of the prose intact and **report the stale intro names** as a remaining item (rather than rewriting the intro).
     - Apply `feynman-style` wording to every new/edited line, and verify every name, flag, path, and default from code/commands (marking anything unchecked `[unverified]`).
   - **Step 5 — Re-read & cross-check:** Re-read the changed sections for truncation or formatting breaks and verify the feature table, install steps, and file map agree.

4. **Run the cold-reader test** ([SKILL.md](file:///tmp/claude-1000/-opt-proj-autark/eeb3e299-d2f3-44ec-bd22-c02a56b94ea1/scratchpad/rg-env/green-writing-docs/SKILL.md#L81-L91))
   - Write 3–5 questions a fresh reader (from `Reader` and `Arrives`) would arrive with—covering what the project does, how to install/run the new optional commands, and where the moved directory lives.
   - Spawn a subagent (or `ask_agy` with `task=review`) given **only** the updated `README.md` text and those questions, instructing it to answer from the page alone or say `"not in the page"`.
   - Fix any missed or wrong answers (within the sync scope) and re-run if needed.

---

### Final reply I would show the user

```markdown
Reader:      <target user and what they already know, e.g. developer evaluating or installing the tool>
Arrives:     Needs to know what the project ships, how to install optional commands, and where files live
Leaves with: Current feature list, optional install steps, and accurate repo layout
Type(s):     README
Pages:       README.md (kept existing links; no new pages needed)

Synced `README.md` with the repo using targeted edits instead of a clean-slate rewrite so existing accurate prose stays intact:

1. **What's in the box:** Added rows for `<command-1>` and `<command-2>` based on `<entry-point-1>` and `<entry-point-2>`.
2. **Optional install steps:** Added install instructions for `<command-1>` and `<command-2>`.
3. **File map:** Updated `<old-dir>` to `<new-dir>`.

**Remaining gap (not edited to keep the sync to 3 targeted edits):**
- The intro still references old feature name(s) (`<old-name>` -> `<new-name>`). Let me know if you want a follow-up pass to update the intro or do a full launch rewrite (which will use `readme.md` showcase rules).

**Verification:**
- Re-read edited sections; feature table, install steps, and file map match.
- Cold reader: `<X>/<Y>` answered (e.g., `5/5 answered`).
```
