# Which helper model to give which work

Measured on 2026-12-23 (Claude Opus on 2026-12-24, Neon medium and Claude Sonnet on 2026-12-26) with `just delegate-bench`: 28 questions with known answers, four for
each kind of work and eight for code review. That's a small sample. A low score is a good reason not to send that work.
A full score isn't proof, so still check what comes back. To measure again, run
`just delegate-bench --model <name>`; `--report` shows the saved results by kind and level.

| Kind of work | Codex | Heretic (local) | Gemini Flash (`gemini-4-hydrogen-medium`) | Gemini Neon (`gemini-4-neon-high`) | Claude Opus 5.5 (`claude-opus-5-5-high`, through agy) | Gemini Neon (`gemini-4-neon-medium`) | Claude Sonnet 5.5 (`claude-sonnet-5-5-medium`, through agy) |
|---|---|---|---|---|---|---|---|
| Pull out fields | 4 of 4 | 2 of 4 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 | 0 of 1 |
| Sort into labels | 4 of 4 | 1 of 4 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 |
| Find facts in a long text | 3 of 4 | 3 of 4 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 |
| Write code | 4 of 4 | 2 of 4 (both hard ones failed) | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 |
| Review code | 12 of 12 (four questions asked twice) | 4 of 8 | 1 of 1 | 5 of 5 | 1 of 1 | 5 of 5 | 1 of 1 |
| Reasoning | 4 of 4 | 3 of 4 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 | 1 of 1 |
| **All** | **31 of 32** | **15 of 28** | **6 of 6, one hard question per kind** | **10 of 10: the same six, and four harder reviews** | **6 of 6, the same six questions** | **10 of 10: the same six, and four harder reviews** | **5 of 6, the same six questions** |

## Let the planner pick

`just delegate-plan --kind review --level 3 src/a.py` reads the scores above and says which model
to use, why the ones before it were passed over, and how to group the files so each piece fits.
It asks no model anything. It tries Heretic first, then Gemini, then Codex, and skips a model that:

- got fewer than three in four right on that kind of work, at the level you asked for or
  counting the easier levels too, or was never measured on it
- was wrong more often than right on real work of that kind: the last 30 days, counted once eight
  or more of its answers have been checked and recorded with `delegate_verdict`
- would take private work off this machine
- can't browse, when you add `--web`
- has no room for one of the files

When an answer fails your check, cut the piece smaller, or run it again with `--failed heretic` to
move up. If nothing fits it says so, and you do the work yourself.

The limits are in `config/delegate-cards.json`. Heretic's window is read live. The 120,000 tokens
for the cloud models is a limit we chose, not one we measured. After a new bench run,
`just delegate-plan --update-scores` copies the results in.

## Codex

- **Send it:** any of these kinds of work. It answered most questions in 8 to 15 seconds.
- **Watch for:** adding up many lines of a long text. It got that wrong, and so did Heretic. Have
  it write a script that does the sum.
- **Effort:** `ask_codex` runs it at high effort since 2026-12-26, except for `task="light"`. On four
  harder code reviews with 17 planted bugs, asked twice, it found all 34 at high, with 2 false alarms. At its own
  default, where it often didn't think at all, it found 27, with 10 false alarms. Extra high did no better and took
  about twice as long. High took about 17 seconds a question against 8. In the table, those four reviews are at
  high and the rest at the default.
  `DELEGATE_CODEX_EFFORT` sets another level. Codex refuses a misspelled one with an error that lists
  the levels it knows.
- **Privacy:** leaves the machine. It refuses in local-only projects.

## Heretic

- **Send it:** private material, finding a fact in a text, simple code, simple questions.
- **Don't send it:** sorting by rules, field extraction with rules to apply, hard code, or a code
  review you'd rely on.
- **Watch for:** it often explains when told to return only JSON. Four of its 13 right answers
  needed unwrapping, and two more were right but had no JSON at all; those count as wrong here.
- **Long texts:** it finds planted facts anywhere in its window. On 2026-12-27 it answered 88 of 88
  questions right, on real project notes of 4,000, 12,000, 20,000 and 28,000 tokens with 12
  near-identical facts spread through them (single facts, one list to gather, and two that weren't
  there). Finding is all that measured: it doesn't show that it reasons well over a long text.
  For a longer text, start it with `HERETIC_CTX=131072 just heretic up -d`: 22 of 22 right at 60,000
  and 120,000 tokens. The first answer took 2.5 and 4.5 minutes, later ones about 6 seconds. It leaves
  6.3 GB of the graphics card free and Klarheit's model needs 6.9, so put it back with `just heretic up -d`.
- **Searching the docs itself:** its tool calls are sound (95 searches, none malformed). On 29
  questions worded unlike the docs (2026-12-27), a plain search put the right file first 7 times and
  in the top five 12 times. Heretic choosing from one search of 15 sections got 14 and 19, in 13
  seconds each. Letting it do up to three searches got 15 and 18, in 20 seconds. Asked to answer from
  the sections it picked, it got 4 of 10 right, hedged once and said "not found" 5 times. It also said so
  for all 4 questions the docs don't answer. Docs search matched by words only that day.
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

## Gemini Neon

- **Send it:** what Neon at medium got wrong. It's no better on anything measured here, and slower: the four
  harder reviews took it 8 minutes, against 4 at medium.
- **Its record on real reviews is good:** all 11 that were checked by 2026-12-26 were right, about 7 minutes each.
- **Watch for, limits, privacy:** as for Gemini Flash. Both share the 12 starts an hour.

## Gemini Neon, medium setting

- **Send it:** code reviews, and what Gemini Flash got wrong. `ask_agy` tries it first for `task="review"` since
  2026-12-26. It found all 17 planted bugs in the four harder reviews with no false alarm, once with the code in the
  question and once when it had to open the files itself.
- **Its record on reviews (2026-12-27):** it answered 8 of 9 calls, in 2 minutes at the median, and all 8 answers
  held up when checked (one was a bench question). High answered 12 of 25, in 7.5 minutes; most of the others ran out of
  time. So `scripts/referee.py` uses medium too.
- **Not known yet:** how it does on long reviews. Record each one with `delegate_verdict`.
- **Watch for, limits, privacy:** as for Gemini Flash.

## Claude Opus 5.5 through agy

- **Send it:** hard work, when Gemini got it wrong. It got the same six questions right as both
  Gemini models, so these questions don't show whether it's better. It took 7 to 91 seconds each.
- **Watch for:** it may do a job by eye that needs a script. On the long count it said so itself,
  and the count was right. Ask for a script when the answer is a sum or a count.
- **The planner doesn't pick it yet.** `ask_agy` uses it for its "hard" tier.
- **Limits, privacy:** as for Gemini Flash. All agy models share the 12 starts an hour.

## Claude Sonnet 5.5 through agy

- **Send it:** code and reasoning. It took 8 to 63 seconds each, about as long as Opus.
- **Watch for:** it explains when told to return only JSON, in three of the three questions that
  asked for that. Two answers were right once unwrapped. The third had the right values plus a
  field nobody asked for, which counts as wrong. It also counted a long list by eye, and said so.
- **The planner doesn't pick it.** Opus and both Gemini models did better on the same questions.
- **Limits, privacy:** as for Gemini Flash.

## Not measured yet

Through agy: Gemini Carbon and Helium, the other settings of Hydrogen and Neon, Opus 5.5 at low and
medium, and Sonnet 5.5 at low and high. `agy models` lists them.

`ask_local` uses the same Heretic server on this machine (checked with `local_status`), so the
Heretic card covers it. On a machine where it points at another model, measure that one.
