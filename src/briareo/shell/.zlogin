if [[ -n $__briareo_yours ]]; then export ZDOTDIR=$__briareo_yours; else unset ZDOTDIR; fi
[[ -r ${ZDOTDIR:-$HOME}/.zlogin ]] && source ${ZDOTDIR:-$HOME}/.zlogin
source $__briareo_here/agents.sh
precmd_functions=(__briareo_prompt $precmd_functions)
unset __briareo_here __briareo_yours
