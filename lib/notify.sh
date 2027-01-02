#!/usr/bin/env bash
# Notification dispatcher. Source this file in alert scripts.
# Reads NOTIFY_CHANNEL (default: telegram) and delegates to the implementation.

_NOTIFY_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Callers run under `set -u`, where the backend's first use of an unset key would end the whole script. Say which key
# is missing and return an error, so the caller's own "|| ..." decides.
_notify_have_telegram_keys() {
  local key missing=0
  for key in TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID; do
    [[ -n "${!key:-}" ]] && continue
    echo "[notify] $key is not set: message not sent" >&2
    missing=1
  done
  return "$missing"
}

notify_send_pitch() {
  local message=$1 keyboard_json=$2
  case "${NOTIFY_CHANNEL:-telegram}" in
    telegram)
      _notify_have_telegram_keys || return 1
      # shellcheck source=lib/notify-telegram.sh
      source "$_NOTIFY_LIB_DIR/notify-telegram.sh"
      _tg_send_pitch "$message" "$keyboard_json"
      ;;
    *)
      echo "[notify] Unknown NOTIFY_CHANNEL: ${NOTIFY_CHANNEL}" >&2
      return 1
      ;;
  esac
}

notify_poll_reply() {
  local message_id=$1
  case "${NOTIFY_CHANNEL:-telegram}" in
    telegram)
      _notify_have_telegram_keys || return 1
      source "$_NOTIFY_LIB_DIR/notify-telegram.sh"
      _tg_poll_reply "$message_id"
      ;;
    *)
      echo "[notify] Unknown NOTIFY_CHANNEL: ${NOTIFY_CHANNEL}" >&2
      return 1
      ;;
  esac
}

notify_send_text() {
  local message=$1
  case "${NOTIFY_CHANNEL:-telegram}" in
    telegram)
      _notify_have_telegram_keys || return 1
      source "$_NOTIFY_LIB_DIR/notify-telegram.sh"
      _tg_send_text "$message"
      ;;
    *)
      echo "[notify] Unknown NOTIFY_CHANNEL: ${NOTIFY_CHANNEL}" >&2
      return 1
      ;;
  esac
}
