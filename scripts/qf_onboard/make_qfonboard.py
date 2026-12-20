"""Build the onboarding wrapper from the reviewed qfbg shell guards."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qf_merge"))
from make_qfmc import build  # noqa: E402

SCRIPT = "scripts/qf_onboard/qf_onboard.py"
FILES = (SCRIPT, "scripts/qf_bg/qfbg.py", "scripts/qf_merge/qfmc.py",
         "scripts/qf_merge/oauth_login.py", "scripts/qf_drift_audit.py",
         "config/qf-oauth-client.txt", "config/qf-drift-repos.txt", "config/qf-onboard.toml")


def render(root):
    shell = build(root, manifest_files=FILES, script_rel=SCRIPT,
                  template_rel="scripts/qf_bg/qfbg-wrapper.sh")
    # Replace only qfbg's argument validation, keeping the isolated interpreter and all checkout checks.
    before, rest = shell.split("# --head is required:")
    python = "/usr/bin/python3 -I -S -c"
    _, after = rest.split(python)
    guard = '(( $# == 1 )) && [[ $1 == plan || $1 == apply ]] || exit 2\n'
    after = after.replace("QFBG checkout", "QFONBOARD checkout").replace("QFBG hash", "QFONBOARD hash")
    return before.replace("QFBG", "QFONBOARD") + guard + python + after


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("usage: python3 scripts/qf_onboard/make_qfonboard.py")
    try:
        sys.stdout.write(render(Path.cwd()))
    except ValueError as error:
        sys.exit(str(error))
