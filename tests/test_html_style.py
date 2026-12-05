"""
Tests of the palette and the stylesheet of the HTML report (spec 008, RF-06, RF-07, ADR-8, ADR-10).

Isolation: pure data. The contrast is computed here with the WCAG 2.x formula, independent of the
module that holds the colours, so a regression in the palette is a failing test and not a silent
change. Every text pair needs 4.5:1 and every graphic that carries meaning needs 3:1 (RF-07).
"""

from __future__ import annotations

import re

import pytest

from mailvigil.html_style import (
    CONTENT_SECURITY_POLICY,
    DARK,
    DECORATIVE,
    GRAPHIC_PAIRS,
    LIGHT,
    STYLESHEET,
    TEXT_PAIRS,
)

# ---------------------------------------------------------------------------
# WCAG contrast
# ---------------------------------------------------------------------------


def _channel(value: int) -> float:
    """One sRGB channel, 0 to 255, linearized as in the WCAG 2.x relative luminance."""
    unit = value / 255
    return unit / 12.92 if unit <= 0.03928 else ((unit + 0.055) / 1.055) ** 2.4


def _luminance(color: str) -> float:
    """The WCAG 2.x relative luminance of a ``#rrggbb`` colour (weights 0.2126, 0.7152, 0.0722)."""
    red, green, blue = (int(color[index : index + 2], 16) for index in (1, 3, 5))
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def contrast(first: str, second: str) -> float:
    """The WCAG contrast ratio of two ``#rrggbb`` colours, from 1 to 21."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_the_contrast_formula_matches_the_known_extremes() -> None:
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
    assert contrast("#777777", "#777777") == pytest.approx(1)


@pytest.mark.parametrize(
    ("color", "ratio"),
    [
        ("#ff0000", 3.998),
        ("#00ff00", 1.372),
        ("#0000ff", 8.592),
        ("#767676", 4.542),
        ("#ffff00", 1.074),
    ],
)
def test_the_contrast_formula_matches_known_ratios_on_white(color: str, ratio: float) -> None:
    """The extremes are right for any weights that add up to one; these are not."""
    assert contrast(color, "#ffffff") == pytest.approx(ratio, abs=0.001)


def test_a_very_dark_channel_is_linear() -> None:
    assert contrast("#0a0a0a", "#000000") == pytest.approx((10 / 255 / 12.92 + 0.05) / 0.05)


# ---------------------------------------------------------------------------
# The palette
# ---------------------------------------------------------------------------

_SCHEMES = {"light": LIGHT, "dark": DARK}


def test_both_palettes_define_the_same_tokens() -> None:
    assert LIGHT.keys() == DARK.keys()


def test_every_color_is_a_six_digit_hex() -> None:
    for palette in _SCHEMES.values():
        for name, color in palette.items():
            assert re.fullmatch(r"#[0-9a-f]{6}", color), name


@pytest.mark.parametrize("scheme", _SCHEMES)
@pytest.mark.parametrize(("foreground", "background"), TEXT_PAIRS)
def test_text_pairs_reach_4_5_to_1(scheme: str, foreground: str, background: str) -> None:
    palette = _SCHEMES[scheme]
    assert contrast(palette[foreground], palette[background]) >= 4.5


@pytest.mark.parametrize("scheme", _SCHEMES)
@pytest.mark.parametrize(("graphic", "surface"), GRAPHIC_PAIRS)
def test_graphic_pairs_reach_3_to_1(scheme: str, graphic: str, surface: str) -> None:
    palette = _SCHEMES[scheme]
    assert contrast(palette[graphic], palette[surface]) >= 3.0


def test_the_pairs_measured_are_exactly_these() -> None:
    """The pairs live beside the palette, so one that left the list would leave the tests too."""
    assert (
        *[
            (foreground, background)
            for foreground in ("fg", "muted")
            for background in ("page", "card", "subtle", "bad-bg", "ok-bg", "warn-bg")
        ],
        *[
            (answer, background)
            for answer in ("ok", "bad", "warn")
            for background in ("card", f"{answer}-bg")
        ],
        ("accent", "card"),
    ) == TEXT_PAIRS
    assert (
        *[(segment, "card") for segment in ("seg-ok", "seg-dkim", "seg-spf", "seg-bad")],
        ("fg", "card"),
        ("fg", "track"),
        ("fg", "bad-bg"),
        ("ok", "track"),
        ("bad", "track"),
        ("bad", "card"),
        ("muted", "card"),
        ("card", "ok"),
        ("card", "bad"),
        ("card", "warn"),
    ) == GRAPHIC_PAIRS
    assert DECORATIVE == ("line", "bad-line", "grid")


def test_every_token_is_measured_or_declared_decorative() -> None:
    measured = {name for pair in TEXT_PAIRS + GRAPHIC_PAIRS for name in pair}
    assert set(LIGHT) == measured | set(DECORATIVE)
    assert measured.isdisjoint(DECORATIVE)


# ---------------------------------------------------------------------------
# The stylesheet
# ---------------------------------------------------------------------------


def _declared(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z-]+):(#[0-9a-f]{6})", block))


def test_the_stylesheet_declares_the_light_tokens_on_root() -> None:
    root = STYLESHEET.split("@media", 1)[0]
    assert _declared(root) == LIGHT


def test_the_stylesheet_declares_the_dark_tokens_by_system_preference() -> None:
    dark = STYLESHEET.split("@media (prefers-color-scheme:dark){", 1)[1].split("}}", 1)[0]
    assert _declared(dark) == DARK


def test_the_stylesheet_announces_both_color_schemes() -> None:
    assert "color-scheme:light dark" in STYLESHEET


def test_the_stylesheet_has_a_print_block_with_the_light_palette() -> None:
    printed = STYLESHEET.split("@media print{", 1)[1]
    assert _declared(printed) == LIGHT


def test_the_print_block_closes_the_sheet_so_it_wins_on_paper() -> None:
    """The dark block has the same weight: the one that comes last is the one that applies."""
    assert re.findall(r"@media[^{]*", STYLESHEET) == [
        "@media (prefers-color-scheme:dark)",
        "@media (max-width:600px)",
        "@media (forced-colors:active)",
        "@media print",
    ]
    _root, *rules = STYLESHEET.split("@media print", 1)[1].splitlines()
    assert rules == [
        ".page{max-width:none;padding:0}",
        ".card,.verdict,.meter,.fails li{break-inside:avoid}",
        ".scroll,.nums .scroll{overflow:visible;max-height:none}",
        "table,.nums table{min-width:0}",
        "* {print-color-adjust:exact;-webkit-print-color-adjust:exact}}",
    ]
    screen = STYLESHEET[: STYLESHEET.index("@media print")].splitlines()
    assert screen[0].startswith(":root{") and screen[1].startswith("@media (prefers")
    assert screen[2] == "*{box-sizing:border-box}"


def _rule(selector: str) -> str:
    """The declarations of the one rule of a selector, which must be there exactly once."""
    (found,) = re.findall(rf"^{re.escape(selector)}\{{([^}}]*)\}}$", STYLESHEET, re.MULTILINE)
    return str(found)


@pytest.mark.parametrize(
    "selector", [".scroll:focus-visible", "details.nums summary:focus-visible"]
)
def test_what_the_keyboard_reaches_shows_its_focus(selector: str) -> None:
    assert "outline:2px solid var(--accent)" in _rule(selector)


def test_a_wide_table_scrolls_inside_its_box() -> None:
    assert "overflow-x:auto" in _rule(".scroll")


def test_the_spf_swatch_is_hatched_not_only_coloured() -> None:
    assert _rule(".seg-spf").startswith("background:repeating-linear-gradient(45deg,")


def _media(query: str) -> str:
    """The one line of a ``@media`` block of the screen, without its query."""
    (found,) = re.findall(rf"^@media \({re.escape(query)}\)\{{(.*)\}}$", STYLESHEET, re.MULTILINE)
    return str(found)


def test_high_contrast_keeps_the_graphics_that_are_only_a_background() -> None:
    """Windows high contrast paints every background in the system colour, so these vanished."""
    assert _media("forced-colors:active") == (
        ".track,.stack,.legend b,.tickkey i{forced-color-adjust:none}"
    )


def test_titles_and_text_keep_a_last_word_company() -> None:
    assert _rule("h1,h2,h3,p,li") == "text-wrap:pretty"
    # On a phone the two largest titles split into lines of about the same length.
    assert _media("max-width:600px") == "h1,h2{text-wrap:balance}"


def test_the_screen_reader_text_is_hidden_from_the_eye_only() -> None:
    declarations = _rule(".sr").split(";")
    for kept in ("position:absolute", "width:1px", "height:1px", "overflow:hidden"):
        assert kept in declarations
    assert "clip-path:inset(50%)" in declarations
    # Hidden this way, a screen reader still reads it; these two would hide it from one as well.
    assert not [d for d in declarations if d.startswith(("display:", "visibility:"))]


def test_the_text_sizes_are_one_scale_of_five_steps() -> None:
    """Sizes 1 px apart told nothing apart (ADR-13): every text is 12, 14, 16, 18 or 34 px."""
    sizes = re.findall(r"font(?:-size)?:(\d+)px", STYLESHEET)
    assert sorted({int(size) for size in sizes}) == [12, 14, 16, 18, 34]
    assert "font:16px/1.5 " in _rule("body")


@pytest.mark.parametrize(
    ("selector", "token"),
    [
        (".seg-ok", "seg-ok"),
        (".seg-dkim", "seg-dkim"),
        (".seg-bad", "seg-bad"),
        (".plot .seg-ok", "seg-ok"),
        (".plot .seg-dkim", "seg-dkim"),
        (".plot .seg-bad", "seg-bad"),
        (".hatch-bg", "seg-spf"),
        (".fill", "ok"),
        (".fail .fill", "bad"),
        (".rstate", "ok"),
        (".fail .rstate", "bad"),
        (".bang", "bad"),
        (".verdict h1", "bad"),
        (".ready h1", "ok"),
        (".early h1", "warn"),
        (".vmark", "bad"),
        (".ready .vmark", "ok"),
        (".early .vmark", "warn"),
        (".chip.bad", "bad"),
    ],
)
def test_a_mark_takes_the_colour_of_what_it_says(selector: str, token: str) -> None:
    (found,) = re.findall(r"(?:^|;)(?:background|color|fill):var\(--([a-z-]+)\)", _first(selector))
    assert found == token


def _first(selector: str) -> str:
    """The declarations of a rule up to its first colour, the one that says what the mark is."""
    declarations = _rule(selector).split(";")
    coloured = [d for d in declarations if re.match(r"(background|color|fill):var", d)]
    return coloured[0]


@pytest.mark.parametrize(
    "forbidden",
    [
        "url(",
        "@import",
        "@font-face",
        "image-set(",
        "expression(",
        "<",
        "javascript:",
        "http",
        "//",
        # A CSS escape could spell any of the others.
        "\\",
    ],
)
def test_the_stylesheet_loads_nothing_and_cannot_close_its_element(forbidden: str) -> None:
    assert forbidden not in STYLESHEET.lower()


def test_every_variable_used_is_a_token() -> None:
    used = set(re.findall(r"var\(--([a-z-]+)\)", STYLESHEET))
    assert used <= set(LIGHT)


def test_every_token_is_used_by_a_rule() -> None:
    used = set(re.findall(r"var\(--([a-z-]+)\)", STYLESHEET))
    assert used == set(LIGHT)


def test_the_stylesheet_is_ascii() -> None:
    assert STYLESHEET.isascii()


# ---------------------------------------------------------------------------
# The policy (ADR-8)
# ---------------------------------------------------------------------------


def test_the_policy_is_exactly_the_one_of_the_design() -> None:
    assert CONTENT_SECURITY_POLICY == (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    )


def test_the_policy_has_no_image_source() -> None:
    assert "img-src" not in CONTENT_SECURITY_POLICY
