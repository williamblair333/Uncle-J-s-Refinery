## 2026-12-25: past incidents, round 8

- Of ten looked at: two new tests, two already covered (the expired agy login, the full /tmp), six still open. The upgrade gate of 2026-08-04 is half covered: its keyword no longer matches "unbreaking", but nothing tests that a breaking change without the word gets reviewed.
- agy still ends a job at the first refused command and drops its answer, as on 2026-11-29: on this round it lost the summary, not the file. Name the test command in a brief as `python -m pytest`, which is allowed, not with the venv's full path.
