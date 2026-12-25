#!/usr/bin/env bash
# The installation check of a release (release-install technical §5): run as root in a fresh ubuntu:24.04 container,
# with KANKAN_RELEASES naming the server of the release's files. It installs the packages of the user manual, creates a
# user and installs kankan as that user, the way a user does. Usage: check-install.sh <version>
set -euo pipefail

version="${1:?usage: check-install.sh <version>}"
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "not a version: $version" >&2; exit 1; }
: "${KANKAN_RELEASES:?KANKAN_RELEASES is not set}"
[[ $(id -u) == 0 ]] || { echo "run it as root, in a container that can be thrown away" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv git tmux pipx curl ca-certificates
useradd --create-home --shell /bin/bash kankan

# `su -` starts from an empty environment: the address of the releases is passed in the command
releases=$(printf '%q' "$KANKAN_RELEASES")
su - kankan -c "set -o pipefail; curl -fsSL $releases/download/v$version/install.sh | KANKAN_RELEASES=$releases bash"

# a new login shell finds kankan, at the version of the release
found=$(su - kankan -c 'kankan --version')
[[ $found == "kankan $version" ]] || { echo "expected kankan $version, found: $found" >&2; exit 1; }
echo "installation check passed: $found"
