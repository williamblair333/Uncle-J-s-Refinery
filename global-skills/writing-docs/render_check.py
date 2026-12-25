#!/usr/bin/env python3
"""Render a markdown file through the repo's forge and report which features rendered.

Usage: python3 render_check.py README.md [--github] [--out DIR]

Gitea: posts to <origin host>/api/v1/markdown with the token `git credential fill` returns
for that same host. GitHub (--github, or an origin on github.com): posts to the /markdown API
through `gh`. GitHub's API leaves alerts and task lists as plain text although github.com
renders them, so those two are labelled rather than failed.
Writes HTML into --out (default: a new temp dir) and prints one line per feature used.
Exit code: 0 every feature rendered, 1 a feature didn't render or an image file is missing,
2 the page was NOT checked (no forge, no login, or the forge refused).
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

# label, regex on the source, regex on rendered HTML that proves it rendered
FEATURES = [
    ("alert", r"^> \[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]", r"attention-header|markdown-alert"),
    ("mermaid", r"^```mermaid", r"language-mermaid"),
    ("math", r"\$\$|^```math", r"language-math|<math"),
    ("footnote", r"^\[\^[^\]]+\]:", r"fnref|footnote"),
    ("task list", r"^\s*[-*] \[[ xX]\] ", r"task-list-item|type=\"checkbox\""),
    ("details", r"<details", r"<details"),
    ("picture", r"<picture", r"<picture"),
    ("video", r"<video", r"<video"),
    ("geojson/stl", r"^```(geojson|topojson|stl)", r"__no_html_proves_this__"),
]
# github.com renders these (alerts, task lists server-side; Mermaid and math in the browser),
# but the /markdown API returns them as plain text or code
GITHUB_API_BLIND = {"alert", "task list", "mermaid", "math", "geojson/stl"}


def origin_host(repo: Path):
    url = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"],
                         capture_output=True, text=True).stdout.strip()
    m = re.match(r"(https?)://(?:[^@/]+@)?([^/]+)/", url)
    return (m.group(1), m.group(2)) if m else (None, None)


def gitea_render(text: str, scheme: str, host: str) -> str:
    cred = subprocess.run(["git", "credential", "fill"], input=f"protocol={scheme}\nhost={host}\n\n",
                          capture_output=True, text=True).stdout
    token = next((l.split("=", 1)[1] for l in cred.splitlines() if l.startswith("password=")), "")
    req = urllib.request.Request(f"{scheme}://{host}/api/v1/markdown",
                                 data=json.dumps({"Text": text, "Mode": "gfm"}).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"token {token}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode()


def github_render(text: str) -> str:
    p = subprocess.run(["gh", "api", "markdown", "--input", "-"],
                       input=json.dumps({"text": text, "mode": "markdown"}),
                       capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr.strip())
    return p.stdout


def report(name: str, src: str, html: str, base: Path, github: bool) -> int:
    """Print one line per feature used and return the number of problems."""
    problems = 0
    print(f"== {name}")
    for label, src_re, html_re in FEATURES:
        used = len(re.findall(src_re, src, re.M))
        if not used:
            continue
        if github and label in GITHUB_API_BLIND:
            verdict = "API can't show it; github.com renders it (docs)"
        elif re.search(html_re, html):
            verdict = "rendered"
        else:
            verdict = "NOT rendered (shows as code or text)"
            problems += 1
        print(f"  {label:12} used {used}x  {verdict}")
    for m in re.finditer(r"!\[[^\]]*\]\((?!https?://)([^)#?\s]+)", src):
        if not (base / m.group(1)).exists():
            print(f"  missing image file: {m.group(1)}")
            problems += 1
    return problems


def not_checked(name: str, error: Exception) -> None:
    print(f"== {name}: NOT CHECKED, render failed: {error}")
    if isinstance(error, urllib.error.HTTPError) and error.code in (401, 403):
        print("  Git has no working login for that host here. Run this as a user who has one,"
              " or look at the page's preview in the forge's web editor.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--github", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--repo", help="repo whose origin forge to use (default: the file's folder)")
    a = ap.parse_args()
    path = Path(a.file).resolve()
    src = path.read_text(encoding="utf-8")
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="render-check-"))
    out.mkdir(parents=True, exist_ok=True)
    problems = checked = failed = 0
    scheme, host = origin_host(Path(a.repo) if a.repo else path.parent)
    if not host:
        print("== no http(s) origin remote: skipping Gitea (use --github for GitHub's API)")
    elif "github.com" not in host:
        try:
            html = gitea_render(src, scheme, host)
            (out / "gitea.html").write_text(html)
            problems += report(f"Gitea {host}", src, html, path.parent, github=False)
            checked += 1
        except Exception as e:  # report it and carry on to GitHub
            not_checked(f"Gitea {host}", e)
            failed += 1
    if a.github or (host and "github.com" in host):
        try:
            html = github_render(src)
            (out / "github.html").write_text(html)
            problems += report("GitHub API", src, html, path.parent, github=True)
            checked += 1
        except Exception as e:
            not_checked("GitHub API", e)
            failed += 1
    print(f"HTML in {out}")
    if failed or not checked:
        return 2
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
