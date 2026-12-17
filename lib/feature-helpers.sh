#!/usr/bin/env bash
# Shared utilities for optional feature installers.
# Source this file; do not execute directly.

load_install_defaults() {
  [[ -f "$1" ]] || return 0
  # Shadow existing inputs locally so config assignments only persist for unset names.
  local name
  for name in INSTALL_DEFAULT_EMAIL INSTALL_DEFAULT_PASSWORD CONTEXT7_API_KEY \
              TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID ALERT_SEND_TIME ALERT_EXPIRY_MINUTES \
              WIRE_POST_MERGE OVERWRITE_TELEGRAM; do
    if [[ -v $name ]]; then local "$name=${!name}"; fi
  done
  source "$1"
}

# Prompt yes/no. Exits 0 for yes, 1 for no.
# In non-interactive mode (stdin not a TTY, or NON_INTERACTIVE=1), returns the default silently.
prompt_yes_no() {
  local question=$1 default=${2:-y} prompt answer
  if [ ! -t 0 ] || [ "${NON_INTERACTIVE:-0}" = "1" ]; then
    [[ "$default" == "y" ]] && return 0 || return 1
  fi
  [[ "$default" == "y" ]] && prompt="[Y/n]" || prompt="[y/N]"
  while true; do
    read -rp "$question $prompt " answer
    answer=${answer:-$default}
    case "${answer,,}" in
      y|yes) return 0 ;;
      n|no)  return 1 ;;
      *) echo "  Please answer y or n." ;;
    esac
  done
}

# Pass "secret" as the fourth argument to hide input and the default.
prompt_value() {
  local question=$1 default=${2:-} varname=$3 visibility=${4:-} prompt value
  case "$varname" in
    EMAIL|*_EMAIL) default=${default:-${INSTALL_DEFAULT_EMAIL:-}} ;;
    PASSWORD|*_PASSWORD)
      default=${default:-${INSTALL_DEFAULT_PASSWORD:-}}
      visibility=secret ;;
  esac
  prompt="$question"
  value=""
  if [[ "${NON_INTERACTIVE:-0}" != 1 ]]; then
    if [[ $visibility == secret ]]; then
      [[ -n "$default" ]] && prompt+=" [Enter to use default]"
      read -rsp "$prompt: " value
      echo
    else
      [[ -n "$default" ]] && prompt+=" [$default]"
      read -rp "$prompt: " value
    fi
  fi
  printf -v "$varname" '%s' "${value:-$default}"
}

# Write or update KEY=VALUE in an env file. Creates the file if absent.
write_env_var() {
  local file=$1 key=$2 value=$3
  [[ ! -f "$file" ]] && touch "$file"
  if grep -q "^${key}=" "$file" 2>/dev/null; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$file"
  else
    echo "${key}=${value}" >> "$file"
  fi
}

# Install a cron entry idempotently using a unique marker comment.
# Usage: install_cron "MARKER" "cron-schedule command"
install_cron() {
  local marker=$1 entry=$2 tmpfile
  tmpfile=$(mktemp)
  # Remove any existing entry for this marker (marker line + command line).
  # Uses prefix match (m followed by end-of-line, space, or open-paren) so that
  # old entries with description suffixes like "# uncle-j-foo (details...)" are
  # also removed when re-installing under the plain marker "# uncle-j-foo".
  # The [^-] guard prevents "uncle-j-mine" from matching "uncle-j-mine-convos".
  crontab -l 2>/dev/null \
    | awk -v m="# $marker" '$0 ~ ("^" m "([^-]|$)") {skip=1; next} skip{skip=0; next} 1' \
    > "$tmpfile" || true
  { cat "$tmpfile"; echo "# $marker"; echo "$entry"; } | crontab -
  rm -f "$tmpfile"
}

# Remove cron entries installed under a given marker.
remove_cron() {
  local marker=$1 tmpfile
  tmpfile=$(mktemp)
  crontab -l 2>/dev/null \
    | awk -v m="# $marker" '$0==m{skip=1; next} skip{skip=0; next} 1' \
    > "$tmpfile" || true
  crontab "$tmpfile"
  rm -f "$tmpfile"
}
