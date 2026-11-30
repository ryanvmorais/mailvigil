"""
Tests of the text and domain rules shared by the report and configuration layers (ADR-4).

Isolation: pure functions called with built strings; nothing touches the disk, the network or an
environment variable. The domains are invented (``example.com`` and friends).
"""

from __future__ import annotations

import string
import unicodedata

import pytest

from mailvigil.text import (
    DROPPED_CATEGORIES,
    MAX_TEXT,
    ascii_lower,
    clean_text,
    has_dropped_characters,
    is_within_domain,
    normalize_domain,
)

# ---------------------------------------------------------------------------
# clean_text (RF-05)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a\x85b", "ab"),  # C1 control (next line)
        ("a\N{RIGHT-TO-LEFT OVERRIDE}b\N{LEFT-TO-RIGHT ISOLATE}c", "abc"),  # bidi override, isolate
        ("a\N{ZERO WIDTH SPACE}b", "ab"),  # zero-width space (Cf)
        ("a\N{LINE SEPARATOR}b\N{PARAGRAPH SEPARATOR}c", "abc"),  # Zl and Zp
        ("a\nb\rc\td", "a b c d"),  # line breaks and tab become a space
        ("  spaced  ", "spaced"),
        ("", ""),
    ],
    ids=["c1", "bidi", "zero-width", "separators", "whitespace-controls", "strip", "empty"],
)
def test_clean_text_removes_or_replaces_what_can_change_a_terminal(raw: str, expected: str) -> None:
    """Characters that hide text or move the cursor never survive ``clean_text``."""
    assert clean_text(raw, 255) == expected


def test_clean_text_cuts_at_the_given_limit() -> None:
    """The limit is the caller's: 255 for a report field, 100 for a configuration key."""
    assert clean_text("a" * 1000, 255) == "a" * 255
    assert clean_text("a" * 1000, 100) == "a" * 100


def test_clean_text_keeps_ordinary_international_text() -> None:
    """Letters of any script are not touched: only control and format characters go."""
    assert clean_text("Müller Støre 日本語", 255) == "Müller Støre 日本語"


# One character of every Unicode category, so dropping one category more, or one less, shows.
_ONE_OF_EACH_CATEGORY = {
    "Cc": "\x85",
    "Cf": "\u200b",
    "Cn": "\u0378",
    "Co": "\ue000",
    "Cs": "\ud800",
    "Ll": "\u00e9",
    "Lm": "\u02b0",
    "Lo": "\u65e5",
    "Lt": "\u01c5",
    "Lu": "\u00c9",
    "Mc": "\u0903",
    "Me": "\u0488",
    "Mn": "\u0301",
    "Nd": "\u0661",
    "Nl": "\u2160",
    "No": "\u00b2",
    "Pc": "\u203f",
    "Pd": "\u2013",
    "Pe": "\u2046",
    "Pf": "\u00bb",
    "Pi": "\u00ab",
    "Po": "\u00a1",
    "Ps": "\u2045",
    "Sc": "\u20ac",
    "Sk": "\u00a8",
    "Sm": "\u00b1",
    "So": "\u00a9",
    "Zl": "\u2028",
    "Zp": "\u2029",
    "Zs": "\u00a0",
}


@pytest.mark.parametrize("category", sorted(_ONE_OF_EACH_CATEGORY))
def test_exactly_the_four_dangerous_categories_are_dropped(category: str) -> None:
    """Control, format, line and paragraph separator go; a character of any other category stays."""
    char = _ONE_OF_EACH_CATEGORY[category]
    assert unicodedata.category(char) == category
    dropped = category in {"Cc", "Cf", "Zl", "Zp"}

    assert clean_text(f"a{char}b", 255) == ("ab" if dropped else f"a{char}b")
    assert has_dropped_characters(f"a{char}b") is dropped


def test_the_dropped_categories_and_the_text_limit_are_the_ones_of_the_design() -> None:
    """Both are read by other modules and by tests, so their values are pinned here."""
    assert {"Cc", "Cf", "Zl", "Zp"} == DROPPED_CATEGORIES
    assert MAX_TEXT == 255


@pytest.mark.parametrize(
    ("raw", "limit", "expected"),
    [
        ("  \u00e9  ", 255, "\u00e9"),
        ("  abc  ", 255, "abc"),
        # Cut after the strip: a space the cut leaves at the end is not taken too.
        ("  \u00e9 b", 2, "\u00e9 "),
        ("  a b", 2, "a "),
        ("\u00e9" * 6, 5, "\u00e9" * 5),
        ("a" * 6, 5, "a" * 5),
    ],
    ids=["strip", "strip-ascii", "then-cut", "then-cut-ascii", "cut", "cut-ascii"],
)
def test_clean_text_strips_and_then_cuts_on_both_paths(raw: str, limit: int, expected: str) -> None:
    """The shortcut for printable ASCII and the walk over each character end the same way."""
    assert clean_text(raw, limit) == expected


# ---------------------------------------------------------------------------
# has_dropped_characters (RF-05)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "a\nb",
        "a\tb",
        "a\x85b",
        "a\N{RIGHT-TO-LEFT OVERRIDE}b",
        "a\N{ZERO WIDTH SPACE}b",
        # At the edges too: ``str.strip`` takes some of these characters away.
        "\nab",
        "ab\n",
        "ab\N{LINE SEPARATOR}",
        "x" * 300 + "\x07",
    ],
    ids=[
        "line-break",
        "tab",
        "c1",
        "bidi",
        "zero-width",
        "first",
        "last",
        "last-separator",
        "far",
    ],
)
def test_has_dropped_characters_detects_what_clean_text_would_remove(raw: str) -> None:
    """The check and the cleaning agree on what is dangerous."""
    assert has_dropped_characters(raw)


@pytest.mark.parametrize(
    "raw", ["Müller 日本語", "plain text", ""], ids=["scripts", "ascii", "empty"]
)
def test_has_dropped_characters_is_false_for_ordinary_text(raw: str) -> None:
    """Letters of any script and plain spaces are fine."""
    assert not has_dropped_characters(raw)


# ---------------------------------------------------------------------------
# normalize_domain and is_within_domain (RF-02, RF-06)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Example.COM. ", "example.com"),
        ("example.com", "example.com"),
        ("EXAMPLE.ORG..", "example.org"),
        # Only the end loses its dots: a leading one is a different, invalid name.
        (".example.com", ".example.com"),
        ("", ""),
    ],
)
def test_normalize_domain_lowercases_and_drops_the_trailing_dot(raw: str, expected: str) -> None:
    """Surrounding spaces, case and trailing dots do not make a different domain."""
    assert normalize_domain(raw) == expected


def test_every_ascii_letter_is_lowered() -> None:
    """The whole alphabet, not the letters of the examples."""
    assert ascii_lower("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == "abcdefghijklmnopqrstuvwxyz"
    unchanged = "abcdefghijklmnopqrstuvwxyz0123456789" + string.punctuation + "\u00c9\u0130\u212a"
    assert ascii_lower(unchanged) == unchanged


def test_normalize_domain_lowers_ascii_letters_only() -> None:
    """The Kelvin sign is not ``k``: ``str.lower`` would make the look-alike equal the real one."""
    look_alike = "\u212aey.example.com"
    assert normalize_domain(look_alike) == look_alike
    assert normalize_domain(look_alike) != "key.example.com"
    assert not is_within_domain(look_alike, "key.example.com")


@pytest.mark.parametrize("candidate", ["example.com", "mail.example.com", "MAIL.Example.com."])
def test_is_within_domain_accepts_the_domain_and_its_subdomains(candidate: str) -> None:
    """The domain itself and any name below it belong to the owner."""
    assert is_within_domain(candidate, "example.com")


@pytest.mark.parametrize(
    "candidate",
    [
        "notexample.com",
        "example.com.evil.net",
        "mail.example.com.evil.net",
        "com",
        "example.org",
        "",
    ],
    ids=["look-alike", "suffix-trick", "inside-trick", "parent", "sibling", "empty"],
)
def test_is_within_domain_refuses_everything_else(candidate: str) -> None:
    """A name that merely ends with the domain's letters is not a subdomain."""
    assert not is_within_domain(candidate, "example.com")


# ---------------------------------------------------------------------------
# clean_text fast path (issue #70)
# ---------------------------------------------------------------------------


def _clean_by_category(value: str, limit: int) -> str:
    """
    Clean a text the slow way: one category lookup per character, no shortcut.

    Args:
        value (str): The text to clean.
        limit (int): The longest result, in characters.

    Returns:
        str: What ``clean_text`` returned before it had a fast path.
    """
    spaced = value.translate(str.maketrans({"\t": " ", "\r": " ", "\n": " "}))
    kept = "".join(
        char for char in spaced if unicodedata.category(char) not in {"Cc", "Cf", "Zl", "Zp"}
    )
    return kept.strip()[:limit]


@pytest.mark.parametrize("code", range(128))
def test_clean_text_agrees_with_the_slow_walk_on_every_ascii_character(code: int) -> None:
    """The shortcut for printable ASCII changes nothing, whatever the one character is."""
    value = f"a{chr(code)}b"
    assert clean_text(value, 255) == _clean_by_category(value, 255)


@pytest.mark.parametrize(
    "value",
    ["  spaced  ", "x" * 300, " " * 10, "a b  c", "mail.example.net", "é plain", "tab\there"],
    ids=["strip", "long", "blank", "inner-spaces", "domain", "non-ascii", "tab"],
)
def test_clean_text_fast_path_keeps_strip_and_cut(value: str) -> None:
    """Printable ASCII is still stripped and cut to the limit, as the slow walk does."""
    assert clean_text(value, 255) == _clean_by_category(value, 255)
    assert clean_text(value, 5) == _clean_by_category(value, 5)
