"""
Tests that what is versioned speaks to whoever cloned the repository, not to one person.

Three rules are guarded. The maintainer's first name appears only where authorship says it (the
license and the package metadata); the files written for an AI assistant (``CLAUDE.md`` and
``.claude/``) and the specs name no tool that only one machine has; and no versioned file holds a
path of one machine or a link to a page made in one assistant session. A fourth group checks the
patterns themselves, so a guard that matches nothing cannot pass by accident.

Isolation: the tests ask ``git ls-files`` which files are versioned and read them as text, so
nothing is created and nothing is written. When ``git`` is missing or the tests run from a source
tree with no repository (an sdist), they are skipped.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# The repository root, one level above the tests folder.
_ROOT = Path(__file__).resolve().parents[1]

# This file, which has to spell every pattern to look for it.
_THIS_FILE = "tests/test_impersonality.py"

# The first name as a whole word: a URL such as ``github.com/ryanvmorais`` is lower case and one
# word, so it does not match.
_NAME = re.compile(r"\bRyan\b")

# Authorship and this file.
_NAME_ALLOWED = frozenset({"LICENSE", "pyproject.toml", _THIS_FILE})

# Commands of personal skills. A slash command is a name after a slash that no word, dot, tilde or
# slash precedes, so ``docs/stack.md`` is not one. The families by prefix catch a skill added later
# without editing this list.
_PERSONAL_SKILLS = re.compile(
    r"(?<![\w/.~-])/(?:idioma|spec|estilo-arquivos|fechar-sessao|revisar-dependabot|"
    r"nova-interface|stack|novo-projeto|preparar-release|qualidade|qualidade-python|"
    r"limpar-branches|retrospectiva|auditoria-[a-z]+|atualizar-[a-z]+|enxugar-[a-z]+)"
    r"(?![\w/.-])"
)

# Paths of one machine, and links that only one assistant session can open: a page published from
# a session, and a note of an assistant's memory (``[[note-name]]`` has a hyphen, so a TOML array
# table such as ``[[entry]]`` does not match).
_MACHINE_TRACES = re.compile(
    r"CLAUDE\.md global|regra global|~[/\\]\.claude\b|orientacoes-pessoais"
    r"|[A-Za-z]:[/\\]+Users[/\\]+ryanv\b|/home/ryan\w*"
    r"|claude\.ai/(?:code/)?artifacts?/"
    r"|\[\[[a-z0-9]+(?:-[a-z0-9]+)+\]\]|\bmemory/[a-z0-9-]+",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _versioned_files() -> list[str]:
    """
    List the versioned files, as paths with ``/`` relative to the repository root.

    Returns:
        list[str]: The paths Git tracks; the test is skipped when Git cannot list them.
    """
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    result = subprocess.run(
        [git, "ls-files", "-z"],
        cwd=_ROOT,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        pytest.skip("not a Git repository")
    return [name for name in result.stdout.decode("utf-8").split("\0") if name]


def _read_text(name: str) -> str | None:
    """
    Read a versioned file as text.

    Args:
        name (str): A path relative to the repository root.

    Returns:
        str | None: The text, or ``None`` for a file that is gone from the working tree or is not
            UTF-8 (an image).
    """
    try:
        return (_ROOT / name).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _is_for_the_assistant_or_a_spec(name: str) -> bool:
    """
    Say whether a file is one of those the personal-skill rule covers.

    Args:
        name (str): A path relative to the repository root.

    Returns:
        bool: ``True`` for ``CLAUDE.md`` and the files under ``.claude/`` and ``specs/``.
    """
    return name == "CLAUDE.md" or name.startswith((".claude/", "specs/"))


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


def test_the_name_of_the_maintainer_is_only_in_authorship() -> None:
    """No versioned file but the license and the package metadata names the maintainer."""
    found: list[str] = []
    for name in _versioned_files():
        if name == "uv.lock" or name in _NAME_ALLOWED:
            continue
        text = _read_text(name)
        if text is not None and _NAME.search(text):
            found.append(name)
    assert found == []


def test_assistant_files_and_specs_do_not_point_at_personal_skills() -> None:
    """``CLAUDE.md``, ``.claude/`` and ``specs/`` name no personal skill command."""
    scanned = [name for name in _versioned_files() if _is_for_the_assistant_or_a_spec(name)]
    # The scope was walked: the assistant file and at least one spec are in it.
    assert "CLAUDE.md" in scanned
    assert any(name.startswith("specs/") for name in scanned)
    found: list[str] = []
    for name in scanned:
        text = _read_text(name)
        if text is not None and _PERSONAL_SKILLS.search(text):
            found.append(name)
    assert found == []


def test_no_versioned_file_holds_a_machine_path_or_a_session_link() -> None:
    """No versioned file names a path of one machine, a session page or a memory note."""
    found: list[str] = []
    for name in _versioned_files():
        if name == "uv.lock" or name == _THIS_FILE:
            continue
        text = _read_text(name)
        if text is not None and _MACHINE_TRACES.search(text):
            found.append(name)
    assert found == []


# ---------------------------------------------------------------------------
# The patterns (positive and negative controls)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "run /fechar-sessao at the end",
        "see /auditoria-interface",
        "then /atualizar-docs",
        "run /enxugar-skill",
        "after /retrospectiva",
        "the /spec flow",
        "(/qualidade)",
    ],
)
def test_the_skill_pattern_matches_a_command(text: str) -> None:
    """Each kind of personal skill command is caught, the families by prefix included."""
    assert _PERSONAL_SKILLS.search(text)


@pytest.mark.parametrize(
    "text",
    [
        "docs/stack.md",
        "specs/README.md",
        "~/.claude/skills",
        "https://example.com/spec",
        "the /specs folder",
    ],
)
def test_the_skill_pattern_spares_paths(text: str) -> None:
    """A path that contains a skill name is not a command."""
    assert _PERSONAL_SKILLS.search(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "see ~/.claude/CLAUDE.md",
        r"C:\Users\ryanv\Documents",
        "/home/ryan/projects",
        "moved to orientacoes-pessoais/",
        "the CLAUDE.md global says",
        "https://claude.ai/artifact/abc",
        "see [[project-known-gaps]]",
        "memory/project-plan",
    ],
)
def test_the_machine_pattern_matches_a_trace(text: str) -> None:
    """Each kind of machine path and session link is caught."""
    assert _MACHINE_TRACES.search(text)


@pytest.mark.parametrize(
    "text",
    [
        "[[entry]]",
        "github.com/ryanvmorais/mailvigil",
        "the summary is held in memory",
        "C:/Users/someone/reports",
    ],
)
def test_the_machine_pattern_spares_ordinary_text(text: str) -> None:
    """A TOML array table, the repository URL and ordinary prose are not traces."""
    assert _MACHINE_TRACES.search(text) is None
