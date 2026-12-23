# Read by zsh and bash at the end of their own files, in the terminals of Briareo.
# Each agent becomes a function that tells Briareo when it opens, and runs it as you typed it.
# If you already have a function with that name, yours stays.
__briareo_run=$BRIAREO_RUN __briareo_address=$BRIAREO_ADDRESS __briareo_names=$BRIAREO_AGENTS __briareo_open=
unset BRIAREO_RUN BRIAREO_ADDRESS BRIAREO_AGENTS

__briareo_agent() {
  __briareo_name=$1
  shift
  # What it prints is how to run the agent, already quoted, or nothing if it is as you typed it.
  __briareo_how=$(eval "$__briareo_run --begin $__briareo_name \"\$__briareo_address\" \"\$@\"")
  __briareo_open=1
  eval "command ${__briareo_how:-$__briareo_name} \"\$@\""
}

# The prompt is back, however the agent ended.
__briareo_prompt() {
  local code=$?
  if [ -n "$__briareo_open" ]; then
    __briareo_open=
    eval "$__briareo_run --end \"\$__briareo_address\""
  fi
  return $code
}

eval "$(printf '%s\n' "$__briareo_names" | tr ' ' '\n' | while read -r name; do
  [ -n "$name" ] && ! typeset -f "$name" >/dev/null && printf 'function %s { __briareo_agent %s "$@"; }\n' "$name" "$name"
done)"
