#!/usr/bin/env python3
"""Merge features/antigravity/permissions.json into agy's user settings.

agy keeps its own keys in ~/.gemini/antigravity-cli/settings.json (trustedWorkspaces and
others), so the file is merged, never replaced: only the `permissions` key is set. The
write is atomic (tmp + rename, mode 0600) and a .bak of the previous file is kept.
Re-running with unchanged rules does not rewrite the file.

Read access to the jail's extra paths is generated, not kept by hand: every path the jail
mounts from config/agy-jail-extra.txt (plus AGY_JAIL_EXTRA as set when this runs) gets a
read_file allow, using the jail's own rules (# comments, ~ expands, a path overlapping
config/delegate-local-only.txt or DELEGATE_LOCAL_ONLY is skipped). Before 11-29 these were
copied into permissions.json by hand, and rhcsa-lab's simulator cache was mounted but
unreadable. AGY_JAIL_EXTRA values set only at job time are not covered; rerun this then.

Usage: apply_permissions.py [--settings PATH] [--rules PATH]
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DEFAULT_SETTINGS = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
EXTRA = REPO / "config" / "agy-jail-extra.txt"
LOCAL_ONLY = REPO / "config" / "delegate-local-only.txt"


def _paths(lines) -> list[str]:
    """The jail's read_paths: drop # comments and blanks, expand ~, resolve like realpath -m."""
    out = []
    for raw in lines:
        raw = raw.split("#", 1)[0].strip()
        if raw:
            out.append(os.path.realpath(os.path.expanduser(raw)))
    return out


def _under(p: str, q: str) -> bool:
    """Is p at or below q? (the jail's `under`)"""
    return q == "/" or p == q or p.startswith(q.rstrip("/") + "/")


def extra_reads(extra: Path = EXTRA, local_only: Path = LOCAL_ONLY, env=None) -> list[str]:
    """read_file allows for the jail's extra paths that exist; [] when the local-only list is unreadable."""
    env = os.environ if env is None else env
    try:
        private = _paths(Path(local_only).read_text(encoding="utf-8").splitlines())
        extras = _paths(Path(extra).read_text(encoding="utf-8").splitlines())
    except OSError as e:                             # missing or unreadable: fail closed, like the jail
        print(f"no extra read allows: {e}", file=sys.stderr)
        return []
    private += _paths(env.get("DELEGATE_LOCAL_ONLY", "").split(":"))
    if not private:
        return []                                    # the jail refuses to run on an empty list
    extras += _paths(env.get("AGY_JAIL_EXTRA", "").split(":"))
    rules = []
    for e in dict.fromkeys(extras):                  # the same path in the file and the env: once
        if any(_under(e, x) or _under(x, e) for x in private):
            print(f"skipping extra {e}: it overlaps a local-only path", file=sys.stderr)
            continue
        if os.path.isdir(e):
            rules.append(f"read_file({e.rstrip('/')}/)")
        elif os.path.isfile(e):
            rules.append(f"read_file({e})")
    return rules


def scratch_rules() -> list[str]:
    """Read and write allows for the jobs' scratch root (~/.cache/agy-scratch, which the jail binds
    writable). Without them a read-only job's notes there were auto-denied (11-30). Generated, so
    no host path is committed."""
    root = os.path.realpath(Path.home() / ".cache" / "agy-scratch")
    return [f"read_file({root}/)", f"write_file({root}/)"]


def with_extras(rules: dict, reads: list[str]) -> dict:
    """rules with reads appended to allow, in order, without duplicates."""
    allow = list(rules.get("allow", []))
    allow += [r for r in reads if r not in allow]
    return {**rules, "allow": allow}


def _sandbox_loadable(rule: str) -> bool:
    """command(...) and mcp(...) rules, or a file rule on an absolute path with no glob."""
    name, _, rest = rule.partition("(")
    if name in ("command", "mcp"):
        return True
    path = rest[:-1]
    return path.startswith("/") and not any(c in path for c in "*?[")


def for_agy(rules: dict) -> dict:
    """rules without the file denies agy's command sandbox can't load.

    agy builds its per-command sandbox from the deny list and refuses every command when one
    entry is a glob ("deny **/.env: globs not supported", 11-29: 23 of 135 commands; 11-30
    lanscout) or relative ("deny .git/: non-absolute file path", 11-30 live test). Those rules go:
    the jail masks the secret names on disk (agy-jail, find -name/-iname) and makes .git hooks and
    config read-only, which is the real wall; tests keep the lists in step. permissions.json keeps
    them: delegate's packet guard (_secret_globs) reads the globs from there."""
    return {**rules, "deny": [r for r in rules.get("deny", []) if _sandbox_loadable(r)]}


def apply(settings: Path, rules: dict) -> bool:
    """Set settings['permissions'] = rules. Returns True when the file changed."""
    settings = Path(settings)
    data = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
    wanted = {k: list(rules.get(k, [])) for k in ("allow", "deny", "ask")}
    if data.get("permissions") == wanted:
        return False
    settings.parent.mkdir(parents=True, exist_ok=True)
    if settings.is_file():
        shutil.copy2(settings, settings.with_name(settings.name + ".bak"))
    data["permissions"] = wanted
    tmp = settings.with_name(settings.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, settings)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    ap.add_argument("--rules", type=Path, default=HERE / "permissions.json")
    args = ap.parse_args(argv)
    rules = json.loads(args.rules.read_text(encoding="utf-8"))
    reads = extra_reads()
    for r in reads:
        print(f"from {EXTRA.name}: {r}")
    for r in scratch_rules():
        print(f"scratch: {r}")
    reads += scratch_rules()
    changed = apply(args.settings, for_agy(with_extras(rules, reads)))
    print(f"{'updated' if changed else 'unchanged'}: {args.settings}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
