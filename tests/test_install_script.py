"""``deploy/bin/install.sh`` (release-install functional §3, technical §3), run for real with stand-ins for pipx, tmux,
git, python3 and apt-get first on ``PATH``. Every run goes through the isolation helpers of ``release_helpers``."""

import importlib.machinery
import importlib.metadata
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from tests.conftest import ROOT
from tests.release_helpers import Releases, isolated_env, popen_isolated, run_isolated

SCRIPT = ROOT / "deploy" / "bin" / "install.sh"
VERSION = "0.3.9"
TOOLS = ("bash", "cat", "chmod", "cp", "dirname", "env", "grep", "ln", "ls", "mkdir", "mktemp", "mv", "readlink", "rm",
         "setsid", "sleep")

PIPX = r"""#!/bin/bash
cat >/dev/null
echo "pipx $*" >> "$STUB_LOG"
venvs="$PIPX_HOME/venvs"
case "$1" in
--version) echo "${STUB_PIPX_VERSION-1.4.3}"; exit 0;;
environment) [ "$3" = PIPX_LOCAL_VENVS ] && echo "$venvs" || echo "$PIPX_BIN_DIR"; exit 0;;
ensurepath) exit "${STUB_ENSUREPATH:-0}";;
install) ;;
*) exit 9;;
esac
url="${!#}"
version="${url##*/kankan-}"; version="${version%%-py3*}"
env="$venvs/kankan"
[ -e "$env" ] && echo "environment already there" >> "$STUB_LOG"
mkdir -p "$env/bin" "$PIPX_BIN_DIR"
echo "new $version" > "$env/marker"
cat > "$env/bin/kankan" <<EOF
#!/bin/bash
cat >/dev/null
echo "kankan \$* (in \$PWD)" >> "$STUB_LOG"
case "\$1" in
--version) [ "$STUB_MODE" = broken ] && exit 1; echo "kankan $version";;
skill) [ "$STUB_MODE" = skillfail ] && exit 1; echo "skills installed";;
esac
EOF
chmod +x "$env/bin/kankan"
rm -f "$PIPX_BIN_DIR/kankan"
ln -s "$env/bin/kankan" "$PIPX_BIN_DIR/kankan"
case "$STUB_MODE" in
fail) echo "pip failed" >&2; exit 1;;
wait)
    count=0
    trap 'count=$((count + 1)); echo "$count" > "$STUB_DIR/got"' INT TERM HUP
    echo ready > "$STUB_DIR/ready"
    while [ "$count" -lt "${STUB_SIGNALS:-1}" ]; do sleep 0.02; done
    exit "${STUB_AFTER:-1}";;
esac
exit 0
"""

PYTHON = r"""#!/bin/bash
cat >/dev/null
case "$*" in
*version_info*) echo "${STUB_PYTHON-3.12}";;
*ensurepip*) exit "${STUB_NOVENV:-0}";;
esac
"""

STUBS = {
    "pipx": PIPX,
    "python3": PYTHON,
    "git": '#!/bin/bash\ncat >/dev/null\necho "git version ${STUB_GIT-2.43.0}"\n',
    "tmux": r"""#!/bin/bash
cat >/dev/null
echo "tmux $*" >> "$STUB_LOG"
case "$*" in
*-V*) echo "${STUB_TMUX-tmux 3.4}";;
*list-sessions*)
	[ -z "$STUB_TMUX_ERROR" ] || { echo "$STUB_TMUX_ERROR" >&2; exit 1; }
	[ -n "$STUB_SESSIONS" ] || { echo "no server running on /tmp/tmux-1000/default" >&2; exit 1; }
	printf '%s\n' "$STUB_SESSIONS";;
esac
""",
    "apt-get": "#!/bin/bash\nexit 0\n",
    "id": '#!/bin/bash\necho "${STUB_UID:-1000}"\n',
    "uname": '#!/bin/bash\necho "${STUB_UNAME:-Linux}"\n',
}


def filled(tmp_path, version=VERSION):
    script = tmp_path / f"install-{version}.sh"
    text = SCRIPT.read_text()
    assert 'VERSION="@VERSION@"' in text
    script.write_text(text.replace('VERSION="@VERSION@"', f'VERSION="{version}"'))
    return script


def write_stub(path, text):
    path.write_text(text)
    path.chmod(0o755)


class Machine:
    """The isolated user of a test: its home, its pipx folders, the stand-ins and what they logged."""

    def __init__(self, tmp_path, on_login_path=True):
        self.tmp = tmp_path
        self.stubs = tmp_path / "stubs"
        self.tools = tmp_path / "tools"
        self.state = tmp_path / "state"
        for folder in (self.stubs, self.tools, self.state):
            folder.mkdir()
        for name, text in STUBS.items():
            write_stub(self.stubs / name, text)
        for tool in TOOLS:
            found = shutil.which(tool)
            assert found, tool
            (self.tools / tool).symlink_to(found)
        self.log = self.state / "log"
        self.path = f"{self.stubs}:{self.tools}"
        self.env = isolated_env(tmp_path, PATH=self.path, STUB_LOG=self.log, STUB_DIR=self.state)
        self.home = Path(self.env["HOME"])
        self.venvs = Path(self.env["PIPX_HOME"]) / "venvs"
        self.kankan_env = self.venvs / "kankan"
        self.link = Path(self.env["PIPX_BIN_DIR"]) / "kankan"
        self.login_path(on_login_path)

    def login_path(self, with_bin):
        folders = self.path + (f":{self.env['PIPX_BIN_DIR']}" if with_bin else "")
        (self.home / ".profile").write_text(f'export PATH="{folders}"\n')

    def run(self, *args, script=None, **env):
        return run_isolated(["bash", script or filled(self.tmp), *args], {**self.env, **env}, cwd=self.tmp)

    def logged(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def installs(self):
        return [line for line in self.logged() if line.startswith("pipx install")]

    def previous(self, imports=None, running=None, version="0.3.6"):
        """A kankan installed before: its environment, with ``python``, ``kankan`` and a link on the PATH. ``running``
        are the folders ``kankan update --running`` prints; None for a kankan without that option."""
        bin_ = self.kankan_env / "bin"
        (self.kankan_env / "lib").mkdir(parents=True)
        bin_.mkdir()
        (self.kankan_env / "lib" / "module.py").write_text("old\n")
        imports = imports if imports is not None else f"{self.kankan_env}/lib/kankan/__init__.py"
        write_stub(bin_ / "python", f"#!/bin/bash\n[ -n '{imports}' ] || exit 1\necho '{imports}'\n")
        update = ("echo 'usage_error: unrecognized arguments' >&2; exit 41" if running is None else
                  "printf '%s' '{}'; echo 'warning: cannot read /x' >&2".format("".join(f"{f}\n" for f in running)))
        write_stub(bin_ / "kankan", f'#!/bin/bash\necho "old kankan $*" >> "{self.log}"\n'
                                    f'case "$1" in\n--version) echo "kankan {version}";;\nupdate) {update};;\nesac\n')
        self.link.parent.mkdir(parents=True, exist_ok=True)
        self.link.symlink_to(bin_ / "kankan")

    def project(self, name):
        """The folder of a project, which exists: the script leaves out those of the tmux sessions that do not."""
        folder = self.tmp / "projects" / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def two_projects(self):
        return f"a:{self.project('shop')}\nb:{self.project('blog')}"

    def snapshot(self):
        """Every file and link of the environments, of the pipx home beside them and of the bin folder."""
        found = {}
        for root in (Path(self.env["PIPX_HOME"]), Path(self.env["PIPX_BIN_DIR"])):
            for path in sorted(root.rglob("*")) if root.exists() else []:
                if path.is_symlink():
                    found[str(path)] = ("link", os.readlink(path))
                elif path.is_file():
                    found[str(path)] = ("file", path.read_bytes())
                else:
                    found[str(path)] = ("folder",)
        return found


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)


def assert_installed(machine, version=VERSION):
    assert (machine.kankan_env / "marker").read_text() == f"new {version}\n"
    assert os.readlink(machine.link) == str(machine.kankan_env / "bin" / "kankan")
    assert sorted(path.name for path in machine.venvs.parent.iterdir()) == ["venvs"]  # nothing left aside


# ---------------------------------------------------------------------- the previous version is kept (T§3 step 3)

@pytest.mark.parametrize("mode", ["fail", "broken", "skillfail"])
def test_a_failed_installation_restores_exactly_the_previous_version(machine, mode):
    machine.previous(running=[])
    before = machine.snapshot()
    done = machine.run(STUB_MODE=mode)
    assert done.returncode == 1, done.stdout + done.stderr
    assert machine.snapshot() == before
    assert "previous" in done.stderr


@pytest.mark.parametrize("mode", ["fail", "broken", "skillfail"])
def test_a_failed_first_installation_leaves_no_environment_and_no_link(machine, mode):
    done = machine.run(STUB_MODE=mode)
    assert done.returncode == 1
    assert not machine.kankan_env.exists() and not os.path.lexists(machine.link)
    assert sorted(path.name for path in machine.venvs.parent.iterdir()) == ["venvs"]


def test_a_failed_first_installation_keeps_a_link_the_user_made(machine):
    machine.link.parent.mkdir(parents=True)
    machine.link.symlink_to("/opt/my/kankan")
    assert machine.run(STUB_MODE="fail").returncode == 1
    assert os.readlink(machine.link) == "/opt/my/kankan"


def wait_for(path, text=None, timeout=30):
    deadline = time.monotonic() + timeout
    while not (path.exists() and (text is None or path.read_text() == text)):
        assert time.monotonic() < deadline, f"{path} not written"
        time.sleep(0.01)


def interrupted(machine, signals, after=1, number=signal.SIGINT, **env):
    process = popen_isolated(["bash", filled(machine.tmp)],
                             {**machine.env, "STUB_MODE": "wait", "STUB_SIGNALS": str(signals),
                              "STUB_AFTER": str(after), **env},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             start_new_session=True,
                             preexec_fn=lambda: [signal.signal(n, signal.SIG_DFL)
                                                 for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)])
    try:
        wait_for(machine.state / "ready")
        for count in range(1, signals + 1):
            os.killpg(process.pid, number)
            wait_for(machine.state / "got", f"{count}\n")
        out, err = process.communicate(timeout=60)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    return process.returncode, out + err


@pytest.mark.parametrize("signals, after, number", [(1, 1, signal.SIGINT), (1, 0, signal.SIGINT),
                                                    (2, 1, signal.SIGINT), (1, 1, signal.SIGTERM),
                                                    (1, 1, signal.SIGHUP)])
def test_an_interrupted_installation_restores_the_previous_version(machine, signals, after, number):
    machine.previous(running=[])
    before = machine.snapshot()
    code, output = interrupted(machine, signals, after, number)
    assert code == 130, output
    assert machine.snapshot() == before


def test_an_interrupted_first_installation_leaves_nothing(machine):
    code, output = interrupted(machine, 1)
    assert code == 130, output
    assert not machine.kankan_env.exists() and not os.path.lexists(machine.link)


# ---------------------------------------------------------------------- installing

def test_a_first_installation_installs_the_wheel_the_skills_and_says_what_next(machine):
    done = machine.run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert_installed(machine)
    url = f"https://github.com/xtianus/kankan/releases/download/v{VERSION}/kankan-{VERSION}-py3-none-any.whl"
    assert machine.installs() == [f"pipx install --force --python {machine.stubs}/python3 {url}"]
    assert f"kankan skill install (in {machine.home})" in machine.logged()
    assert f"kankan {VERSION}" in done.stdout
    assert "kankan doctor" in done.stdout and "kankan init <board-url>" in done.stdout
    assert any("list-sessions" in line for line in machine.logged())
    assert "Another kankan" not in done.stderr


def test_the_script_of_an_older_release_installs_that_release(machine):
    machine.previous(running=[], version="0.3.9")
    done = machine.run(script=filled(machine.tmp, "0.3.7"), KANKAN_RELEASES="http://127.0.0.1:9/r/")
    assert done.returncode == 0, done.stderr
    assert_installed(machine, "0.3.7")
    assert machine.installs()[0].endswith("http://127.0.0.1:9/r/download/v0.3.7/kankan-0.3.7-py3-none-any.whl")


def test_an_installed_kankan_is_replaced_from_a_clean_environment(machine):
    machine.previous(running=[])
    assert machine.run().returncode == 0
    assert_installed(machine)
    assert not (machine.kankan_env / "lib" / "module.py").exists()
    assert "environment already there" not in machine.logged()


def test_a_broken_installation_is_replaced(machine):
    machine.previous(imports="", running=None)
    done = machine.run()
    assert done.returncode == 0, done.stderr
    assert_installed(machine)


def test_an_editable_installation_is_not_replaced(machine):
    machine.previous(imports="/home/dev/kankan/kankan/__init__.py", running=[])
    before = machine.snapshot()
    done = machine.run()
    assert done.returncode == 2 and "editable" in done.stderr
    order = [done.stderr.index(text) for text in ("kankan stop", "pipx uninstall kankan", "kankan start")]
    assert order == sorted(order)
    assert machine.snapshot() == before and not machine.installs()


def test_with_another_kankan_first_the_advice_for_an_editable_installation_names_the_installed_one(machine):
    machine.previous(imports="/home/dev/kankan/kankan/__init__.py", running=[])
    other = machine.tmp / "other"
    other.mkdir()
    write_stub(other / "kankan", "#!/bin/bash\n")
    done = machine.run(PATH=f"{other}:{machine.path}")
    assert done.returncode == 2 and "editable" in done.stderr
    for word in ("stop", "start"):
        assert f"`{machine.kankan_env}/bin/kankan {word}`" in done.stderr


WHEEL_URL = f"https://github.com/xtianus/kankan/releases/download/v{VERSION}/kankan-{VERSION}-py3-none-any.whl"


def listed(done):
    """The folders of the list of running projects."""
    return [line[2:] for line in done.stderr.splitlines() if line.startswith("  /")]


def assert_refused_for_two_projects(machine, done):
    assert done.returncode == 2, done.stdout + done.stderr
    assert listed(done) == [str(machine.project("shop")), str(machine.project("blog"))]
    assert "kankan stop" in done.stderr and "kankan start" in done.stderr


def test_after_an_editable_installation_is_removed_running_projects_still_stop_the_script(machine):
    machine.previous(imports="/home/dev/kankan/kankan/__init__.py", running=[])
    assert machine.run(STUB_SESSIONS=machine.two_projects()).returncode == 2
    shutil.rmtree(machine.kankan_env)
    machine.link.unlink()
    before = machine.snapshot()
    done = machine.run(STUB_SESSIONS=machine.two_projects())
    assert_refused_for_two_projects(machine, done)
    command = advised_pipx(machine)
    assert command in done.stderr and done.stderr.index(command) < done.stderr.index("kankan stop")
    assert machine.snapshot() == before and not machine.installs()


def advised_pipx(machine):
    return f"pipx install --force --python {shlex.quote(str(machine.stubs / 'python3'))} {WHEEL_URL}"


def link_to(machine, target):
    machine.link.parent.mkdir(parents=True)
    machine.link.symlink_to(target)


@pytest.mark.parametrize("bin_on_path", [True, False])
def test_a_link_to_a_checkout_without_an_environment_is_left_while_projects_run(machine, bin_on_path):
    checkout = machine.tmp / "checkout-kankan"
    write_stub(checkout, "#!/bin/bash\n")
    link_to(machine, checkout)
    before = machine.snapshot()
    path = f"{machine.path}:{machine.link.parent}" if bin_on_path else machine.path
    done = machine.run(STUB_SESSIONS=machine.two_projects(), PATH=path)
    assert_refused_for_two_projects(machine, done)
    assert "pipx install" not in done.stderr and "command any more" not in done.stderr
    command = "kankan" if bin_on_path else shlex.quote(str(machine.link))
    assert f"`{command} stop`" in done.stderr and f"`{command} start`" in done.stderr
    assert os.readlink(machine.link) == str(checkout)
    assert machine.snapshot() == before and not machine.installs()


def test_a_dangling_link_without_an_environment_is_replaced_by_the_advised_command(machine):
    link_to(machine, machine.tmp / "gone-kankan")
    done = machine.run(STUB_SESSIONS=machine.two_projects())
    assert_refused_for_two_projects(machine, done)
    assert advised_pipx(machine) in done.stderr


@pytest.mark.parametrize("bin_on_path", [True, False])
def test_the_commands_printed_without_a_kankan_run_one_after_the_other(machine, bin_on_path):
    env = {**machine.env, "PATH": f"{machine.path}:{machine.link.parent}" if bin_on_path else machine.path}
    done = machine.run(STUB_SESSIONS=machine.two_projects(), PATH=env["PATH"])
    assert_refused_for_two_projects(machine, done)
    pipx = re.search(r"^ +(pipx install --force .+)$", done.stderr, re.MULTILINE).group(1)
    stop = re.search(r"Run `(.+? stop)` in each folder", done.stderr).group(1)
    installed = "kankan" if bin_on_path else shlex.quote(str(machine.kankan_env / "bin" / "kankan"))
    assert stop == f"{installed} stop"
    for command in (pipx, stop):
        ran = run_isolated(["bash", "-c", command], env, cwd=machine.tmp)
        assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "kankan stop (in" in "\n".join(machine.logged())


@pytest.mark.parametrize("old_kankan", [False, True], ids=["link to a checkout", "kankan without update"])
def test_the_session_of_a_folder_that_is_gone_does_not_stop_the_script(machine, old_kankan):
    if old_kankan:
        machine.previous(running=None)
    else:
        checkout = machine.tmp / "checkout-kankan"
        write_stub(checkout, "#!/bin/bash\n")
        link_to(machine, checkout)
    gone = machine.tmp / "deleted-project"
    done = machine.run(STUB_SESSIONS=f"a:{gone}")
    assert done.returncode == 0, done.stderr
    assert f"warning: the project folder {gone} does not exist, left out" in done.stderr
    assert_installed(machine)


def test_only_the_folders_that_exist_are_listed_as_running(machine):
    shop, gone = machine.project("shop"), machine.tmp / "deleted-project"
    done = machine.run(STUB_SESSIONS="\n".join([f"a:{gone}", f"b:{shop}", f"c:{gone}"]))
    assert done.returncode == 2, done.stderr
    assert listed(done) == [str(shop)]
    assert done.stderr.count(str(gone)) == 1
    assert f"warning: the project folder {gone} does not exist, left out" in done.stderr
    assert not machine.installs()


@pytest.mark.tmux
def test_a_folder_with_a_non_ascii_name_is_seen_without_a_utf8_locale(machine, tmux_server):
    folder = machine.project("citt\u00e0")
    tmux_server.new_session("one", str(machine.tmp), ["sleep", "60"])
    tmux_server.set_option("one", "@kankan_repo", str(folder))
    (machine.stubs / "tmux").unlink()
    (machine.stubs / "tmux").symlink_to(shutil.which("tmux"))
    for name in ("LC_ALL", "LC_CTYPE", "TMUX"):
        machine.env.pop(name, None)
    done = machine.run(LANG="C", KANKAN_TMUX_SOCKET=tmux_server.socket)
    assert done.returncode == 2, done.stderr
    assert listed(done) == [str(folder)]
    assert not machine.installs()


def test_the_advised_pipx_command_can_be_pasted_when_the_python_path_has_a_space(tmp_path):
    (tmp_path / "my home").mkdir()
    machine = Machine(tmp_path / "my home")
    done = machine.run(STUB_SESSIONS=machine.two_projects())
    assert done.returncode == 2, done.stderr
    pipx = re.search(r"^ +(pipx install --force .+)$", done.stderr, re.MULTILINE).group(1)
    # the stand-in reads only its last argument: the words are checked here
    assert shlex.split(pipx) == ["pipx", "install", "--force", "--python", str(machine.stubs / "python3"), WHEEL_URL]
    ran = run_isolated(["bash", "-c", pipx], machine.env, cwd=machine.tmp)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert machine.installs() == [f"pipx install --force --python {machine.stubs}/python3 {WHEEL_URL}"]


def test_without_an_environment_a_tmux_that_cannot_list_its_sessions_changes_nothing(machine):
    done = machine.run(STUB_TMUX_ERROR="error connecting to /tmp/tmux-1000/default (Permission denied)")
    assert done.returncode == 1, done.stderr
    assert "Permission denied" in done.stderr and "nothing was changed" in done.stderr
    assert not machine.kankan_env.exists() and not machine.installs()


def test_an_update_without_an_environment_does_not_ask_tmux(machine):
    done = machine.run(KANKAN_UPDATE="1", STUB_SESSIONS=machine.two_projects())
    assert done.returncode == 0, done.stderr
    assert_installed(machine)
    assert not any("list-sessions" in line for line in machine.logged())


def test_with_a_project_running_nothing_changes_and_its_folder_is_named(machine):
    machine.previous(running=["/home/me/coding/shop", "/home/me/coding/my blog"])
    before = machine.snapshot()
    done = machine.run()
    assert done.returncode == 2
    assert "/home/me/coding/shop" in done.stderr and "/home/me/coding/my blog" in done.stderr
    assert "kankan update" in done.stderr and "kankan stop" not in done.stderr
    assert "warning: cannot read /x" in done.stderr
    assert machine.snapshot() == before and not machine.installs()


def test_a_kankan_without_update_counts_the_tmux_sessions_of_projects(machine):
    machine.previous(running=None)
    shop, blog, other = (machine.project(name) for name in ("shop", "blog", "other"))
    sessions = "\n".join([f"a:{shop}", f"b:{shop}", f"c:{blog}", "mine:", f"shop-resolve-abc:{other}"])
    done = machine.run(STUB_SESSIONS=sessions)
    assert done.returncode == 2
    assert listed(done) == [str(shop), str(blog)]
    assert str(other) not in done.stderr
    for command in ("kankan stop", "kankan start"):
        assert command in done.stderr
    # its folder is not on this PATH, and installing over it would replace it under the running projects
    assert f"{machine.kankan_env}/bin/kankan stop" in done.stderr and "pipx install" not in done.stderr
    assert "usage_error" not in done.stderr
    assert any(f"-L {machine.env['KANKAN_TMUX_SOCKET']} list-sessions" in line for line in machine.logged())
    assert not machine.installs()


@pytest.mark.parametrize("bin_after", [False, True], ids=["bin folder absent", "bin folder after"])
@pytest.mark.parametrize("running, words", [(["/home/me/shop"], ["update"]), (None, ["stop", "start"])],
                         ids=["update", "stop and start"])
def test_with_another_kankan_first_on_the_path_the_advice_names_the_installed_one(machine, running, words, bin_after):
    machine.previous(running=running)
    other = machine.tmp / "other"
    other.mkdir()
    write_stub(other / "kankan", "#!/bin/bash\n")
    path = f"{other}:{machine.path}" + (f":{machine.link.parent}" if bin_after else "")
    before = machine.snapshot()
    done = machine.run(STUB_SESSIONS=machine.two_projects(), PATH=path)
    assert done.returncode == 2, done.stderr
    for word in words:
        assert f"`{machine.kankan_env}/bin/kankan {word}`" in done.stderr
        assert f"`kankan {word}`" not in done.stderr
    assert machine.snapshot() == before and not machine.installs()


@pytest.mark.parametrize("running, words", [(["/home/me/shop"], ["update"]), (None, ["stop", "start"])],
                         ids=["update", "stop and start"])
def test_with_the_installed_kankan_first_on_the_path_the_advice_is_plain(machine, running, words):
    machine.previous(running=running)
    done = machine.run(STUB_SESSIONS=machine.two_projects(), PATH=f"{machine.path}:{machine.link.parent}")
    assert done.returncode == 2, done.stderr
    for word in words:
        assert f"`kankan {word}`" in done.stderr


def test_the_full_path_in_the_advice_can_be_pasted_when_it_has_a_space(tmp_path):
    (tmp_path / "my home").mkdir()
    machine = Machine(tmp_path / "my home")
    machine.previous(running=["/home/me/shop"])
    done = machine.run()
    assert done.returncode == 2, done.stderr
    command = done.stderr.split("Run `")[1].split("`")[0]
    pasted = run_isolated(["bash", "-c", command], machine.env, cwd=machine.tmp)
    assert pasted.returncode == 0, pasted.stderr
    assert machine.logged()[-1] == "old kankan update"


@pytest.mark.parametrize("sessions", ["", "mine:\nshop-resolve-x:{shop}"])
def test_without_a_session_of_a_project_an_old_kankan_is_replaced(machine, sessions):
    machine.previous(running=None)
    sessions = sessions.format(shop=machine.project("shop"))
    assert machine.run(STUB_SESSIONS=sessions).returncode == 0
    assert_installed(machine)


def test_a_missing_tmux_socket_lets_an_old_kankan_be_replaced(machine):
    machine.previous(running=None)
    error = "error connecting to /tmp/tmux-1000/default (No such file or directory)"
    assert machine.run(STUB_TMUX_ERROR=error).returncode == 0
    assert_installed(machine)


@pytest.mark.parametrize("code", [None, 14], ids=["without update", "update --running fails"])
def test_a_tmux_that_cannot_list_its_sessions_changes_nothing(machine, code):
    machine.previous(running=None)
    if code:
        write_stub(machine.kankan_env / "bin" / "kankan", f"#!/bin/bash\necho 'cannot tell' >&2\nexit {code}\n")
    before = machine.snapshot()
    done = machine.run(STUB_TMUX_ERROR="error connecting to /tmp/tmux-1000/default (Permission denied)")
    assert done.returncode == 1, done.stderr
    assert "Permission denied" in done.stderr and "nothing was changed" in done.stderr
    assert machine.snapshot() == before and not machine.installs()


def test_an_update_skips_the_running_projects_and_the_advice(machine):
    machine.previous(running=["/home/me/coding/shop"])
    done = machine.run(KANKAN_UPDATE="1")
    assert done.returncode == 0, done.stderr
    assert_installed(machine)
    assert "kankan doctor" not in done.stdout
    assert not any("update --running" in line for line in machine.logged())


def test_the_path_is_added_when_a_login_shell_does_not_find_kankan(machine):
    machine.login_path(False)
    done = machine.run()
    assert done.returncode == 0, done.stderr
    assert "pipx ensurepath" in machine.logged() and "log in again" in done.stdout.lower()


def test_a_path_that_cannot_be_changed_does_not_make_a_finished_installation_fail(machine):
    machine.login_path(False)
    done = machine.run(STUB_ENSUREPATH="1")
    assert done.returncode == 0 and f"add {machine.env['PIPX_BIN_DIR']} to your PATH" in done.stderr
    assert_installed(machine)


def test_the_path_is_left_alone_when_a_login_shell_finds_kankan(machine):
    done = machine.run()
    assert done.returncode == 0 and "pipx ensurepath" not in machine.logged()
    assert "log in again" not in done.stdout.lower()


@pytest.mark.parametrize("bin_on_path", [True, False])
def test_another_kankan_first_on_the_login_path_is_named(machine, bin_on_path):
    other = machine.tmp / "other"
    other.mkdir()
    write_stub(other / "kankan", "#!/bin/bash\n")
    folders = f"{other}:{machine.path}" + (f":{machine.link.parent}" if bin_on_path else "")
    (machine.home / ".profile").write_text(f'export PATH="{folders}"\n')
    done = machine.run()
    assert done.returncode == 0, done.stderr
    assert_installed(machine)
    assert str(other / "kankan") in done.stderr and str(machine.link.parent) in done.stderr
    assert "pipx ensurepath" not in machine.logged()


@pytest.mark.parametrize("bin_on_path", [True, False])
def test_a_kankan_function_of_the_login_files_is_not_a_kankan(machine, bin_on_path):
    folders = machine.path + (f":{machine.link.parent}" if bin_on_path else "")
    (machine.home / ".profile").write_text(f'export PATH="{folders}"\nkankan() {{ command kankan "$@"; }}\n')
    done = machine.run()
    assert done.returncode == 0, done.stderr
    assert "Another kankan" not in done.stderr
    assert ("pipx ensurepath" in machine.logged()) is not bin_on_path


# ---------------------------------------------------------------------- the requirements (T§3 step 1)

def check(machine, **env):
    done = machine.run("--check", **env)
    assert not machine.installs() and not machine.kankan_env.exists()
    return done


def test_a_machine_with_the_requirements_passes_the_check(machine):
    done = check(machine)
    assert done.returncode == 0, done.stderr
    assert not any(line.startswith("pipx environment") for line in machine.logged())


@pytest.mark.parametrize("tmux", ["tmux 3.2a", "tmux next-3.5", "tmux 3.10"])
def test_versions_are_read_from_the_usual_forms(machine, tmux):
    assert check(machine, STUB_TMUX=tmux).returncode == 0


def test_a_missing_tmux_and_an_old_git_are_named_together_with_the_apt_command_for_tmux(machine):
    (machine.stubs / "tmux").unlink()
    done = check(machine, STUB_GIT="2.30.2")
    assert done.returncode == 2
    assert "tmux is not installed" in done.stderr
    assert "git 2.30 is too old" in done.stderr and "2.38" in done.stderr
    assert "sudo apt install tmux\n" in done.stderr
    assert "upgrade" in done.stderr.lower()


def test_every_problem_is_listed_at_once(machine):
    for name in ("tmux", "git", "pipx"):
        (machine.stubs / name).unlink()
    done = check(machine, STUB_PYTHON="3.8", STUB_NOVENV="1", STUB_UNAME="Darwin")
    assert done.returncode == 2
    for text in ("Linux", "python3 3.8 is too old", "3.10", "venv", "git is not installed", "tmux is not installed",
                 "pipx is not installed"):
        assert text in done.stderr
    assert "sudo apt install python3-venv git tmux pipx\n" in done.stderr


def test_python_that_is_missing_needs_both_packages(machine):
    (machine.stubs / "python3").unlink()
    done = check(machine)
    assert done.returncode == 2 and "sudo apt install python3 python3-venv\n" in done.stderr


@pytest.mark.parametrize("name, env, found, needed", [
    ("tmux", "STUB_TMUX", "tmux 3.1c", "3.2"), ("git", "STUB_GIT", "2.37.0", "2.38"),
    ("pipx", "STUB_PIPX_VERSION", "1.0.0", "1.1")])
def test_a_tool_too_old_is_named_with_the_version_needed(machine, name, env, found, needed):
    done = check(machine, **{env: found})
    assert done.returncode == 2
    assert f"{name} " in done.stderr and "too old" in done.stderr and needed in done.stderr
    assert "apt install" not in done.stderr


@pytest.mark.parametrize("env", ["STUB_TMUX", "STUB_GIT", "STUB_PIPX_VERSION"])
def test_a_tool_that_prints_no_version_is_a_problem(machine, env):
    done = check(machine, **{env: ""})
    assert done.returncode == 2 and "version" in done.stderr


def test_without_apt_get_no_apt_command_is_printed(machine):
    (machine.stubs / "apt-get").unlink()
    (machine.stubs / "tmux").unlink()
    done = check(machine)
    assert done.returncode == 2 and "tmux is not installed" in done.stderr and "apt" not in done.stderr


def test_run_through_sudo_the_script_refuses(machine):
    done = check(machine, STUB_UID="0", SUDO_USER="me")
    assert done.returncode == 2 and "sudo" in done.stderr and "normal user" in done.stderr
    assert not machine.logged()


@pytest.mark.parametrize("sudo_user", ["", "root"])
def test_the_root_user_may_install(machine, sudo_user):
    assert check(machine, STUB_UID="0", SUDO_USER=sudo_user).returncode == 0


# ---------------------------------------------------------------------- the script itself

def test_an_unfilled_script_names_the_installation_command(machine):
    done = machine.run(script=SCRIPT)
    assert done.returncode == 2
    assert "curl -fsSL https://github.com/xtianus/kankan/releases/latest/download/install.sh | bash" in done.stderr
    assert not machine.logged()


def test_a_truncated_script_runs_nothing(machine):
    lines = filled(machine.tmp).read_text().splitlines(keepends=True)
    assert lines[-1].strip() == 'main "$@"'
    for length in (len(lines) - 1, len(lines) * 3 // 4, len(lines) // 2, len(lines) // 4):
        script = machine.tmp / "cut.sh"
        script.write_text("".join(lines[:length]))
        machine.run(script=script)
    assert not machine.logged() and not machine.venvs.exists()


def test_the_script_is_read_from_standard_input(machine):
    """The stand-ins read all their standard input: one that got the script's would swallow the rest of it."""
    done = run_isolated(["bash"], machine.env, input=filled(machine.tmp).read_text(), cwd=machine.tmp)
    assert done.returncode == 0, done.stderr
    assert_installed(machine)


def test_the_script_is_executable_and_parses():
    assert os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0


def test_an_unknown_option_is_refused(machine):
    done = machine.run("--force")
    assert done.returncode == 2 and not machine.installs()


# ---------------------------------------------------------------------- with the real pipx

PREVIOUS_MARKER = "previous-version.marker"


def build_wheel(tmp_path, version=None):
    """The wheel of this checkout, also under another version, built by setuptools itself: pip would only call it."""
    source = tmp_path / f"source-{version}"
    shutil.copytree(ROOT / "kankan", source / "kankan", ignore=shutil.ignore_patterns("__pycache__"))
    if version is not None:
        (source / "kankan" / "VERSION").write_text(f"{version}\n")
    for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, source / name)
    dist = tmp_path / f"dist-{version}"
    dist.mkdir()
    build = subprocess.run([sys.executable, "-c", "import sys; from setuptools.build_meta import build_wheel; "
                            "build_wheel(sys.argv[1])", str(dist)], capture_output=True, text=True, cwd=source)
    assert build.returncode == 0, build.stderr
    return next(dist.glob("kankan-*.whl"))


@pytest.fixture
def real_pipx():
    """Skip where the real pipx is missing or needs a network."""
    pytest.importorskip("setuptools")
    if not shutil.which("pipx"):
        pytest.skip("pipx is not installed")
    # without an index, pipx's shared pip stays the one ensurepip bundles, which pipx accepts from 23.1
    bundled = subprocess.run(["python3", "-I", "-c", "import ensurepip; print(ensurepip.version())"],
                             capture_output=True, text=True)
    if bundled.returncode or tuple(map(int, bundled.stdout.split(".")[:2])) < (23, 1):
        pytest.skip("pipx cannot work offline with this python3")


def console_script(python, module, function):
    """The command pip writes when the interpreter's path is too long for a first line: a shell wrapper, here with the
    path quoted for the shell. As in pip's, Python reads the path too: one with a backslash may not work."""
    return f"""#!/bin/sh
'''exec' {shlex.quote(str(python))} "$0" "$@"
' '''
import sys
from {module} import {function}
if __name__ == "__main__":
    sys.exit({function}())
"""


@pytest.mark.parametrize("folder", ["a$HOME", 'a"b', "a b"])
def test_the_shell_wrapper_runs_an_interpreter_in_any_folder(tmp_path, folder):
    (tmp_path / folder).mkdir()
    python = tmp_path / folder / "python"
    python.symlink_to(sys.executable)
    command = tmp_path / "command"
    command.write_text(console_script(python, "gc", "disable"))
    command.chmod(0o755)
    done = subprocess.run([str(command)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


def venv_site_packages(venv):
    answer = subprocess.run([str(venv / "bin" / "python"), "-I", "-c",
                             "import sysconfig; print(sysconfig.get_path('purelib'))"],
                            capture_output=True, text=True, check=True)
    return Path(answer.stdout.strip())


def usable_pip(version: str) -> bool:
    """Only a plain release number of 23.1 or later is used; a suffix (rc, local, dev) leaves it to pipx."""
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", version):
        return False
    return tuple(map(int, version.split(".")[:2])) >= (23, 1)


@pytest.mark.parametrize("version, usable", [
    ("23.1", True), ("24.0", True), ("23.3.2", True), ("24", True), ("23.0.1", False), ("22.3", False),
    ("24.0rc1", False), ("25.2+local", False), ("23.1.dev0", False)])
def test_only_a_plain_pip_release_is_copied_for_pipx(version, usable):
    assert usable_pip(version) is usable


def prepare_shared_pip(pipx_home):
    """The shared pip pipx would create with ensurepip, copied from the test environment when its version is usable
    and the copy runs. Otherwise nothing is left behind and pipx creates the libraries itself."""
    try:
        distribution = importlib.metadata.distribution("pip")
    except importlib.metadata.PackageNotFoundError:
        return
    if not usable_pip(distribution.version):
        return
    shared = pipx_home / "shared"
    try:
        subprocess.run(["python3", "-m", "venv", "--without-pip", str(shared)], check=True)
        site = venv_site_packages(shared)
        shutil.copytree(Path(distribution.locate_file("pip")), site / "pip")
        dist_info = Path(str(distribution._path))  # importlib.metadata has no public way to name the dist-info folder
        shutil.copytree(dist_info, site / dist_info.name)
        pip = shared / "bin" / "pip"
        pip.write_text(console_script(shared / "bin" / "python", "pip._internal.cli.main", "main"))
        pip.chmod(0o755)
        # pipx only looks for the package, it never runs it; `install` also loads pip's lazily imported command
        subprocess.run([str(shared / "bin" / "python"), "-I", "-m", "pip", "install", "--help"],
                       capture_output=True, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        shutil.rmtree(shared, ignore_errors=True)


@pytest.mark.parametrize("main, kept", [
    ("import sys; sys.exit(sys.argv[1:] != ['install', '--help'])", True),
    ("import a_module_that_is_missing", False), (None, False)],
    ids=["runs", "does-not-run", "no-package"])
def test_a_copied_pip_that_does_not_run_is_left_to_pipx(tmp_path, monkeypatch, main, kept):
    source = tmp_path / "source"
    dist_info = source / "pip-24.0.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text("Metadata-Version: 2.1\nName: pip\nVersion: 24.0\n")
    if main is not None:
        (source / "pip").mkdir()
        (source / "pip" / "__init__.py").write_text("")
        (source / "pip" / "__main__.py").write_text(f"{main}\n")
        assert importlib.machinery.PathFinder.find_spec("pip", [str(source)])  # pipx would accept it
    distribution = importlib.metadata.PathDistribution(dist_info)
    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: distribution)
    prepare_shared_pip(tmp_path / "pipx")
    shared = tmp_path / "pipx" / "shared"
    assert shared.exists() is kept
    if kept:
        assert (shared / "bin" / "pip").is_file() and (venv_site_packages(shared) / "pip" / "__main__.py").is_file()


@pytest.fixture
def real_release(tmp_path, real_pipx):
    """A releases server and an isolated machine ready for one real pipx installation."""
    server = Releases()
    try:
        env = isolated_env(tmp_path, KANKAN_RELEASES=server.base, PIP_COMPILE="0", PIP_NO_INDEX="1",
                           PIP_DISABLE_PIP_VERSION_CHECK="1")
        prepare_shared_pip(Path(env["PIPX_HOME"]))
        yield server, env
    finally:
        server.close()


def installed_before(env, wheel, version):
    """A previous version laid out as pipx lays it out, with a marker that a correct replacement removes."""
    venv = Path(env["PIPX_HOME"]) / "venvs" / "kankan"
    subprocess.run(["python3", "-m", "venv", "--without-pip", str(venv)], check=True)
    site = venv_site_packages(venv)
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(site)
    package = site / "kankan"
    (package / "VERSION").write_text(f"{version}\n")
    (package / PREVIOUS_MARKER).write_text("previous\n")
    command = venv / "bin" / "kankan"
    command.write_text(console_script(venv / "bin" / "python", "kankan.cli", "main"))
    command.chmod(0o755)
    (venv / "pipx_metadata.json").write_text("{}\n")  # releases.updatable reads only its presence
    link = Path(env["PIPX_BIN_DIR"]) / "kankan"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(command)


def assert_laid_out_as_pipx_does(env):
    """The parts of pipx's layout that the tests imitate for the previous version."""
    venv = Path(env["PIPX_HOME"]) / "venvs" / "kankan"
    command = venv / "bin" / "kankan"
    link = Path(env["PIPX_BIN_DIR"]) / "kankan"
    assert link.is_symlink() and os.readlink(link) == str(command)
    assert (venv / "pipx_metadata.json").is_file()
    assert str(venv / "bin" / "python") in command.read_text()
    site = venv_site_packages(venv)
    assert (site / "kankan" / "VERSION").is_file() and len(list(site.glob("kankan-*.dist-info"))) == 1
    assert not (site / "kankan" / PREVIOUS_MARKER).exists()


def assert_the_release_answers(env, version):
    kankan = Path(env["PIPX_BIN_DIR"]) / "kankan"
    answer = run_isolated([kankan, "--version"], env, cwd=Path(env["HOME"]))
    assert answer.returncode == 0 and answer.stdout == f"kankan {version}\n"
    assert sorted(path.name for path in Path(env["PIPX_HOME"]).glob("kankan-previous*")) == []
    assert_laid_out_as_pipx_does(env)


def published_release(tmp_path, wheel, version):
    return {wheel.name: wheel.read_bytes(), "install.sh": filled(tmp_path, version).read_bytes()}


@pytest.mark.slow
def test_the_real_pipx_installs_the_wheel_of_a_release(tmp_path, real_release):
    server, env = real_release
    version = (ROOT / "kankan" / "VERSION").read_text().strip()
    wheel = build_wheel(tmp_path)
    server.add(version, published_release(tmp_path, wheel, version))
    done = run_isolated(["bash", filled(tmp_path, version)], env, cwd=tmp_path, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr
    assert_the_release_answers(env, version)


@pytest.mark.slow
def test_the_real_pipx_replaces_an_installed_version(tmp_path, real_release):
    server, env = real_release
    version = (ROOT / "kankan" / "VERSION").read_text().strip()
    wheel = build_wheel(tmp_path)
    server.add(version, published_release(tmp_path, wheel, version))
    installed_before(env, wheel, version)
    kankan = Path(env["PIPX_BIN_DIR"]) / "kankan"
    before = run_isolated([kankan, "--version"], env, cwd=tmp_path)
    assert before.returncode == 0 and before.stdout == f"kankan {version}\n"
    done = run_isolated(["bash", filled(tmp_path, version)], env, cwd=tmp_path, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr
    assert_the_release_answers(env, version)


@pytest.mark.slow
def test_an_installed_kankan_updates_itself_to_the_latest_release(tmp_path, real_release):
    """The whole of `kankan update` with nothing running: the installed command, the release's script and pipx."""
    server, env = real_release
    wheel = build_wheel(tmp_path, "98.0.1")
    server.add("98.0.1", published_release(tmp_path, wheel, "98.0.1"))
    server.add("98.0.0", {"install.sh": filled(tmp_path, "98.0.0").read_bytes()})
    installed_before(env, wheel, "98.0.0")
    kankan = Path(env["PIPX_BIN_DIR"]) / "kankan"
    done = run_isolated([kankan, "update"], env, cwd=tmp_path, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "98.0.1 is installed" in done.stdout
    assert_the_release_answers(env, "98.0.1")
    again = run_isolated([kankan, "update"], env, cwd=tmp_path, timeout=300)
    assert again.returncode == 0 and "already installed" in again.stdout


@pytest.mark.slow
def test_an_installed_kankan_updates_itself_to_an_older_release(tmp_path, real_release):
    server, env = real_release
    wheel = build_wheel(tmp_path, "98.0.0")
    server.add("98.0.0", published_release(tmp_path, wheel, "98.0.0"))
    server.add("98.0.1", {"install.sh": filled(tmp_path, "98.0.1").read_bytes()})
    installed_before(env, wheel, "98.0.1")
    kankan = Path(env["PIPX_BIN_DIR"]) / "kankan"
    back = run_isolated([kankan, "update", "98.0.0", "--json"], env, cwd=tmp_path, timeout=300)
    assert back.returncode == 0, back.stdout + back.stderr
    assert json.loads(back.stdout)["data"] == {"from": "98.0.1", "to": "98.0.0", "installed": True, "projects": []}
    assert_the_release_answers(env, "98.0.0")
