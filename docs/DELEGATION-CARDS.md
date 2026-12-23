# Which helper model to give which work

Measured on 2026-12-23 with `just delegate-bench`: 24 questions with known answers, four for
each kind of work. That's a small sample. A low score is a good reason not to send that work.
A full score isn't proof, so still check what comes back. To measure again, run
`just delegate-bench --model <name>`; `--report` shows the saved results by kind and level.

| Kind of work | Codex | Heretic (local) | Gemini Flash (`gemini-4-hydrogen-medium`) |
|---|---|---|---|
| Pull out fields | 4 of 4 | 2 of 4 | 1 of 1 |
| Sort into labels | 4 of 4 | 1 of 4 | 1 of 1 |
| Find facts in a long text | 3 of 4 | 3 of 4 | 1 of 1 |
| Write code | 4 of 4 | 2 of 4 (both hard ones failed) | 1 of 1 |
| Review code | 4 of 4 | 2 of 4 | 1 of 1 |
| Reasoning | 4 of 4 | 3 of 4 | 1 of 1 |
| **All** | **23 of 24** | **13 of 24** | **6 of 6, one hard question per kind** |

## Codex

- **Send it:** any of these kinds of work. It answered most questions in 8 to 15 seconds.
- **Watch for:** adding up many lines of a long text. It got that wrong, and so did Heretic. Have
  it write a script that does the sum.
- **Privacy:** leaves the machine. It refuses in local-only projects.

## Heretic

- **Send it:** private material, finding a fact in a text, simple code, simple questions.
- **Don't send it:** sorting by rules, field extraction with rules to apply, hard code, or a code
  review you'd rely on.
- **Watch for:** it often explains when told to return only JSON. Four of its 13 right answers
  needed unwrapping, and two more were right but had no JSON at all; those count as wrong here.
- **Limits:** a 32,768-token window. Most questions took 7 to 60 seconds; the two longest texts took
  3 to 6 minutes. The first question after a reboot can take over two minutes.
- **Privacy:** nothing leaves the machine.

## Gemini Flash

- **Send it:** the same kinds of work as Codex, when a minute or so per answer is fine. Only six
  questions so far, so this card is the least certain.
- **Watch for:** the wrapper can say "a tool call failed" beside a complete, right answer. Read
  the answer before throwing it away.
- **Limits:** paced to 12 starts an hour.
- **Privacy:** leaves the machine. It refuses in local-only projects.

## Not measured yet

The stronger Gemini models and the Claude models that run through agy.

`ask_local` uses the same Heretic server on this machine (checked with `local_status`), so the
Heretic card covers it. On a machine where it points at another model, measure that one.
