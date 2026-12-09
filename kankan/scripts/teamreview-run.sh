#!/usr/bin/env bash
if (( $# < 3 )) || [[ $2 != -- ]]; then
    printf 'Usage: %s <prompt> -- <command> [argument ...]\n' "$0" >&2
    exit 2
fi
prompt=$1
shift 2
exec "$@" < "$prompt"
