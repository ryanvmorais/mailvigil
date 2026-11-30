"""
Tests of the refusal vocabulary: ``Reason`` and ``ReportRefused``.

Pure value checks: no file, no parser, so no isolation is needed.
"""

from __future__ import annotations

from enum import StrEnum

from mailvigil.reports.errors import Reason, ReportRefused, RunTooLarge


def test_reason_is_a_string_enum_with_exactly_the_published_keys() -> None:
    """The keys are the contract of ``--json``, so every one is pinned, written out here."""
    assert issubclass(Reason, StrEnum)
    assert {member.name: member.value for member in Reason} == {
        "UNSUPPORTED_EXTENSION": "unsupported_extension",
        "UNREADABLE": "unreadable",
        "FILE_TOO_LARGE": "file_too_large",
        "DECOMPRESSED_TOO_LARGE": "decompressed_too_large",
        "NOT_AN_ARCHIVE": "not_an_archive",
        "NO_XML_MEMBER": "no_xml_member",
        "MULTIPLE_XML_MEMBERS": "multiple_xml_members",
        "FORBIDDEN_DECLARATION": "forbidden_declaration",
        "MALFORMED_XML": "malformed_xml",
        "NOT_A_REPORT": "not_a_report",
        "UNSUPPORTED_VERSION": "unsupported_version",
        "INVALID_FIELD": "invalid_field",
        "MESSAGE_TOO_LARGE": "message_too_large",
        "MESSAGE_TOO_COMPLEX": "message_too_complex",
        "NO_REPORT_ATTACHMENT": "no_report_attachment",
        "MALFORMED_MESSAGE": "malformed_message",
        "XML_TOO_COMPLEX": "xml_too_complex",
    }


def test_report_refused_keeps_reason_and_detail() -> None:
    """The exception exposes the machine-readable reason and the English detail."""
    error = ReportRefused(Reason.MALFORMED_XML, "line 3, column 7")

    assert error.reason is Reason.MALFORMED_XML
    assert error.detail == "line 3, column 7"


def test_report_refused_message_is_the_reason_and_the_detail() -> None:
    """``str(error)`` carries both, so an unhandled refusal is still readable in a log."""
    assert str(ReportRefused(Reason.INVALID_FIELD, "count")) == "invalid_field: count"


def test_report_refused_without_a_detail_is_the_reason_alone() -> None:
    """The detail is optional and defaults to empty; the message has no dangling separator."""
    error = ReportRefused(Reason.INVALID_FIELD)

    assert error.detail == ""
    assert str(error) == "invalid_field"


def test_run_too_large_keeps_the_limit_and_says_it() -> None:
    """The caller words the refusal of the run from ``limit``; the message is for a log."""
    error = RunTooLarge(256)

    assert error.limit == 256
    assert str(error) == "more than 256 MB kept in one run"


def test_report_refused_is_an_exception() -> None:
    """It can be raised and caught as an ordinary ``Exception``."""
    assert issubclass(ReportRefused, Exception)
