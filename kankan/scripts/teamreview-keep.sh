#!/usr/bin/env bash
# One request of a team review conversation (teamreview-loop T§4). No trap: a request that was stopped leaves no `exit`.
if (( $# < 4 )) || [[ $3 != -- ]]; then
    printf 'Usage: %s <request folder> <answer file> -- <command> [argument ...]\n' "$0" >&2
    exit 2
fi
folder=$1
# The marker must be in the environment this process started with, where the deletion looks for it, before the claim.
if [[ ${KANKAN_TEAMREVIEW_DIR-} != "$folder" ]]; then
    KANKAN_TEAMREVIEW_DIR=$folder exec bash "$0" "$@"
fi
answer=$folder/$2
shift 3
mask=$(umask)
umask 077
# A request runs once; kankan claims those it retires (a repeated round, the deletion of the conversations).
if [[ -e $folder/../../.ended ]] || ! mkdir -- "$folder/started" 2>/dev/null; then
    printf 'This request already ran or was withdrawn: %s\n' "$folder" >&2
    exit 1
fi
( umask "$mask"; exec "$@" ) < "$folder/prompt.md" > "$folder/output.log" 2>&1  # its own files keep the usual modes
code=$?
missing=
if (( code == 0 )) && ! LC_ALL=C grep -qs '[^[:space:]]' -- "$answer"; then
    missing=1
    code=1
fi
printf '%s\n' "$code" > "$folder/exit.tmp" && mv -f -- "$folder/exit.tmp" "$folder/exit"
if [[ -s $answer ]]; then
    cat -- "$answer"
else
    cat -- "$folder/output.log"
fi
if [[ $missing ]]; then
    printf 'No answer: the command ended without one\n' >&2
fi
exit "$code"
