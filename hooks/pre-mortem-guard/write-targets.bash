# Classify commands whose write operands can be enumerated without running Bash
# expansions. Unsupported syntax stays with the legacy scan.

resolve_write_path() {
  local path=$1
  case "$path" in
    /*) ;;
    *) path="$write_cwd/$path" ;;
  esac
  realpath -m -- "$path" 2>/dev/null
}

# Inspect operands even for commands whose writes the target scanner cannot
# classify. Lex literal words only, without evaluating shell expansions.
references_guard_switch() {
  local remaining=$1 raw word path switch_dir quote char i
  local token_re="^([^[:space:];|&()<>'\"\\\\]+|'[^']*'|\"([^\"\\\\]|\\\\.)*\"|\\\\.)+"
  switch_dir=$(realpath -m -- "$HOME/.config/uj-guards/disabled" 2>/dev/null) || fail_closed "cannot resolve guard switches"
  while [[ -n "$remaining" ]]; do
    if [[ ! "$remaining" =~ $token_re ]]; then
      remaining=${remaining:1}
      continue
    fi
    raw=${BASH_REMATCH[0]}
    remaining=${remaining:${#raw}}
    word=""
    quote=""
    for ((i = 0; i < ${#raw}; i++)); do
      char=${raw:i:1}
      if [[ -n "$quote" && "$char" == "$quote" ]]; then
        quote=""
        continue
      fi
      if [[ -z "$quote" && ( "$char" == "'" || "$char" == '"' ) ]]; then
        quote=$char
        continue
      fi
      if [[ "$quote" != "'" && "$char" == '\' ]]; then
        char=${raw:i+1:1}
        if [[ -z "$quote" || "$char" == '$' || "$char" == '`' ||
              "$char" == '"' || "$char" == '\' || "$char" == $'\n' ]]; then
          ((i += 1))
          [[ "$char" != $'\n' ]] && word+=$char
          continue
        fi
        char='\'
      fi
      if [[ "$quote" != "'" && "$char" == *['$`']* ]] ||
         [[ -z "$quote" && "$char" == *['*?[]{}']* ]]; then
        continue 2
      fi
      word+=$char
    done
    [[ -n "$word" ]] || continue
    [[ "$word" != '~/'* ]] || word="$HOME/${word:2}"
    path=$(resolve_write_path "$word") || continue
    [[ "$path" != "$switch_dir" && "$path" != "$switch_dir/"* ]] || return 0
  done
  return 1
}

is_test_write() {
  case "$1" in
    */tests/fixtures/*.json|*/tests/fixtures/*.txt|*/tests/fixtures/*.md|*/tests/fixtures/*.jsonl|*/tests/fixtures/*.yaml) return 0 ;;
  esac
  is_test_module "$1"
}

is_protected_basename() {
  case "${1##*/}" in
    settings*.json|.mcp.json|justfile|.justfile|CLAUDE.md|Dockerfile*|crontab*) return 0 ;;
  esac
  return 1
}

# q74 (2026-12-13): a link made earlier in the SAME command doesn't exist when the
# guard runs, so realpath can't follow it: `ln -s <repo>/scripts /tmp/l; echo y >
# /tmp/l/a.txt` read as a scratch write. record_links (called for ln/link) maps each
# link path it can parse to its target; a write target that falls under a mapped
# link is classified again as the path it really reaches, and the stricter verdict
# wins. The mapping can only ADD denies: a command with ln never scans as fully
# allowed (ln leaves complete=0), so the legacy scan still decides the rest.
# An ln it can't parse (expansions, globs, unknown options) sets link_unknown, and
# the guard denies it when the command also writes. Not followed (residual): links
# made by interpreters (python os.symlink) or cp -s; an ln the scan never reaches
# because it stopped earlier (a $(...) operand) -- flagging every such command
# denied 184 of 268 real ln commands in the A/B; and ln creating a link INSIDE a
# surface dir (the link itself is not classified as a write).
link_names=()
link_targets=()
# surface_link: the command links to a surface (or a dir holding one); scan_finished:
# the scan read the whole command. The guard denies surface_link && ! scan_finished:
# syntax the scan stops at (`<`, subshells) must not hide a write through the link.
surface_link=0
scan_finished=0
link_unknown=0
wrote=0
# clearance_target: a target is the pre-mortem clearance file, which no clearance covers.
clearance_target=0

# Match the destination even when no token exists to expand a glob against.
clearance_destination() {
  local pattern example="$write_tmp/premortem-cleared-${SESSION_ID:-session}"
  pattern=$(resolve_write_path "$1") || fail_closed "cannot resolve destination"
  # shellcheck disable=SC2053
  [[ "$pattern" == "$write_tmp"/premortem-cleared-* || "$example" == $pattern ]]
}

# Only treat computed names as writes when the text also shows a write operation.
computed_clearance_write() {
  local text joined statement
  text=$(printf '%s' "$1" | tr -d "\042\047\134") || fail_closed "cannot normalize command"
  if [[ "$text" =~ (base64|base32)[[:space:]][^\|]*(-d|--decode|-D)[^\|]*\|[[:space:]]*(/[^[:space:]]*/)?(ba|da|z|k)?sh([[:space:]\;]|$) ]]; then
    return 0
  fi
  [[ "$text" =~ printf[[:space:]]+-v|python[0-9.]*[[:space:]] ]] || return 1
  joined=$(printf '%s' "$text" | tr -d '+,[:space:]') || fail_closed "cannot inspect computed name"
  [[ "$text" =~ (\>|(tee|touch|mv|cp|ln|install|dd)[[:space:]]|open\(.*,[[:space:]]*[wax]|write_(text|bytes)\() ]] || return 1
  [[ "$joined" == *premortem-cleared-* && "$1" != *premortem-cleared-* ]] && return 0
  # printf format substitutions can reverse the order of the name fragments.
  while IFS= read -r statement; do
    [[ "$statement" =~ printf[[:space:]]+-v(.*) ]] || continue
    statement=${BASH_REMATCH[1]}
    [[ "$statement" == *premortem* && "$statement" == *cleared* ]] && return 0
  done <<< "${text//[;|&]/$'\n'}"
  return 1
}

# Record one link: $1 the link's path as written, $2 its resolved target.
add_link() {
  local entry=$1 parent
  entry=${entry/#\~\//$write_home/}
  [[ "$entry" == /* ]] || entry="$write_cwd/$entry"
  parent=$(realpath -m -- "${entry%/*}/" 2>/dev/null) || return 0
  link_names+=("${parent%/}/${entry##*/}")
  link_targets+=("$2")
  parent=$(realpath -m -s -- "$entry" 2>/dev/null) || return 0
  link_names+=("$parent")
  link_targets+=("$2")
}

# Parse `ln [opts] SRC... [DEST]` the way coreutils does and record each link.
# Returns 1 for anything it can't read.
# An ln the parser can't read sets link_unknown: its link may lead anywhere, so
# the guard denies such a command when it also writes (or wasn't read to the end).
record_links() {
  parse_links "$@" || link_unknown=1
  return 0
}

parse_links() {
  local word symbolic=0 relative=0 no_target_dir=0 no_deref=0 options=1 dir="" dest src base link
  local -a files=()
  while (( $# )); do
    word=$1
    shift
    if (( options )); then
      case "$word" in
        --) options=0; continue ;;
        --symbolic) symbolic=1; continue ;;
        --relative) relative=1; continue ;;
        --no-target-directory) no_target_dir=1; continue ;;
        --no-dereference) no_deref=1; continue ;;
        --force|--interactive|--verbose|--backup|--logical|--physical) continue ;;
        --target-directory=*) dir=${word#*=}; continue ;;
        -t|--target-directory) (( $# )) || return 1; dir=$1; shift; continue ;;
        --*) return 1 ;;
        -?*)
          [[ "$word" =~ ^-[sfnTvibLPr]+$ ]] || return 1
          [[ "$word" == *s* ]] && symbolic=1
          [[ "$word" == *r* ]] && relative=1
          [[ "$word" == *T* ]] && no_target_dir=1
          [[ "$word" == *n* ]] && no_deref=1
          continue ;;
      esac
    fi
    # $HOME is fixed for the hook's process; any other expansion is unreadable.
    if [[ -n "$write_home" && "$word" =~ ^\$(HOME|\{HOME\})(/.*)?$ ]]; then
      word="$write_home${BASH_REMATCH[2]}"
    fi
    if (( ! $# )) && [[ -z "$dir" ]] && clearance_destination "$word"; then
      clearance_target=1
    fi
    [[ "$word" != *['$`*?[]{}']* && "$word" != *[[:cntrl:]]* && -n "$word" ]] || return 1
    files+=("$word")
  done
  (( ${#files[@]} )) || return 1
  if [[ -z "$dir" ]]; then
    if (( ${#files[@]} == 1 )); then
      dir=$write_cwd
    else
      dest=${files[-1]}
      unset 'files[-1]'
      dest=${dest/#\~\//$write_home/}
      [[ "$dest" == /* ]] || dest="$write_cwd/$dest"
      if (( ! no_target_dir )) &&
         [[ "$dest" == */ || ( -d "$dest" && ! ( no_deref && -L "$dest" ) ) ]]; then
        dir=$dest
      else
        (( ${#files[@]} == 1 )) || return 1
        link=$dest
      fi
    fi
  fi
  for src in "${files[@]}"; do
    src=${src/#\~\//$write_home/}
    [[ -z "$dir" ]] || link="${dir%/}/${src##*/}"
    link=${link/#\~\//$write_home/}
    [[ "$link" == /* ]] || link="$write_cwd/$link"
    clearance_destination "$link" && clearance_target=1
    base=$write_cwd
    # A relative symlink target is read from the link's own directory.
    (( symbolic && ! relative )) && base=${link%/*}
    [[ "$src" == /* ]] || src="$base/$src"
    src=$(realpath -m -- "$src" 2>/dev/null) || continue
    classify_one_write_target "$src"
    if [[ $? -eq 4 || -d "$src/hooks" || -d "$src/scripts" || -d "$src/features" ]]; then
      surface_link=1
    fi
    add_link "$link" "$src"
  done
  return 0
}

# Print where a write target really lands after the links this command made;
# return 1 when no recorded link applies.
through_links() {
  local entry=$1 path i hops=0 applied=0 hit
  (( ${#link_names[@]} )) || return 1
  entry=${entry/#\~\//$write_home/}
  [[ "$entry" == /* ]] || entry="$write_cwd/$entry"
  path=$(realpath -m -s -- "$entry" 2>/dev/null) || return 1
  while (( hops++ < 8 )); do
    hit=0
    for i in "${!link_names[@]}"; do
      case "$path" in
        "${link_names[i]}"|"${link_names[i]}"/*)
          path=$(realpath -m -s -- "${link_targets[i]}${path#"${link_names[i]}"}" 2>/dev/null) || return 1
          applied=1; hit=1; break ;;
      esac
    done
    (( hit )) || break
  done
  (( applied )) || return 1
  REPLY=$path
}

# 0 allowed (test/scratch), 1 not a surface, 2 can't resolve, 4 a surface file.
# Through a same-command link, the stricter of the two verdicts wins.
classify_write_target() {
  local state linked
  classify_one_write_target "$1"
  state=$?
  through_links "$1" || return "$state"
  linked=$REPLY
  classify_one_write_target "$linked"
  case "$?:$state" in
    4:*|*:4) return 4 ;;
    2:*|*:2) return 2 ;;
    1:*|*:1) return 1 ;;
  esac
  return "$state"
}

classify_one_write_target() {
  local word=$1 path repo_dir repo_root entry parent
  if [[ "$word" == '~/'* ]]; then
    [[ -n "$write_home" ]] || return 2
    word="$write_home/${word:2}"
  fi
  path=$(resolve_write_path "$word") || return 2
  if [[ -n "$write_home" ]]; then
    case "$path" in
      "$write_home/.config/uj-guards"|"$write_home/.config/uj-guards/"*) return 4 ;;
    esac
  fi
  entry=$word
  [[ "$entry" == /* ]] || entry="$write_cwd/$entry"
  if [[ -L "$entry" ]]; then
    is_protected_basename "$entry" && return 4
    parent=$(realpath -m -- "${entry%/*}/" 2>/dev/null) || return 2
    case "$parent/" in */hooks/*|*/scripts/*|*/features/*) return 4 ;; esac
  fi
  case "$word:$path" in
    /tmp/premortem-cleared-*:*|*:"$write_tmp"/premortem-cleared-*) clearance_target=1; return 4 ;;
  esac
  case "$path" in
    "$write_tmp"/?*) return 0 ;;
  esac
  [[ -n "$write_home" && "$path" == "$write_home"/qf-drop/?* ]] && return 0
  case "$path" in
    */hooks/*|*/scripts/*|*/features/*|*/hooks|*/scripts|*/features|*/conftest.py) return 4 ;;
  esac
  is_protected_basename "$path" && return 4
  if is_test_write "$path"; then
    repo_dir=${path%/*}
    while [[ -n "$repo_dir" && ! -d "$repo_dir" ]]; do repo_dir=${repo_dir%/*}; done
    repo_root=$(git -C "${repo_dir:-/}" rev-parse --show-toplevel 2>/dev/null) || repo_root=""
    if [[ -n "$repo_root" ]] && command -v cygpath >/dev/null 2>&1; then
      repo_root=$(cygpath -u "$repo_root" 2>/dev/null) || repo_root=""
    fi
    if [[ -n "$repo_root" && "$path" == "${repo_root%/}"/* ]] &&
       is_test_write "${path#"${repo_root%/}"}"; then
      return 0
    fi
  fi
  case "$path" in
    *.sh|*.py|*.toml|*.yml|*.yaml|*.cfg|*.ini|*.service|*.timer) return 4 ;;
  esac
  return 1
}

# The tokenizer accepts whole quoted words and a small set of shell operators.
# Rejected constructs (including compound commands and shell substitutions) do
# not qualify for the new exemption. Preserve token quoting for tilde expansion.
write_target_word() {
  local raw=$1
  case "$raw" in
    \'*) REPLY=${raw:1:${#raw}-2} ;;
    \"*)
      REPLY=${raw:1:${#raw}-2}
      [[ "$REPLY" != *['$`\']* ]] || return 1 ;;
    *)
      REPLY=$raw
      [[ "$REPLY" =~ ^(~/)?[a-zA-Z0-9_./+@%:,=!-]+$ ]] || return 1 ;;
  esac
  [[ -n "$REPLY" && ( "$raw" == '~/'* || "$REPLY" != '~/'* ) ]]
}

# Resolve a single leading variable reference. Keep single quotes literal and
# require an unquoted expansion to be a single word without glob characters.
write_context_word() {
  local raw=$1 value=$1 name suffix
  local reference_re='^\$(\{([a-zA-Z_][a-zA-Z0-9_]*)\}|([a-zA-Z_][a-zA-Z0-9_]*))(/.*)?$'
  [[ "$raw" == \"* ]] && value=${raw:1:${#raw}-2}
  if [[ "$value" =~ $reference_re ]]; then
    name=${BASH_REMATCH[2]:-${BASH_REMATCH[3]}}
    suffix=${BASH_REMATCH[4]}
    [[ "$suffix" != *\\* ]] || return 1
    [[ -v 'bindings[$name]' ]] || return 1
    value=${bindings[$name]}$suffix
    [[ "$raw" == \"* || "$value" != *[[:space:]]* ]] || return 1
    REPLY=$value
    return 0
  fi
  write_target_word "$raw"
}

# Finish a simple command before processing the next separator. Redirections
# on cd itself use the old directory.
finish_write_segment() {
  local separator=$1 word state directory
  case "${args[0]-}" in
    cd) ;;
    *)
      command_write_targets "${args[@]}"
      case $? in 4) return 4 ;; 0) ;; *) complete=0 ;; esac ;;
  esac
  (( ${#targets[@]} )) && wrote=1
  for word in "${targets[@]}"; do
    if [[ "$word" == *['*?[']* || "$word" == *premortem-cleared-* ]] && clearance_destination "$word"; then
      clearance_target=1
      return 4
    fi
  done
  for word in "${targets[@]}"; do
    [[ "$word" != *['$`*?[]{}']* && "$word" != *[[:cntrl:]]* && -n "$word" ]] || return 2
    classify_write_target "$word"
    state=$?
    case "$state" in 0) allowed=1 ;; 1) other=1 ;; *) return "$state" ;; esac
    if (( changed_cwd || ${#bindings[@]} )); then
      check_context_parent "$word" || return "$?"
    fi
  done
  if [[ "${args[0]-}" == cd ]]; then
    if (( in_pipeline || after_or )) || [[ "$separator" == '|' ]]; then return 3; fi
    [[ ${#args[@]} -eq 2 && ${#targets[@]} -eq 0 ]] || return 2
    [[ "${args[1]}" != -* && "${args[1]}" != *['$`*?[]{}']* ]] || return 2
    directory=${args[1]/#\~\//$write_home/}
    # Bare relative names can be looked up through CDPATH.
    if [[ "$directory" != /* && "$directory" != . && "$directory" != ./* &&
          -n "${CDPATH:-}" ]]; then
      return 2
    fi
    [[ "$directory" == /* ]] || directory="$logical_cwd/$directory"
    # Bash cd normally collapses .. before following directory symlinks.
    directory=$(realpath -s -m -- "$directory" 2>/dev/null) || return 2
    [[ -d "$directory" ]] || return 1
    [[ -x "$directory" ]] || return 3
    write_cwd=$(realpath -e -- "$directory" 2>/dev/null) || return 2
    logical_cwd=$directory
    changed_cwd=1
    if [[ "$separator" == '&&' ]] || (( in_chain )); then conditional_context=1; fi
  fi
  return 0
}

check_context_parent() {
  local entry=$1 parent temporary
  entry=${entry/#\~\//$write_home/}
  [[ "$entry" == /* ]] || entry="$write_cwd/$entry"
  parent=${entry%/*}
  [[ -d "${parent:-/}" ]] && return 0
  for temporary in "${temporary_dirs[@]}"; do
    [[ "$parent" == "$temporary" ]] && return 0
  done
  # Legacy literal /tmp bindings already had an exemption for absent parents.
  if (( ! changed_cwd && ${#temporary_dirs[@]} == 0 )) && [[ "$entry" == /tmp/* ]]; then
    return 1
  fi
  return 2
}

# q74 r2 (manager review): an ln behind another spelling (/usr/bin/ln, \ln) or a
# wrapper (command, env, sudo, timeout, nice, nohup, stdbuf, exec, builtin) is still
# an ln. ln carried by xargs/find/parallel, and cp -s / --symbolic-link, make links
# the parser can't map: they set link_unknown. Returns 0 when it handled a link
# command (the caller then treats the command as unsupported, as before).
# Return the command and its operands in the caller's normalized array.
normalize_write_command() {
  local word
  while (( $# )); do
    word=${1#\\}
    word=${word##*/}
    shift
    case "$word" in
      busybox) ;;
      command|builtin|exec|nohup|time)
        while [[ "${1-}" == -* ]]; do shift; done ;;
      xargs)
        via_xargs=1
        while [[ "${1-}" == -* ]]; do
          case "$1" in
            --) shift; break ;;
            -a|-d|-E|-I|-L|-n|-P|-s|--arg-file|--delimiter|--max-lines|--max-args|--max-procs|--max-chars) shift ;;
          esac
          (( $# )) && shift
        done ;;
      env)
        while (( $# )) && [[ "$1" == -* || "$1" == *=* ]]; do
          case "$1" in -u|-C|-S|--unset|--chdir|--split-string) shift ;; esac
          (( $# )) && shift
        done ;;
      sudo)
        while [[ "${1-}" == -* ]]; do
          case "$1" in -u|-g|-h|-p|-C|-D|-r|-t|-U|-T) shift ;; esac
          (( $# )) && shift
        done ;;
      nice)
        case "${1-}" in
          -n|--adjustment) shift; (( $# )) && shift ;;
          -[0-9]*|-n?*|--adjustment=*) shift ;;
        esac ;;
      timeout)
        while [[ "${1-}" == -* ]]; do
          case "$1" in -s|-k|--signal|--kill-after) shift ;; esac
          (( $# )) && shift
        done
        (( $# )) && shift ;;
      stdbuf)
        while [[ "${1-}" == -* ]]; do
          case "$1" in -i|-o|-e) shift ;; esac
          (( $# )) && shift
        done ;;
      *) normalized=("$word" "$@"); return 0 ;;
    esac
  done
  return 1
}

check_link_command() {
  local command=$1 word
  shift
  case "$command" in
    ln|link)
      if (( via_xargs )); then link_unknown=1; else record_links "$@"; fi
      return 0 ;;
    parallel|find)
      for word; do
        REPLY=${word#\\}; REPLY=${REPLY##*/}
        if [[ "$REPLY" == ln || "$REPLY" == link ]]; then link_unknown=1; return 0; fi
      done
      return 1 ;;
    cp)
      for word; do
        [[ "$word" == -- ]] && break
        if [[ "$word" == --symbolic-link || "$word" =~ ^-[a-zA-Z]*s[a-zA-Z]*$ ]]; then
          link_unknown=1
          return 0
        fi
      done
      return 1 ;;
    *) return 1 ;;
  esac
}

# Opaque commands fall back to the legacy scan unless they name a surface.
opaque_write_status() {
  local text="$*" path
  local path_re='[[:alnum:]_./+@%~-]+'
  while [[ "$text" =~ $path_re ]]; do
    path=${BASH_REMATCH[0]}
    text=${text#*"$path"}
    case "/$path/" in
      */hooks/*|*/scripts/*|*/features/*|*.sh/|*.py/)
        # Preserve the normal scratch exemptions, including symlink resolution.
        classify_write_target "$path" && continue
        return 4 ;;
    esac
  done
  return 1
}

# Parse code as data. Emit only literal destinations, NUL-separated.
python_write_status() {
  local path
  while IFS= read -r -d '' path; do
    classify_write_target "$path"
    [[ $? == 4 ]] && return 4
  done < <(python3 -I -S - "$1" <<'PYTHON'
import ast
import sys

def name(node):
    return getattr(node, "id", getattr(node, "attr", None))

def argument(call, index, key):
    if len(call.args) > index:
        return call.args[index]
    return next((k.value for k in call.keywords if k.arg == key), None)

def literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value

try:
    tree = ast.parse(sys.argv[1])
except (SyntaxError, ValueError, RecursionError):
    sys.exit(0)

# q88: names bound once to a literal path (a str, Path("..."), or a `/` join of those) resolve to it.
bound, rebound = {}, set()

def resolve(node):
    if isinstance(node, ast.Name):
        return bound.get(node.id) if node.id not in rebound else None
    if isinstance(node, ast.Call) and name(node.func) == "Path" and len(node.args) == 1:
        return resolve(node.args[0])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left, right = resolve(node.left), resolve(node.right)
        return f"{left.rstrip('/')}/{right}" if left is not None and right is not None else None
    return literal(node)

for node in ast.walk(tree):
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        target = node.targets[0].id
        if target in bound:
            rebound.add(target)
        bound[target] = resolve(node.value)

def surfacey(text):
    return text.endswith((".sh", ".py", ".bash")) or any(p in text for p in ("hooks/", "scripts/", "features/"))

unresolved = False
for call in ast.walk(tree):
    if not isinstance(call, ast.Call):
        continue
    method = name(call.func)
    if method == "open":
        mode = literal(argument(call, 1, "mode"))
        if not mode or mode[0] not in "wax":
            continue
        target = argument(call, 0, "file")
    elif method in ("write_text", "write_bytes", "symlink_to") and isinstance(call.func, ast.Attribute):
        target = call.func.value
    else:
        continue
    path = resolve(target) if target is not None else None
    if path is None:
        unresolved = True
    elif chr(0) not in path:
        sys.stdout.buffer.write(path.encode() + bytes(1))

# A write whose target can't be resolved (a function argument, a computed name): fail closed when the
# program names a surface-looking path anywhere, by classifying those literals as the targets.
if unresolved:
    for node in ast.walk(tree):
        text = literal(node)
        if text and chr(0) not in text and surfacey(text):
            sys.stdout.buffer.write(text.encode() + bytes(1))
PYTHON
  )
  return 1
}

# q88: python whose program comes from a heredoc on stdin. A header line runs a python interpreter
# (bare or path-qualified, as q75) with no -c/-m and no script file before `-`, then `<<DELIM`; the body up
# to DELIM is parsed by python_write_status. Returns 4 on a surface write, else 1. A python that runs a
# script file reads the heredoc as data, so that form is skipped.
PY_HEREDOC_RE="(^|[;&|(][[:space:]]*)([^[:space:];&|()<>]*/)?python[0-9.]*((([[:space:]]+[^[:space:]<>;&|]+)*))[[:space:]]*<<(-?)[[:space:]]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)['\"]?[[:space:]]*$"
python_heredoc_status() {
  local line delim="" dash=0 body="" collecting=0 args word code=1
  while IFS= read -r line || [[ -n "$line" ]]; do
    if (( collecting )); then
      local cmp=$line
      (( dash )) && cmp="${line#"${line%%[!$'\t']*}"}"
      if [[ "$cmp" == "$delim" ]]; then
        collecting=0
        python_write_status "$body"
        [[ $? == 4 ]] && return 4
        body=""
        continue
      fi
      body+="$line"$'\n'
      continue
    fi
    [[ "$line" =~ $PY_HEREDOC_RE ]] || continue
    args=${BASH_REMATCH[3]} delim=${BASH_REMATCH[8]} dash=0
    [[ -n "${BASH_REMATCH[6]}" ]] && dash=1
    code=0
    for word in $args; do
      case "$word" in
        -) break ;;
        -c*|-m*) code=1; break ;;
        -*) ;;
        *) code=1; break ;;   # a script file: the heredoc is its stdin data
      esac
    done
    (( code == 0 )) && collecting=1
  done <<< "$1"
  # An unterminated body still runs (bash warns and uses what's there): scan it too.
  if (( collecting )) && [[ -n "$body" ]]; then
    python_write_status "$body"
    [[ $? == 4 ]] && return 4
  fi
  return 1
}

# Share filesystem effects (especially ln) but isolate the nested parser state.
inner_write_status() {
  local write_cwd=$write_cwd scan_finished=0 stripped_heredoc=0
  (( depth < 2 )) || return 1
  scan_write_targets "$1" "$((depth + 1))"
  [[ $? == 4 ]] && return 4
  return 1
}

command_write_targets() {
  local command word dest="" source resolved script="" backup=""
  local -a files=()
  local inplace=0 options=1
  [[ $# -gt 0 ]] || return 0
  local -a normalized=()
  local via_xargs=0
  normalize_write_command "$@" || return 1
  command=${normalized[0]}
  set -- "${normalized[@]:1}"
  check_link_command "$command" "$@" && return 1
  case "$command" in
    '$'*|'"$'*) opaque_write_status "$@"; return $? ;;
    eval|bash|sh|python|python3)
      if [[ "$command" != eval ]]; then
        [[ "${1-}" == -*c* ]] || return 1
        shift
      elif (( $# > 1 )); then
        # Multi-word eval ln still establishes a link for later segments.
        check_link_command "$@"
        return 1
      fi
      (( $# == 1 )) || return 1
      case "${raw_args[-1]}" in
        \'*|\"*) write_target_word "${raw_args[-1]}" || return 1 ;;
        *) return 1 ;;
      esac
      case "$command" in
        python*) python_write_status "$REPLY" ;;
        *) inner_write_status "$REPLY" ;;
      esac
      return $? ;;
    :|true|false|echo|cat) return 0 ;;
    printf) [[ "${1-}" != -v && "${1-}" != -v?* ]] ;;
    touch)
      for word; do
        if (( options )); then
          case "$word" in
            --) options=0; continue ;;
            -a|-m|-c|--no-create) continue ;;
            -*) return 1 ;;
          esac
        fi
        targets+=("$word")
      done ;;
    tee)
      for word; do
        if (( options )); then
          case "$word" in
            --) options=0; continue ;;
            -a|--append|-i|--ignore-interrupts|-) continue ;;
            -*) return 1 ;;
          esac
        fi
        targets+=("$word")
      done ;;
    dd)
      for word; do
        case "$word" in of=*) targets+=("${word#of=}") ;; *=*) ;; *) return 1 ;; esac
      done ;;
    cp|mv|install|rsync)
      # Inspect the final operand even if an unfamiliar option stops parsing.
      if (( $# >= 2 )) && clearance_destination "${!#}"; then
        clearance_target=1
        return 4
      fi
      while (( $# )); do
        word=$1
        shift
        if (( options )); then
          if [[ "$command" == rsync && "$word" == -?* && "$word" != -- ]]; then continue; fi
          case "$word" in
            --) options=0; continue ;;
            -f|-n|-v|-p) continue ;;
            -D) [[ "$command" == install ]] || return 1; continue ;;
            -m|--mode|-o|--owner|-g|--group)
              [[ "$command" == install && $# -gt 0 ]] || return 1
              shift
              continue ;;
            -t|--target-directory)
              [[ $# -gt 0 ]] || return 1
              dest="$1/"
              shift
              continue ;;
            --target-directory=*) dest="${word#*=}/"; continue ;;
            -*) return 1 ;;
          esac
        fi
        files+=("$word")
      done
      if [[ -z "$dest" ]]; then
        [[ ${#files[@]} -ge 2 ]] || return 1
        dest=${files[-1]}
        unset 'files[-1]'
      fi
      [[ ${#files[@]} -ge 1 ]] || return 1
      resolved=$(resolve_write_path "${dest/#\~\//$write_home/}") || return 1
      if [[ -d "$resolved" || "$dest" == */ ]]; then
        for source in "${files[@]}"; do
          [[ "$command" == rsync ]] && source=${source%/}
          targets+=("${dest%/}/${source##*/}")
        done
      else
        [[ "$command" == rsync || ${#files[@]} -eq 1 ]] || return 1
        targets+=("$dest")
      fi
      if [[ "$command" == mv ]]; then
        # Moving an entry can change the meaning of later path lookups.
        moved=1
        for source in "${files[@]}"; do
          targets+=("$source")
          source=${source/#\~\//$write_home/}
          [[ "$source" == /* ]] || source="$write_cwd/$source"
          [[ ! -L "$source" && ! -d "$source" ]] || return 1
        done
      fi ;;
    sed|gsed)
      grep -qE -- "${SED_RE-x^}" <<< "$command $*" || return 0
      while (( $# )); do
        word=$1
        shift
        if (( options )); then
          case "$word" in
            --) options=0; continue ;;
            -i|-Ei|-ni|--in-place) inplace=1; continue ;;
            -i?*|--in-place=*)
              inplace=1
              backup=${word#-i}
              backup=${backup#--in-place=}
              [[ "$backup" =~ ^[.a-zA-Z0-9_-]+$ ]] || return 1
              continue ;;
            -E|-n|-s) continue ;;
            -e|--expression)
              [[ -z "$script" && $# -gt 0 ]] || return 1
              script=$1
              shift
              continue ;;
            -*) return 1 ;;
          esac
        fi
        if [[ -z "$script" ]]; then script=$word; else files+=("$word"); fi
      done
      # A plain substitution cannot name extra files or execute commands.
      [[ "$script" =~ ^s/[^/\\]*/[^/\\]*/[gp0-9]*$ ]] || return 1
      if (( inplace )); then
        for word in "${files[@]}"; do
          targets+=("$word")
          if [[ -n "$backup" ]]; then targets+=("$word$backup"); fi
        done
      fi ;;
    *) segment_writes_nothing "$command" "$@" ;;
  esac
}

# A command the scan can't enumerate adds no write targets when its words match none of
# the legacy write patterns: the legacy scan would not flag it either. Shells,
# interpreters, env, sudo and xargs (EXEC_RE) can write anything, so they stay unsupported.
segment_writes_nothing() {
  local text="$*" re
  for re in "${EXEC_RE-}" "${SED_RE-}" "${PY_RE-}" "${PERL_RE-}" "${RUBY_RE-}" "${NODE_RE-}" \
            "${AWK_RE-}" "${CP_RE-}" "${REDIR_RE-}"; do
    [[ -n "$re" ]] || return 1
    grep -qE -- "$re" <<< "$text" && return 1
  done
  return 0
}

# Return 3 when shell control flow makes the legacy context substitutions unsafe.
scan_write_targets() {
  local remaining=$1 depth=${2:-0} raw REPLY op separator name value base
  local complete=1 allowed=0 other=0 moved=0 segments=0 changed_cwd=0
  local logical_cwd=$write_cwd in_chain=0 in_pipeline=0 after_or=0 conditional_context=0 context_lost=0
  local -a args=() raw_args=() targets=() temporary_dirs=()
  local -A bindings=()
  local token_re="^('[^']*'|\"[^\"]*\"|[^\"'[:space:];&|<>()]+)"
  local dd_output_re="^of=('[^']*'|\"[^\"]*\")"
  local operator_re='^(&>>?|>>|>\||>&|>|<<-|<<|<|&&|\|\||[;|&])'
  local boundary_re='^([[:space:];&|<>]|$)'
  local assignment_re="^([a-zA-Z_][a-zA-Z0-9_]*)=('[^']*'|\"[^\"]*\"|[^\"'[:space:];&|<>()]+)"
  local mktemp_re="^([a-zA-Z_][a-zA-Z0-9_]*)=\\\$\\(mktemp[[:blank:]]+-d[[:blank:]]+-p[[:blank:]]+${token_re:1}\\)"
  local assignment_end=$'^[ \t]*(;|&&|\n|$)'
  if (( depth == 0 )); then
    link_names=()
    link_targets=()
    surface_link=0
    scan_finished=0
    link_unknown=0
    wrote=0
  fi
  while [[ -n "$remaining" ]]; do
    # q74 r2: a background `&` ends the command before it (so an ln there is
    # recorded), then the scan stops: what runs alongside it isn't ordered.
    if [[ "$remaining" == '&'* && "$remaining" != '&&'* && "$remaining" != '&>'* ]]; then
      if (( ${#args[@]} || ${#targets[@]} )); then
        finish_write_segment '&' || return "$?"
      fi
      return 1
    fi
    case "$remaining" in
      $'\n'*|';'*|'&&'*|'|'*)
        separator=${remaining:0:1}
        case "$remaining" in
          '&&'*) separator='&&' ;;
          '||'*) separator='||' ;;
        esac
        if (( ${#args[@]} || ${#targets[@]} )); then
          finish_write_segment "$separator" || return "$?"
          segments=$((segments + 1))
        fi
        case "$separator" in
          '&&') in_chain=1; in_pipeline=0 ;;
          '||')
            if (( changed_cwd || ${#bindings[@]} )); then return 3; fi
            after_or=1 ;;
          '|') in_pipeline=1 ;;
          ';'|$'\n')
            # A newline immediately after && continues that list.
            if [[ "$separator" == ';' ]] || (( ${#args[@]} || ${#targets[@]} )); then
              context_lost=$conditional_context
              in_chain=0
              in_pipeline=0
            fi ;;
        esac
        args=()
        raw_args=()
        targets=()
        remaining=${remaining:${#separator}}
        continue ;;
      [$' \t']*) remaining=${remaining:1}; continue ;;
    esac
    (( context_lost )) && return 3
    if (( ! ${#args[@]} )); then
      if [[ "$remaining" == '{'[[:space:]]* ]]; then
        remaining=${remaining:1}
        continue
      fi
      if [[ "$remaining" == '$('* || "$remaining" == '"$('* ]]; then
        opaque_write_status "$remaining"; return $?
      fi
    fi
    if (( ${#args[@]} == 0 && ${#targets[@]} == 0 )) &&
       [[ "$remaining" =~ $mktemp_re || "$remaining" =~ $assignment_re ]]; then
      raw=${BASH_REMATCH[0]}
      name=${BASH_REMATCH[1]}
      value=${BASH_REMATCH[2]}
      base=""
      if [[ "$raw" =~ $mktemp_re ]]; then
        write_target_word "$value" || return 2
        base=$REPLY
        [[ "$base" == /* && "$base" != *['$`*?[]{}']* && "$base" != *[[:cntrl:]]* ]] || return 2
      fi
      remaining=${remaining:${#raw}}
      (( in_pipeline || after_or )) && return 3
      [[ "$remaining" =~ $assignment_end ]] || return 3
      if (( in_chain )); then conditional_context=1; fi
      case "$name" in
        BASH*|CDPATH|GLOBIGNORE|HOME|IFS|PATH|PWD|OLDPWD|SHELLOPTS|TMPDIR|LD_*) return 3 ;;
      esac
      if [[ -n "$base" ]]; then
        [[ -d "$base" && -w "$base" && -x "$base" ]] || return 2
        base=$(realpath -e -- "$base" 2>/dev/null) || return 2
        case "$base" in
          */hooks|*/hooks/*|*/scripts|*/scripts/*|*/features|*/features/*|"$write_tmp"/premortem-cleared-*) return 2 ;;
          "$write_tmp"|"$write_tmp"/*) ;;
          "$write_home"/qf-drop|"$write_home"/qf-drop/*) [[ -n "$write_home" ]] || return 2 ;;
          *) return 2 ;;
        esac
        # A fresh child is known to be a directory, with no entries or links.
        value="$base/.surface-write-mktemp-$$-${#temporary_dirs[@]}"
        [[ ! -e "$value" && ! -L "$value" ]] || return 2
        temporary_dirs+=("$value")
      else
        write_target_word "$value" || return 1
        value=$REPLY
        [[ "$value" != *['$`*?[]{}']* && "$value" != *[[:cntrl:]]* ]] || return 1
        [[ "$value" != -* && "$value" != '~/'* ]] || return 3
      fi
      bindings[$name]=$value
      continue
    fi
    if [[ "$remaining" =~ $operator_re ]]; then
      op=${BASH_REMATCH[1]}
      remaining=${remaining:${#op}}
      remaining=${remaining#"${remaining%%[!$' \t']*}"}
      [[ "$remaining" =~ $token_re ]] || return 1
      raw=${BASH_REMATCH[1]}
      remaining=${remaining:${#raw}}
      if [[ "$op" == '>'* || "$op" == '&>'* ]]; then
        [[ "$remaining" =~ $boundary_re ]] || return 2
      fi
      [[ "$remaining" =~ $boundary_re ]] || return 1
      case "$op" in
        '<') ;;
        '<<'|'<<-')
          [[ "$stripped_heredoc" == 1 && "${args[0]-}" == cat && "$raw" =~ ^(\'[a-zA-Z_][a-zA-Z0-9_]*\'|\"[a-zA-Z_][a-zA-Z0-9_]*\")$ ]] || return 1 ;;
        '>'*|'&>'*)
          if [[ "$op" == '>&' && ( "$raw" =~ ^[0-9]+$ || "$raw" == - ) ]]; then continue; fi
          if ! write_context_word "$raw"; then
            [[ "$raw" == *['*?[']* ]] && clearance_destination "$raw" && { clearance_target=1; return 4; }
            return 2
          fi
          targets+=("$REPLY") ;;
        *) return 1 ;;
      esac
    elif [[ "${args[0]-}" == dd && "$remaining" =~ $dd_output_re ]]; then
      raw=${BASH_REMATCH[1]}
      remaining=${remaining:${#BASH_REMATCH[0]}}
      [[ "$remaining" =~ $boundary_re ]] && write_context_word "$raw" || return 2
      args+=("of=$REPLY")
      raw_args+=("of=$raw")
    elif [[ "$remaining" =~ $token_re ]]; then
      raw=${BASH_REMATCH[1]}
      remaining=${remaining:${#raw}}
      [[ "$remaining" =~ $boundary_re ]] || return 1
      [[ "$raw" == \'* || ( "$raw" != *'`'* && "$raw" != *'$('* ) ]] || return 1
      if [[ "$raw" =~ ^[0-9]+$ && "$remaining" == '>'* ]]; then continue; fi
      raw_args+=("$raw")
      if [[ "${args[0]-}" == cd || ${#args[@]} -eq 0 ]]; then
        if write_target_word "$raw"; then args+=("$REPLY"); else args+=("$raw"); complete=0; fi
      elif write_context_word "$raw"; then
        args+=("$REPLY")
      else
        complete=0
        args+=("$raw")
      fi
    else
      [[ "$remaining" == '('* ]] && return 3
      return 1
    fi
  done
  if (( ${#args[@]} || ${#targets[@]} )); then
    finish_write_segment "" || return "$?"
    segments=$((segments + 1))
  fi
  scan_finished=1
  if (( moved && segments > 1 )); then complete=0; fi
  (( allowed && other )) && return 2
  (( complete && allowed ))
}
