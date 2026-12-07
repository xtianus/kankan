"""In-process launchers for tests: a fake tmux showing a chosen screen and recording kankan's writes, and a launcher
holding its instance's lease without an agent process (agents technical §12: timer-heavy cases run in-process with
``virtual_time``)."""

from types import SimpleNamespace

from kankan import clock
from kankan.v2 import instances
from kankan.v2.launcher import Launcher
from tests.fakes.fake_agent import SCREENS


class FakeTmux:
    """Shows ``screen`` (a key of the fake agent's screens or a text) and records pastes and keys."""

    def __init__(self, harness="claude"):
        self.harness = harness
        self.text = SCREENS[harness]["ready"]
        self.pastes = []
        self.keys = []
        self.activity = None  # wall time of the attached user's last keystroke
        self.on_paste = None  # called with the text: the agent's reaction
        self.runs = []  # other tmux commands, such as the `send-keys` of a `keys:` answer

    def show(self, name_or_text):
        self.text = SCREENS[self.harness].get(name_or_text, name_or_text).replace("{n}", "3")

    def capture(self, pane):
        return self.text

    def paste(self, pane, text, submit_key="Enter"):
        self.pastes.append(text)
        if self.on_paste is not None:
            self.on_paste(text)

    def send_keys(self, pane, keys):
        self.keys.append(list(keys))

    def client_activity(self, session):
        return self.activity

    def pane_pipe(self, pane):
        return False

    def pipe_close(self, pane):
        pass

    def run(self, args, **kwargs):
        self.runs.append(list(args))
        return SimpleNamespace(stdout="", returncode=0)

    def sent_keys(self):
        return [args[-1] for args in self.runs if args and args[0] == "send-keys"]


def make_launcher(project, name, *, harness="claude", agent_type="claude-opus55-medium", state="idle"):
    """A launcher of ``name`` (created when missing) that holds its lease, with a fake tmux and no agent: ready to
    ``step``; ``fresh_agent`` False, so a task starts with the new-conversation command."""
    if project.refs.read(f"refs/agent-instances/{name}") is None:
        instances.create(project, name, agent_type)
    tmux = FakeTmux(harness)
    launcher = Launcher(project, tmux, name)
    launcher.lease = instances.occupy(project, name)
    instances.ensure_worktree(project, name)
    launcher.pane = "%1"
    launcher.session = f"kk-{name}"
    launcher.settled = True
    if state is not None:
        launcher.set_state(state)
    return launcher


def run_steps(launcher, count=1, seconds=1.0):
    """``count`` steps, ``seconds`` of virtual time apart; returns True when a step asked to exit."""
    for _ in range(count):
        if launcher.step():
            return True
        clock.sleep(seconds)
    return False


def release(project, launcher):
    if launcher.lease is not None:
        instances.release(project, launcher.lease)
        launcher.lease = None
