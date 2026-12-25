## 2026-12-25

- **Fixed:** after an old note with approval wording was read, the approval gate refused harmless calls too, such as `date`, `echo` and tool lookup. Those now pass. `cd` is still refused, and so is anything that changes something, until William confirms.
- **Fixed:** the gate now reads a quoted `;` or `|` as text, as bash does, and refuses `$'...'` and `${`. Each of them could hide what a command really runs.
- **Fixed:** an option the shell makes itself, with `{a,b}`, `$NAME` or a leading `*`, is refused for `git`, `rg`, `date` and `pytest`. The gate can't see what it will be.
