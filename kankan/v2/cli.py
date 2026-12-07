"""The command line of version 0.2 (operations technical §1), reached by the hidden ``kankan v2 ...`` until the swap.
A skeleton: the commands are added by the tasks that implement them."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Callable, NoReturn, TypeAlias

from kankan import __version__
from kankan.config import Paths
from kankan.errors import KankanError, Status, envelope
from kankan.v2 import adapters, messages, skill_install, tune


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise KankanError(Status.USAGE_ERROR, message)


CommandData: TypeAlias = dict[str, Any] | list[dict[str, Any]]
CommandResult: TypeAlias = CommandData | tuple[CommandData, str]
CommandHandler: TypeAlias = Callable[[argparse.Namespace], CommandResult]
COMMANDS: dict[str, CommandHandler] = {}


def _common() -> argparse.ArgumentParser:
    """The options a command accepts after its name, as version 1's commands do."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--json", action="store_true", help="print the JSON envelope")
    return parent


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="kankan v2", description=messages.V2_DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"kankan {__version__}")
    parser.add_argument("--json", action="store_true", help="print the JSON envelope")
    # Subcommands use _Parser, but their shared parent can be any ArgumentParser.
    parser_class: type[argparse.ArgumentParser] = _Parser
    sub = parser.add_subparsers(dest="command", parser_class=parser_class, metavar="<command>")
    skill = sub.add_parser("skill", help=messages.SKILL_COMMAND_HELP)
    actions = skill.add_subparsers(dest="action", parser_class=parser_class, metavar="<action>", required=True)
    show = actions.add_parser("show", parents=[_common()], help=messages.SKILL_SHOW_HELP)
    show.add_argument("skill", metavar="<skill>")
    install = actions.add_parser("install", parents=[_common()], help=messages.SKILL_INSTALL_HELP)
    install.add_argument("--force", action="store_true", help=messages.SKILL_FORCE_HELP)
    return parser


def _project_paths() -> Paths | None:
    """The paths of the project whose Git repository holds the current directory (found through the Git common
    directory, so an instance's worktree leads to its project), or ``None`` outside any repository."""
    try:
        return Paths.discover(os.getcwd(), raw={})
    except KankanError:
        return None


def _skill_show(args: argparse.Namespace) -> CommandResult:
    """``kankan skill show <skill>`` (skills technical §2): offline, outside any binding check."""
    paths = _project_paths()
    result = tune.effective(paths.repo if paths else None, args.skill, paths.gcd if paths else None)
    where = ""
    if paths is not None:
        try:
            result.folder = tune.materialize(paths.gcd, args.skill, paths.repo)
            where = messages.SKILL_HEADER_MATERIALIZED.format(folder=result.folder)
        except OSError as err:  # the text can still be printed; the files next to it are missing
            result.folder = None
            where = messages.SKILL_HEADER_NOT_MATERIALIZED.format(reason=err.strerror or err)
    sources = messages.SKILL_HEADER_SOURCES.format(sources=", ".join(result.sources)) if result.sources else ""
    header = messages.SKILL_HEADER.format(skill=args.skill, origin=result.origin, sources=sources, where=where)
    for warning in result.warnings:
        print(messages.SKILL_WARNING_LINE.format(text=warning), file=sys.stderr)
    data = {"skill": args.skill, "origin": result.origin, "sources": result.sources, "warnings": result.warnings,
            "folder": str(result.folder) if result.folder else None, "text": result.text}
    text = result.text.rstrip("\n")
    return data, f"{header}\n{text}"


def _skill_install(args: argparse.Namespace) -> CommandResult:
    """``kankan skill install [--force]`` (skills technical §2): offline; the harnesses are those of the adapters."""
    paths = _project_paths()
    main_checkout = paths.repo if paths else None
    loaded = [adapters.load_adapter(main_checkout, harness) for harness in adapters.adapter_types(main_checkout)]
    lines = skill_install.install(loaded, args.force)
    return {"installed": lines}, "\n".join(lines)


def _cmd_skill(args: argparse.Namespace) -> CommandResult:
    return _skill_show(args) if args.action == "show" else _skill_install(args)


COMMANDS["skill"] = _cmd_skill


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
