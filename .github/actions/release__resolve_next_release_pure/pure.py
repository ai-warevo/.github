from collections.abc import Iterable
import os
import re


def parse_semver(raw: str) -> tuple[int, int, int] | None:
    if m := re.match(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$", raw.strip()):
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def find_latest_tag(raw_tags: str) -> tuple[str | None, tuple[int, int, int]]:
    for line in raw_tags.splitlines():
        tag = line.strip()
        if tag.startswith("v") and (parsed := parse_semver(tag.removeprefix("v"))):
            return tag, parsed
    return None, (0, 0, 0)


def find_changelog_version(changelog_text: str) -> tuple[int, int, int]:
    for line in changelog_text.splitlines():
        if m := re.match(r"^## \[([^\]]+)\]", line):
            if parsed := parse_semver(m.group(1)):
                return parsed
    return 0, 0, 0


def parse_commits(commits_str: str) -> list[str]:
    """Parse commits: handle both single-line and multiline formats.
    
    Cases:
    1. Multiple single-line commits: 'feat: A\nfeat: B'
    2. Multiline commits (blank-line separated): 'feat: A\n\nBREAKING CHANGE: ...'
    3. Literal \\n from GitHub Actions env vars
    
    Returns list of commits where each may be multiline (subject + body).
    """
    if not commits_str:
        return []
    
    commits_str = commits_str.replace("\\n", "\n")
    
    # Group lines: start new commit on conventional commit pattern, keep body lines with it
    commits_list = []
    current_commit = []
    
    for line in commits_str.split('\n'):
        line_stripped = line.strip()
        
        # Detect conventional commit start (type: or type():)
        if re.match(r'^(?:[^\t\n]+\t)?[a-z]+(?:\([^)]*\))?(?:!)?:', line_stripped, re.I):
            if current_commit:
                commits_list.append('\n'.join(current_commit))
            current_commit = [line_stripped]
        elif current_commit:
            # Add line to current commit's body
            if line_stripped or current_commit[-1]:
                current_commit.append(line_stripped)
    
    if current_commit:
        commits_list.append('\n'.join(current_commit).strip())
    
    return [c for c in commits_list if c]


def compute_release(
    base_version: tuple[int, int, int],
    commits: Iterable[str],
    commit_url_base: str = "",
) -> tuple[str, str]:
    major, minor, patch = base_version
    type_map = {
        "feat": "Added",
        "fix": "Fixed",
        "refactor": "Changed",
        "perf": "Changed",
        "deprecate": "Deprecated",
        "remove": "Removed",
        "revert": "Removed",
        "security": "Security",
    }
    sections = {}  # On-demand initialization
    safe_base = commit_url_base.rstrip("/") if re.fullmatch(r"https://[^\s<>()[\]]+/[^\s<>()[\]]+/[^\s<>()[\]]+/commit/?", commit_url_base) else ""

    commits_str = "\n".join(commits) if isinstance(commits, list) else commits
    parsed_commits = parse_commits(commits_str)

    for commit_msg in parsed_commits:
        is_breaking = "BREAKING CHANGE" in commit_msg
        first_line = commit_msg.split("\n")[0]
        sha, separator, subject = first_line.partition("\t")
        if separator and re.match(r"^[a-z]+(?:\([^)]*\))?!?:", subject, re.I):
            first_line = subject
            if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha, re.I):
                sha = ""
        else:
            sha = ""

        if m := re.match(r"^(?P<type>[a-z]+)(?:\([^)]*\))?(?P<bang>!)?:\s*(?P<desc>.+)$", first_line.strip(), re.I):
            desc = m["desc"].strip()
            if sha and safe_base:
                desc = f"[{sha[:7]}]({safe_base}/{sha}) {desc}"
            if m["bang"] or is_breaking:
                sections.setdefault("Breaking", []).append(desc)
            elif cat := type_map.get(m["type"].lower()):
                sections.setdefault(cat, []).append(desc)

    if not sections:
        sections["Changed"] = ["Maintenance release"]

    if sections.get("Breaking"):
        next_version = f"{major + 1}.0.0"
    elif sections.get("Added"):
        next_version = f"{major}.{minor + 1}.0"
    else:
        next_version = f"{major}.{minor}.{patch + 1}"

    section_order = ("Breaking", "Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
    release_notes = "\n\n".join(
        f"### {cat}\n\n" + "\n".join(f"- {i}" for i in sections[cat])
        for cat in section_order if cat in sections
    )
    return next_version, release_notes


def resolve_next_release_pure(raw_tags: str, changelog_text: str, commits: str, commit_url_base: str = "") -> tuple[str, str]:
    """Pure function: deterministic, no I/O, no side effects.
    
    Args:
        raw_tags: Git tags output (one per line, sorted by -v:refname)
        changelog_text: Content of CHANGELOG.md
        commits: Git commit records (SHA<TAB>subject), or legacy subjects
        commit_url_base: URL ending in /commit, supplied by the calling repository
    
    Returns:
        Tuple of (version, release_notes)
    """
    latest_tag, tag_ver = find_latest_tag(raw_tags)
    changelog_ver = find_changelog_version(changelog_text)
    commit_list = [line.strip() for line in commits.splitlines() if line.strip()]
    
    return compute_release(max(tag_ver, changelog_ver), commit_list, commit_url_base)


if __name__ == "__main__":
    import json
    
    raw_tags = os.environ.get("INPUT_RAW_TAGS", "")
    changelog_text = os.environ.get("INPUT_CHANGELOG_TEXT", "")
    commits = os.environ.get("INPUT_COMMITS", "")
    commit_url_base = os.environ.get("INPUT_COMMIT_URL_BASE", "")
    
    # Compute next release (pure function)
    ver, notes = resolve_next_release_pure(raw_tags, changelog_text, commits, commit_url_base)
    
    # Create output object
    output = {
        "version": ver,
        "release_notes": notes
    }
    
    # Prepare JSON output
    json_str = json.dumps(output, ensure_ascii=False)
    
    # Write to GITHUB_OUTPUT
    if gh_out := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"json_output={json_str}\n")
