"""Agent commands run in-process through the v0.2 command line, as an agent of an activated instance runs them: an
occupied instance, a card reserved and activated for it (its worktree on the card branch), the agent environment."""
import json

from kankan import gitutil
from kankan.refstore import card_ref
from kankan.v2 import activation, boardsettings, cli, instances, instancestate
from kankan.v2.cards import Record
from kankan.v2.config import save_config

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"


def configure(project, monkeypatch):
    """Every phase configured with Claude and Codex; model checks pass."""
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}, {"type": CODEX, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def write_record(project, card_id, record):
    current = project.refs.read(card_ref(card_id))
    oid = project.refs.write_blob(record.to_dict())
    if current is None:
        project.refs.create(card_ref(card_id), oid)
    else:
        assert project.refs.update(card_ref(card_id), oid, current.oid)


class Agents:
    """Instances occupied by the test, released at its end."""

    def __init__(self, project, fake, monkeypatch):
        self.project, self.fake, self.monkeypatch = project, fake, monkeypatch
        self.leases = []
        self.counter = 0

    def occupy(self, name, agent_type=CLAUDE):
        if self.project.refs.read(f"refs/agent-instances/{name}") is None:
            instances.create(self.project, name, agent_type)
        lease = instances.occupy(self.project, name)
        self.leases.append(lease)
        return lease

    def release_all(self):
        for lease in self.leases:
            try:
                instances.release(self.project, lease)
            except Exception:  # noqa: BLE001 - a lease a test replaced is already gone
                pass

    def activate(self, card, stage, name=None, agent_type=CLAUDE, kind="task", **fields):
        """Reserve ``card`` for the instance ``name`` (default: the phase's Claude instance) and activate it."""
        name = name or f"{stage}-{agent_type.split('-')[0]}-1"
        lease = next((lease for lease in self.leases if lease.instance == name), None) or self.occupy(name, agent_type)
        self.counter += 1
        assignment = f"{self.counter:016x}"
        current = record_of(self.project, card["id"])
        base = current.evolve() if current is not None else Record(card=card["id"], short=card["shortLink"],
                                                                  stage=stage)
        record = base.evolve(stage=stage, kind=kind, holder=name, holder_type=agent_type, assignment=assignment,
                             held="assigned", **fields)
        write_record(self.project, card["id"], record)
        done = activation.activate(self.project, lease, card["id"], assignment)
        assert done is not None, "activation refused"
        return Agent(self, lease)


class Agent:
    """One instance's agent: runs agent commands in its worktree with its environment."""

    def __init__(self, agents, lease):
        self.agents, self.lease = agents, lease
        self.project = agents.project
        self.instance = lease.instance
        self.worktree = self.project.paths.worktree_root / lease.instance

    def env(self):
        mp = self.agents.monkeypatch
        mp.setenv("KANKAN_INSTANCE", self.instance)
        mp.setenv("KANKAN_SESSION", self.lease.session)
        mp.setenv("KANKAN_PROJECT", str(self.project.paths.repo))
        mp.chdir(self.worktree)

    def run(self, *argv, capsys=None):
        """``kankan v2 <argv> --json``: (exit code, envelope)."""
        self.env()
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main([*argv, "--json"])
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def ok(self, *argv):
        code, envelope = self.run(*argv)
        assert code == 0, envelope
        return envelope["data"]

    def state(self):
        return instancestate.load_state(self.project.paths, self.instance)

    def signal(self):
        return (self.state().signal or {}).get("kind")

    def commit(self, path, text, message="work"):
        target = self.worktree / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        gitutil.out(self.worktree, ["add", path])
        gitutil.out(self.worktree, ["commit", "-q", "-m", message])
        return gitutil.out(self.worktree, ["rev-parse", "HEAD"])
