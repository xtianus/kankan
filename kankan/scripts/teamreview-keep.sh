#!/usr/bin/env bash
# One request of a team review conversation (teamreview-loop T§4). No trap: a request that was stopped leaves no `exit`.
if (( $# < 3 )) || [[ $2 != -- ]]; then
    printf 'Usage: %s <request folder> -- <command> [argument ...]\n' "$0" >&2
    exit 2
fi
folder=$1
shift 2
mask=$(umask)
umask 077
export KANKAN_TEAMREVIEW_DIR="$folder"  # marks the teammate's processes
( umask "$mask"; exec "$@" ) < "$folder/prompt.md" > "$folder/output.log" 2>&1  # its own files keep the usual modes
code=$?
printf '%s\n' "$code" > "$folder/exit.tmp" && mv -f -- "$folder/exit.tmp" "$folder/exit"
if [[ -s $folder/report.md ]]; then
    cat -- "$folder/report.md"
else
    cat -- "$folder/output.log"
fi
exit "$code"
