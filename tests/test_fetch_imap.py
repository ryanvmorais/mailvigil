"""
Tests of the IMAP adapter (spec 009, stage 4: RF-01 to RF-05, RF-10, RNF-01, RNF-02, ADR-2 to
ADR-5).

Isolation: nothing here reaches a network. The pure helpers take plain values; the connection is
tested with ``_BoundedSsl`` replaced by a recorder; the bounds and the commands on the wire run over
a ``socket.socketpair()`` joined to a scripted server in a thread (``imap_peer.py``). Hosts end in
``.invalid``, users and passwords are invented and the password is a canary that must appear in no
output (RNF-06, RNF-02).
"""

from __future__ import annotations

import base64
import binascii
import imaplib
import locale
import re
import socket
import ssl
import threading
import traceback
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from fetch_helpers import TEST_CA_PEM, TEST_CA_SUBJECT, ManualClock
from imap_peer import (
    CANARY,
    Handler,
    ScriptedPeer,
    literal_fetch,
    ok,
    open_mailbox,
    refuse,
)
from mailvigil.fetch import imap
from mailvigil.fetch.errors import DETAIL_LIMIT, FetchReason, FetchRefused
from mailvigil.fetch.imap import (
    ImapMailbox,
    _Bounds,
    _LineTooLong,
    build_context,
    connect,
    encode_folder,
    format_since,
    parse_search,
    parse_sizes,
    parse_validity,
    quote,
)
from mailvigil.fetch.model import (
    LINE_LIMIT,
    LITERAL_OTHER,
    SIZE_BATCH,
    UID_MAX,
    SearchResult,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# A deadline far enough that no test reaches it by accident.
_FAR = 1_000_000.0


@pytest.fixture
def peers() -> Iterator[Callable[..., ScriptedPeer]]:
    """
    Hand out scripted servers and close every one at the end of the test.

    Yields:
        Callable[..., ScriptedPeer]: Builds a peer from a handler and an optional greeting.
    """
    made: list[ScriptedPeer] = []

    def make(handler: Handler | None = None, **options: Any) -> ScriptedPeer:
        peer = ScriptedPeer(handler, **options)
        made.append(peer)
        return peer

    yield make
    for peer in made:
        peer.close()


def _script(*rules: tuple[bytes, bytes | Callable[[bytes, ScriptedPeer], bytes | None]]) -> Handler:
    """
    Build a handler that answers by what the command line contains.

    Args:
        *rules (tuple): Pairs of a fragment of a command and its answer: untagged lines, which get
            the tagged ``OK`` after them, or a function of the tag and the peer returning the whole
            answer (``None`` for silence). The first fragment found wins; a command no rule matches
            gets a plain ``OK``.

    Returns:
        Handler: The handler.
    """

    def handler(tag: bytes, line: bytes, peer: ScriptedPeer) -> bytes | None:
        for needle, reply in rules:
            if needle in line:
                return reply(tag, peer) if callable(reply) else ok(tag, reply)
        return ok(tag)

    return handler


def _refused(call: Callable[[], object]) -> FetchRefused:
    """
    Run a call that must be refused.

    Args:
        call (Callable[[], object]): The call.

    Returns:
        FetchRefused: What it raised.
    """
    with pytest.raises(FetchRefused) as caught:
        call()
    return caught.value


def _all_words(peer: ScriptedPeer) -> bytes:
    """
    Join everything the client sent after the login.

    Args:
        peer (ScriptedPeer): The scripted server, already closed.

    Returns:
        bytes: Every command line after the ``LOGIN`` one.
    """
    lines = peer.commands()
    start = next(i for i, line in enumerate(lines) if line.startswith(b"LOGIN"))
    return b"\n".join(lines[start + 1 :])


# ---------------------------------------------------------------------------
# Folder names and quoting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "encoded"),
    [
        ("INBOX", "INBOX"),
        ("Sent Items", "Sent Items"),
        ("Entwürfe", "Entw&APw-rfe"),  # the RFC's own example
        ("~peter/mail/台北/日本語", "~peter/mail/&U,BTFw-/&ZeVnLIqe-"),  # RFC 3501, 5.1.3
        ("A&B", "A&-B"),
        ("&", "&-"),
        ("é&B", "&AOk-&-B"),  # a "&" is never part of a run, on either side of it
        ("&é", "&-&AOk-"),
        ("é&&é", "&AOk-&-&-&AOk-"),
        ("ñáé", "&APEA4QDp-"),  # one run of three characters
        ("😀", "&2D3eAA-"),  # outside the BMP: a surrogate pair
        ("台北", "&U,BTFw-"),  # a "/" of the base64 becomes ","
        ("a é b é", "a &AOk- b &AOk-"),  # two runs
        (" %'~", " %'~"),  # the ends of the printable ranges around "&" go as they are
    ],
)
def test_encode_folder_is_modified_utf7(name: str, encoded: str) -> None:
    assert encode_folder(name) == encoded


@pytest.mark.parametrize("name", ["a\nb", "a\rb", "a\x00b", "a\tb", "a\x1fb", "\x7f", "caf\x1bé"])
def test_encode_folder_refuses_a_control_character(name: str) -> None:
    assert _refused(lambda: encode_folder(name)).reason is FetchReason.FOLDER_NOT_FOUND


def test_encode_folder_refuses_a_lone_surrogate() -> None:
    assert _refused(lambda: encode_folder("a\ud800b")).reason is FetchReason.FOLDER_NOT_FOUND


def test_quote_escapes_backslash_and_double_quote() -> None:
    assert quote('a"b\\c') == '"a\\"b\\\\c"'
    assert quote("plain") == '"plain"'


# ---------------------------------------------------------------------------
# The SINCE date
# ---------------------------------------------------------------------------


class _NoStrftime(date):
    """A date whose ``strftime`` fails, as a locale-dependent month name would."""

    def strftime(self, format: str) -> str:
        raise AssertionError("the SINCE date must not depend on the locale")


@pytest.mark.parametrize(
    ("day", "text"),
    [
        (date(2026, 10, 28), "28-Oct-2026"),
        (date(2026, 1, 5), "05-Jan-2026"),
        (date(2026, 12, 31), "31-Dec-2026"),
        (date(999, 3, 1), "01-Mar-0999"),
    ],
)
def test_format_since_is_dd_mon_yyyy_in_english(day: date, text: str) -> None:
    assert format_since(day) == text


def test_format_since_names_every_month_in_english() -> None:
    """Written out here, not read from the module: a wrong name there must fail here."""
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    assert [format_since(date(2026, month, 9)) for month in range(1, 13)] == [
        f"09-{name}-2026" for name in names
    ]


def test_format_since_never_calls_strftime() -> None:
    assert format_since(_NoStrftime(2026, 2, 3)) == "03-Feb-2026"


def test_format_since_ignores_the_locale() -> None:
    old = locale.setlocale(locale.LC_TIME)
    for name in ("pt_BR.UTF-8", "pt_BR", "Portuguese_Brazil.1252", "de_DE.UTF-8"):
        try:
            locale.setlocale(locale.LC_TIME, name)
        except locale.Error:
            continue
        try:
            # May is "mai" in Portuguese and "Mai" in German; February is "Feb" in German too.
            assert date(2026, 5, 3).strftime("%b") != "May"
            assert format_since(date(2026, 5, 3)) == "03-May-2026"
        finally:
            locale.setlocale(locale.LC_TIME, old)
        return
    pytest.skip("no non-English locale is installed")


# ---------------------------------------------------------------------------
# The parsers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "uids", "dropped"),
    [
        ([b"1 5 3"], (1, 3, 5), 0),
        ([b"4294967295"], (UID_MAX,), 0),
        ([b"7", b"2 9"], (2, 7, 9), 0),  # several lines are one answer
        ([b""], (), 0),
        ([None], (), 0),
        (None, (), 0),
        ([b"2 2"], (2, 2), 0),  # a repeated UID is kept; the loop counts it
        ([b"1 0 3"], (1, 3), 1),
        ([b"1 -4 3"], (1, 3), 1),
        ([b"1 +4 3"], (1, 3), 1),
        ([b"1 0x10 3"], (1, 3), 1),
        ([b"1 2.5 3"], (1, 3), 1),
        ([b"1 4294967296 3"], (1, 3), 1),  # one over UID_MAX
        ([b"0000000005 00000000007"], (5,), 1),  # ten digits are read, eleven are not
        ([b"1 0 x 3"], (1, 3), 2),  # each bad word is counted
        ([b"1 " + b"9" * 10_000 + b" 3"], (1, 3), 1),  # int() must never see it
        ([b"1 \xd9\xa3 3"], (1, 3), 1),  # a non-ASCII digit
        ([b"abc 1"], (1,), 1),
        ([(b"1 {3}", b"2 3")], (), 0),  # a literal is not a SEARCH answer
    ],
)
def test_parse_search(data: Any, uids: tuple[int, ...], dropped: int) -> None:
    assert parse_search(data) == SearchResult(uids, dropped)


@pytest.mark.parametrize(
    ("data", "sizes"),
    [
        ([b"1 (UID 10 RFC822.SIZE 500)"], {10: 500}),
        ([b"1 (RFC822.SIZE 500 UID 10)"], {10: 500}),  # attributes in the other order
        ([b"1 (UID 10 RFC822.SIZE 500)", b"2 (UID 11 RFC822.SIZE 0)"], {10: 500, 11: 0}),
        ([b"1 (UID 10)"], {}),  # only one of the two numbers
        ([b"1 (RFC822.SIZE 500)"], {}),
        ([b"1 (UID 10 RFC822.SIZE 500 FLAGS (\\Seen))"], {}),  # not exactly those attributes
        ([b"garbage"], {}),
        ([b"1 (UID x RFC822.SIZE 500)"], {}),
        ([b"1 (UID 0 RFC822.SIZE 500)"], {}),  # zero is no UID
        ([b"1 (UID 99 RFC822.SIZE 500)"], {}),  # not asked about
        ([b"1 (UID 10 RFC822.SIZE " + b"9" * 10_000 + b")"], {}),
        # Ten digits are read in each of the three places, eleven in none.
        ([b"1234567890 (UID 10 RFC822.SIZE 500)"], {10: 500}),
        ([b"12345678901 (UID 10 RFC822.SIZE 500)"], {}),
        ([b"1 (UID 10 RFC822.SIZE 9876543210)"], {10: 9876543210}),
        ([b"1 (UID 10 RFC822.SIZE 98765432109)"], {}),
        ([b"1 (UID 4294967295 RFC822.SIZE 500)"], {UID_MAX: 500}),
        ([b"1 (UID 00000000101 RFC822.SIZE 500)"], {}),
        # A third attribute, whatever it is called, makes the line another one.
        ([b"1 (UID 10 RFC822.SIZE 500 MODSEQ 7)"], {}),
        ([b"1 (UID 10 RFC822.SIZE 500 RFC822xSIZE 7)"], {}),
        ([b"1 (UID 10 RFC822.SIZE 500) more"], {}),
        ([None], {}),
        (None, {}),
        ([(b"1 (UID 10 RFC822.SIZE {2}", b"55")], {}),
    ],
)
def test_parse_sizes(data: Any, sizes: dict[int, int]) -> None:
    assert parse_sizes(data, {10, 11, UID_MAX}) == sizes


@pytest.mark.parametrize(
    ("data", "validity"),
    [([b"3857529045"], 3857529045), ([b"1"], 1), ([b"4294967295"], UID_MAX), ([b"9", b"12"], 12)],
)
def test_parse_validity(data: Any, validity: int) -> None:
    assert parse_validity(data) == validity


@pytest.mark.parametrize(
    "data",
    [[None], None, [], [b"0"], [b"-3"], [b"4294967296"], [b"1" * 5000], [b"abc"], [(b"1", b"2")]],
)
def test_parse_validity_refuses_what_is_not_a_validity_number(data: Any) -> None:
    refused = _refused(lambda: parse_validity(data))
    assert str(refused) == "protocol_error: the server sent no valid UIDVALIDITY"


# ---------------------------------------------------------------------------
# The connection: context, errors, login
# ---------------------------------------------------------------------------


class _Recorder:
    """What the replaced ``_BoundedSsl`` saw."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, dict[str, Any]]] = []
        self.logins: list[tuple[str, str]] = []
        self.plain_responses: list[bytes] = []
        self.capabilities: tuple[str, ...] = ("IMAP4REV1", "AUTH=PLAIN")
        self.shutdowns = 0
        self.raises: BaseException | None = None
        self.login_raises: BaseException | None = None
        self.select_raises: BaseException | None = None


@pytest.fixture
def fake_ssl(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """
    Replace the TLS connection by one that records and opens nothing.

    Args:
        monkeypatch (pytest.MonkeyPatch): The fixture.

    Returns:
        _Recorder: What the fake saw; set ``raises``, ``login_raises`` or ``select_raises`` to
            script a failure.
    """
    recorder = _Recorder()

    class Fake:
        def __init__(self, host: str, port: int, **options: Any) -> None:
            recorder.calls.append((host, port, options))
            self.capabilities = recorder.capabilities
            if recorder.raises is not None:
                raise recorder.raises

        def login(self, user: str, password: str) -> None:
            recorder.logins.append((user, password))
            if recorder.login_raises is not None:
                raise recorder.login_raises

        def authenticate(self, mechanism: str, authobject: Callable[[bytes], bytes]) -> None:
            assert mechanism == "PLAIN"
            recorder.plain_responses.append(authobject(b""))
            if recorder.login_raises is not None:
                raise recorder.login_raises

        def begin(self) -> None:
            """Start a command; the fake counts no bytes."""

        def select(self, name: str, readonly: bool) -> None:
            assert recorder.select_raises is not None
            raise recorder.select_raises

        def shutdown(self) -> None:
            recorder.shutdowns += 1

    monkeypatch.setattr(imap, "_BoundedSsl", Fake)
    return recorder


def _connect(**override: Any) -> ImapMailbox:
    """
    Call ``connect`` with invented values.

    Args:
        **override (Any): Arguments to change.

    Returns:
        ImapMailbox: What ``connect`` returned.
    """
    arguments: dict[str, Any] = {
        "host": "mail.invalid",
        "port": 993,
        "user": "reader",
        "password": CANARY,
        "clock": ManualClock(),
        "deadline": _FAR,
    }
    arguments.update(override)
    return connect(**arguments)


def test_the_context_verifies_the_certificate_and_the_host_name() -> None:
    context = build_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_a_loosened_minimum_version_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def loose() -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        return context

    monkeypatch.setattr(ssl, "create_default_context", loose)
    assert build_context().minimum_version == ssl.TLSVersion.TLSv1_2


def test_a_stricter_minimum_version_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    def strict() -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        return context

    monkeypatch.setattr(ssl, "create_default_context", strict)
    assert build_context().minimum_version == ssl.TLSVersion.TLSv1_3


def _cafile(tmp_path: Path, text: str = TEST_CA_PEM) -> Path:
    """
    Write an authority file.

    Args:
        tmp_path (Path): The test's own folder.
        text (str, optional): The content. Default: the synthetic test authority.

    Returns:
        Path: The file.
    """
    path = tmp_path / "ca.pem"
    path.write_text(text, encoding="ascii")
    return path


def test_a_cafile_adds_trust_and_takes_none_away(tmp_path: Path) -> None:
    """The file's authority joins the system's; the checks stay exactly as strict (ADR-10)."""
    plain = build_context()
    extended = build_context(_cafile(tmp_path))

    assert TEST_CA_SUBJECT not in [cert["subject"] for cert in plain.get_ca_certs()]
    assert all(cert in extended.get_ca_certs() for cert in plain.get_ca_certs())
    assert [cert["subject"] for cert in extended.get_ca_certs()].count(TEST_CA_SUBJECT) == 1
    assert extended.verify_mode == ssl.CERT_REQUIRED
    assert extended.check_hostname is True
    assert extended.minimum_version >= ssl.TLSVersion.TLSv1_2


@pytest.mark.parametrize("content", [None, "", "not a certificate\n", TEST_CA_PEM[:120]])
def test_a_cafile_that_holds_no_certificate_is_refused(tmp_path: Path, content: str | None) -> None:
    """A missing, empty, text or cut file is ``cafile_unusable``, with no detail."""
    path = _cafile(tmp_path, content) if content is not None else tmp_path / "missing.pem"
    with pytest.raises(FetchRefused) as refusal:
        build_context(path)
    assert refusal.value.reason is FetchReason.CAFILE_UNUSABLE
    assert refusal.value.detail == ""


def test_a_folder_is_not_a_cafile(tmp_path: Path) -> None:
    """A folder is not a file of authorities: ``cafile_unusable``."""
    with pytest.raises(FetchRefused) as refusal:
        build_context(tmp_path)
    assert refusal.value.reason is FetchReason.CAFILE_UNUSABLE


def test_the_cafile_reaches_the_connection(fake_ssl: _Recorder, tmp_path: Path) -> None:
    """The context given to the connection holds the file's authority and still verifies."""
    _connect(cafile=_cafile(tmp_path))
    ((_, _, options),) = fake_ssl.calls
    context = options["ssl_context"]
    assert TEST_CA_SUBJECT in [cert["subject"] for cert in context.get_ca_certs()]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_an_unusable_cafile_is_refused_before_anything_is_opened(
    fake_ssl: _Recorder, tmp_path: Path
) -> None:
    """A bad authority file fails before any connection is opened."""
    with pytest.raises(FetchRefused) as refusal:
        _connect(cafile=tmp_path / "missing.pem")
    assert refusal.value.reason is FetchReason.CAFILE_UNUSABLE
    assert fake_ssl.calls == []


def test_the_context_that_reaches_the_connection_is_the_verified_one(fake_ssl: _Recorder) -> None:
    _connect()
    ((_, _, options),) = fake_ssl.calls
    context = options["ssl_context"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_the_port_only_changes_where_to_connect(fake_ssl: _Recorder) -> None:
    _connect(port=143)
    _connect(port=10993)
    assert [(host, port) for host, port, _ in fake_ssl.calls] == [
        ("mail.invalid", 143),
        ("mail.invalid", 10993),
    ]
    first, second = (options for _, _, options in fake_ssl.calls)
    for options in (first, second):
        assert options["ssl_context"].verify_mode == ssl.CERT_REQUIRED
        assert options["timeout"] == imap.SOCKET_TIMEOUT


def test_the_clock_and_the_deadline_of_the_run_bound_the_connection(fake_ssl: _Recorder) -> None:
    """The greeting and the login are read through them, before there is a mailbox."""
    clock = ManualClock(3.0)
    _connect(clock=clock, deadline=77.0)
    ((_, _, options),) = fake_ssl.calls
    assert options["clock"] is clock
    assert options["deadline"] == 77.0


def test_the_mailbox_scrubs_the_password_it_logged_in_with(fake_ssl: _Recorder) -> None:
    fake_ssl.select_raises = OSError(f"lost {CANARY} here")
    refused = _refused(lambda: _connect().select("INBOX"))
    assert str(refused) == "host_unreachable: lost *** here"


@pytest.mark.parametrize(
    ("now", "reason"), [(49.9, FetchReason.TIMEOUT), (50.0, FetchReason.DEADLINE_EXCEEDED)]
)
def test_the_mailbox_tells_a_timeout_from_the_deadline(
    fake_ssl: _Recorder, now: float, reason: FetchReason
) -> None:
    fake_ssl.select_raises = TimeoutError("timed out")
    clock = ManualClock()
    mailbox = _connect(clock=clock, deadline=50.0)
    clock.now = now
    assert _refused(lambda: mailbox.select("INBOX")).reason is reason


# The ways to ask for an unverified context, each with a line of code it has to find. The last is
# the library's own ``cafile`` argument, which would replace the system's trust, not add to it.
_LOOSE = {
    r"_create_unverified_context": "ssl._create_unverified_context()",
    r"_create_stdlib_context": "ssl._create_stdlib_context()",
    r"CERT_NONE": "context.verify_mode = ssl.CERT_NONE",
    r"check_hostname\s*=\s*False": "context.check_hostname = False",
    r"ssl_context\s*=\s*None": "ssl_context=None",
    r"create_default_context\([^)]": "ssl.create_default_context(cafile=path)",
}


@pytest.mark.parametrize(("pattern", "sample"), _LOOSE.items())
def test_no_path_builds_an_unverified_context(pattern: str, sample: str) -> None:
    """The module's source names none of the ways to ask for an unverified context (ADR-2)."""
    assert re.search(pattern, sample)
    assert not re.search(pattern, Path(imap.__file__).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("raised", "reason"),
    [
        (
            ssl.SSLCertVerificationError(1, "certificate verify failed"),
            FetchReason.CERTIFICATE_INVALID,
        ),
        (ssl.SSLError(1, "handshake failure"), FetchReason.TLS_FAILED),
        (ssl.SSLEOFError(8, "EOF"), FetchReason.TLS_FAILED),
        (socket.gaierror(11001, "getaddrinfo failed"), FetchReason.HOST_UNREACHABLE),
        (ConnectionRefusedError(10061, "refused"), FetchReason.HOST_UNREACHABLE),
        (OSError(113, "no route to host"), FetchReason.HOST_UNREACHABLE),
        (UnicodeError("label empty or too long"), FetchReason.HOST_UNREACHABLE),
        # ``ssl`` on a server name it cannot use; not the user's ``ValueError``.
        (ValueError("server_hostname cannot be an empty string"), FetchReason.HOST_UNREACHABLE),
        (TimeoutError("timed out"), FetchReason.TIMEOUT),
        (imaplib.IMAP4.error("bad greeting"), FetchReason.PROTOCOL_ERROR),
        (imaplib.IMAP4.abort("socket error: EOF"), FetchReason.PROTOCOL_ERROR),
    ],
)
def test_connect_maps_what_the_library_raises(
    fake_ssl: _Recorder, raised: BaseException, reason: FetchReason
) -> None:
    fake_ssl.raises = raised
    assert _refused(_connect).reason is reason
    assert fake_ssl.logins == []  # a failed handshake or greeting has seen no credential


def test_a_refusal_the_connection_raises_passes_through(fake_ssl: _Recorder) -> None:
    fake_ssl.raises = FetchRefused(FetchReason.DEADLINE_EXCEEDED)
    assert _refused(_connect).reason is FetchReason.DEADLINE_EXCEEDED


@pytest.mark.parametrize("step", ["raises", "login_raises"], ids=["opening", "login"])
@pytest.mark.parametrize(
    ("now", "reason"), [(9.9, FetchReason.TIMEOUT), (10.0, FetchReason.DEADLINE_EXCEEDED)]
)
def test_a_timeout_from_the_deadline_on_is_the_deadline(
    fake_ssl: _Recorder, step: str, now: float, reason: FetchReason
) -> None:
    setattr(fake_ssl, step, TimeoutError("timed out"))
    assert _refused(lambda: _connect(clock=ManualClock(now), deadline=10.0)).reason is reason


@pytest.mark.parametrize("step", ["raises", "login_raises"], ids=["opening", "login"])
def test_a_bug_is_not_dressed_up_as_a_refusal(fake_ssl: _Recorder, step: str) -> None:
    """Only what the library documents becomes a refusal; anything else is left to crash."""
    setattr(fake_ssl, step, RuntimeError("a bug"))
    with pytest.raises(RuntimeError, match=r"^a bug$"):
        _connect()


@pytest.mark.parametrize(
    ("step", "raised"),
    [
        ("raises", OSError(f"bad {CANARY}")),
        ("login_raises", imaplib.IMAP4.error(f"bad {CANARY}")),
        ("login_raises", imaplib.IMAP4.abort(f"bad {CANARY}")),
        ("select_raises", OSError(f"bad {CANARY}")),
    ],
    ids=["opening", "login", "lost-in-login", "mailbox"],
)
def test_a_traceback_of_a_refusal_does_not_show_what_the_library_said(
    fake_ssl: _Recorder, step: str, raised: BaseException
) -> None:
    """The library's text may echo the password; the refusal hides the exception it came from."""
    setattr(fake_ssl, step, raised)
    refused = _refused(lambda: _connect().select("INBOX"))
    assert CANARY in str(raised)
    assert CANARY not in "".join(traceback.format_exception(refused))


def test_a_rejected_login_is_login_failed_with_no_detail(fake_ssl: _Recorder) -> None:
    fake_ssl.login_raises = imaplib.IMAP4.error(f"[AUTHENTICATIONFAILED] bad {CANARY}".encode())
    refused = _refused(_connect)
    assert refused.reason is FetchReason.LOGIN_FAILED
    assert refused.detail == ""
    assert fake_ssl.shutdowns == 1  # the socket is dropped


def test_a_connection_lost_during_the_login_is_not_a_rejected_login(fake_ssl: _Recorder) -> None:
    fake_ssl.login_raises = imaplib.IMAP4.abort(f"socket error: EOF {CANARY}")
    refused = _refused(_connect)
    assert refused.reason is FetchReason.PROTOCOL_ERROR
    assert CANARY not in refused.detail
    assert fake_ssl.shutdowns == 1


def test_a_timeout_during_the_login_is_a_timeout(fake_ssl: _Recorder) -> None:
    fake_ssl.login_raises = TimeoutError("timed out")
    assert _refused(_connect).reason is FetchReason.TIMEOUT


@pytest.mark.parametrize(
    "raised",
    [
        ValueError(f"Exceeds the limit for integer string conversion {CANARY}"),
        # ``binascii.Error`` on a challenge that is not base64, in ``AUTHENTICATE PLAIN``.
        binascii.Error(f"Incorrect padding {CANARY}"),
    ],
)
def test_an_answer_the_library_cannot_read_during_the_login_is_a_protocol_error(
    fake_ssl: _Recorder, raised: ValueError
) -> None:
    """Not a usage error about ``--user``: the server's answer is what failed."""
    fake_ssl.login_raises = raised
    refused = _refused(_connect)
    assert refused.reason is FetchReason.PROTOCOL_ERROR
    assert refused.detail == ""
    assert fake_ssl.shutdowns == 1


def test_the_user_is_quoted_in_the_login(fake_ssl: _Recorder) -> None:
    _connect(user='odd "name"')
    assert fake_ssl.logins == [('"odd \\"name\\""', CANARY)]


@pytest.mark.parametrize(
    "password",
    [
        "",
        "pass\nword",
        "pass\rword",
        "a\x00b",
        "pa\x1fss",
        "pa\x7fss",
        "pa\x80ss",
        "pa\x85ss",
        "pa\x9fss",
        "a\udcffb",
    ],
    ids=["empty", "lf", "cr", "nul", "us", "del", "c1-first", "c1", "c1-last", "lone-surrogate"],
)
def test_an_unusable_password_is_refused_before_the_connection_opens(
    fake_ssl: _Recorder, password: str
) -> None:
    refused = _refused(lambda: _connect(password=password))
    assert refused.reason is FetchReason.PASSWORD_UNUSABLE
    assert fake_ssl.calls == []


@pytest.mark.parametrize("user", ["", "a\nb", "a\x00b", "a\udcffb"])
def test_an_unusable_user_is_a_programming_error(fake_ssl: _Recorder, user: str) -> None:
    with pytest.raises(ValueError, match=r"^the user name is empty or has a control character$"):
        _connect(user=user)
    assert fake_ssl.calls == []


@pytest.mark.parametrize(
    ("user", "password", "expected"),
    [
        ("reader", "sénha", "\0reader\0sénha".encode()),
        ("usér", CANARY, f"\0usér\0{CANARY}".encode()),
        ("日本", "パス", "\0日本\0パス".encode()),
        ("reader", "a\xa0b", "\0reader\0a\xa0b".encode()),  # the first character after C1
    ],
    ids=["password", "user", "both", "after-c1"],
)
def test_a_credential_outside_ascii_goes_by_plain_in_utf8(
    fake_ssl: _Recorder, user: str, password: str, expected: bytes
) -> None:
    _connect(user=user, password=password)
    assert fake_ssl.plain_responses == [expected]
    assert fake_ssl.logins == []  # LOGIN has no encoding for it


def test_an_ascii_credential_still_goes_by_login_whatever_the_server_offers(
    fake_ssl: _Recorder,
) -> None:
    _connect()
    assert fake_ssl.logins == [('"reader"', CANARY)]
    assert fake_ssl.plain_responses == []


def test_a_credential_outside_ascii_needs_plain_advertised(fake_ssl: _Recorder) -> None:
    fake_ssl.capabilities = ("IMAP4REV1", "LOGINDISABLED")
    refused = _refused(lambda: _connect(password="sénha"))
    assert refused.reason is FetchReason.PASSWORD_UNUSABLE
    assert fake_ssl.plain_responses == []  # the secret was never built, let alone sent
    assert fake_ssl.logins == []
    assert fake_ssl.shutdowns == 1


def test_a_rejected_plain_login_is_login_failed_with_no_detail(fake_ssl: _Recorder) -> None:
    fake_ssl.login_raises = imaplib.IMAP4.error(f"AUTHENTICATE failed: bad sénha {CANARY}".encode())
    refused = _refused(lambda: _connect(password="sénha"))
    assert refused.reason is FetchReason.LOGIN_FAILED
    assert refused.detail == ""
    assert fake_ssl.shutdowns == 1


def test_a_connection_lost_during_a_plain_login_shows_no_detail(fake_ssl: _Recorder) -> None:
    """The whole PLAIN response in base64 holds the password, yet not its base64 alone."""
    echoed = base64.b64encode("\0reader\0sénha".encode()).decode()
    fake_ssl.login_raises = imaplib.IMAP4.abort(f"unexpected response: b'{echoed}'")
    refused = _refused(lambda: _connect(password="sénha"))
    assert refused.reason is FetchReason.PROTOCOL_ERROR
    assert refused.detail == ""
    assert fake_ssl.shutdowns == 1


def test_a_password_with_a_space_and_punctuation_is_usable(fake_ssl: _Recorder) -> None:
    _connect(password='pa ss"\\word~')
    assert fake_ssl.logins[0][1] == 'pa ss"\\word~'


# ---------------------------------------------------------------------------
# Secrets and hostile text
# ---------------------------------------------------------------------------


def test_the_password_is_scrubbed_from_every_form_the_library_may_echo() -> None:
    """The scrub also catches the password as ``imaplib`` quotes it and as ``repr`` writes it."""
    secret = 'pa"ss\\w'
    # As typed, as ``imaplib`` quotes it, and as ``repr`` writes it.
    forms = [secret, 'pa\\"ss\\\\w', 'pa"ss\\\\w']
    assert imap._scrub(" | ".join(forms), secret) == "*** | *** | ***"
    assert imap._scrub("nothing to hide", secret) == "nothing to hide"


# A password whose seven forms differ from each other and none of which is inside another: the
# accent changes the bytes, the two quotes make ``repr`` escape one, the backslash is doubled.
_ODD = "é'\"\\z"


@pytest.mark.parametrize(
    "form",
    [
        "é'\"\\z",
        "é'\"\\\\z",
        "é'\\\"\\\\z",
        "é\\'\"\\\\z",
        "\ufffd\ufffd'\"\\z",
        "\\xc3\\xa9\\'\"\\\\z",
        "w6knIlx6",
    ],
    ids=["typed", "escaped", "quoted", "repr", "bytes-as-ascii", "repr-of-bytes", "base64"],
)
def test_each_form_of_the_password_is_scrubbed_wherever_it_is(form: str) -> None:
    """Each form written out, alone and twice: no other form of the list takes its place."""
    assert imap._scrub(f"a {form} b {form} c", _ODD) == "a *** b *** c"


def test_a_password_the_cleaning_leaves_empty_scrubs_nothing_else() -> None:
    """Nothing is left of it to look for, and an empty form would match between every character."""
    assert imap._scrub("no such folder", "\u200b\u200b") == "no such folder"


def test_a_password_with_a_character_the_cleaning_drops_is_scrubbed_in_base64() -> None:
    """The cleaning does not touch the base64 of the password as typed."""
    secret = "zero\u200bwidth-pw"
    echoed = base64.b64encode(secret.encode()).decode()
    assert imap._scrub(f"echo {echoed}", secret) == "echo ***"


def test_the_words_of_a_server_are_read_as_ascii_line_by_line() -> None:
    """A literal and a missing line are no text; a byte outside ASCII is marked, not dropped."""
    lines = [b"caf\xe9 closed", None, (b"1 {3}", b"abc"), b"try later"]
    assert imap._server_text(lines) == "caf\ufffd closed try later"
    assert imap._server_text(None) == ""


@pytest.mark.parametrize("inside", ["\x00", "\x1b", "\u200b", "\u2028"])
def test_an_echo_broken_by_a_character_the_cleaning_drops_is_still_scrubbed(inside: str) -> None:
    """The cleaning would join the two halves; it runs before the scrub, so they never meet."""
    echo = f"no such folder {CANARY[:5]}{inside}{CANARY[5:]}"
    refused = FetchRefused(FetchReason.FOLDER_NOT_FOUND, imap._scrub(echo, CANARY))
    assert CANARY not in refused.detail
    assert refused.detail == "no such folder ***"


def test_a_password_with_a_character_the_cleaning_drops_is_scrubbed_once_cleaned() -> None:
    secret = "zero\u200bwidth-pw"
    for echo in (f"echo {secret}", "echo zerowidth-pw"):
        assert imap._scrub(echo, secret) == "echo ***"


def test_a_hostile_error_text_is_cleaned_and_cut(fake_ssl: _Recorder) -> None:
    fake_ssl.raises = OSError("\x1b[31m‮evil\u0007\r\n" + "x" * 500 + CANARY)
    refused = _refused(_connect)
    assert refused.detail == "[31mevil  " + "x" * (DETAIL_LIMIT - 10)


def test_the_password_never_reaches_a_detail(fake_ssl: _Recorder) -> None:
    fake_ssl.raises = OSError(f"connection to {CANARY} failed")
    assert str(_refused(_connect)) == "host_unreachable: connection to *** failed"


# ---------------------------------------------------------------------------
# What goes on the wire
# ---------------------------------------------------------------------------

# The size answer for three messages; the second line puts the attributes in the other order, as
# some servers do.
_SIZES = (
    b"* 1 FETCH (UID 1 RFC822.SIZE 100)\r\n"
    b"* 2 FETCH (RFC822.SIZE 200 UID 2)\r\n"
    b"* 3 FETCH (UID 3 RFC822.SIZE 300)\r\n"
)


def _mailbox_server() -> Handler:
    """
    Build a server with a folder of three messages.

    Returns:
        Handler: Answers ``EXAMINE``, ``UID SEARCH`` and both forms of ``UID FETCH``.
    """
    return _script(
        (b"EXAMINE", b"* 3 EXISTS\r\n* OK [UIDVALIDITY 77] valid\r\n"),
        (b"UID SEARCH", b"* SEARCH 1 2 3\r\n"),
        (b"RFC822.SIZE", _SIZES),
        (b"BODY.PEEK", lambda tag, peer: ok(tag, literal_fetch(3, b"m" * 101))),
    )


def test_only_the_closed_set_of_commands_is_sent(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(_mailbox_server())
    mailbox = open_mailbox(peer)

    assert mailbox.select("INBOX") == 77
    assert mailbox.search(None).uids == (1, 2, 3)
    assert mailbox.sizes([1, 2, 3]) == {1: 100, 2: 200, 3: 300}
    assert mailbox.message(3, 100) == b"m" * 101
    mailbox.close()
    peer.close()

    commands = peer.commands()
    names = set()
    for line in commands:
        words = line.decode().split(" ")
        names.add(" ".join(words[:2]) if words[0] == "UID" else words[0])
    assert names == {"CAPABILITY", "LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}
    assert commands[-1].startswith(b"LOGOUT")
    assert not any(b"BODY[]" in line for line in commands)


def test_plain_sends_one_base64_response_with_the_utf8_credentials(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """PLAIN is a continuation: the response is a line of its own, not a tagged command."""
    tags: list[bytes] = []

    def handler(tag: bytes, line: bytes, peer: ScriptedPeer) -> bytes | None:
        if line.endswith(b"AUTHENTICATE PLAIN"):
            tags.append(tag)
            return b"+ \r\n"
        return ok(tags[0])  # the next line is the response, not a command

    peer = peers(handler, capabilities=b"IMAP4rev1 AUTH=PLAIN")
    connection = peer.connect()
    imap._sign_in(connection, "usér", "sénha")
    peer.close()

    # Newer ``imaplib`` asks for ``CAPABILITY`` again after the login, so the response is not last.
    start = next(i for i, line in enumerate(peer.received) if line.endswith(b"AUTHENTICATE PLAIN"))
    assert base64.b64decode(peer.received[start + 1]) == "\0usér\0sénha".encode()
    assert not any(line.startswith(b"LOGIN") for line in peer.commands())


def test_the_password_is_scrubbed_in_the_forms_a_utf8_echo_takes() -> None:
    """A server may echo the password as typed, as its bytes read as ASCII, or in base64."""
    secret = "sénha"
    forms = [
        secret,
        secret.encode().decode("ascii", "replace"),  # the bytes of an echo, read as ASCII
        repr(secret.encode())[2:-1],  # the bytes as imaplib quotes a line it did not expect
        base64.b64encode(secret.encode()).decode(),
    ]
    for form in forms:
        assert imap._scrub(f"bad {form} here", secret) == "bad *** here"


def test_the_message_is_fetched_with_peek_and_the_cap_plus_one(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers(_mailbox_server())
    mailbox = open_mailbox(peer)
    mailbox.select("INBOX")
    mailbox.message(3, 100)
    mailbox.close()
    peer.close()
    assert b"UID FETCH 3 (BODY.PEEK[]<0.101>)" in peer.commands()


def test_the_folder_arrives_quoted_and_encoded(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(_mailbox_server())
    mailbox = open_mailbox(peer)
    mailbox.select('Entwürfe "x"')
    mailbox.close()
    peer.close()
    assert b'EXAMINE "Entw&APw-rfe \\"x\\""' in peer.commands()


def test_a_folder_with_a_line_break_sends_nothing(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(_mailbox_server())
    mailbox = open_mailbox(peer)
    assert (
        _refused(lambda: mailbox.select("INBOX\r\nA1 DELETE x")).reason
        is FetchReason.FOLDER_NOT_FOUND
    )
    mailbox.close()
    peer.close()
    assert not any(line.startswith(b"EXAMINE") or b"DELETE" in line for line in peer.commands())


def test_a_no_on_examine_is_folder_not_found(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(
        _script((b"EXAMINE", lambda tag, _: refuse(tag, b"[NONEXISTENT] Unknown Mailbox")))
    )
    mailbox = open_mailbox(peer)
    refused = _refused(lambda: mailbox.select("Nope"))
    assert str(refused) == "folder_not_found: [NONEXISTENT] Unknown Mailbox"
    mailbox.close()


def test_a_bad_on_examine_is_a_protocol_error_and_the_goodbye_is_still_said(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """A ``BAD`` is an answer like any other: the stream is where it should be."""
    peer = peers(_script((b"EXAMINE", lambda tag, _: refuse(tag, b"syntax", b"BAD"))))
    mailbox = open_mailbox(peer)
    assert _refused(lambda: mailbox.select("INBOX")).reason is FetchReason.PROTOCOL_ERROR
    mailbox.close()
    peer.close()
    assert peer.commands()[-1] == b"LOGOUT"


@pytest.mark.parametrize(
    "answer", [b"", b"* OK [UIDVALIDITY 0] zero\r\n", b"* OK [UIDVALIDITY x] x\r\n"]
)
def test_a_missing_or_invalid_validity_is_a_protocol_error(
    peers: Callable[..., ScriptedPeer], answer: bytes
) -> None:
    peer = peers(_script((b"EXAMINE", b"* 3 EXISTS\r\n" + answer)))
    mailbox = open_mailbox(peer)
    assert _refused(lambda: mailbox.select("INBOX")).reason is FetchReason.PROTOCOL_ERROR
    mailbox.close()


def test_the_search_carries_the_subject_with_and_without_since(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers(_mailbox_server())
    mailbox = open_mailbox(peer)
    mailbox.select("INBOX")
    mailbox.search(None)
    mailbox.search(date(2026, 10, 5))
    mailbox.close()
    peer.close()
    searches = [line for line in peer.commands() if line.startswith(b"UID SEARCH")]
    assert searches == [
        b'UID SEARCH SUBJECT "Report Domain:"',
        b'UID SEARCH SINCE 05-Oct-2026 SUBJECT "Report Domain:"',
    ]


def test_an_empty_search_answer_is_no_message(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(
        _script((b"EXAMINE", b"* OK [UIDVALIDITY 5] v\r\n"), (b"UID SEARCH", b"* SEARCH\r\n"))
    )
    mailbox = open_mailbox(peer)
    mailbox.select("INBOX")
    assert mailbox.search(None) == SearchResult((), 0)
    mailbox.close()


def test_sizes_are_asked_in_batches(peers: Callable[..., ScriptedPeer]) -> None:
    def answer(tag: bytes, line: bytes) -> bytes:
        asked = line.split(b" ")[3].split(b",")
        return ok(tag, b"".join(b"* 1 FETCH (UID %s RFC822.SIZE 9)\r\n" % uid for uid in asked))

    peer = peers(lambda tag, line, _: answer(tag, line) if b"RFC822.SIZE" in line else ok(tag))
    mailbox = open_mailbox(peer, selected=True)
    uids = list(range(1, 2 * SIZE_BATCH + 51))
    sizes = mailbox.sizes(uids)
    mailbox.close()
    peer.close()
    fetches = [line for line in peer.commands() if line.startswith(b"UID FETCH")]
    assert [len(line.split(b" ")[2].split(b",")) for line in fetches] == [
        SIZE_BATCH,
        SIZE_BATCH,
        50,
    ]
    assert sizes == dict.fromkeys(uids, 9)


def test_a_size_for_a_message_of_another_batch_is_ignored(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """The server answers the first batch for the message the second one asks about."""
    extra = b"* 1 FETCH (UID %d RFC822.SIZE 9)\r\n" % (SIZE_BATCH + 1)
    first = b"* 1 FETCH (UID 1 RFC822.SIZE 8)\r\n" + extra
    peer = peers(_script((b"FETCH 1,", first)))
    mailbox = open_mailbox(peer, selected=True)
    assert mailbox.sizes(range(1, SIZE_BATCH + 2)) == {1: 8}
    mailbox.close()
    peer.close()
    assert b"UID FETCH %d (RFC822.SIZE)" % (SIZE_BATCH + 1) in peer.commands()


def test_no_sizes_to_ask_sends_nothing(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers()
    mailbox = open_mailbox(peer)
    assert mailbox.sizes([]) == {}
    mailbox.close()
    peer.close()
    assert not any(line.startswith(b"UID") for line in peer.commands())


def test_a_no_on_a_command_is_a_protocol_error(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(_script((b"UID", lambda tag, _: refuse(tag, b"try later"))))
    mailbox = open_mailbox(peer, selected=True)
    for call in (lambda: mailbox.search(None), lambda: mailbox.sizes([1])):
        refused = _refused(call)
        assert str(refused) == "protocol_error: try later"
    mailbox.close()


def test_a_message_the_server_does_not_give_is_none(peers: Callable[..., ScriptedPeer]) -> None:
    refusal = _script((b"BODY.PEEK", lambda tag, _: refuse(tag, b"gone")))
    nothing = _script((b"BODY.PEEK", b""))
    for handler in (refusal, nothing):
        peer = peers(handler)
        mailbox = open_mailbox(peer, selected=True)
        assert mailbox.message(9, 100) is None
        mailbox.close()


def test_close_after_the_server_left_drops_the_socket(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers()
    mailbox = open_mailbox(peer)
    peer.hang_up()  # the server leaves before the goodbye
    mailbox.close()  # must not raise
    assert peer.client.fileno() == -1
    mailbox.close()  # and again, on a connection that is already gone


@pytest.mark.parametrize(
    "raised",
    [
        OSError("lost"),
        ValueError("too many digits"),
        imaplib.IMAP4.error("BAD"),
        imaplib.IMAP4.abort("EOF"),
        FetchRefused(FetchReason.DEADLINE_EXCEEDED),
    ],
    ids=["socket", "value", "error", "abort", "deadline"],
)
def test_a_goodbye_that_fails_is_ignored_and_the_socket_is_dropped(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch, raised: BaseException
) -> None:
    peer = peers()
    mailbox = open_mailbox(peer)
    said: list[str] = []

    def logout() -> None:
        said.append("LOGOUT")
        raise raised

    monkeypatch.setattr(mailbox._connection, "logout", logout)
    mailbox.close()
    assert said == ["LOGOUT"]
    assert peer.client.fileno() == -1


def test_a_connection_in_an_unknown_state_is_dropped_with_no_goodbye(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers(_script((b"UID SEARCH", lambda tag, p: p.send(b"not IMAP\r\n") or None)))
    mailbox = open_mailbox(peer, selected=True)
    refused = _refused(lambda: mailbox.search(None))
    mailbox.close()
    assert peer.client.fileno() == -1
    peer.close()
    assert peer.commands()[-1].startswith(b"UID SEARCH")
    # A search that fails for another reason than its length is not "too many matches".
    assert refused.reason is FetchReason.PROTOCOL_ERROR


def test_a_bug_during_a_command_is_not_dressed_up_as_a_refusal(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = open_mailbox(peers(), selected=True)

    def broken(*_args: object) -> None:
        raise RuntimeError("a bug")

    monkeypatch.setattr(mailbox._connection, "uid", broken)
    with pytest.raises(RuntimeError, match=r"^a bug$"):
        mailbox.search(None)


def test_a_server_error_line_with_control_characters_comes_out_clean(
    peers: Callable[..., ScriptedPeer],
) -> None:
    hostile = b"\x01\x1b[31m" + b"A" * 600 + b"\x07"
    peer = peers(_script((b"UID SEARCH", lambda tag, _: refuse(tag, hostile))))
    mailbox = open_mailbox(peer, selected=True)
    refused = _refused(lambda: mailbox.search(None))
    assert refused.detail == "[31m" + "A" * (DETAIL_LIMIT - 4)
    mailbox.close()


def test_the_password_is_in_no_command_after_the_login_nor_in_any_detail(
    peers: Callable[..., ScriptedPeer],
) -> None:
    echo = f"your password {CANARY} is not good".encode()
    peer = peers(
        _script(
            (b'"Nope"', lambda tag, _: refuse(tag, echo)),
            (b"EXAMINE", b"* OK [UIDVALIDITY 5] valid\r\n"),
            (b"UID SEARCH", lambda tag, _: refuse(tag, echo, b"BAD")),
            (b"RFC822.SIZE", lambda tag, _: refuse(tag, echo)),
        )
    )
    mailbox = open_mailbox(peer)
    refusals = [_refused(lambda: mailbox.select("Nope"))]
    mailbox.select("INBOX")
    refusals += [_refused(lambda: mailbox.search(None)), _refused(lambda: mailbox.sizes([1]))]
    mailbox.close()
    peer.close()
    for refused in refusals:
        assert CANARY not in refused.detail
        assert CANARY not in str(refused)
        assert "***" in refused.detail
    assert CANARY.encode() not in _all_words(peer)
    assert any(CANARY.encode() in line for line in peer.commands())  # only the LOGIN line has it


# ---------------------------------------------------------------------------
# The bounds
# ---------------------------------------------------------------------------


def test_a_literal_over_the_limit_is_refused_before_any_of_it_is_read(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = peers()
    connection = peer.connect()

    def never(self: object) -> bool:
        raise AssertionError("the socket was read for a literal the bounds should have refused")

    monkeypatch.setattr(_Bounds, "_receive", never)
    connection.max_literal = 10
    with pytest.raises(imaplib.IMAP4.abort, match="announced a literal of 11 bytes"):
        connection.read(11)


def test_a_literal_within_the_limit_is_read_whole(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers()
    connection = peer.connect()
    body = bytes(range(256)) * 600  # 153,600 bytes: three slices
    connection.max_literal = len(body)
    peer.send(body)
    assert connection.read(len(body)) == body


def test_a_literal_is_handed_over_once(peers: Callable[..., ScriptedPeer]) -> None:
    """What was read leaves the buffer; what came with it stays for the next read."""
    peer = peers()
    connection = peer.connect()
    peer.send(b"abcdef* 1 EXISTS\r\n")
    assert connection.read(3) == b"abc"
    assert connection.read(3) == b"def"
    assert connection.readline() == b"* 1 EXISTS\r\n"
    assert connection.pending == b""


def test_a_literal_cut_short_by_the_server_returns_what_arrived(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers()
    # The clock moves at each receive: one that takes the end for silence meets the deadline.
    clock = _Ticking()
    connection = peer.connect(clock=clock, deadline=50.0)
    clock.step = 1.0
    connection.max_literal = 1000
    peer.send(b"abc")
    peer.hang_up()
    assert connection.read(1000) == b"abc"


def test_the_announced_literal_of_an_answer_is_refused_as_a_protocol_error(
    peers: Callable[..., ScriptedPeer],
) -> None:
    announce = b"* 1 FETCH (UID 3 BODY[]<0> {%d}\r\n" % (LITERAL_OTHER + 1)
    peer = peers(_script((b"RFC822.SIZE", lambda tag, p: p.send(announce) or None)))
    mailbox = open_mailbox(peer, selected=True)
    refused = _refused(lambda: mailbox.sizes([3]))
    assert refused.reason is FetchReason.PROTOCOL_ERROR
    mailbox.close()
    peer.close()
    assert not any(line.startswith(b"LOGOUT") for line in peer.commands())  # an abort ends it


def test_the_literal_limit_is_other_outside_message_and_cap_plus_one_inside(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers(_script((b"BODY.PEEK", lambda tag, _: ok(tag, literal_fetch(3, b"m" * 102)))))
    mailbox = open_mailbox(peer, selected=True)
    connection = mailbox._connection
    assert connection.max_literal == LITERAL_OTHER

    seen: list[int] = []
    real = connection.uid

    def spy(command: str, *args: str) -> Any:
        seen.append(connection.max_literal)
        return real(command, *args)

    connection.uid = spy  # type: ignore[method-assign]  # a test spy on the instance
    # The cap is 100, so the literal may be 101 bytes; 102 is the server ignoring the partial fetch.
    assert _refused(lambda: mailbox.message(3, 100)).reason is FetchReason.PROTOCOL_ERROR
    assert seen == [101]
    assert connection.max_literal == LITERAL_OTHER  # restored on the way out, refusal or not


def test_a_literal_of_exactly_the_cap_plus_one_is_accepted(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers(_script((b"BODY.PEEK", lambda tag, _: ok(tag, literal_fetch(3, b"m" * 101)))))
    mailbox = open_mailbox(peer, selected=True)
    assert mailbox.message(3, 100) == b"m" * 101
    assert mailbox._connection.max_literal == LITERAL_OTHER
    mailbox.close()


def test_the_greeting_and_the_first_answer_share_the_budget_of_one_command(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers()
    connection = peer.connect()
    tag = peer.received[0].partition(b" ")[0]
    read = b"* OK ready\r\n" + b"* CAPABILITY IMAP4rev1\r\n" + ok(tag)
    assert connection.budget == 65_536 + 4_000_000 - len(read)


@pytest.mark.parametrize(
    ("literal", "budget"), [(65_536, 4_065_536), (101, 4_000_101)], ids=["other", "message"]
)
def test_a_command_starts_with_the_literal_it_may_ask_for_and_four_lines_more(
    peers: Callable[..., ScriptedPeer], literal: int, budget: int
) -> None:
    connection = peers().connect()
    connection.max_literal = literal
    connection.begin()
    assert connection.budget == budget
    connection.begin()  # not the sum of the two
    assert connection.budget == budget


def test_the_last_byte_of_the_budget_may_be_read(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers()
    connection = peer.connect()
    connection.budget = 10
    peer.send(b"mmmm* OK\r\nx")
    assert connection.read(4) == b"mmmm"
    assert connection.readline() == b"* OK\r\n"
    assert connection.budget == 0
    with pytest.raises(
        imaplib.IMAP4.abort, match=r"^the server sent more than one command may read$"
    ):
        connection.read(1)


def test_a_server_that_never_stops_greeting_is_cut(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before there is a command, the budget is the one the connection starts with."""
    monkeypatch.setattr(imap, "LITERAL_OTHER", 0)
    monkeypatch.setattr(imap, "_COMMAND_BYTES", 1000)
    peer = peers(capabilities=b"X" * 1000)
    with pytest.raises(imaplib.IMAP4.abort, match="the server sent more than one command may read"):
        peer.connect()


def test_a_server_that_never_stops_answering_one_command_is_cut(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each line is short and the run has time left; what one command may read in all is spent."""
    monkeypatch.setattr(imap, "LITERAL_OTHER", 0)
    monkeypatch.setattr(imap, "_COMMAND_BYTES", 1000)
    chatter = b"* OK " + b"x" * 45 + b"\r\n"
    peer = peers(_script((b"EXAMINE", chatter * 30)))
    mailbox = open_mailbox(peer)
    assert str(_refused(lambda: mailbox.select("INBOX"))) == (
        "protocol_error: command: EXAMINE => the server sent more than one command may read"
    )


def test_two_literals_within_the_cap_but_over_the_budget_are_cut(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imap, "_COMMAND_BYTES", 150)
    twice = literal_fetch(3, b"m" * 101) * 2
    peer = peers(_script((b"BODY.PEEK", lambda tag, _: ok(tag, twice))))
    mailbox = open_mailbox(peer, selected=True)
    assert _refused(lambda: mailbox.message(3, 100)).reason is FetchReason.PROTOCOL_ERROR


def test_untagged_answers_do_not_pile_up_across_commands(
    peers: Callable[..., ScriptedPeer],
) -> None:
    examine = b"* 3 EXISTS\r\n* FLAGS (\\Seen)\r\n* OK [UIDVALIDITY 77] valid\r\n"
    peer = peers(_script((b"EXAMINE", examine), (b"UID SEARCH", b"* SEARCH 1\r\n")))
    mailbox = open_mailbox(peer)
    mailbox.select("INBOX")
    assert "FLAGS" in mailbox._connection.untagged_responses  # what the library keeps
    assert mailbox.search(None).uids == (1,)
    assert "FLAGS" not in mailbox._connection.untagged_responses
    mailbox.close()


def test_an_announced_size_the_library_cannot_read_is_a_protocol_error(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """Too many digits for ``int``: the library raises ``ValueError``, not one of its own errors."""
    announce = b"* 1 FETCH (UID 3 BODY[]<0> {" + b"9" * 5000 + b"}\r\n"
    peer = peers(_script((b"RFC822.SIZE", lambda tag, p: p.send(announce) or None)))
    mailbox = open_mailbox(peer, selected=True)
    assert _refused(lambda: mailbox.sizes([3])).reason is FetchReason.PROTOCOL_ERROR
    mailbox.close()
    peer.close()
    assert not any(line.startswith(b"LOGOUT") for line in peer.commands())  # the stream is lost


def test_a_silent_server_ends_in_timeout(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imap, "SOCKET_TIMEOUT", 0.3)
    peer = peers(_script((b"UID SEARCH", lambda tag, _: None)))
    mailbox = open_mailbox(peer, selected=True, deadline=5.0)
    assert _refused(lambda: mailbox.search(None)).reason is FetchReason.TIMEOUT
    mailbox.close()


def test_a_literal_that_never_ends_ends_in_timeout(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imap, "SOCKET_TIMEOUT", 0.3)
    start = b"* 1 FETCH (UID 3 BODY[]<0> {100}\r\n" + b"m" * 10
    peer = peers(_script((b"BODY.PEEK", lambda tag, p: p.send(start) or None)))
    mailbox = open_mailbox(peer, selected=True, deadline=5.0)
    assert _refused(lambda: mailbox.message(3, 100)).reason is FetchReason.TIMEOUT
    mailbox.close()


class _Ticking:
    """A clock that moves by ``step`` each time it is read, so every receive sees a later time."""

    def __init__(self) -> None:
        """Start at zero and still."""
        self.now = 0.0
        self.step = 0.0

    def __call__(self) -> float:
        """
        Read the time, then move it.

        Returns:
            float: The time before the step.
        """
        value = self.now
        self.now += self.step
        return value


def test_a_line_that_arrives_slowly_stops_at_the_deadline(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline passes between two receives of one line; the rest of it is not waited for."""
    monkeypatch.setattr(imap, "SOCKET_TIMEOUT", 0.3)
    clock = _Ticking()
    peer = peers()
    connection = peer.connect(clock=clock, deadline=50.0)
    clock.step = 60.0
    peer.send(b"* OK the first part of a line")
    with pytest.raises(FetchRefused) as refused:
        connection.readline()
    assert refused.value.reason is FetchReason.DEADLINE_EXCEEDED


def test_a_literal_that_arrives_slowly_stops_at_the_deadline(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Within one slice too: the deadline is looked at before every receive."""
    monkeypatch.setattr(imap, "SOCKET_TIMEOUT", 0.3)
    clock = _Ticking()
    peer = peers()
    connection = peer.connect(clock=clock, deadline=50.0)
    connection.max_literal = 1000
    clock.step = 60.0
    peer.send(b"m" * 10)
    with pytest.raises(FetchRefused) as refused:
        connection.read(1000)
    assert refused.value.reason is FetchReason.DEADLINE_EXCEEDED


class _Scanned(bytearray):
    """A buffer that records where each search for a line break starts."""

    def __init__(self) -> None:
        """Start empty, with no search."""
        super().__init__()
        self.starts: list[int] = []

    def find(self, sub: Any, start: Any = None, end: Any = None, /) -> int:
        """
        Search, and record the start.

        Args:
            sub (Any): What to look for.
            start (Any, optional): Where to start. Default: the beginning.
            end (Any, optional): Where to stop. Default: the end.

        Returns:
            int: The position, or -1.
        """
        self.starts.append(start)
        return super().find(sub, start, end)


def test_each_byte_of_a_line_is_scanned_once(
    peers: Callable[..., ScriptedPeer], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The search goes on where the last receive ended, at the very byte a line break may be."""
    connection = peers().connect()
    parts = [b"* 1 EX", b"ISTS", b"\n* 2"]
    buffer = _Scanned()

    def receive(self: _Bounds) -> bool:
        self.pending += parts.pop(0)
        return True

    monkeypatch.setattr(_Bounds, "_receive", receive)
    connection.pending = buffer
    assert connection.readline() == b"* 1 EXISTS\n"
    assert buffer.starts == [0, 0, 6, 10]
    assert connection.pending == b"* 2"


def test_an_empty_line_ends_at_its_line_break(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers()
    connection = peer.connect()
    peer.send(b"\n* 1 EXISTS\r\n")
    assert connection.readline() == b"\n"
    assert connection.readline() == b"* 1 EXISTS\r\n"


def test_a_line_the_server_leaves_unfinished_is_handed_over_once(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """The library refuses a line with no line break; a second read finds the end."""
    peer = peers()
    # The clock moves at each receive: one that takes the end for silence meets the deadline.
    clock = _Ticking()
    connection = peer.connect(clock=clock, deadline=50.0)
    clock.step = 1.0
    peer.send(b"* 1 EXI")
    peer.hang_up()
    assert connection.readline() == b"* 1 EXI"
    assert connection.readline() == b""


def test_a_receive_asks_the_socket_for_64_kib(peers: Callable[..., ScriptedPeer]) -> None:
    connection = peers().connect()
    asked: list[int] = []

    class Socket:
        """Stand in for the socket and record what is asked of it."""

        def settimeout(self, seconds: float) -> None:
            """Ignore the timeout."""

        def recv(self, size: int) -> bytes:
            """Record the size and give a short line."""
            asked.append(size)
            return b"* OK\r\n"

    real, connection.sock = connection.sock, Socket()  # type: ignore[assignment]  # a stand-in
    line = connection.readline()
    connection.sock = real
    assert line == b"* OK\r\n"
    assert asked == [65_536]


def test_lines_split_over_many_receives_are_read_whole(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers()
    connection = peer.connect()
    for part in (b"* 1 EXISTS", b" and more", b"\r\n* 2 EXISTS\r\n"):
        peer.send(part)
    assert connection.readline() == b"* 1 EXISTS and more\r\n"
    assert connection.readline() == b"* 2 EXISTS\r\n"


def test_an_endless_line_is_a_protocol_error(peers: Callable[..., ScriptedPeer]) -> None:
    peer = peers(_script((b"RFC822.SIZE", lambda tag, p: p.send(b"x" * (LINE_LIMIT + 50)) or None)))
    mailbox = open_mailbox(peer, selected=True)
    assert _refused(lambda: mailbox.sizes([1])).reason is FetchReason.PROTOCOL_ERROR
    mailbox.close()
    peer.close()
    assert not any(line.startswith(b"LOGOUT") for line in peer.commands())


def test_a_search_line_over_the_limit_is_too_many_matches(
    peers: Callable[..., ScriptedPeer],
) -> None:
    numbers = b" ".join(b"%d" % n for n in range(1_000_000, 1_150_000))
    assert len(numbers) > LINE_LIMIT
    peer = peers(
        _script((b"UID SEARCH", lambda tag, p: p.send(b"* SEARCH " + numbers + b"\r\n") or None))
    )
    mailbox = open_mailbox(peer, selected=True)
    assert _refused(lambda: mailbox.search(None)).reason is FetchReason.TOO_MANY_MATCHES
    mailbox.close()


def test_a_search_answer_just_under_the_limit_is_read(peers: Callable[..., ScriptedPeer]) -> None:
    numbers = b" ".join(b"%d" % n for n in range(1_000_000, 1_123_750))
    assert LINE_LIMIT - 20_000 < len(numbers) < LINE_LIMIT - 20
    peer = peers(_script((b"UID SEARCH", b"* SEARCH " + numbers + b"\r\n")))
    mailbox = open_mailbox(peer, selected=True)
    assert len(mailbox.search(None).uids) == 123_750
    mailbox.close()


def _send_in_background(peer: ScriptedPeer, data: bytes) -> None:
    """
    Write more than a socket buffer holds while the test reads it.

    Args:
        peer (ScriptedPeer): The scripted server.
        data (bytes): What to write.
    """
    threading.Thread(target=peer.send, args=(data,), daemon=True).start()


def test_a_line_of_exactly_the_limit_with_no_line_break_is_too_long(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers()
    connection = peer.connect()
    assert not connection.overlong
    _send_in_background(peer, b"x" * LINE_LIMIT)
    with pytest.raises(_LineTooLong, match=r"^a line of more than 1000000 bytes$"):
        connection.readline()
    assert connection.overlong


def test_a_line_one_byte_over_the_limit_is_too_long_even_when_it_is_all_there(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """One receive may bring the end of the line and its line break past the limit together."""
    connection = peers().connect()
    connection.pending += b"x" * (LINE_LIMIT - 1) + b"\r\n"
    with pytest.raises(_LineTooLong):
        connection.readline()


def test_a_line_of_exactly_the_limit_with_its_line_break_is_fine(
    peers: Callable[..., ScriptedPeer],
) -> None:
    peer = peers()
    connection = peer.connect()
    line = b"x" * (LINE_LIMIT - 2) + b"\r\n"
    _send_in_background(peer, line)
    assert connection.readline() == line


def test_a_clock_past_the_deadline_between_chunks_ends_the_transfer(
    peers: Callable[..., ScriptedPeer],
) -> None:
    """The server sends the literal in two parts and the time runs out between them."""
    late = threading.Event()

    def clock() -> float:
        return 100.0 if late.is_set() else 0.0

    def answer(tag: bytes, peer: ScriptedPeer) -> None:
        peer.send(b"* 1 FETCH (UID 3 BODY[]<0> {200000}\r\n" + b"m" * 70_000)
        late.set()  # the time runs out while the literal is still arriving
        peer.send(b"m" * 130_000 + b")\r\n" + ok(tag))

    peer = peers(_script((b"BODY.PEEK", lambda tag, p: answer(tag, p))))
    mailbox = open_mailbox(peer, selected=True, clock=clock, deadline=50.0)
    assert _refused(lambda: mailbox.message(3, 300_000)).reason is FetchReason.DEADLINE_EXCEEDED
    mailbox.close()
    peer.close()
    assert not any(line.startswith(b"LOGOUT") for line in peer.commands())


def test_a_command_after_the_deadline_reads_nothing(peers: Callable[..., ScriptedPeer]) -> None:
    clock = ManualClock()
    peer = peers()
    mailbox = open_mailbox(peer, selected=True, clock=clock, deadline=10.0)
    clock.now = 11.0
    assert _refused(lambda: mailbox.search(None)).reason is FetchReason.DEADLINE_EXCEEDED
    mailbox.close()


def test_the_socket_timeout_is_the_time_left_when_that_is_less(
    peers: Callable[..., ScriptedPeer],
) -> None:
    clock = ManualClock()
    peer = peers()
    connection = peer.connect(clock=clock, deadline=100.0)
    clock.now = 98.0
    connection._arm()
    assert connection.sock.gettimeout() == pytest.approx(2.0)
    clock.now = 0.0
    connection._arm()
    assert connection.sock.gettimeout() == imap.SOCKET_TIMEOUT
    clock.now = 100.0  # nothing is left: a timeout of zero would be a socket that does not wait
    with pytest.raises(FetchRefused) as refused:
        connection._arm()
    assert refused.value.reason is FetchReason.DEADLINE_EXCEEDED


def test_the_bounds_are_a_mixin_over_the_library_connection() -> None:
    assert issubclass(imap._BoundedSsl, _Bounds)
    assert issubclass(imap._BoundedSsl, imaplib.IMAP4_SSL)
