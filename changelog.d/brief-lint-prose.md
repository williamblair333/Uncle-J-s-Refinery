## 2026-12-25

- **Fixed:** `ask_agy` refused many good briefs (`error: brief_lint`), because it took any path or "run:" in the text as something Gemini was asked to do. A path now counts only when the brief says to read it, and these no longer count as commands: the sender's own check ("I'll run ..."), a run that already happened ("second run: changed=0"), what some file must run, and anything in a `content` fence. Replayed on 1,171 real briefs: 64 refused, was 178. The two known-failing tests from 2026-11-27 now pass, so 28 past incidents are still open.
