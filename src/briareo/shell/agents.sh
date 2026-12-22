# Read by zsh and bash at the end of their own files, in the terminals of Briareo.
# Each agent becomes a function that tells Briareo when it opens, and runs it as you typed it.
# If you already have a function with that name, yours stays.
__briareo_run=$BRIAREO_RUN __briareo_log=$BRIAREO_LOG __briareo_names=$BRIAREO_AGENTS __briareo_open=
unset BRIAREO_RUN BRIAREO_LOG BRIAREO_AGENTS

__briareo_agent() {
  # What it prints are more options for the agent, already quoted.
  __briareo_more=$(eval "$__briareo_run --begin $1 \"\$__briareo_log\"")
  __briareo_open=1 __briareo_name=$1
  shift
  eval "command $__briareo_name $__briareo_more \"\$@\""
}

# The prompt is back, however the agent ended.
__briareo_prompt() {
  local code=$?
  if [ -n "$__briareo_open" ]; then
    __briareo_open=
    eval "$__briareo_run --end \"\$__briareo_log\""
  fi
  return $code
}

eval "$(printf '%s\n' "$__briareo_names" | tr ' ' '\n' | while read -r name; do
  [ -n "$name" ] && ! typeset -f "$name" >/dev/null && printf 'function %s { __briareo_agent %s "$@"; }\n' "$name" "$name"
done)"
