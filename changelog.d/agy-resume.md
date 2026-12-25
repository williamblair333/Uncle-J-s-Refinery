## 2026-12-25

- An agy job that a refused command ended now still gives its answer: `ask_agy` continues the same conversation once, without that command. Before, the whole answer was lost. The result says so in `resumed_after_denied`, and the refusal is still logged. Turn it off with `AGY_RESUME=off`.
