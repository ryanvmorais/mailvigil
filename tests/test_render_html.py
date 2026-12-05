"""
Tests of ``render_html``: the page that prints a ``Summary`` and a ``Verdict`` (spec 008, RF-02,
RF-05, RF-07, RF-08, RNF-03, RNF-04).

Isolation: a pure function over invented values, no disk and no command (``tests/html_helpers.py``
builds three runs, one for each answer). The page is judged through the standard library's parser,
never by comparing a whole string; the facts are compared with what the text format says for the
same run, since the two must agree (RF-02). The attack strings are in ``test_render_html_hostile``.
"""

from __future__ import annotations

import dataclasses
import itertools
import re
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from tests.html_helpers import (
    Node,
    Page,
    early_summary,
    judged,
    make_days,
    make_period,
    not_ready_summary,
    ready_summary,
    tree,
)

from mailvigil import __version__
from mailvigil.html_style import CONTENT_SECURITY_POLICY, STYLESHEET
from mailvigil.messages import ENGLISH, PORTUGUESE, Messages
from mailvigil.render import render_summary
from mailvigil.render_html import render_html
from mailvigil.render_verdict import (
    answer_phrase,
    measured_text,
    next_sentence,
    note_sentence,
    reason_sentence,
    render_verdict,
)
from mailvigil.reports import PolicyPublished
from mailvigil.senders import Outcome
from mailvigil.summary import Counts, FailingSource, SenderRow, Summary
from mailvigil.verdict import Answer, Note, NoteKind, Verdict, judge

# The logo file: the page and the README icon must draw the same path (one symbol for the tool).
_SYMBOL_FILE = (
    Path(__file__).resolve().parent.parent / "docs" / "images" / "mailvigil-dmarc-analyzer-logo.svg"
)
_README_ICON = _SYMBOL_FILE.with_name("mailvigil-dmarc-analyzer-icon.svg")

_RUNS = {
    Answer.READY: ready_summary,
    Answer.TOO_EARLY: early_summary,
    Answer.NOT_READY: not_ready_summary,
}


def page_of(answer: Answer, messages: Messages = ENGLISH) -> tuple[str, Page, Summary, Verdict]:
    """
    Render the invented run of an answer and parse it.

    Args:
        answer (Answer): Which run.
        messages (Messages): The language. Default: English.

    Returns:
        tuple[str, Page, Summary, Verdict]: The document, its parsed form, and the values it was
            made from.
    """
    summary, verdict = judged(_RUNS[answer]())
    assert verdict.answer is answer
    document = render_html(summary, verdict, messages)
    return document, Page(document), summary, verdict


def tree_of(summary: Summary, messages: Messages = ENGLISH) -> Node:
    """
    Render a summary with its own verdict and read the page as nested elements.

    Args:
        summary (Summary): The summary.
        messages (Messages): The language. Default: English.

    Returns:
        Node: The root of the page.
    """
    return tree(render_html(summary, judge(summary), messages))


answers = pytest.mark.parametrize("answer", list(Answer))
languages = pytest.mark.parametrize("messages", [ENGLISH, PORTUGUESE], ids=["en", "pt-BR"])

# ---------------------------------------------------------------------------
# Structure (RF-02, RF-07)
# ---------------------------------------------------------------------------


@answers
def test_the_page_is_one_ascii_document_that_ends_in_a_newline(answer: Answer) -> None:
    document, _page, _summary, _verdict = page_of(answer)
    assert document.startswith("<!doctype html>")
    assert document.isascii()
    assert document.endswith("</html>\n")


@answers
def test_the_page_carries_the_policy_that_forbids_loading_anything(answer: Answer) -> None:
    _document, page, _summary, _verdict = page_of(answer)
    policies = [
        attrs["content"]
        for tag, attrs in page.elements
        if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"
    ]
    assert policies == [CONTENT_SECURITY_POLICY]


@answers
@languages
def test_the_page_declares_its_language_and_has_a_title(answer: Answer, messages: Messages) -> None:
    _document, page, _summary, _verdict = page_of(answer, messages)
    html = next(attrs for tag, attrs in page.elements if tag == "html")
    assert html["lang"] == {"en": "en", "pt-BR": "pt-BR"}[messages.html.lang]
    document, _page, summary, _verdict = page_of(answer, messages)
    title = messages.html.page_title.format(domain=summary.domain)
    assert summary.domain in title
    assert tree(document).one("title").text == title


@answers
def test_the_page_carries_the_stylesheet(answer: Answer) -> None:
    document, _page, _summary, _verdict = page_of(answer)
    assert tree(document).one("style").text == STYLESHEET


@answers
def test_the_page_is_a_header_a_main_and_a_footer_in_this_order(answer: Answer) -> None:
    document, _page, _summary, _verdict = page_of(answer)
    page = tree(document).one("body").one(css="page")
    assert [(node.tag, node.css) for node in page.kids] == [
        ("header", "top"),
        ("main", ""),
        ("footer", ""),
    ]
    banner, *cards = page.one("main").kids
    tones = {
        Answer.READY: "verdict ready",
        Answer.TOO_EARLY: "verdict early",
        Answer.NOT_READY: "verdict",
    }
    assert (banner.tag, banner.css) == ("section", tones[answer])
    assert [(node.tag, node.css) for node in cards] == [("section", "card")] * 4 + [("div", "cols")]


@answers
@languages
def test_every_labelled_element_is_named_by_one_heading_on_the_page(
    answer: Answer, messages: Messages
) -> None:
    document, _page, _summary, _verdict = page_of(answer, messages)
    root = tree(document)
    ids = [node.attrs["id"] for node in root.walk() if "id" in node.attrs]
    assert len(ids) == len(set(ids))
    labelled = [node for node in root.walk() if "aria-labelledby" in node.attrs]
    for node in labelled:
        (heading,) = [n for n in root.walk() if n.attrs.get("id") == node.attrs["aria-labelledby"]]
        assert heading.tag in {"h1", "h2", "h3"} and heading.text
        # A section is named by its own heading; a list, by the one just before it.
        assert heading in node.walk() or node.tag == "ul"
    sections = root.every("section")
    assert sections and all("aria-labelledby" in node.attrs for node in sections)
    meters = root.every(css="meters")
    assert [node.attrs["aria-labelledby"] for node in meters] == ["grp-data", "grp-problem"]


def test_the_header_says_the_tool_the_domain_the_period_and_the_reports() -> None:
    period = dataclasses.replace(make_period(ready_summary().days[0].day, 29), days_with_reports=24)
    summary = dataclasses.replace(ready_summary(), period=period, reports=41, reporters=3)
    header = tree_of(summary).one("header")
    assert header.one(css="brand").text == "MailVigil"
    assert header.one(css="meta").text == (
        "example.com \u00b7 2026-09-01 to 2026-09-29 (24 of 29 days have a report) "
        "\u00b7 41 from 3 reporters"
    )


def test_the_header_of_a_run_with_no_period_says_so() -> None:
    header = tree_of(Summary(domain="example.com")).one("header")
    assert header.one(css="meta").text == (
        "example.com \u00b7 no reports \u00b7 0 from 0 reporters"
    )


def test_no_days_section_without_a_period() -> None:
    root = tree_of(dataclasses.replace(not_ready_summary(), period=None))
    titles = [node.text for node in root.every("h2")]
    assert ENGLISH.html.days_title not in titles
    assert ENGLISH.html.mix_title.of(1222) in titles
    # The messages were counted and some fail, so the answer is not that nothing was kept.
    assert root.one("h1").text == "NOT READY for p=reject"
    assert ENGLISH.verdict.no_report_kept not in root.texts


@answers
def test_the_only_h1_is_the_answer(answer: Answer) -> None:
    _document, page, _summary, verdict = page_of(answer)
    phrase = answer_phrase(verdict, ENGLISH)
    assert [text for level, text in page.headings if level == 1] == [
        phrase[:1].upper() + phrase[1:]
    ]


@answers
def test_the_headings_never_skip_a_level(answer: Answer) -> None:
    _document, page, _summary, _verdict = page_of(answer)
    levels = [level for level, _text in page.headings]
    assert levels[0] == 1
    assert all(after <= before + 1 for before, after in itertools.pairwise(levels))


@answers
def test_the_sections_come_in_the_order_of_the_design(answer: Answer) -> None:
    _document, page, summary, _verdict = page_of(answer)
    html, text = ENGLISH.html, ENGLISH.summary
    expected = [
        html.rules_title,
        html.mix_title.of(summary.totals.total),
        html.days_title,
        text.senders_title,
        html.failing_heading,
    ]
    sections = [title for level, title in page.headings if level == 2]
    assert sections[: len(expected)] == expected


@answers
def test_every_table_header_says_what_it_heads(answer: Answer) -> None:
    _document, page, _summary, _verdict = page_of(answer)
    headers = [attrs for tag, attrs in page.elements if tag == "th"]
    assert headers
    assert all(attrs.get("scope") in {"col", "row"} for attrs in headers)


@answers
def test_every_svg_is_named_or_marked_decorative(answer: Answer) -> None:
    _document, page, _summary, _verdict = page_of(answer)
    drawings = [attrs for tag, attrs in page.elements if tag == "svg"]
    assert drawings
    for attrs in drawings:
        decorative = attrs.get("aria-hidden") == "true"
        named = attrs.get("role") == "img" and bool(attrs.get("aria-label"))
        assert decorative or named


@answers
def test_the_symbol_in_the_header_is_the_one_of_the_svg_file(answer: Answer) -> None:
    # The page draws the path of the logo file, so the tool has one symbol.
    _document, page, _summary, _verdict = page_of(answer)
    marks = [attrs for tag, attrs in page.elements if tag == "path" and "fill-rule" in attrs]
    assert len(marks) == 1
    assert marks[0]["fill-rule"] == "evenodd"
    found = re.search(r' d="([^"]+)"', _SYMBOL_FILE.read_text(encoding="utf-8"))
    assert found is not None
    assert marks[0]["d"] == found.group(1)
    assert marks[0]["fill"] == "currentColor"
    document, _page, _summary, _verdict = page_of(answer)
    (symbol,) = tree(document).one(css="brand").every("svg")
    assert symbol.attrs["viewbox"] == "0 0 64 64"
    assert symbol.attrs["width"] == symbol.attrs["height"] == "28"


def test_the_readme_icon_draws_the_path_of_the_svg_file() -> None:
    # The README title shows the icon: the same drawing, in white on a square of the brand colour.
    logo = re.search(r' d="([^"]+)"', _SYMBOL_FILE.read_text(encoding="utf-8"))
    icon = re.search(r'fill-rule="evenodd" d="([^"]+)"', _README_ICON.read_text(encoding="utf-8"))
    assert logo is not None
    assert icon is not None
    assert icon.group(1) == logo.group(1)


@answers
def test_the_scrolling_boxes_can_be_reached_from_the_keyboard(answer: Answer) -> None:
    _document, page, _summary, _verdict = page_of(answer)
    boxes = page.with_class("scroll")
    assert boxes
    assert all(box.get("tabindex") == "0" and box.get("role") == "region" for box in boxes)
    assert [box.get("aria-label") for box in boxes] == ["Messages per day", "Senders table"]


def test_the_five_rules_are_in_two_groups() -> None:
    document, _page, _summary, _verdict = page_of(Answer.NOT_READY)
    rules = tree(document).section("The five rules behind the answer")
    _title, *parts = rules.kids
    assert [(part.tag, part.css) for part in parts] == [
        ("h3", "grp"),
        ("ul", "meters"),
        ("h3", "grp"),
        ("ul", "meters"),
        ("div", "tickkey"),
    ]
    assert [part.text for part in parts if part.tag == "h3"] == [
        "Is there enough evidence?",
        "Is anything wrong?",
    ]
    # The first text of a name is the one on screen; the pause after it is for a screen reader.
    named = [
        [node.texts[0] for node in part.every(css="rname")] for part in parts if part.tag == "ul"
    ]
    assert named == [
        ["period covered", "days with a report", "messages seen"],
        ["recognized failures", "unrecognized failures"],
    ]
    # The key shows the mark it names.
    assert [node.tag for node in parts[-1].kids] == ["i", "span"]
    assert parts[-1].text == "The dark mark is the limit of each rule."


def test_the_footer_names_the_version() -> None:
    _document, page, _summary, _verdict = page_of(Answer.READY)
    assert ENGLISH.html.footer.format(version=__version__) in page.texts


# ---------------------------------------------------------------------------
# What each answer shows (RF-02, RF-05)
# ---------------------------------------------------------------------------

_MARKS = {
    Answer.READY: "M5 12.5l4.5 4.5L19 7.5",
    Answer.NOT_READY: "M6 6l12 12M18 6L6 18",
    Answer.TOO_EARLY: "M12 6.5V12l3.5 2",
}

_BANNERS = {
    Answer.READY: ["Ready for p=reject?", "READY for p=reject", "every rule passes."],
    Answer.TOO_EARLY: [
        "Ready for p=reject?",
        "TOO EARLY to say",
        "not enough reports to tell yet.",
        "Next: keep collecting reports until the rules marked 'fail (too early)' pass.",
    ],
    Answer.NOT_READY: [
        "Ready for p=reject?",
        "NOT READY for p=reject",
        "a recognized sender fails DMARC.",
        "Next: make Example Mail sign with your domain (DKIM) or add its servers to SPF, then "
        "collect another period.",
    ],
}


@answers
def test_the_banner_says_the_answer_why_and_what_to_do_next(answer: Answer) -> None:
    document, _page, _summary, _verdict = page_of(answer)
    banner = tree(document).one(css="verdict")
    mark, body, _policy = banner.kids
    assert [node.text for node in body.kids] == _BANNERS[answer]
    css = ["eyebrow", "", "why", "next"]
    assert [node.css for node in body.kids] == css[: len(body.kids)]
    assert [node.text for node in body.every("strong")] == ["Next:"] * (len(body.kids) - 3)
    assert mark.css == "vmark"
    icon = mark.one("svg")
    assert icon.one("path").attrs["d"] == _MARKS[answer]
    assert icon.attrs["stroke"] == "currentColor"


@pytest.mark.parametrize(
    ("messages", "phrase"),
    [
        (ENGLISH, "Already at p=reject: NO PROBLEM SEEN"),
        (PORTUGUESE, "J\u00e1 em p=reject: NENHUM PROBLEMA VISTO"),
    ],
    ids=["en", "pt-BR"],
)
def test_the_answer_starts_with_a_capital_and_keeps_the_rest(
    messages: Messages, phrase: str
) -> None:
    policy = PolicyPublished(domain="example.com", p="reject")
    summary = dataclasses.replace(ready_summary(), policy=policy)
    assert tree_of(summary, messages).one("h1").text == phrase


def test_a_run_with_no_report_kept_says_so_under_the_reason() -> None:
    body = tree_of(Summary(domain="example.com")).one(css="vbody")
    assert [(node.css, node.text) for node in body.kids[2:]] == [
        ("why", "not enough reports to tell yet."),
        ("why", "no report was kept for this domain"),
        ("next", _BANNERS[Answer.TOO_EARLY][3]),
    ]


def test_a_run_with_one_day_and_no_message_does_not_say_no_report_was_kept() -> None:
    summary = dataclasses.replace(
        early_summary(),
        period=dataclasses.replace(
            make_period(early_summary().days[0].day, 1), days_with_reports=0
        ),
        totals=Counts(),
    )
    verdict = judge(summary)
    assert verdict.answer is Answer.TOO_EARLY
    assert [rule.measured for rule in verdict.rules[:3]] == [1, 0, 0]
    page = Page(render_html(summary, verdict))
    assert ENGLISH.verdict.no_report_kept not in page.texts


def test_the_next_step_points_at_the_sources_below_on_the_page() -> None:
    summary = dataclasses.replace(
        not_ready_summary(),
        totals=Counts(ok=1000, failing=200),
        failing=(FailingSource(Outcome.UNKNOWN, "203.0.113.7", 200),),
    )
    following = tree_of(summary).one(css="next").text
    assert following.startswith("Next: look at the sources below and add")


def test_a_ready_page_has_no_deciding_rule_and_no_failing_sources() -> None:
    _document, page, _summary, verdict = page_of(Answer.READY)
    assert verdict.deciding is None
    assert page.with_class("next") == []
    assert page.with_class("meter") and not page.with_class("fail")
    assert page.with_class("fails") == []
    assert ENGLISH.summary.no_failures in page.texts


def test_a_ready_page_with_a_source_still_failing_says_so() -> None:
    summary = ready_summary()
    ok = Counts(ok=1200, dkim_only=13, failing=5)
    summary = Summary(
        **{
            **vars_of(summary),
            "totals": ok,
            "senders": (SenderRow(Outcome.UNKNOWN, source_ip="198.51.100.9", counts=ok),),
            "failing": (FailingSource(Outcome.UNKNOWN, "198.51.100.9", 5),),
        }
    )
    verdict = judge(summary)
    assert verdict.answer is Answer.READY
    card = tree(render_html(summary, verdict)).section("Failing sources")
    assert [(node.tag, node.text) for node in card.kids[1:]] == [
        ("p", "Still failing from unrecognized sources, under the limit:"),
        ("h3", "Unrecognized sources that fail"),
        ("ul", "198.51.100.95 messages  dkim: none, spf: none"),
    ]


def test_a_not_ready_page_does_not_say_still_failing() -> None:
    _document, page, _summary, _verdict = page_of(Answer.NOT_READY)
    assert ENGLISH.verdict.still_failing not in page.texts


@pytest.mark.parametrize(
    ("source", "title"),
    [
        (
            FailingSource(Outcome.KNOWN, "192.0.2.10", 10, service="Example Mail"),
            "Recognized senders that fail",
        ),
        (FailingSource(Outcome.UNKNOWN, "203.0.113.7", 200), "Unrecognized sources that fail"),
    ],
    ids=["recognized", "unrecognized"],
)
def test_a_page_with_one_kind_of_failing_source_has_only_its_group(
    source: FailingSource, title: str
) -> None:
    summary = dataclasses.replace(not_ready_summary(), failing=(source,))
    card = tree_of(summary).section("Failing sources")
    assert [node.text for node in card.every("h3")] == [title]
    assert len(card.every(css="fails")) == 1
    assert ENGLISH.summary.no_failures not in card.texts


def vars_of(summary: Summary) -> dict[str, object]:
    """
    Read the fields of a summary, to build a changed copy of it.

    Args:
        summary (Summary): The summary.

    Returns:
        dict[str, object]: Field name to value.
    """
    return {name: getattr(summary, name) for name in summary.__dataclass_fields__}


def test_a_too_early_page_says_what_is_missing() -> None:
    _document, page, _summary, verdict = page_of(Answer.TOO_EARLY)
    missing = [rule for rule in verdict.rules if not rule.passed]
    assert missing
    assert page.with_class("next")
    assert len(page.with_class("fail")) == len(missing)
    assert ENGLISH.verdict.need_days.of(missing[0].missing) in page.text


def sources_of(root: Node) -> list[tuple[str, list[list[str]]]]:
    """
    Read the failing sources of a page, group by group.

    Args:
        root (Node): The page.

    Returns:
        list[tuple[str, list[list[str]]]]: The title of each group and, for each item, the texts of
            its name, of its chip (when it has one) and of its detail.
    """
    card = root.section("Failing sources")
    titles = [node.text for node in card.every("h3")]
    groups = [
        [[n.text for n in item.walk() if n.tag in {"strong", "span", "p"}] for item in group.kids]
        for group in card.every(css="fails")
    ]
    return list(zip(titles, groups, strict=True))


_DOT = "\u00b7"


def test_a_not_ready_page_lists_the_failing_sources_recognized_first() -> None:
    """Each kind of source: who it is, where, how many messages and what failed."""
    summary = dataclasses.replace(
        not_ready_summary(),
        failing=(
            FailingSource(
                Outcome.KNOWN,
                "192.0.2.10",
                10,
                service="Example Mail",
                selectors=("s1",),
                dkim=("fail", "none"),
                spf=("softfail", "neutral"),
                override_reasons=("forwarded", "other"),
            ),
            FailingSource(Outcome.KNOWN, "", 4, service="Example News"),
            FailingSource(Outcome.FOREIGN_DOMAIN, "198.51.100.1", 3, selectors=("s1", "s2")),
            FailingSource(Outcome.FAILING_SIGNATURE, "", 2),
            FailingSource(Outcome.UNKNOWN, "203.0.113.7", 1, spf_domains=("a.example.com",)),
        ),
    )
    assert sources_of(tree_of(summary)) == [
        (
            "Recognized senders that fail",
            [
                [
                    "Example Mail",
                    f"192.0.2.10 {_DOT} 10 messages  dkim: fail/none, spf: softfail/neutral; "
                    "forwarded, other",
                ],
                ["Example News", f"no address {_DOT} 4 messages  dkim: none, spf: none"],
            ],
        ),
        (
            "Unrecognized sources that fail",
            [
                [
                    "198.51.100.1",
                    "foreign domain (selectors s1, s2)",
                    "3 messages  dkim: none, spf: none",
                ],
                ["no address", "failing signature", "2 messages  dkim: none, spf: none"],
                [
                    "203.0.113.7",
                    "1 message  dkim: none, spf: none; SPF domain a.example.com",
                ],
            ],
        ),
    ]


def test_a_portuguese_page_names_a_missing_address_in_portuguese() -> None:
    summary = dataclasses.replace(
        not_ready_summary(),
        senders=(SenderRow(Outcome.UNKNOWN, source_ip="", counts=Counts(ok=1)),),
        failing=(FailingSource(Outcome.UNKNOWN, "", 2),),
    )
    root = tree_of(summary, PORTUGUESE)
    missing = "sem endere\u00e7o"
    assert root.section(PORTUGUESE.summary.senders_title).one("tbody").one("th").texts[0] == missing
    assert root.one(css="fails").one("strong").text == missing


@pytest.mark.parametrize("extra", [0, 1, 2])
def test_a_group_lists_ten_sources_and_counts_the_others(extra: int) -> None:
    """The line counts the sources left out and their messages, all different here."""
    sources = tuple(
        FailingSource(Outcome.UNKNOWN, f"198.51.100.{n}", 100 - n) for n in range(1, 11 + extra)
    )
    ((_title, items),) = sources_of(
        tree_of(dataclasses.replace(not_ready_summary(), failing=sources))
    )
    assert [item[0] for item in items[:10]] == [f"198.51.100.{n}" for n in range(1, 11)]
    assert (
        items[10:]
        == [
            [],
            [["... and 1 other source: 89 failing messages"]],
            [["... and 2 other sources: 177 failing messages"]],
        ][extra]
    )


def test_the_policy_box_shows_each_policy_beside_its_name() -> None:
    policy = PolicyPublished(domain="example.com", p="none", sp="quarantine", np="reject", pct=50)
    box = tree_of(dataclasses.replace(ready_summary(), policy=policy)).one(css="policy")
    assert [[node.text for node in pair.kids] for pair in box.kids] == [
        ["p", "none"],
        ["sp", "quarantine"],
        ["np", "reject"],
        ["pct", "50"],
    ]


def test_the_policy_box_shows_the_subdomain_policies_only_when_present() -> None:
    _document, ready, _summary, _verdict = page_of(Answer.READY)
    _document, bad, _summary, _verdict = page_of(Answer.NOT_READY)
    assert ready.terms == ["p", "pct"]
    assert bad.terms == ["p", "sp", "np", "pct"]


def test_no_policy_box_when_the_reports_gave_no_policy() -> None:
    summary = ready_summary()
    summary = Summary(**{**vars_of(summary), "policy": None})
    page = Page(render_html(summary, judge(summary)))
    assert page.with_class("policy") == []


def test_every_note_of_the_verdict_is_on_the_page() -> None:
    _document, page, _summary, verdict = page_of(Answer.NOT_READY)
    assert len(verdict.notes) >= 3
    for note in verdict.notes:
        assert note_sentence(note, ENGLISH) in page.texts
    assert ENGLISH.verdict.notes_title in [text for _level, text in page.headings]


def test_the_reliance_note_on_the_page_names_the_answer_as_the_title_does() -> None:
    """Under ``p=reject`` the page says "BLOCKING REAL MAIL", as the text does (spec 011)."""
    summary = ready_summary()
    note = Note(NoteKind.REPORTER_RELIANCE, (1500, 2000, 2, 5), ("big.example.net", "not_ready"))
    for enforcing, words in (
        ("none", "NOT READY for p=reject"),
        ("quarantine", "NOT READY for p=reject"),
        ("reject", "BLOCKING REAL MAIL"),
    ):
        verdict = dataclasses.replace(judge(summary), enforcing=enforcing, notes=(note,))

        page = Page(render_html(summary, verdict))

        sentence = note_sentence(note, ENGLISH, enforcing == "reject")
        assert sentence in page.texts
        assert f"would be {words}." in sentence


def test_there_is_no_notes_block_without_notes() -> None:
    summary = ready_summary()
    summary = Summary(**{**vars_of(summary), "totals": Counts(ok=1218)})
    verdict = judge(summary)
    assert verdict.notes == ()
    page = Page(render_html(summary, verdict))
    assert ENGLISH.verdict.notes_title not in [text for _level, text in page.headings]


def test_what_was_left_out_appears_only_when_something_was() -> None:
    _document, early, _summary, _verdict = page_of(Answer.TOO_EARLY)
    _document, ready, _summary, _verdict = page_of(Answer.READY)
    title = ENGLISH.summary.left_out_title
    assert title in [text for _level, text in early.headings]
    assert title not in [text for _level, text in ready.headings]
    document, _page, _summary, _verdict = page_of(Answer.TOO_EARLY)
    card = tree(document).section(title)
    assert card.css == "card quiet"
    assert [item.text for item in card.one("ul").kids] == [
        "1 file skipped",
        "2 duplicates",
        "1 report of another domain",
    ]


def test_the_notes_come_before_what_was_left_out_beside_the_sources() -> None:
    document, _page, _summary, _verdict = page_of(Answer.TOO_EARLY)
    sources, side = tree(document).one(css="cols").kids
    assert sources.one("h2").text == "Failing sources"
    assert (side.tag, side.css) == ("div", "stackcol")
    assert [node.text for node in side.every("h2")] == ["Notes", "Left out of these numbers"]


def test_the_side_column_is_there_for_notes_alone_and_not_for_nothing() -> None:
    document, _page, _summary, _verdict = page_of(Answer.READY)
    _sources, side = tree(document).one(css="cols").kids
    assert [node.tag for node in side.kids] == ["section"]
    bare = dataclasses.replace(ready_summary(), totals=Counts(ok=1218))
    (only,) = tree_of(bare).one(css="cols").kids
    assert only.one("h2").text == "Failing sources"


def test_the_page_shows_no_path_and_no_file_name() -> None:
    document, _page, _summary, _verdict = page_of(Answer.TOO_EARLY)
    assert "notes.txt" not in document


def test_the_senders_table_has_a_row_per_sender_and_a_total() -> None:
    """Every figure under its own heading: the counts of each row are all different."""
    rows = (
        SenderRow(
            Outcome.KNOWN,
            service="Example Mail",
            counts=Counts(ok=700, dkim_only=50, spf_only=30, failing=2),
        ),
        SenderRow(Outcome.UNKNOWN, source_ip="203.0.113.7", counts=Counts(ok=11, spf_only=7)),
        SenderRow(Outcome.FOREIGN_DOMAIN, source_ip="198.51.100.1", counts=Counts(dkim_only=5)),
        SenderRow(Outcome.FAILING_SIGNATURE, source_ip="", counts=Counts(failing=1)),
    )
    totals = Counts(ok=711, dkim_only=55, spf_only=37, failing=3)
    summary = dataclasses.replace(not_ready_summary(), senders=rows, totals=totals)
    table = tree_of(summary).section("Senders").one("table")
    assert [node.tag for node in table.kids] == ["thead", "tbody", "tfoot"]
    assert table.rows() == [
        ["sender", "ok", "fragile", "failing", "total"],
        ["Example Mailfailing", "700", "80", "2", "782"],
        ["203.0.113.7unrecognized", "11", "7", "0", "18"],
        ["198.51.100.1foreign domain", "0", "5", "0", "5"],
        ["no addressfailing signaturefailing", "0", "0", "1", "1"],
        ["Total", "711", "92", "3", "806"],
    ]
    chips = [
        [(chip.css, chip.text) for chip in row.every("span")]
        for row in table.one("tbody").every("th")
    ]
    assert chips == [
        [("chip bad", "failing")],
        [("chip", "unrecognized")],
        [("chip", "foreign domain")],
        [("chip", "failing signature"), ("chip bad", "failing")],
    ]


def test_a_run_with_no_sender_says_so_instead_of_a_table() -> None:
    card = tree_of(Summary(domain="example.com")).section("Senders")
    assert [(node.tag, node.text) for node in card.kids[1:]] == [("p", "no messages counted")]


# ---------------------------------------------------------------------------
# How much of a third party's text is shown (RNF-03)
# ---------------------------------------------------------------------------


def _with_source(**fields: object) -> Callable[[str], Summary]:
    """
    Make a run whose one failing source carries a text.

    Args:
        **fields (object): The fields of the source; ``VALUE`` in one is replaced by the text.

    Returns:
        Callable[[str], Summary]: The run, given the text.
    """

    def build(value: str) -> Summary:
        """Put the text in the fields that ask for it."""
        filled = {
            name: value if field == _VALUE else ((value,) if field == (_VALUE,) else field)
            for name, field in fields.items()
        }
        source = FailingSource(**filled)  # type: ignore[arg-type]  # the caller names the fields
        return dataclasses.replace(not_ready_summary(), failing=(source,))

    return build


def _with_policy(**fields: str) -> Callable[[str], Summary]:
    """Make a run whose published policy has a text in one tag."""

    def build(value: str) -> Summary:
        """Put the text in the tag."""
        tags = {"p": "none", **dict.fromkeys(fields, value)}
        policy = PolicyPublished(domain="example.com", **tags)
        return dataclasses.replace(ready_summary(), policy=policy)

    return build


def _with_sender(outcome: Outcome, field: str) -> Callable[[str], Summary]:
    """Make a run whose one sender has a text as its service or its address."""

    def build(value: str) -> Summary:
        """Put the text in the field."""
        row = SenderRow(outcome, **{field: value}, counts=Counts(ok=9))  # type: ignore[arg-type]  # same
        return dataclasses.replace(ready_summary(), senders=(row,))

    return build


def _domain(value: str) -> Summary:
    """Make a run of a domain."""
    return dataclasses.replace(ready_summary(), domain=value)


def _policy_tag(name: str) -> Callable[[Node], str]:
    """Read the value the policy box shows for a tag."""

    def read(root: Node) -> str:
        """Find the pair of the tag."""
        pairs = {pair.kids[0].text: pair.kids[1].text for pair in root.one(css="policy").kids}
        return pairs[name]

    return read


def _sender_name(root: Node) -> str:
    """Read the name of the one sender, without its chips."""
    return root.section("Senders").one("tbody").one("th").texts[0]


def _between(before: str, after: str) -> Callable[[Node], str]:
    """Read what the detail of the one failing source says between two pieces."""

    def read(root: Node) -> str:
        """Cut the detail."""
        detail = root.one(css="fwhy").text
        start = detail.index(before) + len(before)
        return detail[start : detail.index(after, start) if after else len(detail)]

    return read


def _source_name(root: Node) -> str:
    """Read the name of the one failing source."""
    return root.one(css="fhead").one("strong").text


def _source_selectors(root: Node) -> str:
    """Read the selectors in the chip of the one failing source."""
    chip = root.one(css="fhead").one(css="chip").text
    return chip.removeprefix("foreign domain (selector ").removesuffix(")")


_VALUE = "VALUE"
_PLAIN = {"outcome": Outcome.UNKNOWN, "source_ip": "203.0.113.7", "messages": 3}
_NAMED = {"outcome": Outcome.KNOWN, "source_ip": "192.0.2.10", "messages": 3, "service": "S"}

# Every place that shows a third party's text: the most characters it takes, a run with a text in
# it, and where the page shows it.
_CUTS = [
    pytest.param(253, _domain, lambda root: root.one(css="meta").text.split(" ")[0], id="domain"),
    pytest.param(
        253,
        _domain,
        lambda root: root.one("title").text.removeprefix("DMARC report for "),
        id="domain in the title",
    ),
    pytest.param(30, _with_policy(p=_VALUE), _policy_tag("p"), id="p"),
    pytest.param(30, _with_policy(sp=_VALUE), _policy_tag("sp"), id="sp"),
    pytest.param(30, _with_policy(np=_VALUE), _policy_tag("np"), id="np"),
    pytest.param(60, _with_sender(Outcome.KNOWN, "service"), _sender_name, id="sender service"),
    pytest.param(45, _with_sender(Outcome.UNKNOWN, "source_ip"), _sender_name, id="sender address"),
    pytest.param(60, _with_source(**{**_NAMED, "service": _VALUE}), _source_name, id="service"),
    pytest.param(
        45,
        _with_source(**{**_NAMED, "source_ip": _VALUE}),
        _between("", f" {_DOT} "),
        id="address of a service",
    ),
    pytest.param(45, _with_source(**{**_PLAIN, "source_ip": _VALUE}), _source_name, id="address"),
    pytest.param(
        60, _with_source(**_PLAIN, dkim=(_VALUE,)), _between("dkim: ", ", spf: "), id="dkim"
    ),
    pytest.param(60, _with_source(**_PLAIN, spf=(_VALUE,)), _between("spf: ", ""), id="spf"),
    pytest.param(
        60,
        _with_source(**_PLAIN, override_reasons=(_VALUE,)),
        _between("; ", ""),
        id="override reasons",
    ),
    pytest.param(
        60,
        _with_source(**_PLAIN, spf_domains=(_VALUE,)),
        _between("; SPF domain ", ""),
        id="spf domain",
    ),
    pytest.param(
        60,
        _with_source(**{**_PLAIN, "outcome": Outcome.FOREIGN_DOMAIN}, selectors=(_VALUE,)),
        _source_selectors,
        id="selector",
    ),
]


@pytest.mark.parametrize(("width", "build", "shown"), _CUTS)
def test_a_text_of_a_third_party_is_shown_up_to_its_width_and_cut_past_it(
    width: int, build: Callable[[str], Summary], shown: Callable[[Node], str]
) -> None:
    whole = "x" * width
    assert shown(tree_of(build(whole))) == whole
    assert shown(tree_of(build(whole + "x"))) == "x" * (width - 3) + "..."


@pytest.mark.parametrize(("width", "build", "shown"), _CUTS)
def test_a_text_of_a_third_party_is_cleaned_before_it_is_shown(
    width: int, build: Callable[[str], Summary], shown: Callable[[Node], str]
) -> None:
    """Control and bidirectional characters take no room; markup is only text."""
    dirty = "\x00\x1b\u202e\u2066" + "a<b>&\x07" + "x" * (width - 5)
    assert shown(tree_of(build(dirty))) == "a<b>&" + "x" * (width - 5)


# ---------------------------------------------------------------------------
# Parity with the text format (RF-02)
# ---------------------------------------------------------------------------


@answers
def test_the_answer_the_reason_and_the_next_step_are_the_ones_of_the_text(answer: Answer) -> None:
    _document, page, _summary, verdict = page_of(answer)
    text = render_verdict(verdict)
    sentence = reason_sentence(verdict, ENGLISH)
    assert sentence in page.texts
    assert " ".join(sentence.split()) in " ".join(text.split())
    following = next_sentence(verdict, ENGLISH, on_page=True)
    if following:
        assert following in page.texts


@answers
def test_the_five_figures_are_the_ones_of_the_text(answer: Answer) -> None:
    _document, page, _summary, verdict = page_of(answer)
    text = render_verdict(verdict)
    for rule in verdict.rules:
        figure = measured_text(rule, ENGLISH)
        assert figure in page.text
        assert figure in text
        assert ENGLISH.verdict.rule_names[rule.id] in page.texts


@answers
def test_the_senders_and_the_failing_sources_are_the_ones_of_the_summary(answer: Answer) -> None:
    _document, page, summary, _verdict = page_of(answer)
    text = render_summary(summary, None)
    for row in summary.senders:
        label = row.service or row.source_ip
        assert label in text
        assert label in page.text
    for source in summary.failing:
        assert source.source_ip in text
        assert source.source_ip in page.text


def test_the_texts_of_the_sections_are_read_from_the_catalog() -> None:
    _document, page, summary, _verdict = page_of(Answer.NOT_READY)
    titles = [text for level, text in page.headings if level == 2]
    assert ENGLISH.html.rules_title in titles
    assert ENGLISH.html.mix_title.of(summary.totals.total) in titles
    assert ENGLISH.html.days_title in titles


# ---------------------------------------------------------------------------
# Language and contract (RF-08, RNF-03, RNF-04)
# ---------------------------------------------------------------------------


@answers
def test_portuguese_gives_a_portuguese_ascii_page(answer: Answer) -> None:
    document, page, _summary, verdict = page_of(answer, PORTUGUESE)
    assert document.isascii()
    assert 'lang="pt-BR"' in document
    phrase = answer_phrase(verdict, PORTUGUESE)
    assert phrase[:1].upper() + phrase[1:] in [text for _level, text in page.headings]
    assert PORTUGUESE.html.rules_title in [text for _level, text in page.headings]


@answers
def test_two_runs_give_the_same_page(answer: Answer) -> None:
    summary, verdict = judged(_RUNS[answer]())
    assert render_html(summary, verdict) == render_html(summary, verdict)


def test_english_is_the_default_language() -> None:
    summary, verdict = judged(ready_summary())
    assert render_html(summary, verdict) == render_html(summary, verdict, ENGLISH)
    assert render_html(summary, verdict) != render_html(summary, verdict, PORTUGUESE)


@answers
@languages
def test_every_class_of_the_page_has_a_rule_in_the_stylesheet(
    answer: Answer, messages: Messages
) -> None:
    document, _page, _summary, _verdict = page_of(answer, messages)
    used = {name for node in tree(document).walk() for name in node.css.split()}
    styled = set(re.findall(r"\.([a-z][a-z-]*)", STYLESHEET))
    # ``sub`` classes with no rule of their own would be a misspelt name.
    assert used and used <= styled


def test_a_year_from_a_dozen_senders_stays_under_the_ceiling() -> None:
    first = ready_summary().period.first_day  # type: ignore[union-attr]  # the period of a built summary is never None
    per_day = Counts(ok=300, dkim_only=20, spf_only=10, failing=2)
    year = 365
    totals = Counts(
        ok=per_day.ok * year,
        dkim_only=per_day.dkim_only * year,
        spf_only=per_day.spf_only * year,
        failing=per_day.failing * year,
    )
    senders = tuple(
        SenderRow(Outcome.KNOWN, service=f"Service {number}", counts=Counts(ok=1000 + number))
        for number in range(12)
    )
    summary = Summary(
        domain="example.com",
        reports=year,
        reporters=3,
        period=make_period(first, year),
        totals=totals,
        senders=senders,
        days=make_days(first, year, per_day),
        covered=((first, first + timedelta(days=year - 1)),),
    )
    document = render_html(summary, judge(summary))
    assert len(document) < 200_000


def test_an_unrecognized_source_says_what_kind_it_is_and_which_selectors_are_involved() -> None:
    summary = Summary(
        **{
            **vars_of(not_ready_summary()),
            "failing": (
                FailingSource(Outcome.FOREIGN_DOMAIN, "198.51.100.1", 3, selectors=("s1",)),
                FailingSource(Outcome.FAILING_SIGNATURE, "198.51.100.2", 2),
            ),
        }
    )
    page = Page(render_html(summary, judge(summary)))
    kinds = ENGLISH.common.kinds
    named = ENGLISH.common.selectors_named.of(1, names="s1")
    assert f"{kinds[Outcome.FOREIGN_DOMAIN]} ({named})" in page.texts
    assert kinds[Outcome.FAILING_SIGNATURE] in page.texts


def test_the_policy_list_keeps_its_own_role_and_a_group_names_it() -> None:
    # A ``role`` on the ``dl`` takes its terms out of a list (axe: ``dlitem``, serious).
    _document, page, _summary, _verdict = page_of(Answer.NOT_READY)
    lists = [attrs for tag, attrs in page.elements if tag == "dl"]
    assert lists and all("role" not in attrs and "aria-label" not in attrs for attrs in lists)
    groups = [attrs for tag, attrs in page.elements if attrs.get("role") == "group"]
    assert [attrs.get("aria-label") for attrs in groups] == [ENGLISH.html.policy_label]


def test_an_unrecognized_source_lists_the_spf_domains_that_passed_under_the_owner() -> None:
    summary = Summary(
        **{
            **vars_of(not_ready_summary()),
            "failing": (
                FailingSource(
                    Outcome.UNKNOWN,
                    "198.51.100.1",
                    3,
                    spf_domains=("a.example.com", "<b>.example.com"),
                ),
            ),
        }
    )
    page = Page(render_html(summary, judge(summary)))
    named = ENGLISH.common.spf_domains_named.of(2, names="a.example.com, <b>.example.com")
    assert any(named in found for found in page.texts)
    assert "<b>" not in render_html(summary, judge(summary))


def test_the_spf_domains_of_one_source_are_named_up_to_the_limit_and_the_rest_counted() -> None:
    """A report decides how many domains a source has; the page names ten of them."""
    domains = tuple(f"d{i:02}.example.com" for i in range(15))
    summary = Summary(
        **{
            **vars_of(not_ready_summary()),
            "failing": (FailingSource(Outcome.UNKNOWN, "198.51.100.1", 3, spf_domains=domains),),
        }
    )
    page = Page(render_html(summary, judge(summary)))
    names = ", ".join(domains[:10]) + " " + ENGLISH.summary.skipped_more.format(n=5)
    named = ENGLISH.common.spf_domains_named.of(15, names=names)
    (detail,) = [found for found in page.texts if named in found]
    assert detail.count(".example.com") == 10
