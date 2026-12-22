# zsh looks for its files in this folder, and each one reads yours. Yours always see their
# own ZDOTDIR, because they keep things there. It is left as it was once all are read.
__briareo_here=$ZDOTDIR __briareo_yours=$BRIAREO_ZDOTDIR
unset BRIAREO_ZDOTDIR
if [[ -n $__briareo_yours ]]; then export ZDOTDIR=$__briareo_yours; else unset ZDOTDIR; fi
[[ -r ${ZDOTDIR:-$HOME}/.zshenv ]] && source ${ZDOTDIR:-$HOME}/.zshenv
__briareo_yours=$ZDOTDIR
export ZDOTDIR=$__briareo_here
