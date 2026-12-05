"""
Tests of ``html_charts``: the meter, the stacked bar and the timeline of the HTML report (spec 008,
RF-03, RF-04, RF-07, ADR-4, ADR-5, ADR-9).

Isolation: pure functions over built values, no disk and no command. The geometry is tested alone,
as integers, because the pictures are only as right as the numbers under them; the markup is tested
by what a reader gets (the figures, the words, the labels) and by counting elements, never by
comparing a whole SVG. ``Rule``, ``Counts`` and ``Summary`` are built by hand here, with invented
dates and counts.
"""

from __future__ import annotations

import itertools
import re
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from tests.html_helpers import Node, tree

from mailvigil.html_charts import (
    MAX_COLUMNS,
    Column,
    ColumnKind,
    bar_widths,
    column_segments,
    days_per_column,
    hundredths,
    meter,
    meter_geometry,
    percent_tenths,
    plan_columns,
    stacked_bar,
    timeline,
)
from mailvigil.htmlkit import finish
from mailvigil.messages import ENGLISH, PORTUGUESE, Messages
from mailvigil.messages.fold import fold_text
from mailvigil.render import format_share
from mailvigil.summary import Counts, DayCounts, Period, Summary
from mailvigil.verdict import Rule, RuleId, RuleKind

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------

_FIRST = date(2026, 9, 1)


def make_rule(
    rule_id: RuleId,
    measured: int,
    whole: int = 0,
    *,
    needed: int | None = None,
    passed: bool = True,
    missing: int = 0,
) -> Rule:
    """
    Build a rule the way ``verdict`` builds it, with the thresholds of the real rules.

    Args:
        rule_id (RuleId): Which of the five rules.
        measured (int): The value found.
        whole (int): The denominator of a share. Default: 0.
        needed (int | None): The threshold; ``None`` takes the real one. Default: ``None``.
        passed (bool): Whether the rule passes. Default: ``True``.
        missing (int): What a failed data rule lacks. Default: 0.

    Returns:
        Rule: The rule.
    """
    real = {
        RuleId.PERIOD: (28, True, RuleKind.DATA),
        RuleId.COVERAGE: (80, True, RuleKind.DATA),
        RuleId.VOLUME: (100, True, RuleKind.DATA),
        RuleId.RECOGNIZED_FAILURES: (0, False, RuleKind.PROBLEM),
        RuleId.UNRECOGNIZED_FAILURES: (5, False, RuleKind.PROBLEM),
    }
    limit, at_least, kind = real[rule_id]
    return Rule(
        id=rule_id,
        kind=kind,
        measured=measured,
        whole=whole,
        needed=limit if needed is None else needed,
        at_least=at_least,
        passed=passed,
        missing=missing,
    )


def make_summary(
    days: dict[date, Counts],
    *,
    first: date = _FIRST,
    last: date | None = None,
    covered: tuple[tuple[date, date], ...] | None = None,
) -> Summary:
    """
    Build a summary whose reports each begin on one day and last until the end of it.

    Args:
        days (dict[date, Counts]): The messages of the one report that begins on each day.
        first (date): The first day of the period. Default: 2026-09-01.
        last (date | None): The last day of the period; ``None`` is the last day with a report.
            Default: ``None``.
        covered (tuple[tuple[date, date], ...] | None): The merged covered intervals; ``None`` is
            one interval per day with a report. Default: ``None``.

    Returns:
        Summary: The summary, with its period, totals, days and covered intervals.
    """
    last_day = last or max(days)
    intervals = covered if covered is not None else tuple((day, day) for day in sorted(days))
    total = Counts(
        ok=sum(c.ok for c in days.values()),
        dkim_only=sum(c.dkim_only for c in days.values()),
        spf_only=sum(c.spf_only for c in days.values()),
        failing=sum(c.failing for c in days.values()),
    )
    spanned = (last_day - first).days + 1
    period = Period(
        begin=datetime(first.year, first.month, first.day, tzinfo=UTC),
        end=datetime(last_day.year, last_day.month, last_day.day, tzinfo=UTC) + timedelta(days=1),
        first_day=first,
        last_day=last_day,
        days_spanned=spanned,
        days_with_reports=sum((b - a).days + 1 for a, b in intervals),
    )
    return Summary(
        domain="example.com",
        reports=len(days),
        reporters=1,
        period=period,
        totals=total,
        days=tuple(DayCounts(day, 1, days[day]) for day in sorted(days)),
        covered=intervals,
    )


def month(failing_days: frozenset[int] = frozenset({2, 3}), length: int = 29) -> Summary:
    """
    Build a summary with one daily report for each day of a period.

    Args:
        failing_days (frozenset[int]): The days (1-based) whose report has failing messages.
            Default: days 2 and 3.
        length (int): The days of the period. Default: 29.

    Returns:
        Summary: The summary.
    """
    days = {
        _FIRST
        + timedelta(days=index): Counts(
            ok=250, dkim_only=40, failing=6 if index + 1 in failing_days else 0
        )
        for index in range(length)
    }
    return make_summary(days)


def shape_of(root: Node) -> list[tuple[str, str]]:
    """
    Describe markup by its elements, without its text.

    Args:
        root (Node): The parsed markup.

    Returns:
        list[tuple[str, str]]: The tag and the class of every element, in document order.
    """
    return [(node.tag, node.css) for node in root.walk()][1:]


def attribute(markup: str, name: str) -> str:
    """The value of the first ``name="..."`` attribute in a piece of markup."""
    found = re.search(rf'{name}="([^"]*)"', markup)
    assert found, f"no {name} in {markup[:200]}"
    return found.group(1)


_BOTH = pytest.mark.parametrize("messages", [ENGLISH, PORTUGUESE], ids=["en", "pt-BR"])

# ---------------------------------------------------------------------------
# The meter: geometry (ADR-5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        # The numbers of board B in spec 008.
        (make_rule(RuleId.PERIOD, 29), (1000, 965)),
        (make_rule(RuleId.UNRECOGNIZED_FAILURES, 48, 7323, passed=False), (655, 500)),
        (make_rule(RuleId.COVERAGE, 29, 29), (1000, 800)),
        (make_rule(RuleId.VOLUME, 735), (1000, 136)),
        # The scale ends at the limit while the value is below it.
        (make_rule(RuleId.PERIOD, 27, passed=False), (964, 1000)),
        (make_rule(RuleId.COVERAGE, 7, 29, passed=False), (301, 1000)),
        (make_rule(RuleId.VOLUME, 40, passed=False), (400, 1000)),
        # A value under the limit of a rule that must stay below it.
        (make_rule(RuleId.UNRECOGNIZED_FAILURES, 7, 7323), (95, 500)),
        # A value exactly at the limit.
        (make_rule(RuleId.PERIOD, 28), (1000, 1000)),
        (make_rule(RuleId.UNRECOGNIZED_FAILURES, 36, 7200), (500, 500)),
        # A value far above the limit: the fill is capped, the tick is pushed to the left.
        (make_rule(RuleId.UNRECOGNIZED_FAILURES, 7000, 7323, passed=False), (1000, 5)),
        (make_rule(RuleId.VOLUME, 10**15), (1000, 0)),
        # Nothing measured.
        (make_rule(RuleId.PERIOD, 0, passed=False), (0, 1000)),
        (make_rule(RuleId.VOLUME, 0, passed=False), (0, 1000)),
        # Rule 4 allows nothing: any failure fills the bar, the tick sits at the left edge.
        (make_rule(RuleId.RECOGNIZED_FAILURES, 0), (0, 0)),
        (make_rule(RuleId.RECOGNIZED_FAILURES, 3, passed=False), (1000, 0)),
        # No whole to measure against: an empty meter, never a division by zero.
        (make_rule(RuleId.COVERAGE, 0, 0, passed=False), (0, 0)),
        (make_rule(RuleId.UNRECOGNIZED_FAILURES, 0, 0), (0, 0)),
    ],
)
def test_the_meter_geometry_follows_the_table_of_the_design(
    rule: Rule, expected: tuple[int, int]
) -> None:
    assert meter_geometry(rule) == expected


@pytest.mark.parametrize("rule_id", list(RuleId))
@pytest.mark.parametrize("measured", [0, 1, 5, 28, 29, 1000, 10**6, 10**18])
@pytest.mark.parametrize("whole", [0, 1, 28, 7323, 10**9])
def test_the_fill_and_the_tick_never_leave_the_track(
    rule_id: RuleId, measured: int, whole: int
) -> None:
    fill, tick = meter_geometry(make_rule(rule_id, measured, whole))
    assert 0 <= fill <= 1000
    assert 0 <= tick <= 1000


def test_tenths_of_a_percent_are_written_with_one_decimal() -> None:
    assert percent_tenths(0) == "0.0%"
    assert percent_tenths(655) == "65.5%"
    assert percent_tenths(1000) == "100.0%"


def test_hundredths_are_written_with_two_decimals() -> None:
    assert hundredths(0) == "0.00"
    assert hundredths(8603) == "86.03"
    assert hundredths(10000) == "100.00"
    assert hundredths(5) == "0.05"


def test_no_column_holds_less_than_a_day() -> None:
    assert days_per_column(0) == 1


# ---------------------------------------------------------------------------
# The meter: markup (RF-03, RF-07)
# ---------------------------------------------------------------------------


_CHECK = "M5 12.5l4.5 4.5L19 7.5"
_CROSS = "M6 6l12 12M18 6L6 18"

# What a screen reader hears between the name and the result: hidden from the eye, and with a
# no-break space, the one a browser keeps after the colon.
_PAUSE = ":\u00a0"

# Every rule, passing and failing: the texts the eye meets, in order (the name, the result, the
# measure, the limit and what is missing), and the widths of the fill and of the mark.
_METERS = [
    pytest.param(rule, texts, styles, id=f"{rule.id}-{'pass' if rule.passed else 'fail'}")
    for rule, texts, styles in (
        (
            make_rule(RuleId.PERIOD, 29),
            ["period covered", "pass", "29 days", "at least 28 needed"],
            ("100.0%", "96.5%"),
        ),
        (
            make_rule(RuleId.PERIOD, 27, passed=False, missing=1),
            [
                "period covered",
                "fail (too early)",
                "27 days",
                "at least 28 needed",
                "need 1 more day",
            ],
            ("96.4%", "100.0%"),
        ),
        (
            make_rule(RuleId.COVERAGE, 27, 29),
            ["days with a report", "pass", "27 of 29 (93.1%)", "at least 80% needed"],
            ("100.0%", "85.9%"),
        ),
        (
            make_rule(RuleId.COVERAGE, 7, 29, passed=False, missing=17),
            [
                "days with a report",
                "fail (too early)",
                "7 of 29 (24.1%)",
                "at least 80% needed",
                "need 17 more days",
            ],
            ("30.1%", "100.0%"),
        ),
        (
            make_rule(RuleId.VOLUME, 735),
            ["messages seen", "pass", "735 messages", "at least 100 needed"],
            ("100.0%", "13.6%"),
        ),
        (
            make_rule(RuleId.VOLUME, 40, passed=False, missing=60),
            [
                "messages seen",
                "fail (too early)",
                "40 messages",
                "at least 100 needed",
                "need 60 more messages",
            ],
            ("40.0%", "100.0%"),
        ),
        (
            make_rule(RuleId.RECOGNIZED_FAILURES, 0),
            ["recognized failures", "pass", "0 failing messages", "none allowed"],
            ("0.0%", "0.0%"),
        ),
        (
            make_rule(RuleId.RECOGNIZED_FAILURES, 2, passed=False),
            ["recognized failures", "FAIL", "2 failing messages", "none allowed"],
            ("100.0%", "0.0%"),
        ),
        (
            make_rule(RuleId.UNRECOGNIZED_FAILURES, 7, 7323),
            ["unrecognized failures", "pass", "7 (0.1%) of 7323 messages", "at most 0.5% allowed"],
            ("9.5%", "50.0%"),
        ),
        (
            make_rule(RuleId.UNRECOGNIZED_FAILURES, 48, 7323, passed=False),
            ["unrecognized failures", "FAIL", "48 (0.7%) of 7323 messages", "at most 0.5% allowed"],
            ("65.5%", "50.0%"),
        ),
    )
]


@pytest.mark.parametrize(("rule", "texts", "styles"), _METERS)
def test_a_meter_says_the_rule_the_result_the_measure_and_the_limit(
    rule: Rule, texts: list[str], styles: tuple[str, str]
) -> None:
    root = tree(meter(rule, ENGLISH))
    assert root.texts == [texts[0], _PAUSE, *texts[1:]]
    name, _result, measured, needed = texts[:4]
    track = root.one(css="track")
    assert track.attrs["role"] == "img"
    assert track.attrs["aria-label"] == f"{name}: {measured}, {needed}"
    fill, tick = track.kids
    assert (fill.css, fill.attrs["style"]) == ("fill", f"width:{styles[0]}")
    assert (tick.css, tick.attrs["style"]) == ("tick", f"left:{styles[1]}")
    # The measure is the strong one, so it stands out from the limit beside it.
    assert root.one("strong").text == measured


@pytest.mark.parametrize(("rule", "texts", "styles"), _METERS)
def test_a_meter_marks_its_result_with_an_icon_a_word_and_a_class(
    rule: Rule, texts: list[str], styles: tuple[str, str]
) -> None:
    root = tree(meter(rule, ENGLISH))
    (item,) = root.kids
    assert (item.tag, item.css) == ("li", "meter" if rule.passed else "meter fail")
    state = root.one(css="rstate")
    assert state.text == texts[1]
    (icon,) = state.kids
    assert (icon.attrs["stroke"], icon.attrs["fill"]) == ("currentColor", "none")
    assert icon.attrs["aria-hidden"] == "true"
    assert icon.one("path").attrs["d"] == (_CHECK if rule.passed else _CROSS)


def test_a_meter_is_made_of_a_head_a_track_and_a_foot() -> None:
    rule = make_rule(RuleId.PERIOD, 27, passed=False, missing=1)
    assert shape_of(tree(meter(rule, ENGLISH))) == [
        ("li", "meter fail"),
        ("div", "mhead"),
        ("span", "rname"),
        ("span", "sr"),
        ("span", "rstate"),
        ("svg", ""),
        ("path", ""),
        ("div", "track"),
        ("div", "fill"),
        ("div", "tick"),
        ("div", "mfoot"),
        ("span", ""),
        ("strong", ""),
        ("span", ""),
        ("span", ""),
    ]


def test_a_limit_of_nothing_is_only_a_prohibition_for_a_rule_that_must_stay_below_it() -> None:
    texts = tree(meter(make_rule(RuleId.PERIOD, 5, needed=0), ENGLISH)).texts
    assert texts == ["period covered", _PAUSE, "pass", "5 days", "at least 0 needed"]


def test_the_share_of_rule_five_is_the_one_of_the_text_format() -> None:
    """A failure that rounds to its own limit never reads as ``0.5%`` beside ``FAIL`` (005)."""
    rule = make_rule(RuleId.UNRECOGNIZED_FAILURES, 37, 7323, passed=False)
    assert "&gt;0.5%" in meter(rule, ENGLISH)


@_BOTH
def test_a_meter_is_a_list_item_with_ascii_markup(messages: Messages) -> None:
    """ASCII but for the accents and the no-break space of the pause, which ``page`` escapes."""
    for rule_id in RuleId:
        markup = meter(make_rule(rule_id, 1, 10), messages)
        assert markup.startswith("<li ")
        assert markup.endswith("</li>")
        assert fold_text(markup).replace(_PAUSE, ":").isascii()


@_BOTH
def test_a_screen_reader_hears_a_pause_between_the_rule_and_its_result(messages: Messages) -> None:
    """Side by side in a flex row, the name and the result were read as one word ("coveredPASS")."""
    for rule_id in RuleId:
        root = tree(meter(make_rule(rule_id, 1, 10), messages))
        name = root.one(css="rname")
        (pause,) = name.kids
        assert (pause.tag, pause.css, pause.text) == ("span", "sr", _PAUSE)
        # The pause closes the name, so nothing comes between it and the result.
        assert name.content[-1] is pause
        assert name.texts == [messages.verdict.rule_names[rule_id], _PAUSE]
    # The page writes the space as a reference, so it stays ASCII (ADR-7).
    assert '<span class="sr">:&#160;</span>' in finish(meter(make_rule(RuleId.PERIOD, 1), ENGLISH))


def test_the_portuguese_meter_speaks_portuguese() -> None:
    markup = meter(make_rule(RuleId.UNRECOGNIZED_FAILURES, 48, 7323, passed=False), PORTUGUESE)
    assert "máximo permitido" in markup
    assert PORTUGUESE.verdict.result_fail in markup


# ---------------------------------------------------------------------------
# The stacked bar (RF-04)
# ---------------------------------------------------------------------------

_MIX = Counts(ok=6300, dkim_only=975, spf_only=0, failing=48)


def test_the_widths_of_the_bar_are_hundredths_of_a_percent_that_never_pass_the_whole() -> None:
    widths = bar_widths(_MIX)
    assert widths == (8603, 1331, 0, 65)
    assert sum(widths) <= 10000


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        (Counts(ok=1, dkim_only=1, spf_only=1, failing=1), (2500, 2500, 2500, 2500)),
        (Counts(ok=4, dkim_only=3, spf_only=2, failing=1), (4000, 3000, 2000, 1000)),
        # Each share is rounded down on its own.
        (Counts(ok=2, dkim_only=1), (6666, 3333, 0, 0)),
        (Counts(spf_only=2, failing=1), (0, 0, 6666, 3333)),
    ],
)
def test_each_situation_has_its_own_share_of_the_bar(
    counts: Counts, expected: tuple[int, int, int, int]
) -> None:
    assert bar_widths(counts) == expected


def test_a_bar_of_nothing_has_no_width() -> None:
    assert bar_widths(Counts()) == (0, 0, 0, 0)


@pytest.mark.parametrize(
    "counts",
    [Counts(ok=1), Counts(failing=1), Counts(ok=3, dkim_only=3, spf_only=3, failing=1), _MIX],
)
def test_the_widths_never_pass_the_whole_for_any_mix(counts: Counts) -> None:
    assert sum(bar_widths(counts)) <= 10000


# One count per situation, all different, so none can stand in for another.
_FOUR = Counts(ok=400, dkim_only=300, spf_only=200, failing=100)


def segments_of(markup: str) -> list[tuple[str, str | None]]:
    """The class and the style of every segment of a stacked bar, in order."""
    return [(node.css, node.attrs["style"]) for node in tree(markup).one(css="stack").kids]


def test_the_bar_draws_each_situation_with_its_class_and_its_width() -> None:
    assert segments_of(stacked_bar(_FOUR, ENGLISH)) == [
        ("seg-ok", "width:40.00%"),
        ("seg-dkim", "width:30.00%"),
        ("seg-spf", "width:20.00%"),
        ("seg-bad", "width:10.00%;min-width:5px"),
    ]


def test_the_legend_prints_the_count_and_the_share_of_the_text_format() -> None:
    root = tree(stacked_bar(_FOUR, ENGLISH))
    assert [node.css for node in root.kids] == ["stack", "legend"]
    items = root.one(css="legend").kids
    assert [item.text for item in items] == [
        "Pass both 400 (40.0%)",
        "DKIM only 300 (30.0%)",
        "SPF only 200 (20.0%)",
        "Failing 100 (10.0%)",
    ]
    assert [item.one("b").css for item in items] == ["seg-ok", "seg-dkim", "seg-spf", "seg-bad"]
    assert [item.one("strong").text for item in items] == ["400", "300", "200", "100"]
    assert [format_share(count, 1000) for count in (400, 300, 200, 100)] == [
        "40.0%",
        "30.0%",
        "20.0%",
        "10.0%",
    ]


def test_a_zero_segment_takes_no_space_and_is_still_named_in_the_legend() -> None:
    markup = stacked_bar(_MIX, ENGLISH)
    assert segments_of(markup) == [
        ("seg-ok", "width:86.03%"),
        ("seg-dkim", "width:13.31%"),
        ("seg-bad", "width:0.65%;min-width:5px"),
    ]
    assert tree(markup).one(css="legend").kids[2].text == "SPF only 0 (0%)"


def test_one_message_among_many_still_has_its_segment() -> None:
    counts = Counts(ok=99_997, dkim_only=1, spf_only=1, failing=1)
    assert segments_of(stacked_bar(counts, ENGLISH)) == [
        ("seg-ok", "width:99.99%"),
        ("seg-dkim", "width:0.00%"),
        ("seg-spf", "width:0.00%"),
        ("seg-bad", "width:0.00%;min-width:5px"),
    ]


def test_a_tiny_failing_share_keeps_a_minimum_width() -> None:
    markup = stacked_bar(Counts(ok=999_999, failing=1), ENGLISH)
    failing = re.search(r'<i class="seg-bad"[^>]*>', markup)
    assert failing
    assert "min-width:5px" in failing.group(0)


def test_only_the_failing_segment_has_a_minimum_width() -> None:
    markup = stacked_bar(_MIX, ENGLISH)
    assert markup.count("min-width") == 1


def test_the_bar_states_the_figures_in_its_accessible_name() -> None:
    bar = tree(stacked_bar(_FOUR, ENGLISH)).one(css="stack")
    assert bar.attrs["role"] == "img"
    assert bar.attrs["aria-label"] == (
        "Pass both: 400 (40.0%); DKIM only: 300 (30.0%); "
        "SPF only: 200 (20.0%); Failing: 100 (10.0%)"
    )


def test_the_four_situations_differ_by_more_than_colour() -> None:
    """The hatched segment is not a hue: a legend swatch has its own class for each."""
    markup = stacked_bar(Counts(ok=1, dkim_only=1, spf_only=1, failing=1), ENGLISH)
    classes = re.findall(r'<b class="([^"]+)"', markup)
    assert classes == ["seg-ok", "seg-dkim", "seg-spf", "seg-bad"]


def test_a_bar_with_no_messages_does_not_divide_by_zero() -> None:
    markup = stacked_bar(Counts(), ENGLISH)
    assert "<i " not in markup
    assert "<strong>0</strong> (0%)" in markup


@_BOTH
def test_the_bar_is_ascii_in_both_languages(messages: Messages) -> None:
    assert fold_text(stacked_bar(_MIX, messages)).isascii()


# ---------------------------------------------------------------------------
# The timeline: columns (ADR-4)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spanned", "group"),
    [(1, 1), (29, 1), (90, 1), (91, 2), (180, 2), (181, 3), (365, 5), (366, 5), (36525, 406)],
)
def test_the_group_is_the_days_spanned_over_the_ceiling_rounded_up(
    spanned: int, group: int
) -> None:
    assert days_per_column(spanned) == group


@pytest.mark.parametrize("spanned", [*range(1, 400), 1000, 3650, 36525, 3_000_000])
def test_there_are_never_more_columns_than_the_ceiling(spanned: int) -> None:
    group = days_per_column(spanned)
    assert -(-spanned // group) <= MAX_COLUMNS


def _span_summary(length: int) -> Summary:
    """
    Build a summary with a report on the first day and one on the last.

    Args:
        length (int): The days of the period.

    Returns:
        Summary: The summary, with the days between them uncovered.
    """
    last = _FIRST + timedelta(days=length - 1)
    days = {_FIRST: Counts(ok=10), last: Counts(ok=20, failing=1)}
    return make_summary(days, last=last, covered=((_FIRST, _FIRST), (last, last)))


def _plan(summary: Summary) -> tuple[Column, ...]:
    """Plan the columns of a summary that has a period."""
    assert summary.period
    return plan_columns(summary.period, summary.days, summary.covered)


def test_a_month_is_one_column_per_day() -> None:
    columns = _plan(month())
    assert len(columns) == 29
    assert all(column.first == column.last for column in columns)
    assert columns[0].first == _FIRST
    assert columns[-1].last == _FIRST + timedelta(days=28)


def test_ninety_days_are_one_column_each_and_ninety_one_are_groups_of_two() -> None:
    assert len(_plan(_span_summary(90))) == 90
    columns = _plan(_span_summary(91))
    assert len(columns) == 46
    assert columns[0].last == columns[0].first + timedelta(days=1)
    assert columns[-1].first == columns[-1].last == _FIRST + timedelta(days=90)


def test_a_year_is_groups_of_five() -> None:
    columns = _plan(_span_summary(365))
    assert len(columns) == 73
    assert all((c.last - c.first).days == 4 for c in columns)


def test_a_century_is_at_most_the_ceiling_in_bounded_time() -> None:
    summary = _span_summary(36525)
    started = time.perf_counter()
    markup = timeline(summary, ENGLISH)
    assert time.perf_counter() - started < 2
    assert len(_plan(summary)) <= MAX_COLUMNS
    # 90 columns of at most four elements, a few lines and a table: never one per day.
    assert markup.count("<") < 6000


def test_the_columns_cover_the_period_without_a_hole_or_an_overlap() -> None:
    for length in (1, 2, 29, 91, 100, 365):
        columns = _plan(_span_summary(length))
        assert columns[0].first == _FIRST
        assert columns[-1].last == _FIRST + timedelta(days=length - 1)
        for before, after in itertools.pairwise(columns):
            assert after.first == before.last + timedelta(days=1)


def test_a_group_adds_every_situation_and_every_report_of_its_days() -> None:
    """Two days in one column, with all eight counts different and more reports than days."""
    second = _FIRST + timedelta(days=1)
    last = _FIRST + timedelta(days=90)
    days = (
        DayCounts(_FIRST, 2, Counts(ok=1, dkim_only=2, spf_only=3, failing=4)),
        DayCounts(second, 5, Counts(ok=10, dkim_only=20, spf_only=30, failing=40)),
        DayCounts(last, 1, Counts(ok=7)),
    )
    period = make_summary({_FIRST: Counts(ok=1)}, last=last).period
    assert period
    columns = plan_columns(period, days, ((_FIRST, second), (last, last)))
    total = Counts(ok=11, dkim_only=22, spf_only=33, failing=44)
    assert columns[0] == Column(_FIRST, second, total, 7, ColumnKind.BARS)
    assert columns[-1] == Column(last, last, Counts(ok=7), 1, ColumnKind.BARS)


def test_the_counts_of_the_columns_add_up_to_the_totals() -> None:
    for length in (29, 91, 365):
        summary = month(length=length)
        columns = _plan(summary)
        assert sum(c.counts.ok for c in columns) == summary.totals.ok
        assert sum(c.counts.dkim_only for c in columns) == summary.totals.dkim_only
        assert sum(c.counts.failing for c in columns) == summary.totals.failing
        assert sum(c.reports for c in columns) == summary.reports


def test_a_day_with_a_report_that_begins_there_is_a_bar_column() -> None:
    kinds = [column.kind for column in _plan(month())]
    assert kinds == [ColumnKind.BARS] * 29


@pytest.mark.parametrize(
    "counts", [Counts(ok=1), Counts(dkim_only=1), Counts(spf_only=1), Counts(failing=1)]
)
def test_one_message_of_any_situation_makes_a_bar(counts: Counts) -> None:
    (column,) = _plan(make_summary({_FIRST: counts}))
    assert column.kind is ColumnKind.BARS


def test_a_report_with_no_messages_is_a_covered_day_not_a_bar() -> None:
    (column,) = _plan(make_summary({_FIRST: Counts()}))
    assert (column.reports, column.kind) == (1, ColumnKind.COVERED)


def _gap_summary() -> Summary:
    """
    Build five days: a report on day 1 that covers days 1 to 3, nothing on day 4, one on day 5.

    Returns:
        Summary: The summary.
    """
    last = _FIRST + timedelta(days=4)
    return make_summary(
        {_FIRST: Counts(ok=10), last: Counts(ok=10)},
        last=last,
        covered=((_FIRST, _FIRST + timedelta(days=2)), (last, last)),
    )


def test_a_covered_day_is_a_dash_and_a_day_in_no_interval_is_a_ghost() -> None:
    kinds = [column.kind for column in _plan(_gap_summary())]
    assert kinds == [
        ColumnKind.BARS,
        ColumnKind.COVERED,
        ColumnKind.COVERED,
        ColumnKind.EMPTY,
        ColumnKind.BARS,
    ]


def test_a_group_with_a_covered_day_but_no_begin_is_covered() -> None:
    # 100 days: groups of two. The report begins on day 0 and covers days 0 to 3.
    last = _FIRST + timedelta(days=99)
    summary = make_summary(
        {_FIRST: Counts(ok=10), last: Counts(ok=10)},
        last=last,
        covered=((_FIRST, _FIRST + timedelta(days=3)), (last, last)),
    )
    kinds = [column.kind for column in _plan(summary)]
    assert kinds[:3] == [ColumnKind.BARS, ColumnKind.COVERED, ColumnKind.EMPTY]
    assert kinds[-1] == ColumnKind.BARS


def test_a_group_is_covered_by_an_interval_that_touches_only_one_of_its_days() -> None:
    # 100 days: groups of two. One interval is the second day of a group, one the first of another.
    day = [_FIRST + timedelta(days=n) for n in range(100)]
    summary = make_summary(
        {day[0]: Counts(ok=10), day[99]: Counts(ok=10)},
        last=day[99],
        covered=((day[0], day[0]), (day[3], day[3]), (day[8], day[8]), (day[99], day[99])),
    )
    kinds = [column.kind for column in _plan(summary)]
    covered = [index for index, kind in enumerate(kinds) if kind is ColumnKind.COVERED]
    assert covered == [1, 4]
    assert kinds.count(ColumnKind.EMPTY) == 46


def test_a_summary_built_the_old_way_has_only_ghost_columns() -> None:
    summary = make_summary({_FIRST: Counts(ok=1)}, last=_FIRST + timedelta(days=2))
    old = Summary(domain="example.com", period=summary.period)
    assert [c.kind for c in _plan(old)] == [ColumnKind.EMPTY] * 3


# ---------------------------------------------------------------------------
# The timeline: the segments of a column (T1)
# ---------------------------------------------------------------------------


def test_the_failing_segment_is_the_base_and_never_shorter_than_three_units() -> None:
    segments = column_segments(Counts(ok=253, dkim_only=40, failing=6), 299)
    name, y, height = segments[0]
    assert name == "seg-bad"
    assert y + height == 10000
    assert height == 300


def test_a_failing_share_above_three_units_is_drawn_to_scale() -> None:
    segments = column_segments(Counts(ok=50, failing=50), 100)
    assert segments[0] == ("seg-bad", 5000, 5000)


@pytest.mark.parametrize(
    ("counts", "tallest", "expected"),
    [
        # The height is the share of the tallest column, rounded down.
        (Counts(ok=50), 100, (("seg-ok", 5000, 5000),)),
        (Counts(ok=2), 3, (("seg-ok", 3334, 6666),)),
        (Counts(failing=1), 3, (("seg-bad", 6667, 3333),)),
        # Three units are the least the failing segment takes.
        (Counts(failing=3), 100, (("seg-bad", 9700, 300),)),
        (Counts(failing=4), 100, (("seg-bad", 9600, 400),)),
        # The others share what the failing segment leaves, each edge from the running total.
        (
            Counts(ok=1, dkim_only=1, spf_only=1),
            3,
            (("seg-spf", 6667, 3333), ("seg-dkim", 3334, 3333), ("seg-ok", 0, 3334)),
        ),
        (
            Counts(ok=5, dkim_only=5, failing=10),
            20,
            (("seg-bad", 5000, 5000), ("seg-dkim", 2500, 2500), ("seg-ok", 0, 2500)),
        ),
        (
            Counts(ok=10, dkim_only=5, spf_only=4, failing=1),
            40,
            (
                ("seg-bad", 9700, 300),
                ("seg-spf", 8711, 989),
                ("seg-dkim", 7474, 1237),
                ("seg-ok", 5000, 2474),
            ),
        ),
    ],
)
def test_a_column_is_as_tall_as_its_share_and_split_by_its_counts(
    counts: Counts, tallest: int, expected: tuple[tuple[str, int, int], ...]
) -> None:
    assert column_segments(counts, tallest) == expected


def test_a_column_with_no_failures_has_no_failing_segment() -> None:
    names = [name for name, _y, _h in column_segments(Counts(ok=250, dkim_only=40), 299)]
    assert names == ["seg-dkim", "seg-ok"]


def test_the_segments_stack_from_the_base_in_the_order_failing_spf_dkim_ok() -> None:
    segments = column_segments(Counts(ok=40, dkim_only=30, spf_only=20, failing=10), 100)
    assert [name for name, _y, _h in segments] == ["seg-bad", "seg-spf", "seg-dkim", "seg-ok"]


@pytest.mark.parametrize(
    "counts",
    [
        Counts(ok=253, dkim_only=40, failing=6),
        Counts(ok=1, failing=1),
        Counts(failing=2),
        Counts(ok=7, dkim_only=7, spf_only=7, failing=7),
        Counts(ok=999_999, failing=1),
        Counts(dkim_only=1),
    ],
)
def test_the_segments_are_contiguous_from_the_base_and_never_leave_the_plot(
    counts: Counts,
) -> None:
    tallest = max(counts.total, 1_000_000)
    segments = column_segments(counts, tallest)
    top = 10000
    for _name, y, height in segments:
        assert height > 0
        assert y + height == top
        top = y
    assert top >= 0


def test_the_tallest_column_reaches_the_top() -> None:
    segments = column_segments(Counts(ok=250, dkim_only=49, failing=0), 299)
    assert segments[-1][1] == 0


def test_a_column_taller_than_its_share_because_of_the_minimum_stays_inside_the_plot() -> None:
    segments = column_segments(Counts(failing=1), 1_000_000)
    assert segments == (("seg-bad", 9700, 300),)


def test_a_column_of_nothing_has_no_segments() -> None:
    assert column_segments(Counts(), 299) == ()
    assert column_segments(Counts(ok=5), 0) == ()


# ---------------------------------------------------------------------------
# The timeline: markup (RF-04, RF-07, ADR-9)
# ---------------------------------------------------------------------------


def test_a_month_draws_one_column_per_day_in_a_plot_ten_units_wide_each() -> None:
    markup = timeline(month(), ENGLISH)
    plot = re.search(r'<svg class="plot"[^>]*>', markup)
    assert plot
    assert attribute(plot.group(0), "viewBox") == "0 0 290 100"
    assert len(re.findall(r'<span class="fl">', markup)) == 29


def _mixed_summary() -> Summary:
    """
    Build five days that draw every mark: all four situations, a covered day, a day with no report,
    a day with no failures and a day with nothing but one.

    Returns:
        Summary: The summary; its tallest day has 20 messages.
    """
    day = [_FIRST + timedelta(days=n) for n in range(5)]
    return make_summary(
        {
            day[0]: Counts(ok=10, dkim_only=5, spf_only=4, failing=1),
            day[3]: Counts(ok=4, spf_only=6),
            day[4]: Counts(failing=2),
        },
        covered=((day[0], day[1]), (day[3], day[4])),
    )


def test_every_rectangle_of_the_plot_is_where_its_day_and_its_counts_put_it() -> None:
    plot = tree(timeline(_mixed_summary(), ENGLISH)).one(css="plot")
    assert plot.attrs["viewbox"] == "0 0 50 100"
    assert plot.attrs["preserveaspectratio"] == "none"
    drawn = [
        (r.css, r.attrs["x"], r.attrs["y"], r.attrs["width"], r.attrs["height"])
        for r in plot.every("rect")
    ]
    assert drawn == [
        ("seg-bad", "1", "95.00", "8", "5.00"),
        ("seg-spf", "1", "75.00", "8", "20.00"),
        ("seg-dkim", "1", "50.00", "8", "25.00"),
        ("seg-ok", "1", "0.00", "8", "50.00"),
        ("cov", "11", "97", "8", "3"),
        ("ghost", "21", "0", "8", "100"),
        ("seg-spf", "31", "70.00", "8", "30.00"),
        ("seg-ok", "31", "50.00", "8", "20.00"),
        ("seg-bad", "41", "90.00", "8", "10.00"),
    ]
    filled = [(r.css, r.attrs["fill"]) for r in plot.every("rect") if "fill" in r.attrs]
    assert filled == [("seg-spf", "url(#hatch)")] * 2


def test_the_grid_crosses_the_plot_at_the_top_and_at_the_middle() -> None:
    plot = tree(timeline(_mixed_summary(), ENGLISH)).one(css="plot")
    lines = [
        tuple(line.attrs[key] for key in ("class", "x1", "y1", "x2", "y2"))
        for line in plot.every("line")
    ]
    assert lines == [("grid", "0", "0", "50", "0"), ("grid", "0", "50", "50", "50")]


def test_the_timeline_is_the_caption_the_key_the_chart_the_note_and_the_table() -> None:
    root = tree(timeline(_mixed_summary(), ENGLISH))
    assert [(node.tag, node.css) for node in root.kids] == [
        ("svg", ""),
        ("p", "sub"),
        ("ul", "legend"),
        ("div", "chart"),
        ("p", "note"),
        ("details", "nums"),
    ]
    assert [(node.tag, node.css) for node in root.one(css="chart").kids] == [
        ("div", "flags"),
        ("svg", "plot"),
        ("div", "xl"),
    ]
    # The marks repeat what the name of the plot says, so a screen reader skips them.
    assert root.one(css="flags").attrs["aria-hidden"] == "true"


def test_a_triangle_sits_above_exactly_the_columns_with_failures() -> None:
    markup = timeline(month(frozenset({2, 3, 9})), ENGLISH)
    flags = tree(markup).one(css="flags").kids
    marked = [index + 1 for index, flag in enumerate(flags) if flag.kids]
    assert marked == [2, 3, 9]
    assert [flag.one("path").css for flag in flags if flag.kids] == ["bang"] * 3
    assert {flag.one("path").attrs["d"] for flag in flags if flag.kids} == {"M5 0L10 9H0Z"}


def test_a_single_failing_message_is_marked() -> None:
    summary = make_summary({_FIRST: Counts(ok=999, failing=1)})
    (flag,) = tree(timeline(summary, ENGLISH)).one(css="flags").kids
    assert [node.css for node in flag.every("path")] == ["bang"]


def test_a_month_without_failures_has_no_triangle_above_any_column() -> None:
    flags = re.findall(r'<span class="fl">(.*?)</span>', timeline(month(frozenset()), ENGLISH))
    assert len(flags) == 29
    assert not any("bang" in flag for flag in flags)


def test_spf_only_is_the_hatched_segment_and_the_others_are_solid() -> None:
    days = {_FIRST: Counts(ok=10, dkim_only=5, spf_only=5, failing=1)}
    markup = timeline(make_summary(days), ENGLISH)
    rects = tree(markup).one(css="plot").every("rect")
    assert [(rect.css, rect.attrs.get("fill")) for rect in rects] == [
        ("seg-bad", None),
        ("seg-spf", "url(#hatch)"),
        ("seg-dkim", None),
        ("seg-ok", None),
    ]


def test_the_hatch_is_defined_once_in_a_hidden_svg_outside_the_plot() -> None:
    root = tree(timeline(month(), ENGLISH))
    hidden = root.kids[0]
    assert hidden.attrs == {
        "width": "0",
        "height": "0",
        "style": "position:absolute",
        "aria-hidden": "true",
    }
    pattern = hidden.one("defs").one("pattern")
    assert pattern.attrs == {
        "id": "hatch",
        "width": "5",
        "height": "5",
        "patternunits": "userSpaceOnUse",
        "patterntransform": "rotate(45)",
    }
    ground, stripe = pattern.kids
    assert (ground.tag, ground.attrs) == (
        "rect",
        {"class": "hatch-bg", "width": "5", "height": "5"},
    )
    assert (stripe.tag, stripe.attrs) == (
        "line",
        {"class": "hatch-ln", "x1": "0", "y1": "0", "x2": "0", "y2": "5"},
    )
    assert len(root.every("pattern")) == 1


def test_a_covered_day_is_a_short_dash_and_a_missing_day_is_a_ghost_column() -> None:
    markup = timeline(_gap_summary(), ENGLISH)
    assert markup.count('<rect class="cov"') == 2
    assert markup.count('<rect class="ghost"') == 1


def test_the_x_labels_are_the_first_the_middle_and_the_last_date() -> None:
    markup = timeline(month(), ENGLISH)
    labels = re.search(r'<div class="xl">(.*?)</div>', markup)
    assert labels
    assert re.findall(r"<span>([^<]*)</span>", labels.group(1)) == [
        "2026-09-01",
        "2026-09-15",
        "2026-09-29",
    ]


@pytest.mark.parametrize(
    ("length", "labels"),
    [
        (2, ["2026-09-01", "2026-09-02"]),
        (3, ["2026-09-01", "2026-09-02", "2026-09-03"]),
        # The middle of an even period is the first day of its second half.
        (4, ["2026-09-01", "2026-09-03", "2026-09-04"]),
    ],
)
def test_the_middle_label_is_the_middle_day_and_no_date_is_written_twice(
    length: int, labels: list[str]
) -> None:
    root = tree(timeline(_span_summary(length), ENGLISH))
    assert root.one(css="xl").texts == labels


def test_a_period_of_one_day_has_one_label() -> None:
    markup = timeline(make_summary({_FIRST: Counts(ok=5)}), ENGLISH)
    labels = re.search(r'<div class="xl">(.*?)</div>', markup)
    assert labels
    assert re.findall(r"<span>([^<]*)</span>", labels.group(1)) == ["2026-09-01"]


def test_the_table_behind_the_chart_has_one_row_per_column_with_the_same_figures() -> None:
    summary = month()
    markup = timeline(summary, ENGLISH)
    table = markup[markup.index("<details") :]
    assert 'class="nums"' in table
    assert ENGLISH.html.show_numbers in table
    rows = re.findall(r"<tbody>(.*?)</tbody>", table)[0].split("</tr>")[:-1]
    assert len(rows) == 29
    first = re.findall(r"<t[hd][^>]*>([^<]*)</t[hd]>", rows[0])
    assert first == ["2026-09-01", "250", "40", "0", "0"]
    second = re.findall(r"<t[hd][^>]*>([^<]*)</t[hd]>", rows[1])
    assert second == ["2026-09-02", "250", "40", "0", "6"]


def test_the_table_behind_the_chart_says_every_figure_under_its_own_heading() -> None:
    details = tree(timeline(_mixed_summary(), ENGLISH)).one("details")
    assert details.one("summary").text == "Show the numbers"
    assert [node.tag for node in details.one("table").kids] == ["thead", "tbody"]
    assert details.rows() == [
        ["Day", "Pass both", "DKIM only", "SPF only", "Failing"],
        ["2026-09-01", "10", "5", "4", "1"],
        ["2026-09-02", "0", "0", "0", "0"],
        ["2026-09-03", "0", "0", "0", "0"],
        ["2026-09-04", "4", "0", "6", "0"],
        ["2026-09-05", "0", "0", "0", "2"],
    ]


def test_the_table_of_a_grouped_chart_names_the_range_of_each_column() -> None:
    rows = tree(timeline(_span_summary(91), ENGLISH)).one("details").rows()
    assert len(rows) == 47
    assert [row[0] for row in (rows[1], rows[2], rows[-1])] == [
        "2026-09-01 to 2026-09-02",
        "2026-09-03 to 2026-09-04",
        "2026-11-30",
    ]


def test_the_table_is_a_focusable_region_with_header_cells_that_have_a_scope() -> None:
    region = tree(timeline(month(), ENGLISH)).one(css="scroll")
    assert region.attrs == {
        "class": "scroll",
        "role": "region",
        "aria-label": "Messages per day",
        "tabindex": "0",
    }
    scopes = [cell.attrs.get("scope") for cell in region.every("th")]
    assert scopes == ["col"] * 5 + ["row"] * 29


def test_the_caption_says_how_many_days_a_column_is_and_when_a_report_counts() -> None:
    single = tree(timeline(month(), ENGLISH)).one(css="sub").text
    assert single == ("Each column is one day, in UTC. A report counts on the day it begins.")
    grouped = tree(timeline(_span_summary(365), ENGLISH)).one(css="sub").text
    assert grouped == "Each column is 5 days, in UTC. A report counts on the day it begins."


def test_the_note_names_the_tallest_column() -> None:
    note = tree(timeline(month(frozenset({1})), ENGLISH)).one(css="note").text
    assert "The tallest column had 296." in note


def test_the_plot_has_an_accessible_name_with_the_figures() -> None:
    plot = tree(timeline(month(frozenset({2, 3, 9})), ENGLISH)).one(css="plot")
    assert plot.attrs["role"] == "img"
    assert plot.attrs["aria-label"] == (
        "Messages per day from 2026-09-01 to 2026-09-29: 29 columns, 3 with failing messages."
    )


def test_the_accessible_name_of_a_grouped_plot_counts_its_columns_not_its_days() -> None:
    plot = tree(timeline(_span_summary(91), ENGLISH)).one(css="plot")
    assert plot.attrs["aria-label"] == (
        "Messages per day from 2026-09-01 to 2026-11-30: 46 columns, 1 with failing messages."
    )


def test_the_key_puts_each_name_beside_its_own_mark() -> None:
    items = tree(timeline(month(), ENGLISH)).one(css="legend").kids
    assert [(item.kids[0].tag, item.kids[0].css, item.text) for item in items] == [
        ("b", "seg-ok", "Pass both"),
        ("b", "seg-dkim", "DKIM only"),
        ("b", "seg-spf", "SPF only"),
        ("b", "seg-bad", "Failing"),
        ("svg", "", "Day with failing messages"),
        ("b", "ghostsw", "No report"),
        ("b", "covsw", "Covered by a report that counts on another day"),
    ]
    assert items[4].one("path").css == "bang"


def test_no_period_draws_nothing() -> None:
    assert timeline(Summary(domain="example.com"), ENGLISH) == ""


def test_two_calls_give_the_same_markup() -> None:
    assert timeline(month(), ENGLISH) == timeline(month(), ENGLISH)


@_BOTH
def test_the_timeline_is_ascii_in_both_languages(messages: Messages) -> None:
    assert fold_text(timeline(month(), messages)).isascii()


def test_the_portuguese_timeline_speaks_portuguese() -> None:
    markup = timeline(month(), PORTUGUESE)
    assert "Cada coluna é um dia" in markup
    assert PORTUGUESE.html.show_numbers in markup
