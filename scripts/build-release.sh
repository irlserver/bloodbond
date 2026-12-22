#!/usr/bin/env bash
#
# Build a release binary whose version line names the commit it came from.
#
# Usage: scripts/build-release.sh <output> [extra `blood build` options...]
#
#   BLOOD_CPU=generic scripts/build-release.sh build/srtla_send --target aarch64-unknown-linux-gnu
#
# The build runs on a copy, because stamping the commit into the checkout would make it dirty.
# Without a git checkout, or on a detached head, the version line leaves out what isn't known.

set -euo pipefail

out="${1:?usage: build-release.sh <output> [blood build options...]}"
shift
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$(dirname "${out}")"
out="$(cd "$(dirname "${out}")" && pwd)/$(basename "${out}")"

commit="" branch="" dirty=""
if [[ "$(git -C "${root}" rev-parse --show-toplevel 2>/dev/null)" == "${root}" ]] &&
	commit="$(git -C "${root}" rev-parse --short HEAD 2>/dev/null)"; then
	branch="$(git -C "${root}" rev-parse --abbrev-ref HEAD)"
	# Anything unusual would have to be escaped twice, for sed and for the source.
	[[ ${branch} == HEAD || ! ${branch} =~ ^[A-Za-z0-9._/-]+$ ]] && branch=""
	# Only exit code 1 means dirty. git also fails for other reasons.
	status=0
	git -C "${root}" diff --quiet || status=$?
	[[ ${status} -eq 1 ]] && dirty="-dirty"
else
	commit=""
fi

copy="$(mktemp -d)"
trap 'rm -rf "${copy}"' EXIT
cp -R "${root}"/{wire,bond,srtla-send,oracle,workspace.blood,package.lock} "${copy}/"
sed -E \
	-e "s|^(pub const BUILD_BRANCH: str = )\"\"|\1\"${branch}\"|" \
	-e "s|^(pub const BUILD_COMMIT: str = )\"\"|\1\"${commit}\"|" \
	-e "s|^(pub const BUILD_DIRTY: str = )\"\"|\1\"${dirty}\"|" \
	"${root}/srtla-send/build_info.blood" >"${copy}/srtla-send/build_info.blood"

cd "${copy}"
blood pkg fetch
blood build srtla-send --release -o "${out}" "$@"
