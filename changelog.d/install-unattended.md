- `install.sh --yes` runs unattended: prompts take defaults from `config/install-defaults.env`
  (example in `config/install-defaults.env.example`), and every skipped or failed step is logged
  with its reason and fix to `state/install-skipped.log`. GPU services are skipped on hosts without
  NVIDIA display hardware; healthcheck reports Langfuse as "not set up on this host" unless a local
  langfuse container or volume exists (`LANGFUSE_LOCAL=1/0` overrides).
  The past-incident Langfuse skip test now stubs docker and follows the host-aware check.
  lib/nvidia.sh declares its shell for shellcheck.
