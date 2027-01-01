"""The kankan command line (operations technical §1, §3 and §9)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sys
import time
import traceback
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Iterator, NoReturn, TextIO, TypeAlias

from kankan import __version__, auditlog
from kankan.boardreader import LIVE
from kankan.config import Paths
from kankan.errors import KankanError, Status, envelope
from kankan import adapters, messages, releases, skill_install, tune
from kankan.config import check_registry
from kankan.project import Project


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise KankanError(Status.USAGE_ERROR, message)


CommandData: TypeAlias = dict[str, Any] | list[dict[str, Any]]
CommandResult: TypeAlias = CommandData | tuple[CommandData, str | None]
CommandHandler: TypeAlias = Callable[[argparse.Namespace], CommandResult]
COMMANDS: dict[str, CommandHandler] = {}

# Operations technical §1 and §3: the commands that run whatever the board's version. ``migrate`` converts the board,
# ``doctor``, ``destroy``, ``status`` and ``stop`` handle a board that has not been migrated, ``skill`` and
# ``statusline`` are offline machine commands (``--version`` is answered by the parser, and `adapter check` on a saved
# screen by ``is_exempt``). Every other command is checked first: a command added later is refused on a board of
# another version unless it is listed here.
EXEMPT_COMMANDS = frozenset({"cost", "migrate", "doctor", "destroy", "status", "stop", "skill", "statusline", "partner-run", "inspector-run", "suite-run", "update"})
# ``init`` binds the clone and reads the registry block of the board it is given itself (operations technical §2.3):
# there is no binding to check before it runs, and a clone whose board another clone took over must still reach it.
# The hidden ``dispatcher`` and ``supervisor`` check the board themselves at every cycle and stop with ``FATAL_EXIT``
# and alert A1 on a board of another version (operations technical §3, agents technical §6.1): a refusal by the
# frame would only make the supervisor restart them.
# ``card`` checks the binding on the same live read that chooses its list (card creation T§2) or finds its card (card
# reading and editing T§2). ``release`` needs no board when the suite passes, and checks it before it writes to it
# (release T§2).
SELF_CHECKING_COMMANDS = frozenset({"init", "dispatcher", "supervisor", "launcher", "card", "release"})


def _common() -> argparse.ArgumentParser:
    """The options a command accepts after its name, as version 1's commands do."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print the JSON envelope")
    return parent


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="kankan", description=messages.V2_DESCRIPTION.format(version=__version__))
    parser.add_argument("--version", action="version", version=f"kankan {__version__}")
    parser.add_argument("--json", action="store_true", help="print the JSON envelope")
    # Subcommands use _Parser, but their shared parent can be any ArgumentParser.
    parser_class: type[argparse.ArgumentParser] = _Parser
    sub = parser.add_subparsers(dest="command", parser_class=parser_class, metavar="<command>")
    init = sub.add_parser("init", parents=[_common()], help=messages.INIT_HELP)
    init.add_argument("url", nargs="?")
    init.add_argument("--credentials", help=messages.INIT_CREDENTIALS_HELP)
    init.add_argument("--takeover", action="store_true", help=messages.INIT_TAKEOVER_HELP)
    init.add_argument("--reauth", action="store_true", help=messages.INIT_REAUTH_HELP)
    sub.add_parser("migrate", parents=[_common()], help=messages.MIGRATE_HELP)
    up = sub.add_parser("up", parents=[_common()], help=messages.UP_HELP, description=messages.UP_DESCRIPTION,
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    up.add_argument("wanted", nargs="*", metavar="[<phase>=]<type>[:<max>][,...]")
    autostart = sub.add_parser("autostart", parents=[_common()], help=messages.AUTOSTART_HELP)
    autostart.add_argument("action", choices=["enable", "disable"])
    stop = sub.add_parser("stop", parents=[_common()], help=messages.STOP_HELP)
    stop.add_argument("--graceful", action="store_true", help=messages.STOP_GRACEFUL_HELP)
    stop.add_argument("--yes", action="store_true", help=messages.STOP_YES_HELP)
    sub.add_parser("start", parents=[_common()], help=messages.START_HELP)
    instance = sub.add_parser("instance", parents=[_common()], help=messages.INSTANCE_HELP)
    instance_sub = instance.add_subparsers(dest="action", parser_class=parser_class, metavar="<action>",
                                           required=True)
    recover = instance_sub.add_parser("recover", parents=[_common()], help=messages.INSTANCE_RECOVER_HELP)
    recover.add_argument("instance")
    recover.add_argument("--kill", action="store_true", help=messages.INSTANCE_KILL_HELP)
    reset = sub.add_parser("reset", parents=[_common()], help=messages.RESET_HELP)
    reset.add_argument("card", metavar="<card>")
    release = sub.add_parser("release", parents=[_common()], help=messages.RELEASE_HELP)
    how = release.add_mutually_exclusive_group()
    how.add_argument("--skip-tests", action="store_true", help=messages.RELEASE_SKIP_TESTS_HELP)
    how.add_argument("--find-test-command", action="store_true", help=messages.RELEASE_FIND_HELP)
    release.add_argument("card", nargs="*", help=argparse.SUPPRESS)  # the former command: refused, naming `reset`
    release.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("claims", parents=[_common()], help=messages.CLAIMS_HELP)
    purge = sub.add_parser("purge-remote", parents=[_common()], help=messages.PURGE_REMOTE_HELP)
    purge.add_argument("--remote", default="origin", help=messages.PURGE_REMOTE_REMOTE_HELP)
    status = sub.add_parser("status", parents=[_common()], help=messages.STATUS_HELP)
    status.add_argument("--verbose", action="store_true", help=messages.STATUS_VERBOSE_HELP)
    reconcile = sub.add_parser("reconcile", parents=[_common()], help=messages.RECONCILE_HELP)
    reconcile.add_argument("--fix", action="store_true", help=messages.RECONCILE_FIX_HELP)
    doctor = sub.add_parser("doctor", parents=[_common()], help=messages.DOCTOR_HELP)
    doctor.add_argument("--no-fix", action="store_true", help=messages.DOCTOR_NO_FIX_HELP)
    doctor.add_argument("--offline", action="store_true", help=messages.DOCTOR_OFFLINE_HELP)
    destroy = sub.add_parser("destroy", parents=[_common()], help=messages.DESTROY_HELP)
    destroy.add_argument("--confirm", action="append", default=[], metavar="PHRASE", help=messages.DESTROY_CONFIRM_HELP)
    adapter = sub.add_parser("adapter", parents=[_common()], help=messages.ADAPTER_HELP)
    adapter.add_argument("action", choices=["check", "models"])
    adapter.add_argument("target", metavar="<instance>|<file>")
    adapter.add_argument("--harness", help=messages.ADAPTER_HARNESS_HELP)
    adapter.add_argument("--free", action="store_true", help=messages.MODELS_FREE_HELP)
    update = sub.add_parser("update", parents=[_common()], help=messages.UPDATE_HELP)
    update.add_argument("version", nargs="?", metavar="<version>", help=messages.UPDATE_VERSION_HELP)
    update.add_argument("--yes", action="store_true", help=messages.UPDATE_YES_HELP)
    update.add_argument("--running", action="store_true", help=argparse.SUPPRESS)  # for install.sh (T§3 step 2)
    sub.add_parser("statusline", parents=[_common()])  # hidden: Claude Code's status line (agents technical §5.7)
    sub.add_parser("partner-run", parents=[_common()]).add_argument("directory")  # hidden: strong-weak T§6.3
    sub.add_parser("inspector-run", parents=[_common()]).add_argument("directory")  # hidden: inspector T§2
    sub.add_parser("suite-run", parents=[_common()]).add_argument("directory")  # hidden: suite warden T§5
    sub.add_parser("dispatcher", parents=[_common()])  # hidden: the dispatcher (agents technical §6.1)
    launcher = sub.add_parser("launcher", parents=[_common()])  # hidden: an instance's launcher (agents technical §5)
    launcher.add_argument("--instance", required=True)
    supervisor = sub.add_parser("supervisor", parents=[_common()])  # hidden: agents technical §5.1, §6.1
    supervisor.add_argument("--instance")
    supervisor.add_argument("--dispatcher", action="store_true")
    skill = sub.add_parser("skill", help=messages.SKILL_COMMAND_HELP)
    actions = skill.add_subparsers(dest="action", parser_class=parser_class, metavar="<action>", required=True)
    show = actions.add_parser("show", parents=[_common()], help=messages.SKILL_SHOW_HELP)
    show.add_argument("skill", metavar="<skill>")
    install = actions.add_parser("install", parents=[_common()], help=messages.SKILL_INSTALL_HELP)
    install.add_argument("--force", action="store_true", help=messages.SKILL_FORCE_HELP)
    request = sub.add_parser("merge-request", parents=[_common()], help=messages.MERGE_REQUEST_HELP)
    request.add_argument("source", nargs="?", metavar="<source>")
    request.add_argument("--into", metavar="<branch>")
    request.add_argument("--remote", action="store_true")
    request.add_argument("--bottom", action="store_true")
    sub.add_parser("cost", parents=[_common()], help=messages.COST_HELP).add_argument(
        "card", metavar="<card>", help=messages.CARD_REF_HELP)
    card = sub.add_parser("card", help=messages.CARD_HELP)
    card_actions = card.add_subparsers(dest="action", parser_class=parser_class, metavar="<action>", required=True)
    card_add = card_actions.add_parser("add", parents=[_common()], help=messages.CARD_ADD_HELP)
    card_add.add_argument("list", metavar="<list>", help=messages.CARD_ADD_LIST_HELP)
    card_add.add_argument("title", metavar="<title>", help=messages.CARD_ADD_TITLE_HELP)
    card_add.add_argument("description", metavar="<description>", help=messages.CARD_ADD_DESCRIPTION_HELP)
    card_add.add_argument("--pos", default="top", metavar="<top|bottom|number>", help=messages.CARD_ADD_POS_HELP)
    card_read = card_actions.add_parser("read", parents=[_common()], help=messages.CARD_READ_HELP)
    card_read.add_argument("card", metavar="<card>", help=messages.CARD_REF_HELP)
    card_edit = card_actions.add_parser("edit", parents=[_common()], help=messages.CARD_EDIT_HELP)
    card_edit.add_argument("card", metavar="<card>", help=messages.CARD_REF_HELP)
    card_edit.add_argument("description", metavar="<description>", help=messages.CARD_EDIT_DESCRIPTION_HELP)
    resolve = sub.add_parser("resolve", parents=[_common()], help=messages.RESOLVE_COMMAND_HELP)
    resolve.add_argument("short", metavar="<shortLink>")
    resolve.add_argument("--done", action="store_true", help=messages.RESOLVE_DONE_HELP)
    _suite_parsers(sub)
    _agent_parsers(sub)
    return parser


def _suite_parsers(sub: Any) -> None:
    """``kankan suite submit|wait|status|cancel`` (suite warden T§6): ``status`` and ``cancel`` are also the user's."""
    suite = sub.add_parser("suite", help=messages.SUITE_HELP)
    actions = suite.add_subparsers(dest="action", parser_class=_Parser, metavar="<action>", required=True)
    submit = actions.add_parser("submit", parents=[_common()], help=messages.SUITE_SUBMIT_HELP)
    submit.add_argument("--again", action="store_true", help=messages.SUITE_AGAIN_HELP)
    submit.add_argument("suite_command", nargs="*", metavar="-- <command>", help=messages.SUITE_COMMAND_HELP)
    waiting = actions.add_parser("wait", parents=[_common()], help=messages.SUITE_WAIT_HELP)
    waiting.add_argument("--timeout", type=int, metavar="<seconds>", help=messages.SUITE_TIMEOUT_HELP)
    status = actions.add_parser("status", parents=[_common()], help=messages.SUITE_STATUS_HELP)
    cancel = actions.add_parser("cancel", parents=[_common()], help=messages.SUITE_CANCEL_HELP)
    for action in (waiting, status, cancel):
        action.add_argument("ticket", nargs="?", metavar="<ticket>")


def _agent_parsers(sub: Any) -> None:
    """The agent commands (skills technical §5.2)."""
    sub.add_parser("task", parents=[_common()], help=messages.TASK_HELP)
    for name, argument, help_text in (("note", "text", messages.NOTE_HELP), ("ask", "question", messages.ASK_HELP),
                                      ("fail", "reason", messages.FAIL_HELP), ("block", "reason", messages.BLOCK_HELP)):
        sub.add_parser(name, parents=[_common()], help=help_text).add_argument(argument)
    sub.add_parser("yield", parents=[_common()], help=messages.YIELD_HELP)
    sub.add_parser("wait", parents=[_common()], help=messages.WAIT_HELP)
    sub.add_parser("question", parents=[_common()], help=messages.QUESTION_HELP)
    done = sub.add_parser("done", parents=[_common()], help=messages.DONE_HELP)
    done.add_argument("--spec", metavar="<path>")
    done.add_argument("--technical", metavar="<path>")
    done.add_argument("--plan", metavar="<path>")
    done.add_argument("--skip-review", action="store_true")
    changes = sub.add_parser("changes", parents=[_common()], help=messages.CHANGES_HELP)
    changes.add_argument("--file", required=True, metavar="<path>")
    review = sub.add_parser("teamreview", parents=[_common()], help=messages.TEAMREVIEW_HELP)
    review.add_argument("--file", metavar="<prompt>", type=Path, help=messages.TEAMREVIEW_FILE_HELP)
    review.add_argument("--round", metavar="<n>", type=int, help=messages.TEAMREVIEW_ROUND_HELP)
    review.add_argument("--fixes", metavar="<prompt>", type=Path, help=messages.TEAMREVIEW_FIXES_HELP)
    review.add_argument("--check", metavar="<conversation>=<prompt>", action="append", default=[],
                        help=messages.TEAMREVIEW_CHECK_HELP)
    partner = sub.add_parser("partner", help=messages.PARTNER_HELP)
    partner_actions = partner.add_subparsers(dest="action", parser_class=_Parser, metavar="<action>",
                                             required=True)
    partner_actions.add_parser("list", parents=[_common()], help=messages.PARTNER_LIST_HELP)
    partner_start = partner_actions.add_parser("start", parents=[_common()], help=messages.PARTNER_START_HELP)
    partner_start.add_argument("--type", required=True, metavar="<type>", help=messages.PARTNER_START_TYPE_HELP)
    partner_start.add_argument("--brief", required=True, metavar="<file>", help=messages.PARTNER_START_BRIEF_HELP)
    partner_continue = partner_actions.add_parser("continue", parents=[_common()], help=messages.PARTNER_CONTINUE_HELP)
    partner_continue.add_argument("--id", type=int, required=True, metavar="<n>", help=messages.PARTNER_CONTINUE_ID_HELP)
    partner_continue.add_argument("--brief", required=True, metavar="<file>", help=messages.PARTNER_START_BRIEF_HELP)
    partner_wait = partner_actions.add_parser("wait", parents=[_common()], help=messages.PARTNER_WAIT_HELP)
    partner_wait.add_argument("--id", type=int, nargs="+", default=[], metavar="<n>", help=messages.PARTNER_WAIT_ID_HELP)
    partner_stop = partner_actions.add_parser("stop", parents=[_common()], help=messages.PARTNER_STOP_HELP)
    partner_stop.add_argument("--id", type=int, nargs="+", default=[], metavar="<n>", help=messages.PARTNER_STOP_ID_HELP)
    partner_stop.add_argument("--all", action="store_true", dest="every", help=messages.PARTNER_STOP_ALL_HELP)
    for name, help_text in (("answer", messages.ANSWER_HELP), ("handoff", messages.HANDOFF_HELP)):
        posting = sub.add_parser(name, parents=[_common()], help=help_text)
        posting.add_argument("--turn", required=True, metavar="<turn>")
        posting.add_argument("--file", metavar="<path>")
        posting.add_argument("text", nargs="?")
    sub.add_parser("make-task", parents=[_common()], help=messages.MAKE_TASK_HELP).add_argument(
        "--turn", required=True, metavar="<turn>")
    sub.add_parser("sync", parents=[_common()], help=messages.SYNC_HELP)
    for name, help_text in (("verify", messages.VERIFY_HELP), ("integrate", messages.INTEGRATE_HELP)):
        parser = sub.add_parser(name, parents=[_common()], help=help_text)
        parser.add_argument("--tested", required=True, metavar="<hash>")
        if name == "verify":
            parser.add_argument("--timeout", type=int, metavar="<seconds>", help=messages.SUITE_TIMEOUT_HELP)
    sub.add_parser("tests-failed", parents=[_common()], help=messages.TESTS_FAILED_HELP).add_argument(
        "--file", required=True, metavar="<path>")


# The keys of the arguments of ``kankan up`` that name a phase, the teammates or the partners (agents technical §7.1,
# strong-weak T§3)
PHASE_KEYS = frozenset({"analysis", "impl", "implementation", "review", "integration", "teamreview", "partners"})


def removed_form(argv: list[str]) -> str | None:
    """The answer to a removed command or argument (operations technical §9), naming its replacement; None when
    ``argv`` uses none. It reads the words as typed, before parsing, because the old forms have options of their own
    (``agent claude --qa``, ``seat remove claude-1 --graceful``) that the parser no longer knows."""
    words = [word for word in argv if word != "--json"]
    if not words:
        return None
    command, rest = words[0], [word for word in words[1:] if not word.startswith("-")]
    if command == "agent":
        return messages.REMOVED_AGENT
    if command == "seat":
        return {"start": messages.REMOVED_SEAT_START, "stop": messages.REMOVED_SEAT_STOP,
                "remove": messages.REMOVED_SEAT_REMOVE, "recover": messages.REMOVED_SEAT_RECOVER
                }.get(rest[0] if rest else "", messages.REMOVED_SEAT)
    if command == "up":
        for word in rest:
            key, equals, value = word.partition("=")
            if not equals:
                continue
            if key == "qa":
                return messages.REMOVED_QA.format(word=word)
            if key not in PHASE_KEYS and value.isascii() and value.isdigit():  # <type>=<n>
                return messages.REMOVED_TYPE_COUNT.format(word=word)
    if command == "autostart" and len(rest) > 1:
        return messages.REMOVED_AUTOSTART_ARGS.format(action=rest[0], words=" ".join(rest[1:]))
    return None


def is_saved_screen(target: str) -> bool:
    """Whether the target of ``kankan adapter check`` is a saved screen (a file) rather than an instance's name."""
    return Path(target).is_file()


def is_exempt(args: argparse.Namespace) -> bool:
    """Whether the parsed command runs without the board version check (operations technical §1)."""
    if args.command in EXEMPT_COMMANDS or args.command in SELF_CHECKING_COMMANDS:
        return True
    return args.command == "adapter" and (args.action == "models" or (args.action == "check" and is_saved_screen(args.target)))


def check_board_version() -> Project:
    """The binding and the board version, from a live read of the board description (operations technical §1, §3, §6):
    ``config_error`` naming ``kankan migrate`` or an upgrade when the board is of another version, or when the clone
    is not initialized or its board is bound to another registry. Returns the project it opened, which the command
    reuses."""
    project = Project.open(os.getcwd())  # a version-1 configuration (no schema) is a version-1 board
    check_registry(project.cfg, project.board.snapshot(LIVE).desc)
    return project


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
    loaded = [adapters.load_adapter(main_checkout, harness, names=False)  # agy-quota-groups T§2: no model needed
              for harness in adapters.adapter_types(main_checkout)]
    lines = skill_install.install(loaded, args.force)
    return {"installed": lines}, "\n".join(lines)


def _cmd_skill(args: argparse.Namespace) -> CommandResult:
    return _skill_show(args) if args.action == "show" else _skill_install(args)


COMMANDS["skill"] = _cmd_skill


def _cmd_init(args: argparse.Namespace) -> CommandResult:
    """``kankan init <board-url> [--credentials <file>] [--takeover] [--reauth]`` (operations technical §2.1)."""
    from kankan import init
    interactive = sys.stdin.isatty()  # without a URL, the saved board (init.init refuses when there is none)
    cfg, warnings = init.init(os.getcwd(), args.url, Path(args.credentials) if args.credentials else None,
                              args.takeover, args.reauth, prompt=input, interactive=interactive)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    text = messages.INIT_DONE.format(short=cfg.board_short) if not args.reauth else messages.INIT_CREDENTIALS_DONE
    return {"board_id": cfg.board_id, "registry_id": cfg.registry_id, "lists": cfg.lists, "warnings": warnings}, text


COMMANDS["init"] = _cmd_init


def _cmd_migrate(_args: argparse.Namespace) -> CommandResult:
    from kankan import migrate

    def prompt(question: str) -> str:
        print(question, end="", file=sys.stderr, flush=True)
        return input()

    changed = migrate.migrate(os.getcwd(), prompt=prompt, say=_say, interactive=sys.stdin.isatty())
    return {"migrated": changed}, messages.MIGRATE_DONE if changed else messages.MIGRATE_NOTHING


COMMANDS["migrate"] = _cmd_migrate


def _say(text: str) -> None:
    """Progress, on standard error. A closed terminal does not stop the command."""
    try:
        print(text, file=sys.stderr, flush=True)
    except OSError:
        pass


def _confirm(args: argparse.Namespace, command: str) -> Callable[[str], bool]:
    """The ``[y/N]`` question of a command (on stderr); ``--yes`` answers it, and is required without a terminal
    (``usage_error``)."""
    def confirm(text: str) -> bool:
        if args.yes:
            return True
        if not sys.stdin.isatty():
            raise KankanError(Status.USAGE_ERROR, messages.STOP_CONFIRM_NEEDS_TERMINAL.format(command=command))
        print(text, end="", file=sys.stderr, flush=True)
        try:
            return input().strip().lower() in ("y", "yes")
        except EOFError:
            return False
    return confirm


def _cmd_up(args: argparse.Namespace) -> CommandResult:
    """``kankan up [<type>[:<max>][,...] ...] [<phase>=<type>[:<max>][,...] ...] [teamreview=[<type>,...]]
    [partners=[<type>,...]]`` (agents technical §7.1, up-short-syntax technical §1, strong-weak T§3); without a
    terminal (in practice at boot, by autostart) a failure posts alert A6."""
    from kankan import agents_up
    project = _user_project(args)
    try:
        report = agents_up.up(project, list(args.wanted), say=_say, announced=True)
    except KankanError as err:
        if not sys.stdin.isatty():
            from kankan import alerts
            alerts.post(project, "up_failed", err.message)
        raise
    return report, agents_up.up_text(report)


COMMANDS["up"] = _cmd_up


def _cmd_autostart(args: argparse.Namespace) -> CommandResult:
    """``kankan autostart enable|disable`` (agents technical §7.2)."""
    from kankan import agents_up
    project = _user_project(args)
    if args.action == "enable":
        warnings = agents_up.autostart_enable(project)
        for warning in warnings:
            print(f"warning: {warning}", file=sys.stderr)
        unit = agents_up.unit_name(project.paths)
        return {"unit": unit, "enabled": True, "warnings": warnings}, messages.AUTOSTART_ENABLED.format(unit=unit)
    removed = agents_up.autostart_disable(project.paths)
    project.log("autostart_disabled", unit=agents_up.unit_name(project.paths), removed=removed)
    return {"enabled": False, "removed": removed}, \
        messages.AUTOSTART_DISABLED if removed else messages.AUTOSTART_NOT_ENABLED


COMMANDS["autostart"] = _cmd_autostart


def _cmd_stop(args: argparse.Namespace) -> CommandResult:
    """``kankan stop [--graceful] [--yes]`` (agents technical §7.3): exempt from the board-version refusal, so a clone
    still configured by version 1 stops its seats."""
    from kankan import stopall
    from kankan.config import BoardVersionError, discover, read_v1
    confirm = _confirm(args, "kankan stop")
    try:
        project = Project.open(os.getcwd())
    except BoardVersionError as err:
        if (err.data or {}).get("board_version") != 1:
            raise
        raw = read_v1(discover(os.getcwd()))
        report = stopall.stop_v1(Paths.discover(os.getcwd(), raw=raw), raw, graceful=args.graceful, confirm=confirm,
                                 say=_say)
        return report, stopall.report_text(report)
    report = stopall.stop_all(project, graceful=args.graceful, confirm=confirm, say=_say)
    return report, stopall.report_text(report)


COMMANDS["stop"] = _cmd_stop


def _cmd_start(args: argparse.Namespace) -> CommandResult:
    """``kankan start`` (agents technical §7.4)."""
    from kankan import stopall
    report = stopall.start_all(_user_project(args), say=_say)
    for warning in report["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    return report, stopall.start_text(report)


COMMANDS["start"] = _cmd_start


def _cmd_update(args: argparse.Namespace) -> CommandResult:
    """``kankan update [<version>] [--yes]`` and the hidden ``--running`` (release-install technical §6)."""
    from kankan import update
    commands = update.default_commands(_say)
    if args.running:  # for install.sh: no refusal, no question
        folders = [project.folder for project in commands.find(_say)]
        if folders and not getattr(args, "json", False):
            print("\n".join(folders))
        return {"projects": folders}, None
    data, text = update.run(args.version, confirm=_confirm(args, "kankan update"), say=_say, commands=commands,
                            as_json=getattr(args, "json", False))
    return data, text


COMMANDS["update"] = _cmd_update


def _cmd_instance(args: argparse.Namespace) -> CommandResult:
    """``kankan instance recover <instance> [--kill]`` (agents technical §7.5)."""
    from kankan import admin
    data = admin.instance_recover(_user_project(args), args.instance, args.kill)
    message = messages.ADMIN_RECOVER_DONE if data["cards"] else messages.ADMIN_RECOVER_CARDLESS_DONE
    return data, message.format(instance=args.instance, killed=" (killed)" if data["killed"] else "")


COMMANDS["instance"] = _cmd_instance


def _cmd_reset(args: argparse.Namespace) -> CommandResult:
    """``kankan reset <card>`` (operations technical §5.2)."""
    from kankan import admin
    data = admin.reset(_user_project(args), args.card)
    return data, messages.ADMIN_RESET_DONE.format(
        short=data["short"], holder=data["old_holder"] or "no instance",
        detached=messages.ADMIN_RESET_DETACHED if data["detached"] else "")


COMMANDS["reset"] = _cmd_reset


@contextlib.contextmanager
def _ended_like_ctrl_c() -> Iterator[None]:
    """Within the block, a closed terminal or a SIGTERM raises ``KeyboardInterrupt``, as Ctrl-C does (release T§2). Later
    signals are ignored: what the first one ends is ended to the last process. A signal that is ignored at the start
    (``nohup``, a background job of a script) stays ignored."""
    def interrupt(*_: object) -> None:
        for number in previous:
            signal.signal(number, signal.SIG_IGN)
        raise KeyboardInterrupt
    previous = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
                if signal.getsignal(number) != signal.SIG_IGN}
    for number in previous:
        signal.signal(number, interrupt)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _cmd_release(args: argparse.Namespace) -> CommandResult:
    """``kankan release [--skip-tests | --find-test-command]`` (release T§2)."""
    if args.card or args.force:
        raise KankanError(Status.USAGE_ERROR, messages.RELEASE_NO_CARD)
    if _by_agent():
        raise KankanError(Status.USAGE_ERROR, messages.RELEASE_BY_AGENT)
    from kankan import init, release, releasefind
    try:
        with _ended_like_ctrl_c():
            if args.find_test_command:
                asked = sys.stdin.isatty() and not getattr(args, "json", False)
                return releasefind.run(check_board_version(), init.Asker(_ask_on_stderr, asked), _say)
            return release.run(Project.open(os.getcwd()), skip_tests=args.skip_tests, say=_say)
    except KeyboardInterrupt:  # before the release began
        raise release.refusal("interrupted", messages.RELEASE_INTERRUPTED) from None


def _ask_on_stderr(question: str) -> str:
    print(question, end="", file=sys.stderr, flush=True)
    return input()


COMMANDS["release"] = _cmd_release


def _cmd_claims(args: argparse.Namespace) -> CommandResult:
    from kankan import admin
    rows = admin.claims(_user_project(args))
    return {"claims": rows}, admin.claims_text(rows)


COMMANDS["claims"] = _cmd_claims


def _cmd_purge_remote(args: argparse.Namespace) -> CommandResult:
    from kankan import admin
    data = admin.purge_remote(_user_project(args), args.remote)
    text = messages.ADMIN_PURGED.format(remote=data["remote"], refs=", ".join(data["deleted"])) if data["deleted"] \
        else messages.ADMIN_NOTHING_PURGED.format(remote=data["remote"])
    return data, text


COMMANDS["purge-remote"] = _cmd_purge_remote


def _cmd_status(args: argparse.Namespace) -> CommandResult:
    """``kankan status [--verbose]`` (operations technical §9.1): exempt from the board-version refusal, so a clone
    still configured by version 1 is told to run ``kankan migrate``."""
    from kankan import diag
    from kankan.config import BoardVersionError, discover
    try:
        project = Project.open(os.getcwd())
    except BoardVersionError as err:
        return diag.status_v1(discover(os.getcwd()), err)
    data = diag.status(project, verbose=args.verbose)
    return data, diag.status_text(data)


COMMANDS["status"] = _cmd_status


def _cmd_destroy(args: argparse.Namespace) -> CommandResult:
    """``kankan destroy [--confirm <phrase>]...`` (operations F§7, T§7): exempt from the board version check, it
    never opens the project (a version-1 clone, an unbound one or a broken configuration is destroyed too). Without a
    terminal every phrase must be given with ``--confirm``; the phrase asked for is never the board name."""
    from kankan.tmux import Tmux
    from kankan import destroy
    ctx = destroy.Ctx.open(os.getcwd())

    def ask(prompt: str) -> str | None:
        if not sys.stdin.isatty():
            phrases = {
                messages.DESTROY_ASK_DISCARD.format(phrase=destroy.DISCARD_PHRASE): destroy.DISCARD_PHRASE,
                messages.DESTROY_ASK_LOCAL.format(phrase=destroy.LOCAL_PHRASE): destroy.LOCAL_PHRASE,
                messages.DESTROY_ASK_BOARD: messages.DESTROY_QUESTION_BOARD,
            }
            raise KankanError(Status.USAGE_ERROR, messages.DESTROY_NEEDS_TERMINAL.format(phrase=phrases[prompt]))
        print(prompt, end="", file=sys.stderr, flush=True)
        try:
            return input()
        except (KeyboardInterrupt, EOFError):
            print(file=sys.stderr)
            return None

    def say(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    report = destroy.destroy(ctx, tmux=Tmux(), ask=ask, say=say, confirm=args.confirm)
    return report, destroy.report_text(report)


COMMANDS["destroy"] = _cmd_destroy


def _doctor_print(text: str, stream: TextIO, *, end: str = "\n") -> bool:
    """Print doctor output without interrupting checks when the output is unavailable."""
    try:
        try:
            print(text, end=end, file=stream, flush=True)
        except UnicodeEncodeError:
            encoding = stream.encoding or "ascii"
            escaped = text.encode(encoding, errors="backslashreplace").decode(encoding)
            print(escaped, end=end, file=stream, flush=True)
        return True
    except (OSError, ValueError):
        try:
            with open(os.devnull, "w") as sink:
                os.dup2(sink.fileno(), stream.fileno())
        except (OSError, ValueError):
            pass
        return False


def _cmd_doctor(args: argparse.Namespace) -> CommandResult:
    """``kankan doctor [--no-fix] [--offline]`` (operations technical §4): exempt from the board-version refusal (a
    clone of another version is told what to run); ``needs_action`` when a manual step remains."""
    from kankan import doctor
    interactive = not args.no_fix and sys.stdin.isatty() and not args.json

    def ask(question: str) -> bool:
        if not _doctor_print(question, sys.stderr, end=""):
            return False
        try:
            return input().strip().lower() in ("y", "yes")
        except EOFError:
            return False

    output_closed = False

    def print_line(line: str) -> None:
        nonlocal output_closed
        if not output_closed:
            output_closed = not _doctor_print(line, sys.stdout)

    if args.json:
        checks = doctor.run(Path(os.getcwd()), fix=not args.no_fix, online=not args.offline, ask=ask,
                            interactive=interactive)
    else:
        checks = doctor.run(Path(os.getcwd()), fix=not args.no_fix, online=not args.offline, ask=ask,
                            interactive=interactive, found=lambda check: print_line(doctor.finding_rows(check)))
        for line in doctor.closing_lines(checks):
            print_line(line)
    data = {"checks": doctor.checks_data(checks)}
    text = doctor.report_text(checks) if args.json else None
    if any(check.status == doctor.MANUAL for check in checks):
        message = messages.DOCTOR_MANUAL_NEEDED
        if text is not None:
            message += "\n" + text
        raise KankanError(Status.NEEDS_ACTION, message, data)
    return data, text


COMMANDS["doctor"] = _cmd_doctor


def _cmd_reconcile(args: argparse.Namespace) -> CommandResult:
    """``kankan reconcile [--fix]`` (operations technical §5.1)."""
    from kankan import diag
    issues = diag.reconcile(_user_project(args), fix=args.fix)
    return diag.issues_data(issues), diag.issues_text(issues, fix=args.fix)


COMMANDS["reconcile"] = _cmd_reconcile


def _cmd_adapter(args: argparse.Namespace) -> CommandResult:
    """``kankan adapter check <instance>|<file> [--harness <harness>]`` (agents technical §2.4): a saved screen is
    classified offline, without any binding (operations technical §1)."""
    from kankan import diag
    if args.action == "models":
        from kankan import models_cmd
        paths = _project_paths()
        return models_cmd.models(paths.repo if paths else None, args.target, args.free)
    if is_saved_screen(args.target):
        return diag.adapter_check(args.target, args.harness, _project_paths(), saved=True)
    project = _user_project(args)
    return diag.adapter_check(args.target, args.harness, project.paths, saved=False, project=project)


COMMANDS["adapter"] = _cmd_adapter


def _user_project(args: argparse.Namespace) -> Project:
    found = getattr(args, "project", None)
    return found if isinstance(found, Project) else Project.open(os.getcwd())


def _cmd_resolve(args: argparse.Namespace) -> CommandResult:
    """``kankan resolve <shortLink> [--done]`` (workflow technical §13.2)."""
    from kankan import integrate
    data, text = integrate.resolve(_user_project(args), args.short, args.done)
    if not args.done and not args.json and sys.stdout.isatty():
        # workflow T§13.2: on a terminal, kankan attaches to the resolve session after the help
        from kankan.tmux import Tmux
        print(text, flush=True)
        # the server the session was created on (``KANKAN_TMUX_SOCKET``); inside tmux the client switches to it
        action = "switch-client" if os.environ.get("TMUX") else "attach-session"
        os.execvp("tmux", Tmux()._base() + [action, "-t", str(data["tmux_session"])])
    return data, text


COMMANDS["resolve"] = _cmd_resolve


def _cmd_merge_request(args: argparse.Namespace) -> CommandResult:
    """``kankan merge-request`` (workflow technical §14)."""
    from kankan import integrate
    from kankan.cards import AdminActor
    card = integrate.merge_request(_user_project(args), AdminActor(), args.source, args.into, args.remote, args.bottom)
    return {"card": card.id, "short": card.short, "url": card.url, "list": card.list_id}, \
        messages.MR_CREATED.format(short=card.short, url=card.url)


COMMANDS["merge-request"] = _cmd_merge_request


def _cmd_card(args: argparse.Namespace) -> CommandResult:
    """``kankan card add|read|edit`` (card creation T§1, card reading and editing T§1): any worktree of the bound
    repository, no task needed. The arguments are checked before the board is read."""
    if args.action == "read":
        return _card_read(args)
    if args.action == "edit":
        return _card_edit(args)
    from kankan import cardadd
    pos = cardadd.parse_position(args.pos)
    cardadd.check_content(args.title, args.description)
    data = cardadd.add(Project.open(os.getcwd()), args.list, args.title, args.description, pos)
    text = messages.CARD_ADDED.format(short=data["short"], list_name=data["list_name"], url=data["url"])
    return data, text + (f"; {data['cache_warning']}" if "cache_warning" in data else "")


def _card_read(args: argparse.Namespace) -> CommandResult:
    """Without ``--json``, the description alone on standard output, ending with a line break unless empty."""
    from kankan import cardedit
    wanted = cardedit.parse_card(args.card)
    data = cardedit.read(Project.open(os.getcwd()), wanted)
    if args.json:
        return data, messages.CARD_READ.format(**data)
    desc = data["desc"]
    sys.stdout.write(desc if not desc or desc.endswith("\n") else desc + "\n")
    return data, None


def _card_edit(args: argparse.Namespace) -> CommandResult:
    from kankan import cardadd, cardedit
    wanted = cardedit.parse_card(args.card)
    cardadd.check_description(args.description)
    data = cardedit.edit(Project.open(os.getcwd()), wanted, args.description)
    return data, messages.CARD_EDITED.format(**data)


COMMANDS["card"] = _cmd_card


def _cmd_cost(args: argparse.Namespace) -> CommandResult:
    """``kankan cost <card>`` (card-cost T§8): offline, from any worktree of the repository."""
    from kankan import costs
    return costs.command(os.getcwd(), args.card)


COMMANDS["cost"] = _cmd_cost


def _cmd_dispatcher(args: argparse.Namespace) -> CommandResult:
    """``kankan dispatcher``: runs until stopped; its exit code is the process's (agents technical §6.1)."""
    from kankan import dispatcher
    raise SystemExit(dispatcher.main())


def _cmd_supervisor(args: argparse.Namespace) -> CommandResult:
    """``kankan supervisor --instance=<instance> | --dispatcher``: the first process of an instance's or the
    dispatcher's tmux pane."""
    from kankan import instances, supervisor
    if bool(args.instance) == bool(args.dispatcher):
        raise KankanError(Status.USAGE_ERROR, messages.SUPERVISOR_ONE_TARGET)
    if args.instance:
        instances.parse_name(args.instance)
    raise SystemExit(supervisor.run(os.getcwd(), args.instance or None))


def _cmd_launcher(args: argparse.Namespace) -> CommandResult:
    """``kankan launcher --instance=<instance>``: runs until its instance stops; its exit code is the process's
    (agents technical §5.1)."""
    from kankan import launcher
    raise SystemExit(launcher.main(args.instance))


def _cmd_statusline(args: argparse.Namespace) -> CommandResult:
    """``kankan statusline``: Claude Code's status line command (agents technical §5.7)."""
    from kankan import statusline
    try:
        text = sys.stdin.read()
    except Exception:  # noqa: BLE001 - the status line always exits 0
        text = ""
    raise SystemExit(statusline.main(text, os.getcwd()))


# ---------------------------------------------------------------------- agent commands (skills technical §5)

AGENT_COMMANDS = frozenset({"task", "note", "ask", "fail", "block", "yield", "question", "done", "changes", "answer",
                            "handoff", "make-task", "teamreview", "sync", "verify", "integrate", "tests-failed",
                            "partner", "wait"})


# kankan-path T§2: the other commands an agent's call hands to the launcher's kankan
LAUNCHER_COMMANDS = frozenset({("skill", "show"), ("card", "add"), ("card", "read"), ("card", "edit")})


def _project_of(args: argparse.Namespace) -> Project | None:
    """The project the version check opened (operations technical §1), reused by the command."""
    found = getattr(args, "project", None)
    return found if isinstance(found, Project) else None


def _agent(name: str, args: argparse.Namespace, *key_args: Any) -> Any:
    from kankan import agentcmds
    key = agentcmds.command_key(name, *key_args)
    return agentcmds.context(name, project=_project_of(args), key=key), key


def _cmd_task(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, _ = _agent("task", args)
    data = agentcmds.task(ctx)
    return data, agentcmds.task_text(data)


def _cmd_note(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, _ = _agent("note", args)
    return agentcmds.note(ctx, args.text), "note added"


def _cmd_ask(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, _ = _agent("ask", args)
    return agentcmds.ask(ctx, args.question), "question posted; wait for the answer"


def _cmd_fail(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, _ = _agent("fail", args)
    return agentcmds.fail(ctx, args.reason), "problem reported; wait for the user"


def _cmd_block(args: argparse.Namespace) -> CommandResult:
    from kankan import blocks
    ctx, key = _agent("block", args, args.reason)
    return blocks.block(ctx, args.reason, key), "card blocked"


def _cmd_yield(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, key = _agent("yield", args)
    return agentcmds.yield_(ctx, key), "card given back"


def _cmd_wait(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, _ = _agent("wait", args)
    return agentcmds.wait(ctx), "waiting for the approval again"


def _cmd_question(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, key = _agent("question", args)
    return agentcmds.question(ctx, key), "card classified as a question"


def _cmd_done(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    name = agentcmds.done_form(args.spec, args.technical, args.plan, args.skip_review)
    try:
        ctx, key = _agent(name, args, args.spec, args.technical, args.plan, args.skip_review)
    except KankanError as err:
        if err.status != Status.NOT_OWNER or name != "done":
            raise
        from kankan import integrate  # workflow T§10.4: a card convergence already closed
        data = integrate.done_after_convergence(_project_of(args), err)
        return data, "done (done)"
    data = agentcmds.done(ctx, spec=args.spec, technical=args.technical, plan=args.plan,
                          skip_review=args.skip_review, key=key)
    return data, f"done ({data.get('signal') or data.get('stage') or data.get('step')})"


def _cmd_changes(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, key = _agent("changes", args, args.file)
    data = agentcmds.changes(ctx, args.file, key)
    return data, f"{data['report']} attached"


def _cmd_teamreview(args: argparse.Namespace) -> CommandResult:
    from kankan import teamreview
    ctx, _ = _agent("teamreview", args)
    review = teamreview.prepare(ctx, args.file, round_number=args.round, fixes_file=args.fixes, checks=args.check)
    return asdict(review), review.text()


def _partner_attempt_text(attempt: dict[str, Any]) -> str:
    text = f"{attempt['id']} {attempt['status']}"
    if attempt["continues"] is not None:
        text += messages.PARTNER_CONTINUES.format(id=attempt["continues"])
    if attempt["can_continue"]:
        return text + messages.PARTNER_CONTINUABLE
    if attempt["continue_reason"]:
        return text + messages.PARTNER_NOT_CONTINUABLE.format(reason=attempt["continue_reason"])
    return text


def _cmd_partner(args: argparse.Namespace) -> CommandResult:
    """``kankan partner list|start|continue|wait|stop`` (strong-weak T§5)."""
    from kankan import partners
    ctx, _ = _agent("partner", args)
    if args.action == "list":
        data = partners.list_attempts(ctx)
        return data, messages.PARTNER_LISTED.format(
            available=", ".join(entry["type"] for entry in data["available"]) or messages.PARTNER_NONE_AVAILABLE,
            left_out=", ".join(f"{e['type']} ({e['reason']})" for e in data["left_out"]) or "-",
            running=", ".join(str(a["id"]) for a in data["attempts"] if a["status"] in partners.ACTIVE) or "-",
            finished=", ".join(_partner_attempt_text(a) for a in data["attempts"] if a["status"] in partners.FINAL)
            or "-")
    if args.action == "start":
        data = partners.start(ctx, args.type, args.brief)
        return data, messages.PARTNER_STARTED.format(id=data["id"], type=args.type, mode=data["mode"],
                                                     deadline=time.strftime("%H:%M", time.localtime(data["deadline"])),
                                                     report=data["report"])
    if args.action == "continue":
        data = partners.continue_attempt(ctx, args.id, args.brief)
        return data, messages.PARTNER_CONTINUED.format(
            id=data["id"], parent=data["continues"],
            deadline=time.strftime("%H:%M", time.localtime(data["deadline"])), report=data["report"])
    if args.action == "wait":
        data = partners.wait(ctx, args.id)
        text = messages.PARTNER_WAITED.format(
            attempts=", ".join(_partner_attempt_text(a) for a in data["attempts"]) or "-",
            ended=", ".join(map(str, data["ended"])) or "-")
        if data["attention"]:
            text += "\n" + messages.PARTNER_WAIT_ATTENTION.format(attention=data["attention"])
        return data, text
    data = partners.stop(ctx, args.id, args.every)
    return data, messages.PARTNER_STOPPED.format(attempts=", ".join(f"{a['id']} {a['status']}"
                                                                    for a in data["attempts"]) or "-")


def _cmd_partner_run(args: argparse.Namespace) -> CommandResult:
    """``kankan partner-run <attempt dir>``: a partner's runner (strong-weak T§6.3), hidden."""
    from kankan import partners
    raise SystemExit(partners.run(args.directory))


def _cmd_inspector_run(args: argparse.Namespace) -> CommandResult:
    """``kankan inspector-run <attempt dir>``: an Inspector's worker (inspector T§2), hidden."""
    from kankan import inspector_run
    raise SystemExit(inspector_run.worker_main(args.directory))


def _by_agent() -> bool:
    """Whether an agent runs the command: a launcher's agent, or a partner. ``kankan suite`` is then an agent's (suite
    warden T§6), and ``kankan release`` is refused (release T§2)."""
    from kankan import partners
    return bool(os.environ.get("KANKAN_INSTANCE")) or partners.partner_of_this_process() is not None


def _cmd_suite(args: argparse.Namespace) -> CommandResult:
    from kankan import suitewarden
    if not _by_agent():
        return _suite_of_user(args)
    ctx, _ = _agent("suite", args)
    paths = ctx.project.paths
    if args.action == "submit":
        data = suitewarden.submit(ctx, args.suite_command, args.again)
        if data["reused"]:
            return data, messages.SUITE_REUSED.format(ticket=data["ticket"], ended=data["ended_at"], log=data["log"])
    elif args.action == "wait":
        data = suitewarden.wait(ctx, args.ticket, args.timeout)
    elif args.action == "status":
        data = suitewarden.status(ctx, args.ticket)
    else:
        data = suitewarden.cancel(ctx, args.ticket)
    directory = suitewarden.ticket_dir(paths, data["ticket"])
    text = suitewarden.state_text(directory, suitewarden.read_ticket(directory) or {})
    if data.get("waiting"):
        text = messages.SUITE_WAIT_STARTED.format(text=text, until=data["until"])
    if args.action == "status":
        text += "\n" + suitewarden.queue_text(ctx.project, data["queue"])
    return data, text


def _suite_of_user(args: argparse.Namespace) -> CommandResult:
    from kankan import suitewarden
    if args.action not in ("status", "cancel"):
        raise KankanError(Status.USAGE_ERROR, messages.SUITE_USER_ACTION.format(action=args.action))
    project = _user_project(args)
    if args.action == "status":
        rows = suitewarden.queue(project)
        return {"enabled": suitewarden.enabled(project), "queue": rows}, suitewarden.queue_text(project, rows)
    if args.ticket is None:
        raise KankanError(Status.USAGE_ERROR, messages.SUITE_USER_TICKET)
    data = suitewarden.user_cancel(project, args.ticket)
    directory = suitewarden.ticket_dir(project.paths, data["ticket"])
    return data, suitewarden.state_text(directory, suitewarden.read_ticket(directory) or {})


COMMANDS["suite"] = _cmd_suite


def _cmd_suite_run(args: argparse.Namespace) -> CommandResult:
    """``kankan suite-run <ticket dir>``: the runner of a full test run (suite warden T§5), hidden."""
    from kankan import suitewarden
    raise SystemExit(suitewarden.run(args.directory))


def _posted_text(args: argparse.Namespace) -> str:
    """The text of ``answer`` or ``handoff``: the argument or the file (``--file``), not both."""
    if (args.text is None) == (args.file is None):
        raise KankanError(Status.USAGE_ERROR, messages.QA_TEXT_ARGS)
    if args.file is None:
        return str(args.text)
    try:
        return Path(args.file).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        reason = err.strerror if isinstance(err, OSError) and err.strerror else type(err).__name__
        raise KankanError(Status.USAGE_ERROR, messages.QA_TEXT_FILE.format(path=args.file, reason=reason)) from err


def _cmd_answer(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    text = _posted_text(args)
    ctx, _ = _agent("answer", args)
    return agentcmds.answer(ctx, args.turn, text), "answer posted; wait for the user"


def _cmd_handoff(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    text = _posted_text(args)
    ctx, _ = _agent("handoff", args)
    return agentcmds.handoff(ctx, args.turn, text), "card handed over as a task"


def _cmd_make_task(args: argparse.Namespace) -> CommandResult:
    from kankan import agentcmds
    ctx, _ = _agent("make-task", args)
    data = agentcmds.make_task(ctx, args.turn)
    return data, f"the card is now a task on branch {data['branch']}: produce the file, commit it, then `kankan done`"


def _cmd_sync(args: argparse.Namespace) -> CommandResult:
    from kankan import integrate
    ctx, _ = _agent("sync", args)
    data = integrate.sync(ctx)
    return data, f"merged `{data['integration_branch']}` into {data['branch']}"


def _cmd_verify(args: argparse.Namespace) -> CommandResult:
    from kankan import integrate
    ctx, _ = _agent("verify", args)
    data = integrate.verify(ctx, args.tested, args.timeout)
    if data.get("waiting"):
        from kankan import suitewarden
        directory = suitewarden.ticket_dir(ctx.project.paths, data["ticket"])
        text = suitewarden.state_text(directory, suitewarden.read_ticket(directory) or {})
        return data, messages.VERIFY_WAITING.format(text=messages.SUITE_WAIT_STARTED.format(
            text=text, until=data["until"]))
    return data, "verification skipped" if data.get("skipped") else "tests passed"


def _cmd_integrate(args: argparse.Namespace) -> CommandResult:
    from kankan import integrate
    ctx, _ = _agent("integrate", args)
    data = integrate.integrate(ctx, args.tested)
    return data, f"integrated as {data['merge']}: now run `kankan done`"


def _cmd_tests_failed(args: argparse.Namespace) -> CommandResult:
    from kankan import integrate
    ctx, key = _agent("tests-failed", args, args.file)
    data = integrate.tests_failed(ctx, args.file, key)
    return data, f"card returned ({data['stage']}); stop here"


for _name, _handler in (("task", _cmd_task), ("note", _cmd_note), ("ask", _cmd_ask), ("fail", _cmd_fail),
                        ("block", _cmd_block), ("yield", _cmd_yield), ("question", _cmd_question),
                        ("done", _cmd_done), ("changes", _cmd_changes), ("answer", _cmd_answer),
                        ("handoff", _cmd_handoff), ("make-task", _cmd_make_task), ("teamreview", _cmd_teamreview),
                        ("sync", _cmd_sync),
                        ("verify", _cmd_verify), ("integrate", _cmd_integrate), ("tests-failed", _cmd_tests_failed),
                        ("partner", _cmd_partner), ("wait", _cmd_wait)):
    COMMANDS[_name] = _handler

COMMANDS["dispatcher"] = _cmd_dispatcher
COMMANDS["launcher"] = _cmd_launcher
COMMANDS["statusline"] = _cmd_statusline
COMMANDS["partner-run"] = _cmd_partner_run
COMMANDS["suite-run"] = _cmd_suite_run
COMMANDS["inspector-run"] = _cmd_inspector_run
COMMANDS["supervisor"] = _cmd_supervisor


def _log_internal(err: BaseException) -> None:
    try:
        from kankan.config import Paths
        auditlog.append(Paths.discover(os.getcwd()), "internal_error", error=repr(err),
                        traceback=traceback.format_exc())
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    """Run ``kankan <argv>``: the exit code of the command, its text or JSON envelope printed."""
    argv = sys.argv[1:] if argv is None else argv
    command, args = None, None
    already_printed = False
    as_json = "--json" in argv
    try:
        removed = removed_form(argv)
        if removed is not None:
            raise KankanError(Status.USAGE_ERROR, removed)
        parser = build_parser()
        try:
            args = parser.parse_args(argv)
        except KankanError as err:
            if "destroy" in argv and err.status == Status.USAGE_ERROR:
                # argparse would echo the arguments, and an unquoted --confirm phrase holds the board name
                raise KankanError(Status.USAGE_ERROR, messages.DESTROY_USAGE) from None
            raise
        if args.command is None:
            if not as_json:
                parser.print_help()
                return Status.USAGE_ERROR.exit_code
            raise KankanError(Status.USAGE_ERROR, messages.V2_NO_COMMAND)
        command = args.command
        handler = COMMANDS.get(command)
        if handler is None:
            raise KankanError(Status.USAGE_ERROR, messages.V2_NOT_IMPLEMENTED.format(command=args.command))
        if args.command in AGENT_COMMANDS or (args.command == "suite" and _by_agent()):  # skills technical §5.1: the code identity is checked first
            from kankan import agentcmds, partners
            attempt = partners.partner_of_this_process()  # strong-weak T§9: before anything that could act
            if attempt is not None:
                raise partners.refuse(attempt, args.command)
            agentcmds.check_code_first(unavailable=agentcmds.run_as_launcher(command, argv))
        elif (command, getattr(args, "action", None)) in LAUNCHER_COMMANDS:
            from kankan import agentcmds
            agentcmds.run_as_launcher(command, argv)
        if command == "up":
            _say(messages.UP_PROGRESS_START)
        if not is_exempt(args):
            args.project = check_board_version()
        result = handler(args)
        data, message = result if isinstance(result, tuple) else (result, "")
        already_printed = message is None
        out = envelope(data, message or "")
        code = 0
    except KankanError as err:
        out = envelope(err)
        code = err.status.exit_code
    except Exception as err:
        if command != "destroy":
            _log_internal(err)
        out = envelope(KankanError(Status.INTERNAL_ERROR, f"internal error: {type(err).__name__}: {err}"))
        code = Status.INTERNAL_ERROR.exit_code
    if as_json:
        print(json.dumps(out, indent=None, default=str))
    elif out["ok"]:
        if not already_printed:
            print(out["message"] or json.dumps(out["data"], default=str))
    else:
        message = f"{out['status']}: {out['message']}"
        if command == "doctor":
            _doctor_print(message, sys.stderr)
        else:
            print(message, file=sys.stderr)
    if command in releases.NOTICE_COMMANDS and not as_json:
        refresh = releases.DAILY
        if command == "doctor":
            refresh = releases.NEVER if getattr(args, "offline", False) else releases.ALWAYS
        releases.notice(refresh)
    return code
