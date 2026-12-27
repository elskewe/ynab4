"""Validate a release tag and date the corresponding changelog entry."""

import argparse
import re
from datetime import datetime, timezone
from pathlib import Path

REPOSITORY = "https://github.com/elskewe/ynab4"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--notes", action="store_true")
    args = parser.parse_args()

    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", args.tag):
        parser.error("Expected a vMAJOR.MINOR.PATCH tag without leading zeros")
    version = args.tag[1:]

    path = Path("CHANGELOG.md")
    changelog = path.read_text(encoding="utf-8")
    heading = "## [Unreleased]\n"
    if changelog.count(heading) != 1:
        parser.error("Expected exactly one ## [Unreleased] heading")
    body, link, references = changelog.partition("\n[unreleased]: ")
    if not link:
        parser.error("Expected an [unreleased] link at the end of CHANGELOG.md")
    before, _, remaining = body.partition(heading)
    notes, _, _ = remaining.partition("\n## ")
    if not notes.strip():
        parser.error("Add release notes under ## [Unreleased] before tagging")
    if f"## [{version}]" in body:
        parser.error(f"Version {version} already appears in CHANGELOG.md")

    if args.notes:
        print(notes.strip())
        return
    if args.check:
        print(version)
        return

    today = datetime.now(timezone.utc).date()
    previous = re.search(r"^## \[([0-9.]+)\] - ", remaining, re.MULTILINE)
    if previous:
        release_url = f"{REPOSITORY}/compare/v{previous.group(1)}...{args.tag}"
    else:
        release_url = f"{REPOSITORY}/tree/{args.tag}"
    _, _, older_links = references.partition("\n")
    path.write_text(
        f"{before}{heading}\n## [{version}] - {today}\n{remaining}\n"
        f"[unreleased]: {REPOSITORY}/compare/{args.tag}...HEAD\n"
        f"[{version}]: {release_url}\n{older_links}",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
