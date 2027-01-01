## 2027-01-01: old HANDOFF entries name the control for their incident

- **Added:** each of the 184 incidents in `bench/incident-controls.md` that came from a HANDOFF entry now has a line in that entry with the test or gate that stops it, or a note that the thing is retired or has no control yet. `tests/test_incident_controls.py` fails when one is missing.
