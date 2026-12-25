## 2026-12-25

- **Fixed:** after an old note with approval wording was read, the approval gate refused harmless calls too, such as `date`, `cd` plus `tail`, and tool lookup. Those now pass. Anything that changes something is still refused until William confirms.
- **Fixed:** the gate now refuses commands with `$'` or `${`. Bash and the gate's parser can read those differently.
