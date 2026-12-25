# README as showcase

A README has two readers. A visitor deciding in seconds whether this is for them, and a user
who has decided and wants to run it. Serve the visitor first, then route the user onward.

## The first screen

What shows before anyone scrolls decides whether they read on. In this order:

1. **Name and one-line promise.** What it does for the reader, in their words, not the
   architecture. "What's on my network, and what is each thing?" beats "An mDNS/SSDP probe suite".
2. **A hero image** that shows the result: a screenshot, a short terminal recording, or a diagram.
   See "Hero images without real data" below. If you truly can't make one, a real
   terminal-output block is the fallback.
3. **Three to six badges**, each backed by something real (licence file, CI that runs, a version
   that's published). A badge for a CI that doesn't exist is a false claim. Put them after the
   promise, not before it.
4. **Two or three sentences**: who it's for and what makes it different.
5. **The shortest path to a first result**: install plus one command, copy-pasteable.

Everything after that is routing: links to the how-to guides, reference and explanation pages
(see SKILL.md). Keep the README to about two screens. Move full flag tables, config reference and
design essays into `docs/` and link them.

## What each forge renders

Measured 2026-11-30 by rendering one probe file through our Gitea 1.27 API and GitHub's
`/markdown` API; GitHub column confirmed against docs.github.com. Re-run `render_check.py` on the
probe after a forge upgrade.

| Feature | Syntax | Gitea 1.27 | GitHub |
|---|---|---|---|
| Alerts | `> [!NOTE]` / `TIP` / `IMPORTANT` / `WARNING` / `CAUTION` | yes | yes |
| Mermaid diagram | ` ```mermaid ` | yes | yes |
| Math | `$x$`, `$$…$$`, ` ```math ` | yes | yes |
| Footnotes | `text[^1]` + `[^1]: note` | yes | yes |
| Task list | `- [ ] item` | yes | yes |
| Collapsed section | `<details><summary>More</summary>…</details>` | yes | yes |
| Centering, keys, sub/sup | `<p align="center">`, `<kbd>`, `<sub>`, `<sup>`, `<ins>` | yes | yes |
| Dark/light images | `<picture><source media="(prefers-color-scheme: dark)" srcset="d.png"><img src="l.png" alt="…"></picture>` or `img.png#gh-dark-mode-only` | yes (picture: "auto" theme only) | yes |
| Emoji | `:rocket:` | yes | yes |
| Tables, anchors, relative links | standard | yes | yes |
| Auto table of contents | none needed | only with front matter `include_toc: true` | built in (outline button) |
| Colour chip | `` `#ff0000` `` | yes, in files | issues and PRs only |
| GeoJSON / TopoJSON map, STL 3D | ` ```geojson `, ` ```stl ` | **no**, shows as code | yes |
| `<video src="…">` | HTML tag | yes | **no**, stripped; only uploaded attachments play |

Rule for repos on both forges (Gitea origin, GitHub mirror): nothing a reader needs may depend on
a "no" cell. A map or 3D model can be a bonus; a video must also exist as a GIF or a link.

## Hero images without real data

Projects that touch real networks, people or private data (check the repo's CLAUDE.md) can't
screenshot a real run. Make the image from synthetic input instead:

- **Terminal tools:** run against a fixture or loopback, with made-up hostnames and documentation
  addresses (`192.0.2.0/24`, `198.51.100.0/24`, `example.com`), then record it as a GIF or SVG.
  No recorder is installed here yet; run `alternatives-scan` before adding one (VHS,
  asciinema + agg and svg-term are the usual candidates).
- **GUIs and pages:** screenshot a seeded demo state, not your own account.
- **CAD and 3D:** render a listing image (e.g. `partikus_listing`) and commit the PNG.
- **No image possible:** a Mermaid diagram of what it does, plus a real output block.

Commit images under `docs/img/` or `.github/` and link them relatively so they render on both forges.

## Use a feature when it helps this reader

"Use every feature" means know them all and pick the ones that do a job here:

| Job | Feature |
|---|---|
| Show the result at a glance | Hero image, output block |
| Warn before a destructive step | `> [!WARNING]` |
| Show how parts connect | Mermaid flowchart (short labels, `flowchart LR`) |
| Long tables or optional detail | `<details>` |
| Credit or a side fact | Footnote |
| Roadmap a visitor can scan | Task list |
| Keys to press | `<kbd>` |

Don't add a formula, a map or an emoji row just because the forge renders it.

## Check it rendered

```bash
python3 <skill-dir>/render_check.py README.md            # origin's forge (Gitea here)
python3 <skill-dir>/render_check.py README.md --github   # also GitHub's API
python3 <skill-dir>/render_check.py draft.md --repo /path/to/repo   # a draft outside the repo
```

It prints one line per feature used ("rendered", "NOT rendered", or for GitHub's API "API can't
show it; github.com renders it") and any relative image path that doesn't exist. A "NOT rendered"
line is a bug to fix before calling the README done.

Exit code: `0` everything rendered, `1` something didn't render or an image is missing, `2` the page
was **not checked** (no forge, no login, or the forge refused). `2` says nothing about the page: run
it as a user whose git has a login for that host, or say in your report that it wasn't checked.
