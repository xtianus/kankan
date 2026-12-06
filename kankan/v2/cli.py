"""The command line of version 0.2 (operations technical §1), reached by the hidden ``kankan v2 ...`` until the swap.
A skeleton: the commands are added by the tasks that implement them."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable, NoReturn, TypeAlias

from kankan import __version__
from kankan.errors import KankanError, Status, envelope
from kankan.v2 import messages


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise KankanError(Status.USAGE_ERROR, message)


CommandData: TypeAlias = dict[str, Any] | list[dict[str, Any]]
CommandResult: TypeAlias = CommandData | tuple[CommandData, str]
CommandHandler: TypeAlias = Callable[[argparse.Namespace], CommandResult]
COMMANDS: dict[str, CommandHandler] = {}


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="kankan v2", description=messages.V2_DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"kankan {__version__}")
    parser.add_argument("--json", action="store_true", help="print the JSON envelope")
    parser.add_subparsers(dest="command", parser_class=_Parser, metavar="<command>")
    return parser


def main(argv: list[str]) -> int:
    """Run ``kankan v2 <argv>``: the exit code of the command, its text or JSON envelope printed."""
    as_json = "--json" in argv
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        if args.command is None:
            if not as_json:
                parser.print_help()
                return Status.USAGE_ERROR.exit_code
            raise KankanError(Status.USAGE_ERROR, messages.V2_NO_COMMAND)
        result = COMMANDS[args.command](args)
        data, message = result if isinstance(result, tuple) else (result, "")
        out = envelope(data, message)
        code = 0
    except KankanError as err:
        out = envelope(err)
        code = err.status.exit_code
    if as_json:
        print(json.dumps(out, indent=None, default=str))
    elif out["ok"]:
        print(out["message"] or json.dumps(out["data"], default=str))
    else:
        print(f"{out['status']}: {out['message']}", file=sys.stderr)
    return code
