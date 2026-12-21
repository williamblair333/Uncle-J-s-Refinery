- secret_scan no longer blocks SSH public keys or option lists such as QEMU `-nic` strings; tokens inside them are still
  found. The break-glass audit no longer flags merges by `qf-merger` as `raw_merge`. (q152, q153)
