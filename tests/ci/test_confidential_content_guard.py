from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCANNER = Path(__file__).parents[2] / ".github/scripts/confidential_content_guard.py"
SAFE_IDENT = "Safe User <safe@example.test>"
SENTINEL = "quokka-sentinel-987"
WORKFLOW = Path(__file__).parents[2] / ".github/workflows/confidential-content.yml"
ALLOWED_AUTHORS_KEY = "BOOLEY_LEAK_GUARD_ALLOWED_AUTHORS"
# Bot commit identity of the booley-release GitHub App (boldaxolotl/booley#3831).
RELEASE_APP_NAME = "booley-release[bot]"
RELEASE_APP_EMAIL = "363449203+booley-release[bot]@users.noreply.github.com"


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        env=env,
        text=True,
    )
    return result.stdout.strip()


def _commit(
    repo: Path, message: str, *, name: str = "Safe User", email: str = "safe@example.test"
) -> str:
    env = os.environ | {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", message, env=env)
    return _git(repo, "rev-parse", "HEAD")


def _repository(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("clean\n", encoding="utf-8")
    return repo, _commit(repo, "initial commit")


def _encoded_config(*terms: str) -> str:
    configured_terms = terms or (SENTINEL,)
    rendered_terms = ", ".join(f'"{term}"' for term in configured_terms)
    document = f'''[guard]
allowed_authors = ["{SAFE_IDENT}"]

[private]
words = [{rendered_terms}]
'''
    return base64.b64encode(document.encode()).decode()


def _workflow_allowed_authors_blocks() -> list[str]:
    """Return each literal-block value of the allowed-authors env key in the workflow.

    The tests avoid a YAML dependency, so this reads the ``KEY: |`` block scalar
    directly: every following line indented deeper than the key belongs to it.
    """
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    blocks: list[str] = []
    for index, line in enumerate(lines):
        if line.strip() != f"{ALLOWED_AUTHORS_KEY}: |":
            continue
        key_indent = len(line) - len(line.lstrip())
        values: list[str] = []
        for following in lines[index + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= key_indent:
                break
            values.append(following.strip())
        blocks.append("\n".join(value for value in values if value) + "\n")
    return blocks


def _scan(
    repo: Path,
    base: str,
    head: str,
    *,
    config: str | None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    # Isolate from a caller's environment; tests opt in via extra_env.
    env.pop(ALLOWED_AUTHORS_KEY, None)
    env.update(extra_env or {})
    if config is not None:
        env["BOOLEY_LEAK_GUARD_CONFIG_B64"] = config
    record = f"refs/heads/topic {head} refs/heads/main {base}\n"
    return subprocess.run(
        [sys.executable, str(SCANNER), "--repo", str(repo), "pre-push"],
        input=record,
        capture_output=True,
        check=False,
        env=env,
        text=True,
    )


def test_clean_commit_passes(tmp_path: Path) -> None:
    repo, base = _repository(tmp_path)
    (repo / "clean.txt").write_text("ordinary public content\n", encoding="utf-8")
    head = _commit(repo, "add public fixture")

    result = _scan(repo, base, head, config=_encoded_config())

    assert result.returncode == 0, result.stderr


def test_term_and_unapproved_identity_are_blocked_without_echoing_term(tmp_path: Path) -> None:
    repo, base = _repository(tmp_path)
    (repo / "payload.txt").write_text(f"contains {SENTINEL}\n", encoding="utf-8")
    head = _commit(repo, "add fixture", name="Unexpected User", email="unexpected@example.test")

    result = _scan(repo, base, head, config=_encoded_config())

    assert result.returncode == 1
    assert "confidential term" in result.stderr
    assert "identity not allowed" in result.stderr
    assert SENTINEL not in result.stderr


def test_workflow_trusts_release_app_in_both_scan_steps() -> None:
    blocks = _workflow_allowed_authors_blocks()

    # One block for the pull-request pre-push scan, one for the main audit.
    assert len(blocks) == 2
    assert all(RELEASE_APP_EMAIL.replace("[bot]", "[[]bot[]]") in block for block in blocks)


def test_workflow_allowlist_admits_release_app_commit(tmp_path: Path) -> None:
    repo, base = _repository(tmp_path)
    (repo / "release.txt").write_text("ordinary release content\n", encoding="utf-8")
    head = _commit(repo, "prepare release", name=RELEASE_APP_NAME, email=RELEASE_APP_EMAIL)

    for allowed_authors in _workflow_allowed_authors_blocks():
        result = _scan(
            repo,
            base,
            head,
            config=_encoded_config(),
            extra_env={ALLOWED_AUTHORS_KEY: allowed_authors},
        )
        assert result.returncode == 0, result.stderr


def test_workflow_allowlist_still_scans_release_app_content(tmp_path: Path) -> None:
    repo, base = _repository(tmp_path)
    (repo / "release.txt").write_text(f"contains {SENTINEL}\n", encoding="utf-8")
    head = _commit(repo, "prepare release", name=RELEASE_APP_NAME, email=RELEASE_APP_EMAIL)
    allowed_authors = _workflow_allowed_authors_blocks()[0]

    result = _scan(
        repo, base, head, config=_encoded_config(), extra_env={ALLOWED_AUTHORS_KEY: allowed_authors}
    )

    assert result.returncode == 1
    assert "confidential term" in result.stderr
    assert "identity not allowed" not in result.stderr


@pytest.mark.parametrize(
    "email",
    [
        # An unescaped "[bot]" would be a one-character class matching this.
        "363449203+booley-releaseb@users.noreply.github.com",
        # Escaped brackets match only themselves, not other bracketed text.
        "363449203+booley-release[app]@users.noreply.github.com",
        # A different App ID is a different identity.
        "1+booley-release[bot]@users.noreply.github.com",
    ],
)
def test_workflow_allowlist_rejects_lookalike_identities(tmp_path: Path, email: str) -> None:
    repo, base = _repository(tmp_path)
    (repo / "release.txt").write_text("ordinary release content\n", encoding="utf-8")
    head = _commit(repo, "prepare release", name="Lookalike", email=email)
    allowed_authors = _workflow_allowed_authors_blocks()[0]

    result = _scan(
        repo, base, head, config=_encoded_config(), extra_env={ALLOWED_AUTHORS_KEY: allowed_authors}
    )

    assert result.returncode == 1
    assert "identity not allowed" in result.stderr


def test_missing_secret_fails_closed(tmp_path: Path) -> None:
    repo, base = _repository(tmp_path)
    (repo / "clean.txt").write_text("ordinary public content\n", encoding="utf-8")
    head = _commit(repo, "add public fixture")

    result = _scan(repo, base, head, config=None)

    assert result.returncode == 1
    assert "could not complete" in result.stderr


def test_overlapping_terms_cannot_hide_a_longer_match(tmp_path: Path) -> None:
    repo, base = _repository(tmp_path)
    (repo / "payload.txt").write_text("foobar\n", encoding="utf-8")
    head = _commit(repo, "add overlapping fixture")

    result = _scan(repo, base, head, config=_encoded_config("foo", "foobar"))

    assert result.returncode == 1
    assert "confidential term" in result.stderr
    assert "foobar" not in result.stderr


@pytest.mark.parametrize("term", ["Acme", "секрет"])
def test_binary_blob_terms_are_not_discarded(tmp_path: Path, term: str) -> None:
    repo, base = _repository(tmp_path)
    (repo / "payload.bin").write_bytes(b"\x00" + term.encode() + b"\x00")
    head = _commit(repo, "add binary fixture")

    result = _scan(repo, base, head, config=_encoded_config(term))

    assert result.returncode == 1
    assert "confidential term" in result.stderr
    assert term not in result.stderr
