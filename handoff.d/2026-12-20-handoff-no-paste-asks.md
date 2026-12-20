- For diagnostics like the 12-20 qf-merge journal check, get the data directly when possible.
  If William must run it, use a `~/qf*` wrapper that appends `=== START` and `=== DONE` markers to
  `~/.local/state/quality-framework/william-run.log` and arm a Monitor before handing it over.
