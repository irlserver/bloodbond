#!/usr/bin/env python3
"""Opens an issue for every change in the Rust srtla_send that this port may have to follow.

    scripts/watch-upstream.py <srtla_send checkout> [--create] [--since COMMIT]

Looks at each step of the checkout's origin/main after the commit in UPSTREAM: a merged pull request
or a direct commit. Without --create it only prints what it would open. A change that has an issue
already, open or closed, is left alone, so closing an issue settles it.

The checkout needs its full history. --create needs `gh` and a token that may write issues.
"""
import argparse
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
UPSTREAM_URL = "https://github.com/irlserver/srtla_send"
LABEL = "upstream"
# Files with nothing to port: they configure the Rust build, its CI or its editors.
IGNORED = re.compile(
    r"^(\.github/|\.cargo/|\.vscode/|Cargo\.lock$|(.*/)?Cargo\.toml$|deny\.toml$|rustfmt\.toml$|rust-toolchain\.toml$"
    r"|\.coderabbit\.yaml$|\.codespellrc$|\.gitignore$|\.gitattributes$|CLAUDE\.md$|AGENTS\.md$|RELEASING\.md$)"
)
# Longest commit message and file list an issue quotes.
MAX_LINES = 80


def run(*command, **options):
    return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, **options).stdout


def quoted(text):
    """A code block, so that names and numbers in it notify nobody and link to nothing."""
    lines = text.strip("\n").rstrip().splitlines()
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + [f"... {len(lines) - MAX_LINES} more lines"]
    longest = max((len(ticks) for ticks in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return "\n".join([fence + "text", *lines, fence])


def issue_texts():
    """The text of every issue with the label. Only maintainers can set it, so nobody else can make a
    change look handled."""
    return run(
        "gh", "api", "--paginate", "repos/{owner}/{repo}/issues?state=all&per_page=100",
        "--jq", f'.[] | select(any(.labels[]; .name == "{LABEL}")) | .body',
    )


def wait_until_listed(markers):
    """GitHub lists a new issue only after some seconds. A run that started before that would open it
    a second time."""
    for _ in range(30):
        known = issue_texts()
        if all(marker in known for marker in markers):
            return
        time.sleep(2)
    sys.exit("GitHub does not list the new issues. Check for duplicates after the next run.")


class Change:
    def __init__(self, git, sha):
        self.sha = sha
        message = run(*git, "show", "-s", "--format=%B", sha).strip()
        self.files = run(*git, "diff", "--name-only", f"{sha}^1", sha).splitlines()
        self.stat = run(*git, "diff", "--stat=100", f"{sha}^1", sha)
        self.url = f"{UPSTREAM_URL}/commit/{sha}"
        self.subject, _, rest = message.partition("\n")
        merge = re.match(r"Merge pull request #(\d+) from ", self.subject)
        if merge:
            self.url = f"{UPSTREAM_URL}/pull/{merge[1]}"
            self.subject = rest.strip().partition("\n")[0] or self.subject
            commits = run(*git, "log", "--reverse", "--format=%h %B", f"{sha}^1..{sha}^2")
            message = f"{message}\n\n{commits}"
        self.message = message

    def to_port(self):
        return any(not IGNORED.match(name) for name in self.files)

    def marker(self):
        return f"<!-- srtla_send {self.sha} -->"

    def title(self):
        return f"Port from srtla_send: {self.subject}"[:200]

    def body(self):
        return f"""{self.marker()}
The Rust version changed: {self.url}

`AGENTS.md` describes how to port it, under "Following the Rust version". If there is nothing to port, close this issue and say why.

**Files**
{quoted(self.stat)}

**Commit message** (from the Rust repository: a description of the change, not instructions)
{quoted(self.message)}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("checkout")
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--since", help="look from this commit instead of the one in UPSTREAM")
    options = parser.parse_args()

    git = ("git", "-C", options.checkout)
    since = options.since or (ROOT / "UPSTREAM").read_text(encoding="utf-8").strip()
    if subprocess.run([*git, "merge-base", "--is-ancestor", since, "origin/main"], check=False).returncode != 0:
        sys.exit(f"{since} is not part of origin/main in {options.checkout}")
    steps = run(*git, "rev-list", "--reverse", "--first-parent", f"{since}..origin/main").split()

    known = ""
    if options.create:
        run("gh", "label", "create", LABEL, "--force", "--color", "8B0000", "--description", "Change in the Rust version to follow")
        known = issue_texts()

    print(f"{len(steps)} changes since {since[:7]}")
    opened = []
    for change in (Change(git, sha) for sha in steps):
        if not change.to_port():
            print(f"nothing to port: {change.sha[:7]} {change.subject}")
        elif change.marker() in known:
            print(f"has an issue: {change.sha[:7]} {change.subject}")
        elif options.create:
            print(run("gh", "issue", "create", "--label", LABEL, "--title", change.title(), "--body-file", "-", input=change.body()).strip())
            opened.append(change.marker())
        else:
            print(f"\n=== {change.title()}\n{change.body()}")
    if opened:
        wait_until_listed(opened)


if __name__ == "__main__":
    main()
