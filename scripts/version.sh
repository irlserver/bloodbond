#!/usr/bin/env bash
# Print the version from srtla-send/build_info.blood.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version="$(sed -nE 's/^pub const BUILD_VERSION: str = "([^"]+)"$/\1/p' "${root}/srtla-send/build_info.blood")"
if [[ -z ${version} ]]; then
	echo "srtla-send/build_info.blood: no version found" >&2
	exit 1
fi
printf '%s\n' "${version}"
