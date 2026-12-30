"""Bridge plain prompts and responses to the agy stream JSON protocol."""
import argparse
import io
import json
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Sequence

from kankan import procutil


def is_agy_stream(argv: Sequence[str]) -> bool:
    return any(a == '--input-format' and i + 1 < len(argv) and argv[i + 1] == 'stream-json'
               for i, a in enumerate(argv))


def encode_prompt(text: str) -> bytes:
    return (json.dumps({'event': 'user', 'message': {'content': text}}) + '\n').encode()


def _parse_events(lines: Iterable[str], *, finished: bool = False) -> Iterator[dict[str, Any]]:
    for line in lines:
        if not finished and not line.endswith('\n'):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _events(output: Path, *, finished: bool = False) -> Iterator[dict[str, Any]]:
    try:
        with output.open(encoding='utf-8', errors='replace') as stream:
            yield from _parse_events(stream, finished=finished)
    except OSError:
        return


def extract_conversation_id(output: Path, *, strict: bool = False) -> Optional[str]:
    for event in _events(output):
        payload = event.get('result') if event.get('event') == 'result' else event
        value = payload.get('conversation_id') if isinstance(payload, dict) else None
        if event.get('event') in ('init', 'result') and isinstance(value, str):
            if strict:
                try:
                    uuid.UUID(value)
                except ValueError:
                    continue
            return value
    return None


def extract_result(output: Path) -> tuple[Optional[str], Optional[str], Optional[str]]:
    return _result(list(_events(output, finished=True)))


def parse_result(text: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    return _result(list(_parse_events(io.StringIO(text), finished=True)))


def _result(events: list[dict[str, Any]]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    for event in reversed(events):
        if event.get('event') == 'result':
            payload = event.get('result')
            if not isinstance(payload, dict):
                continue
            status, response, error = payload.get('status'), payload.get('response'), payload.get('error')
            if status == 'SUCCESS' and not response:
                response = ''.join(delta for e in events if e.get('event') == 'agent_response'
                                   and isinstance(delta := e.get('text_delta'), str))
            return (status if isinstance(status, str) else None,
                    response if isinstance(response, str) else None,
                    str(error) if error else None)
    return None, None, None


def extract_error(output: Path) -> tuple[str, bool]:
    events = list(_events(output, finished=True))
    _, _, error = _result(events)
    try:
        lines = output.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        lines = []
    diagnostics = []
    for line in lines:
        try:
            json.loads(line)
        except ValueError:
            diagnostics.append(line)
    return '\n'.join(filter(None, [error, *diagnostics])), any(e.get('event') == 'agent_response' for e in events)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--report')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        return 1
    with tempfile.TemporaryFile() as prompt:
        prompt.write(encode_prompt(sys.stdin.read()))
        prompt.seek(0)
        try:
            child = subprocess.Popen(command, stdin=prompt, stdout=subprocess.PIPE, start_new_session=True)
        except OSError as exc:
            print(exc, file=sys.stderr)
            return 1

    def stop(signum: int, frame: object) -> None:
        procutil.terminate_session(child.pid, set(), grace=1.0)
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        assert child.stdout is not None
        with tempfile.NamedTemporaryFile() as output:
            for line in child.stdout:
                output.write(line)
                output.flush()
                if args.report:
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
            code = child.wait()
            path = Path(output.name)
            status, response, error = extract_result(path)
            if code or status != 'SUCCESS' or response is None:
                diagnostic, _ = extract_error(path)
                print(error or diagnostic or 'agy did not return a successful result', file=sys.stderr)
                return code or 1
            if args.report:
                Path(args.report).write_text(response, encoding='utf-8')
            else:
                sys.stdout.write(response)
        return 0
    except BrokenPipeError:
        return 1
    finally:
        if child.poll() is None:
            procutil.terminate_session(child.pid, set(), grace=1.0)
        child.wait()


if __name__ == '__main__':
    sys.exit(main())
