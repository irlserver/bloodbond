# Releasing

1. Set `BUILD_VERSION` in `srtla-send/build_info.blood` and commit it.
2. Read the coming release notes with `scripts/changelog.sh HEAD`. They are made from the commit subjects, which follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/).
3. Tag and push: `git tag -m vX.Y.Z vX.Y.Z && git push origin main vX.Y.Z`.
4. The Release workflow builds both packages, tests them and creates a draft. It stops if the tag and `BUILD_VERSION` differ.
5. Install a package on a real device and stream through it. Then read the notes and publish the draft.

`GLIBC_FLOOR` in `.github/workflows/build.yml` is the oldest glibc the packages support. `scripts/cc-old-glibc.sh` links against that version with zig, and `scripts/package-deb.sh` refuses a binary that needs a newer one.
