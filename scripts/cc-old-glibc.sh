#!/usr/bin/env bash
#
# A C compiler for BLOOD_CC that links against an older glibc than the build machine has.
#
#   LINK_TARGET=aarch64-linux-gnu.2.27 BLOOD_CC=scripts/cc-old-glibc.sh BLOOD_CPU=generic \
#     blood build srtla-send --release --target aarch64-unknown-linux-gnu -o build/srtla_send
#
# clang compiles and `zig cc` links, because zig carries the symbol list of every glibc version.
# CLANG and ZIG name the programs to use.

set -euo pipefail

: "${LINK_TARGET:?set LINK_TARGET, for example x86_64-linux-gnu.2.27}"

for arg in "$@"; do
	case "${arg}" in
	-c | -E | -S | --version | -v | -print-* | --print-*) exec "${CLANG:-clang}" "$@" ;;
	esac
done

args=()
for arg in "$@"; do
	case "${arg}" in
	# zig has its own target names and its own linker, and does not know `--`.
	-- | --target=* | -fuse-ld=*) ;;
	# Nor these. The first two only limit how far --as-needed reaches. Packed relocations need glibc
	# 2.36, and zig never packs them.
	-Wl,--push-state | -Wl,--pop-state | -Wl,-z,pack-relative-relocs | -Wl,-z,nopack-relative-relocs) ;;
	*) args+=("${arg}") ;;
	esac
done
read -ra zig <<<"${ZIG:-zig}"
exec "${zig[@]}" cc -target "${LINK_TARGET}" "${args[@]}"
