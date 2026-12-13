- New QF floor gate `docs/quality-framework/gates/evidence_gate.py` (QF Stage 3, item 3.3): checks that a CAD
  figure rebuilt offline matches its tracked `evidence.toml` (normalised STEP, one STL per body, SVG sheets, PDF
  page renders by a pinned pdftoppm, numeral mapping) and that every view has 0 lead-line crossings. Validity,
  watertightness and sheet rules stay with the figure repo's own checker.
- QF 3.3 figure deploy templates: a Gitea-only bridge, an offline runner config and a workflow that
  builds figures as an unprivileged user and judges them with trusted code.
  Its lint tests are `test_figure_deploy.py`, named apart from stage 2's `test_deploy.py` so one pytest run collects both.
  Build, check and judge run as three separate users, and nothing judges as root. The builder never holds
  the repo's git metadata.
