#!/usr/bin/env bash
# Installs one release of kankan for the current user with pipx (release-install functional §3, technical §3).
#   curl -fsSL https://github.com/xtianus/kankan/releases/latest/download/install.sh | bash
# Option --check: only check the requirements. KANKAN_UPDATE=1 (set by `kankan update`): skip the running projects
# and the closing advice. Exit codes: 0 done, 1 failed, 2 requirements not met or refused, 130 interrupted.
# Everything is in functions and the last line calls main, so a download cut halfway runs nothing. The script itself
# may be the standard input (`curl | bash`): every command that could read it gets </dev/null.

VERSION="@VERSION@"  # filled in when the release is built

RELEASES="https://github.com/xtianus/kankan/releases"
INSTALL_COMMAND="curl -fsSL $RELEASES/latest/download/install.sh | bash"
MIN_PYTHON="3.10"
MIN_GIT="2.38"
MIN_TMUX="3.2"
MIN_PIPX="1.1"
PATH_MARKER="kankan-doctor-path:"

# Where kankan is, set by main, and the state of the installation step, read by the EXIT trap.
ENV_DIR=""      # kankan's pipx environment
BIN_LINK=""     # kankan in pipx's bin folder
ASIDE=""        # temporary folder beside the environments: env (the previous one) and link (the previous BIN_LINK)
FRESH=0         # there was no environment before
STARTED=0       # pipx was called
DONE=0          # the new version is installed and works

say() {
	printf '%s\n' "$*"
}

warn() {
	printf '%s\n' "$*" >&2
}

die() {  # <exit code> <message>
	warn "$2"
	exit "$1"
}

interrupted() {
	trap '' INT TERM HUP
	warn ""
	warn "Interrupted."
	exit 130
}

# ------------------------------------------------------------------------------------- requirements

version_of() {  # the first <major>.<minor> in the text, as "<major> <minor>"
	[[ $1 =~ ([0-9]+)\.([0-9]+) ]] && printf '%d %d' "$((10#${BASH_REMATCH[1]}))" "$((10#${BASH_REMATCH[2]}))"
}

at_least() {  # <version> <minimum>, both as <major>.<minor>
	local have need
	read -r -a have <<<"${1/./ }"
	read -r -a need <<<"${2/./ }"
	((have[0] > need[0] || (have[0] == need[0] && have[1] >= need[1])))
}

PROBLEMS=()
PACKAGES=()
OLD=0

missing() {  # <name> <apt package>
	PROBLEMS+=("$1 is not installed")
	PACKAGES+=("$2")
}

check_version() {  # <name> <output of its version command> <minimum>
	local found
	found=$(version_of "$2")
	if [ -z "$found" ]; then
		PROBLEMS+=("$1 printed no version number: reinstall it (version $3 or later is needed)")
		return
	fi
	found=${found/ /.}
	if ! at_least "$found" "$3"; then
		PROBLEMS+=("$1 $found is too old: $3 or later is needed")
		OLD=1
	fi
}

check_requirements() {
	if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER:-}" != root ]; then
		die 2 "Do not run this script through sudo: run it as the normal user who will use kankan."
	fi
	[ "$(uname -s)" = Linux ] || PROBLEMS+=("kankan needs Linux")
	if command -v python3 >/dev/null 2>&1; then
		check_version python3 "$(python3 -I -c 'import sys; print("%d.%d" % sys.version_info[:2])' </dev/null 2>/dev/null)" \
			"$MIN_PYTHON"
		if ! python3 -I -c 'import venv, ensurepip' </dev/null >/dev/null 2>&1; then
			PROBLEMS+=("python3 cannot create virtual environments (the venv and ensurepip modules)")
			PACKAGES+=(python3-venv)
		fi
	else
		missing python3 python3
		PACKAGES+=(python3-venv)
	fi
	if command -v git >/dev/null 2>&1; then
		check_version git "$(git --version </dev/null 2>/dev/null)" "$MIN_GIT"
	else
		missing git git
	fi
	if command -v tmux >/dev/null 2>&1; then
		check_version tmux "$(tmux -V </dev/null 2>/dev/null)" "$MIN_TMUX"
	else
		missing tmux tmux
	fi
	if command -v pipx >/dev/null 2>&1; then
		check_version pipx "$(pipx --version </dev/null 2>/dev/null)" "$MIN_PIPX"
	else
		missing pipx pipx
	fi

	[ "${#PROBLEMS[@]}" -eq 0 ] && return 0
	warn "kankan cannot be installed, this machine does not meet its requirements:"
	local problem
	for problem in "${PROBLEMS[@]}"; do
		warn "  - $problem"
	done
	if [ "${#PACKAGES[@]}" -gt 0 ] && command -v apt-get >/dev/null 2>&1; then
		warn "Install what is missing with:"
		warn "  sudo apt install ${PACKAGES[*]}"
	fi
	if [ "$OLD" = 1 ]; then
		warn "For what is too old, upgrade your distribution's package, or the distribution."
	fi
	exit 2
}

# ------------------------------------------------------------------------------------- the installed kankan

wheel_url() {
	local base="${KANKAN_RELEASES:-$RELEASES}"
	printf '%s/download/v%s/kankan-%s-py3-none-any.whl' "${base%/}" "$VERSION" "$VERSION"
}

kankan_command() {  # how to call the installed kankan from this terminal
	local found
	found=$(type -P kankan)
	# there is one, but this PATH does not lead to it: name the file, quoted to be pasted
	if [ -x "$ENV_DIR/bin/kankan" ]; then
		if [ -z "$found" ] || [ "$(readlink -m -- "$found")" != "$(readlink -m -- "$ENV_DIR/bin/kankan")" ]; then
			printf '%q' "$ENV_DIR/bin/kankan"
			return
		fi
	elif [ -z "$found" ] && [ -x "$BIN_LINK" ]; then
		# not of this pipx environment, such as a link to a developer's checkout
		printf '%q' "$BIN_LINK"
		return
	fi
	printf 'kankan'
}

check_editable() {
	local imported environment command
	imported=$("$ENV_DIR/bin/python" -I -c 'import kankan; print(kankan.__file__)' </dev/null 2>/dev/null) || return 0
	imported=$(readlink -m -- "$imported")
	environment=$(readlink -m -- "$ENV_DIR")
	case "$imported" in
	"$environment"/*) ;;
	*)
		imported=$(dirname -- "$(dirname -- "$imported")")
		warn "The installed kankan is an editable installation of $imported: nothing was changed."
		command=$(kankan_command)
		die 2 "Stop the running projects with \`$command stop\` in each folder, remove it with \`pipx uninstall kankan\`, run this script again, then \`$command start\` in each folder."
		;;
	esac
}

tmux_projects() {  # the folders of the sessions that kankan marked, without those of `kankan resolve`
	local socket=() line name folder seen=$'\n' sessions errors error status
	[ -n "${KANKAN_TMUX_SOCKET:-}" ] && socket=(-L "$KANKAN_TMUX_SOCKET")
	errors=$(mktemp) || die 1 "Cannot create a temporary file."
	# -u: without a UTF-8 locale tmux replaces the non-ASCII letters, and an existing folder would look missing
	sessions=$(tmux -u "${socket[@]}" list-sessions -F '#{session_name}:#{@kankan_repo}' </dev/null 2>"$errors") &&
		status=0 || status=$?
	error=$(cat -- "$errors")
	rm -f -- "$errors"
	if [ "$status" != 0 ]; then
		# only the absence of a server means that no project runs
		case "$error" in
		"no server running on "* | *"(No such file or directory)") return 0 ;;
		esac
		die 1 "tmux could not list its sessions (${error:-exit code $status}): the running projects are unknown, so nothing was changed."
	fi
	# a session name never holds ":"
	while IFS= read -r line; do
		name=${line%%:*}
		folder=${line#*:}
		[ "$line" != "$name" ] && [ -n "$folder" ] || continue
		case "$name" in *-resolve-*) continue ;; esac
		case "$seen" in *$'\n'"$folder"$'\n'*) continue ;; esac
		seen+="$folder"$'\n'
		if [ ! -d "$folder" ]; then
			warn "warning: the project folder $folder does not exist, left out"
			continue
		fi
		printf '%s\n' "$folder"
	done <<<"$sessions"
}

check_running() {
	local folders folder known=1 status errors command
	[ -x "$ENV_DIR/bin/kankan" ] || known=0
	if [ "$known" = 1 ]; then
		errors=$(mktemp) || die 1 "Cannot create a temporary file."
		# the installed kankan applies the same rule as `kankan update`; one without the option fails (exit 41), and
		# its usage error is not shown. Other warnings pass through.
		{ folders=$("$ENV_DIR/bin/kankan" update --running </dev/null 2>&3) && status=0 || status=$?; } 3>"$errors"
		[ "$status" = 41 ] || cat -- "$errors" >&2
		[ "$status" = 0 ] || known=0
		rm -f -- "$errors"
	fi
	# die inside $(…) ends only the subshell
	[ "$known" = 1 ] || folders=$(tmux_projects) || exit $?
	[ -n "$folders" ] || return 0
	warn "kankan is running in these projects, so nothing was changed:"
	while IFS= read -r folder; do
		warn "  $folder"
	done <<<"$folders"
	command=$(kankan_command)
	if [ "$known" = 1 ]; then
		die 2 "Run \`$command update\` instead: it stops them, updates and starts them again."
	fi
	if [ "$command" = kankan ] && ! type -P kankan >/dev/null; then
		warn "There is no \`kankan\` command any more. First bring one back with:"
		warn "  pipx install --force --python $(printf '%q' "$(command -v python3)") $(wheel_url)"
		# where pipx will put it, when this PATH will not lead to it
		case ":$PATH:" in
		*":$(dirname -- "$BIN_LINK"):"*) ;;
		*) command=$(printf '%q' "$ENV_DIR/bin/kankan") ;;
		esac
	fi
	die 2 "Run \`$command stop\` in each folder, this script again, then \`$command start\` in each folder."
}

# ------------------------------------------------------------------------------------- installation

finish_installation() {
	local status=$? restored=1
	trap '' INT TERM HUP PIPE
	[ -n "$ASIDE" ] || exit "$status"
	if [ "$DONE" != 1 ]; then
		# the bin link first: pipx replaces it, also one that was not pipx's
		if [ "$STARTED" = 1 ]; then
			rm -f -- "$BIN_LINK" || restored=0
			if [ -e "$ASIDE/link" ] || [ -L "$ASIDE/link" ]; then
				cp -a -- "$ASIDE/link" "$BIN_LINK" || restored=0
			fi
		fi
		# the rename happened exactly when ASIDE/env exists
		if [ -e "$ASIDE/env" ]; then
			{ rm -rf -- "$ENV_DIR" && mv -- "$ASIDE/env" "$ENV_DIR"; } || restored=0
		elif [ "$FRESH" = 1 ]; then
			rm -rf -- "$ENV_DIR" || restored=0
		fi
		if [ "$restored" != 1 ]; then
			warn "kankan could not be restored: the previous installation is in $ASIDE."
			warn "Run the installation command again: $INSTALL_COMMAND"
			exit "$status"
		fi
		if [ "$FRESH" = 1 ]; then
			warn "kankan was not installed."
		else
			warn "The previous kankan is kept."
		fi
	fi
	rm -rf -- "$ASIDE"
	exit "$status"
}

install_release() {  # <environments folder> <python>
	local venvs=$1 parent wheel found
	parent=$(dirname -- "$venvs")
	wheel=$(wheel_url)

	trap finish_installation EXIT
	[ -e "$ENV_DIR" ] || FRESH=1
	mkdir -p -- "$parent" || die 1 "Cannot create $parent."
	ASIDE=$(mktemp -d "$parent/kankan-previous.XXXXXX") || die 1 "Cannot create a temporary folder in $parent."
	if [ -e "$BIN_LINK" ] || [ -L "$BIN_LINK" ]; then
		cp -a -- "$BIN_LINK" "$ASIDE/link" || die 1 "Cannot save $BIN_LINK."
	fi
	# pipx starts from nothing and never mixes two versions
	if [ "$FRESH" = 0 ]; then
		mv -- "$ENV_DIR" "$ASIDE/env" || die 1 "Cannot move the installed kankan aside."
	fi

	say "Installing kankan $VERSION..."
	STARTED=1
	pipx install --force --python "$2" "$wheel" </dev/null || die 1 "pipx could not install kankan $VERSION."
	found=$("$ENV_DIR/bin/kankan" --version </dev/null)
	[ "$found" = "kankan $VERSION" ] || die 1 "The installed kankan $VERSION does not start."
	# from the home folder, so that no project's adapters apply
	(cd -- "$HOME" && "$ENV_DIR/bin/kankan" skill install </dev/null) || die 1 "The agent skills could not be installed."
	DONE=1
	trap '' INT TERM HUP PIPE  # the new version is in place: the little that is left cannot make the result a failure
}

# ------------------------------------------------------------------------------------- PATH

check_path() {
	local session=() output line found=""
	command -v setsid >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1 && session=(setsid -w timeout 10)
	# as `kankan doctor` does: a login shell, without a terminal, whose startup output is told apart by the marker.
	# type -P finds only files, not a function of the login files that wraps kankan
	output=$("${session[@]}" bash -lc "printf '\\n%s%s\\n' '$PATH_MARKER' \"\$(type -P kankan)\"" </dev/null 2>/dev/null)
	while IFS= read -r line; do
		case "$line" in "$PATH_MARKER"*) found=${line#"$PATH_MARKER"} ;; esac
	done <<<"$output"
	if [ -n "$found" ]; then
		if [ "$(readlink -m -- "$found")" != "$(readlink -m -- "$ENV_DIR/bin/kankan")" ]; then
			warn "Another kankan, $found, is found first in your PATH and is still the one in use."
			warn "Remove it, or put $1 before its folder in your PATH."
		fi
		return 0
	fi
	if ! pipx ensurepath </dev/null; then
		warn "\`pipx ensurepath\` failed: add $1 to your PATH yourself."
		return 0
	fi
	say "Added $1 to your PATH: log out and log in again before using kankan."
}

# -------------------------------------------------------------------------------------

main() {
	local check_only=0 venvs bin argument
	trap interrupted INT TERM HUP
	for argument in "$@"; do
		case "$argument" in
		--check) check_only=1 ;;
		*) die 2 "Unknown option $argument: the only option is --check." ;;
		esac
	done
	case "$VERSION" in
	[0-9]*.[0-9]*.[0-9]*) ;;
	*) die 2 "This is not the script of a release. Install kankan with: $INSTALL_COMMAND" ;;
	esac

	check_requirements
	[ "$check_only" = 1 ] && exit 0

	venvs=$(pipx environment --value PIPX_LOCAL_VENVS </dev/null) && [ -n "$venvs" ] ||
		die 1 "pipx did not say where its environments are."
	bin=$(pipx environment --value PIPX_BIN_DIR </dev/null) && [ -n "$bin" ] ||
		die 1 "pipx did not say where it puts commands."
	ENV_DIR="$venvs/kankan"
	BIN_LINK="$bin/kankan"
	if [ -e "$ENV_DIR" ]; then
		check_editable
	fi
	# also without an environment: the kankan in use may be elsewhere, or removed while its projects run
	[ "${KANKAN_UPDATE:-}" = 1 ] || check_running

	install_release "$venvs" "$(command -v python3)"
	check_path "$bin"
	say "kankan $VERSION is installed."
	if [ "${KANKAN_UPDATE:-}" != 1 ]; then
		say "Next: run \`kankan doctor\`, then \`kankan init <board-url>\` in a project."
	fi
	exit 0
}

main "$@"
