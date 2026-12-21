- q153: after merge, re-vendor `leak_scan.py` + `test_gates.py` into spore, qf-voice and anatomy-lab (protected, so William
  approves). The Stage 1 false-block recheck counts from spore's re-vendor. A looser first version missed 5 kinds of
  secret; they're in `test_secrets_near_keys_and_options_still_found`, so keep that test when changing the rule.
