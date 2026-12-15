#!/usr/bin/env python3
"""Zero-dependency Git working-tree and full commit-history secret scanner (S5).

Scans both:
1. All Git-tracked working-tree files (`git ls-files -z`).
2. Full commit history diffs across all refs (`git log -p --all`).

Never prints matched secret values — reports only rule name, source scope,
file path, commit hash (for history), and line number. Exits 0 iff 0 findings.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SELF_REL_PATH = "scripts/scan_git_secrets.py"


@dataclass(frozen=True)
class SecretRule:
    name: str
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Finding:
    scope: str  # "WORKING_TREE" | "GIT_HISTORY"
    rule_name: str
    file_path: str
    line_no: int | None
    commit: str | None = None


RULES: tuple[SecretRule, ...] = (
    SecretRule(
        name="GOOGLE_API_KEY",
        pattern=re.compile(r"AIzaSy[0-9A-Za-z_-]{33}"),
    ),
    SecretRule(
        name="GITHUB_CLASSIC_PAT",
        pattern=re.compile(r"ghp_[0-9A-Za-z]{36}"),
    ),
    SecretRule(
        name="GITHUB_FINE_GRAINED_PAT",
        pattern=re.compile(r"github_pat_[0-9A-Za-z_]{20,}"),
    ),
    SecretRule(
        name="ANTHROPIC_API_KEY",
        pattern=re.compile(r"sk-ant-[0-9A-Za-z_-]{20,}"),
    ),
    SecretRule(
        name="SUPERMEMORY_API_KEY",
        pattern=re.compile(r"\bsm_[0-9A-Za-z_-]{20,}"),
    ),
    SecretRule(
        name="PRIVATE_KEY_BLOCK",
        pattern=re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
)

_DIFF_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
_HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _repo_root() -> Path:
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(proc.stdout.strip())


def _is_excluded_path(rel_path: str) -> bool:
    normalized = rel_path.replace("\\", "/").lstrip("./")
    return normalized == SELF_REL_PATH


def _scan_text_lines(
    text: str,
    *,
    scope: str,
    file_path: str,
    commit: str | None = None,
) -> list[Finding]:
    findings: list[Finding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in RULES:
            if rule.pattern.search(line):
                findings.append(
                    Finding(
                        scope=scope,
                        rule_name=rule.name,
                        file_path=file_path,
                        line_no=line_no,
                        commit=commit,
                    )
                )
    return findings


def scan_working_tree(repo_root: Path) -> tuple[int, list[Finding]]:
    """Scan all tracked working-tree files cleanly without emitting matched values."""
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=str(repo_root),
        capture_output=True,
        check=True,
    )
    raw_entries = proc.stdout.split(b"\x00")
    findings: list[Finding] = []
    files_scanned = 0

    for entry in raw_entries:
        if not entry:
            continue
        rel_path = entry.decode("utf-8", errors="replace")
        if _is_excluded_path(rel_path):
            continue
        abs_path = repo_root / rel_path
        if not abs_path.is_file():
            continue
        files_scanned += 1
        data = abs_path.read_bytes()
        # Skip binary files (NUL byte heuristic) while still checking UTF-8 text safely
        if b"\x00" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="ignore")
        findings.extend(
            _scan_text_lines(
                text,
                scope="WORKING_TREE",
                file_path=rel_path,
            )
        )

    return files_scanned, findings


def scan_git_history(repo_root: Path) -> tuple[int, list[Finding]]:
    """Stream `git log -p --all` and scan all commit diffs for real credential patterns."""
    proc = subprocess.Popen(
        [
            "git",
            "-c",
            "core.quotepath=false",
            "log",
            "-p",
            "--all",
            "--no-color",
            "--format=COMMIT_MARKER %H",
        ],
        cwd=str(repo_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None
    assert proc.stderr is not None

    findings: list[Finding] = []
    commits_seen: set[str] = set()
    current_commit: str | None = None
    current_file: str | None = None
    current_line_no: int | None = None

    for raw_line in proc.stdout:
        line = raw_line.decode("utf-8", errors="ignore").rstrip("\r\n")

        if line.startswith("COMMIT_MARKER "):
            current_commit = line.split(" ", 1)[1].strip()
            commits_seen.add(current_commit)
            current_file = None
            current_line_no = None
            continue

        if line.startswith("diff --git "):
            current_file = None
            current_line_no = None
            continue

        file_match = _DIFF_FILE_RE.match(line)
        if file_match:
            current_file = file_match.group(1)
            current_line_no = None
            continue

        if line.startswith("--- "):
            continue

        hunk_match = _HUNK_HEADER_RE.match(line)
        if hunk_match:
            current_line_no = int(hunk_match.group(1))
            continue

        if current_file is None or _is_excluded_path(current_file):
            continue

        if line.startswith("+") and not line.startswith("+++"):
            content_line = line[1:]
            for rule in RULES:
                if rule.pattern.search(content_line):
                    findings.append(
                        Finding(
                            scope="GIT_HISTORY",
                            rule_name=rule.name,
                            file_path=current_file,
                            line_no=current_line_no,
                            commit=current_commit,
                        )
                    )
            if current_line_no is not None:
                current_line_no += 1
        elif line.startswith(" ") and current_line_no is not None:
            current_line_no += 1

    stderr_bytes = proc.stderr.read()
    ret = proc.wait()
    if ret != 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git log failed with exit code {ret}: {err_msg}")

    return len(commits_seen), findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit Git working tree and full commit history for leaked credentials."
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="Optional repository root path (defaults to current git top-level).",
    )
    args = parser.parse_args(argv)

    repo_root = args.repo.resolve() if args.repo is not None else _repo_root()
    files_scanned, wt_findings = scan_working_tree(repo_root)
    commits_scanned, hist_findings = scan_git_history(repo_root)
    all_findings = [*wt_findings, *hist_findings]

    print("TradeFlow AI Secret Audit Summary (S5)")
    print(f"  Repository        : {repo_root}")
    print(f"  Rules checked     : {len(RULES)} ({', '.join(r.name for r in RULES)})")
    print(f"  Tracked files     : {files_scanned}")
    print(f"  Git commits (--all): {commits_scanned}")
    print(f"  Working-tree hits : {len(wt_findings)}")
    print(f"  Git-history hits  : {len(hist_findings)}")
    print(f"  Total findings    : {len(all_findings)}")

    if all_findings:
        print("\nDetected secret findings (matched values intentionally redacted):")
        for idx, item in enumerate(all_findings, start=1):
            commit_part = f" commit={item.commit[:12]}" if item.commit else ""
            line_part = f":{item.line_no}" if item.line_no is not None else ""
            print(
                f"  [{idx}] scope={item.scope} rule={item.rule_name}"
                f"{commit_part} location={item.file_path}{line_part}"
            )
        return 1

    print("PASS: 0 real credential patterns found across working tree and full Git history.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
