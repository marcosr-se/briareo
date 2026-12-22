if [[ -n $__briareo_yours ]]; then export ZDOTDIR=$__briareo_yours; else unset ZDOTDIR; fi
[[ -r ${ZDOTDIR:-$HOME}/.zprofile ]] && source ${ZDOTDIR:-$HOME}/.zprofile
__briareo_yours=$ZDOTDIR
export ZDOTDIR=$__briareo_here
