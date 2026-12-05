# shellcheck shell=bash
# uj_paths: resolve state directory and secrets file for Uncle J's Refinery cron jobs.
# Source this file, then:   uj_paths "$PROJ_ROOT"
# Sets UJ_STATE and UJ_SECRETS; honours UJ_STATE_DIR and UJ_SECRETS_FILE when set.
uj_paths() {
  local root="${1:-}"
  if [[ -z "$root" ]]; then
    echo "uj_paths: project root argument is required" >&2
    return 1
  fi

  if [[ -n "${UJ_STATE_DIR+x}" ]]; then
    if [[ -z "$UJ_STATE_DIR" || "$UJ_STATE_DIR" != /* ]]; then
      echo "uj_paths: UJ_STATE_DIR must be a non-empty absolute path (got: '$UJ_STATE_DIR')" >&2
      return 1
    fi
    UJ_STATE="$UJ_STATE_DIR"
  else
    UJ_STATE="$root/state"
  fi

  if [[ -n "${UJ_SECRETS_FILE+x}" ]]; then
    if [[ -z "$UJ_SECRETS_FILE" || "$UJ_SECRETS_FILE" != /* ]]; then
      echo "uj_paths: UJ_SECRETS_FILE must be a non-empty absolute path (got: '$UJ_SECRETS_FILE')" >&2
      return 1
    fi
    UJ_SECRETS="$UJ_SECRETS_FILE"
  else
    UJ_SECRETS="$root/.env"
  fi
}
