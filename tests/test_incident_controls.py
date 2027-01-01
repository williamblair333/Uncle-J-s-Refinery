"""bench/incident-controls.md must agree with itself and with the tests it links to."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEXT = (REPO / "bench/incident-controls.md").read_text(encoding="utf-8")
ROWS = [line.strip("|").split(" | ") for line in TEXT.splitlines() if re.match(r"\| 20\d\d-", line)]
LISTED = re.findall(r"^- \*\*(\d{4}-\d\d-\d\d) · (.*?)\*\* (?!Done:)", TEXT, re.M)


def _total(pattern):
    return int(re.search(pattern, TEXT).group(1))


def test_totals_match_the_table():
    retired = sum(row[-1].strip().startswith("retired:") for row in ROWS)
    assert _total(r"\*\*(\d+) incidents\*\*") == len(ROWS)
    assert _total(r"\*\*(\d+)\*\* concern something since retired") == retired
    assert _total(r"\*\*(\d+)\*\* still have no verified control") == len(LISTED)
    assert _total(r"\*\*(\d+)\*\* have a regression test") == len(ROWS) - retired - len(LISTED)


def test_every_incident_without_a_control_is_listed_with_a_proposal():
    missing = {(row[0].strip(), row[1].strip()) for row in ROWS if row[-1].strip() == "none found"}
    assert missing, "all closed: drop this test and the list"
    assert missing <= set(LISTED), missing - set(LISTED)


def test_every_linked_test_exists():
    refs = set(re.findall(r"`([\w./-]+\.py)::(\w+)", TEXT))
    assert len(refs) > 80
    gone = [f"{path}::{name}" for path, name in sorted(refs)
            if not (REPO / path).is_file()
            or not re.search(rf"^\s*(?:async )?def {name}\b|^class {name}\b", (REPO / path).read_text(encoding="utf-8"), re.M)]
    assert gone == []


def test_every_link_leads_to_its_file_and_heading():
    links = re.findall(r"\[([^\]]+)\]\((\.[^)]+)\)", TEXT)
    assert len(links) > 300
    headings = {}
    wrong = []
    for text, target in links:
        path = REPO / "bench" / target
        if not path.is_file():
            wrong.append((text, target))
        elif path.suffix == ".md":
            if path not in headings:
                headings[path] = set(re.findall(r"^#+ (.+?)\s*$", path.read_text(encoding="utf-8"), re.M))
            if text not in headings[path]:
                wrong.append((text, target))
    assert wrong == []


def test_every_handoff_entry_names_its_incidents_control():
    """The way back: a reader of an old HANDOFF entry sees what now stops that incident."""
    sections, heading = {}, None
    for line in (REPO / "HANDOFF.md").read_text(encoding="utf-8").splitlines():
        if re.match(r"#+ ", line):
            heading = re.sub(r"^#+ ", "", line).strip()
        elif heading and line.startswith("- Incident control "):
            sections.setdefault(heading, []).append(line)
    missing = []
    for row in ROWS:
        link = re.search(r"\[(.+?)\]\(\.\./HANDOFF\.md\)", row[2])
        control = "none yet" if row[-1].strip() == "none found" else row[-1].strip().replace("](../", "](")
        if link and not any(line.endswith(f"{row[1].strip()} {control}") for line in sections.get(link[1], [])):
            missing.append((link[1], row[1].strip()))
    assert missing == []
