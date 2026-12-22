if [[ -n $__briareo_yours ]]; then export ZDOTDIR=$__briareo_yours; else unset ZDOTDIR; fi
# The system has just chosen where your history goes, looking at this folder.
[[ $HISTFILE == $__briareo_here/* ]] && HISTFILE=${ZDOTDIR:-$HOME}/${HISTFILE:t}
[[ -r ${ZDOTDIR:-$HOME}/.zshrc ]] && source ${ZDOTDIR:-$HOME}/.zshrc
__briareo_yours=$ZDOTDIR
export ZDOTDIR=$__briareo_here
