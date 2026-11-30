"""
Tests of the configuration loader: the vocabulary, the file, the domain, the selector map and
the ``[fetch]`` table.

Isolation: every file is written in ``tmp_path`` as explicit bytes, so the newline style and the
encoding of the platform do not matter, and nothing outside it is touched. The domains
(``example.com`` and friends) and the service names are invented (RNF-07). Each refusal test expects
a ``ConfigError`` and checks its ``reason`` and its ``key``.
"""

from __future__ import annotations

import io
import string
from dataclasses import FrozenInstanceError, fields
from enum import StrEnum
from ipaddress import ip_network
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from mailvigil.config import (
    MAX_CONFIG_BYTES,
    MAX_DOMAINS,
    MAX_SERVICE_NAME,
    MIN_PREFIX_V4,
    MIN_PREFIX_V6,
    Config,
    ConfigError,
    ConfigReason,
    FetchSettings,
    check_domain,
    load_configs,
)
from mailvigil.text import normalize_domain

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------

# The smallest valid file: tests append one line to it, so a refusal comes only from that line.
_VALID = 'domain = "example.com"\n'


def write(tmp_path: Path, content: str | bytes, name: str = "mailvigil.toml") -> Path:
    """
    Write a configuration file as explicit bytes.

    Args:
        tmp_path (Path): The test's private folder.
        content (str | bytes): The file content; text is encoded as UTF-8.
        name (str, optional): The file name. Default: ``mailvigil.toml``.

    Returns:
        Path: The file written.
    """
    path = tmp_path / name
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return path


def refusal(path: Path) -> ConfigError:
    """
    Load a file that must be refused.

    Args:
        path (Path): The configuration file.

    Returns:
        ConfigError: The refusal, for the test to inspect.
    """
    with pytest.raises(ConfigError) as caught:
        load_configs(path)
    return caught.value


def load_one(path: Path) -> Config:
    """
    Load a file that holds exactly one domain.

    Args:
        path (Path): The configuration file.

    Returns:
        Config: The only configuration of the file.
    """
    configs = load_configs(path)
    assert len(configs) == 1
    return configs[0]


# ---------------------------------------------------------------------------
# Vocabulary (RF-07, RNF-04, ADR-5)
# ---------------------------------------------------------------------------


def test_config_reason_has_exactly_the_stable_keys_of_the_design() -> None:
    """Values are the keys spec 006 translates and never change, so each one is pinned."""
    assert issubclass(ConfigReason, StrEnum)
    assert {member.name: member.value for member in ConfigReason} == {
        "UNREADABLE": "unreadable",
        "FILE_TOO_LARGE": "file_too_large",
        "NOT_UTF8": "not_utf8",
        "MALFORMED_TOML": "malformed_toml",
        "UNKNOWN_KEY": "unknown_key",
        "MISSING_DOMAIN": "missing_domain",
        "INVALID_DOMAIN": "invalid_domain",
        "NON_ASCII_DOMAIN": "non_ascii_domain",
        "WRONG_TYPE": "wrong_type",
        "INVALID_SELECTOR": "invalid_selector",
        "DUPLICATE_SELECTOR": "duplicate_selector",
        "INVALID_SERVICE_NAME": "invalid_service_name",
        "FORBIDDEN_CHARACTER": "forbidden_character",
        "INVALID_FETCH_VALUE": "invalid_fetch_value",
        "PASSWORD_NOT_ALLOWED": "password_not_allowed",
        "INVALID_SPF_DOMAIN": "invalid_spf_domain",
        "FOREIGN_SPF_DOMAIN": "foreign_spf_domain",
        "INVALID_IP_RANGE": "invalid_ip_range",
        "DUPLICATE_KEY": "duplicate_key",
        "DOMAIN_CONFLICT": "domain_conflict",
        "NO_DOMAINS": "no_domains",
        "TOO_MANY_DOMAINS": "too_many_domains",
        "DUPLICATE_DOMAIN": "duplicate_domain",
    }


def test_the_limits_of_the_file_are_the_ones_of_the_design() -> None:
    """The other tests derive their inputs from these, so the values are pinned here."""
    assert MAX_CONFIG_BYTES == 65_536
    assert MAX_SERVICE_NAME == 100
    assert MAX_DOMAINS == 50
    assert (MIN_PREFIX_V4, MIN_PREFIX_V6) == (16, 32)


def test_config_error_keeps_reason_key_and_detail() -> None:
    """The exception exposes the machine-readable reason, the key and the English detail."""
    error = ConfigError(ConfigReason.INVALID_SELECTOR, "bad key!", "not a selector")

    assert error.reason is ConfigReason.INVALID_SELECTOR
    assert error.key == "bad key!"
    assert error.detail == "not a selector"


def test_config_error_message_has_the_reason_the_key_and_the_detail() -> None:
    """``str(error)`` carries all three, so an unhandled refusal is still readable in a log."""
    reason = ConfigReason.DUPLICATE_SELECTOR

    assert str(ConfigError(reason, "resend", "twice")) == "duplicate_selector [resend]: twice"
    assert str(ConfigError(reason, "resend")) == "duplicate_selector [resend]"
    assert str(ConfigError(reason, detail="twice")) == "duplicate_selector: twice"


def test_config_error_cleans_and_cuts_the_key() -> None:
    """A key comes straight from the file, so it never reaches a terminal raw (RF-05)."""
    hostile = "a\nb\N{RIGHT-TO-LEFT OVERRIDE}c" + "x" * 500

    error = ConfigError(ConfigReason.UNKNOWN_KEY, hostile)

    assert error.key == "a b" + "c" + "x" * 96
    assert len(error.key) == 100


def test_config_error_key_and_detail_default_to_empty() -> None:
    """File-level reasons concern no key."""
    error = ConfigError(ConfigReason.UNREADABLE)

    assert error.key == ""
    assert error.detail == ""
    assert str(error) == "unreadable"


def test_config_is_frozen_and_its_senders_are_read_only() -> None:
    """Neither a field nor the selector map can be changed after the load (RNF-04)."""
    config = Config("example.com", MappingProxyType({"resend": "Example Mailer"}))

    with pytest.raises(FrozenInstanceError):
        config.domain = "example.org"  # type: ignore[misc]  # frozen dataclass: read-only field
    with pytest.raises(TypeError):
        config.senders["zoho"] = "Example Mail"  # type: ignore[index]  # read-only view


def test_the_fetch_settings_are_frozen_and_both_types_use_slots() -> None:
    """Every configuration of a file shares one ``FetchSettings``, so it cannot be edited."""
    settings = FetchSettings(host="imap.example.com")

    with pytest.raises(FrozenInstanceError):
        settings.host = "imap.example.org"  # type: ignore[misc]  # frozen on purpose
    assert FetchSettings.__slots__ == ("host", "user", "port", "folder")
    assert Config.__slots__ == ("domain", "senders", "fetch", "spf", "ranges", "range_lengths")


def test_a_config_built_by_hand_has_empty_maps_by_default() -> None:
    """Only the domain and the senders are required."""
    config = Config("example.com", {})

    assert (config.spf, config.ranges, config.range_lengths) == ({}, {}, {})
    assert config.fetch == FetchSettings()


def test_the_derived_lengths_are_read_only_and_not_part_of_the_value() -> None:
    """They follow from the ranges, so they neither change nor show nor compare."""
    config = Config("example.com", {}, ranges={ip_network("192.0.2.0/24"): "Example Office"})

    with pytest.raises(TypeError):
        config.range_lengths[6] = (32,)  # type: ignore[index]  # read-only view
    assert "range_lengths" not in repr(config)
    compared = {field.name for field in fields(Config) if field.compare}
    assert compared == {"domain", "senders", "fetch", "spf", "ranges"}


# ---------------------------------------------------------------------------
# Reading the file (RF-01, RNF-02)
# ---------------------------------------------------------------------------


def test_a_minimal_valid_file_loads(tmp_path: Path) -> None:
    """A domain alone is a complete configuration: every sender will be unknown."""
    config = load_one(write(tmp_path, _VALID))

    assert config.domain == "example.com"
    assert dict(config.senders) == {}


def test_a_missing_path_is_unreadable(tmp_path: Path) -> None:
    """A path that does not exist is a refusal, not a crash."""
    error = refusal(tmp_path / "absent.toml")

    # The name of the error, never its message, which repeats the path.
    assert str(error) == "unreadable: FileNotFoundError"


def test_a_folder_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a regular file is read, and nothing else is opened: a pipe would block the run."""
    regular = write(tmp_path, _VALID)
    opened: list[Path] = []
    real_open = Path.open

    # ``Any``: the signature of ``Path.open`` is forwarded as it comes.
    def spy(self: Path, *args: Any, **kwargs: Any) -> Any:
        """Record the path and open it as usual."""
        opened.append(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy)

    assert str(refusal(tmp_path)) == "unreadable: not a regular file"
    assert opened == []
    # The spy does see the file that is read.
    load_one(regular)
    assert opened == [regular]


def test_the_reader_never_asks_for_more_than_the_cap_and_one_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that grows, or a huge one, costs the cap: the size is asked for, not trusted."""
    path = write(tmp_path, _VALID)
    asked: list[int] = []

    class _Stream(io.BytesIO):
        """A file that records the size of each read."""

        def read(self, size: int | None = -1, /) -> bytes:
            """Record the size asked for and read as usual."""
            asked.append(-1 if size is None else size)
            return super().read(size)

    monkeypatch.setattr(Path, "open", lambda self, mode: _Stream(_VALID.encode()))

    assert load_one(path).domain == "example.com"
    assert asked == [65_537]


def test_exactly_the_size_cap_is_accepted(tmp_path: Path) -> None:
    """The cap is inclusive: 64 KiB is the largest file read."""
    base = _VALID.encode()
    content = base + b"#" * (MAX_CONFIG_BYTES - len(base))
    assert len(content) == MAX_CONFIG_BYTES

    assert load_one(write(tmp_path, content)).domain == "example.com"


def test_one_byte_over_the_cap_is_refused_without_parsing(tmp_path: Path) -> None:
    """The content is not valid TOML, so a parse would say ``malformed_toml`` instead."""
    error = refusal(write(tmp_path, b"\xff" * (MAX_CONFIG_BYTES + 1)))

    assert error.reason is ConfigReason.FILE_TOO_LARGE


def test_bytes_that_are_not_utf8_are_refused(tmp_path: Path) -> None:
    """The decoder is strict: invalid bytes are never replaced."""
    error = refusal(write(tmp_path, b'domain = "\xff\xfe.example.com"\n'))

    assert error.reason is ConfigReason.NOT_UTF8


def test_a_byte_order_mark_is_accepted(tmp_path: Path) -> None:
    """Windows editors add one; ``tomllib`` alone would reject it as an invalid statement."""
    config = load_one(write(tmp_path, b"\xef\xbb\xbf" + _VALID.encode()))

    assert config.domain == "example.com"


def test_malformed_toml_is_refused_with_the_line(tmp_path: Path) -> None:
    """The parser's own position reaches the detail, not a stack trace."""
    error = refusal(write(tmp_path, 'domain = "example.com"\nsenders = \n'))

    assert error.reason is ConfigReason.MALFORMED_TOML
    assert "line 2" in error.detail


def test_the_detail_of_a_refusal_is_cleaned_and_cut() -> None:
    """The detail can quote the TOML parser on the file's own text, so it is kept as the key is."""
    error = ConfigError(ConfigReason.MALFORMED_TOML, detail="bad \x1b[2J value " + "x" * 500)

    assert error.detail == "bad [2J value " + "x" * 186
    assert len(error.detail) == 200
    assert str(error) == f"malformed_toml: {error.detail}"


def test_a_deeply_nested_array_is_refused_not_a_crash(tmp_path: Path) -> None:
    """Within the size cap, 30,000 nested brackets still exhaust the parser's recursion."""
    depth = 30_000
    content = "a = " + "[" * depth + "]" * depth + "\n" + _VALID
    assert len(content) <= MAX_CONFIG_BYTES

    error = refusal(write(tmp_path, content))

    assert str(error) == "malformed_toml: nested too deeply"


def test_loading_creates_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is opened for reading only (RNF-02), and nothing lands in the current folder."""
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path, _VALID + '[senders]\nresend = "Example Mailer"\n')
    before = (sorted(tmp_path.iterdir()), path.read_bytes(), path.stat().st_mtime_ns)

    load_one(path)

    assert (sorted(tmp_path.iterdir()), path.read_bytes(), path.stat().st_mtime_ns) == before


# ---------------------------------------------------------------------------
# The text of each refusal (RF-07)
# ---------------------------------------------------------------------------

_LONG_NAME = "n" * 101


_REFUSALS: list[tuple[str | bytes, str]] = [
    (
        "#" * (MAX_CONFIG_BYTES + 1),
        "file_too_large: more than 65536 bytes",
    ),
    (b"\xff", "not_utf8: the file is not valid UTF-8"),
    ("domain = 42\n", "invalid_domain [domain]: the domain must be a string"),
    ('domain = "localhost"\n', "invalid_domain [domain]: not a plausible host name"),
    (
        'domain = "faß.example"\n',
        "non_ascii_domain [domain]: the name could not be converted as written; "
        "write it in its xn-- (punycode) form",
    ),
    ("[senders]\n", "missing_domain [domain]: the file has no domain"),
    (
        f"{_VALID}colour = 1\n",
        "unknown_key [colour]: allowed keys: domain, senders, spf, ips, fetch, domains",
    ),
    (f"{_VALID}domian = 1\n", 'unknown_key [domian]: did you mean "domain"?'),
    (f"{_VALID}sender = 1\n", 'unknown_key [sender]: did you mean "senders"?'),
    (f"{_VALID}ip = 1\n", 'unknown_key [ip]: did you mean "ips"?'),
    (f"{_VALID}senders = 1\n", "wrong_type [senders]: senders must be a table"),
    (f"{_VALID}spf = 1\n", "wrong_type [spf]: spf must be a table"),
    (f"{_VALID}ips = 1\n", "wrong_type [ips]: ips must be a table"),
    (f"{_VALID}fetch = 1\n", "wrong_type [fetch]: fetch must be a table"),
    (f'{_VALID}[senders]\n"a b" = "x"\n', "invalid_selector [a b]: not a DKIM selector"),
    (
        f'{_VALID}[senders]\na = "x"\nA = "y"\n',
        "duplicate_selector [a]: differs only by case",
    ),
    (
        f"{_VALID}[senders]\na = 1\n",
        "invalid_service_name [a]: the name must be a string",
    ),
    (
        f'{_VALID}[senders]\na = ""\n',
        "invalid_service_name [a]: the name must have 1 to 100 characters",
    ),
    (
        f'{_VALID}[senders]\na = "{_LONG_NAME}"\n',
        "invalid_service_name [a]: the name must have 1 to 100 characters",
    ),
    (
        f'{_VALID}[senders]\na.b = "x"\n',
        "invalid_service_name [a]: the name must be a string; "
        'write a key with dots in quotes: "a.b" = "name"',
    ),
    (
        f'{_VALID}[senders]\na = "x\\n"\n',
        "forbidden_character [a]: control or format character",
    ),
    (
        f'{_VALID}[spf]\nlocalhost = "x"\n',
        "invalid_spf_domain [spf.localhost]: not a plausible host name",
    ),
    (
        f'{_VALID}[spf]\n"example.org" = "x"\n',
        "foreign_spf_domain [spf.example.org]: not example.com or a subdomain of it",
    ),
    (
        f'{_VALID}[spf]\n"a.example.com" = "x"\n"A.example.com" = "y"\n',
        "duplicate_key [spf.a.example.com]: the same domain written twice",
    ),
    (
        f'{_VALID}[ips]\nx = "y"\n',
        "invalid_ip_range [ips.x]: not an address range, or it has bits set past its prefix",
    ),
    (
        f'{_VALID}[ips]\n"10.0.0.0/15" = "y"\n',
        "invalid_ip_range [ips.10.0.0.0/15]: wider than the /16 floor",
    ),
    (
        f'{_VALID}[ips]\n"2001:db8::/31" = "y"\n',
        "invalid_ip_range [ips.2001:db8::/31]: wider than the /32 floor",
    ),
    (
        f'{_VALID}[ips]\n"::ffff:192.0.2.0/120" = "y"\n',
        "invalid_ip_range [ips.::ffff:192.0.2.0/120]: write an IPv4-mapped range as IPv4",
    ),
    (
        f'{_VALID}[ips]\n"2001:DB8::/32" = "y"\n"2001:db8:0::/32" = "z"\n',
        "duplicate_key [ips.2001:DB8::/32]: the same range written twice",
    ),
    (
        f"{_VALID}[fetch]\nhost = 1\n",
        "invalid_fetch_value [fetch.host]: the value must be a string",
    ),
    (
        f'{_VALID}[fetch]\nuser = "a b"\n',
        "invalid_fetch_value [fetch.user]: " "the value must have 1 to 253 characters and no space",
    ),
    (
        f'{_VALID}[fetch]\nfolder = ""\n',
        "invalid_fetch_value [fetch.folder]: the value must have 1 to 253 characters",
    ),
    (
        f'{_VALID}[fetch]\nfolder = "a\\nb"\n',
        "forbidden_character [fetch.folder]: control or format character",
    ),
    (
        f"{_VALID}[fetch]\nport = 0\n",
        "invalid_fetch_value [fetch.port]: the port must be a whole number 1-65535",
    ),
    (f"{_VALID}[fetch]\nhots = 1\n", 'unknown_key [fetch.hots]: did you mean "host"?'),
    (
        f"{_VALID}[fetch]\nto = 1\n",
        "unknown_key [fetch.to]: allowed keys: host, user, port, folder",
    ),
    (
        f'{_VALID}[fetch]\npassword = "hunter2"\n',
        "password_not_allowed [fetch.password]: "
        "the password is never kept in the file: use the prompt or --password-file",
    ),
    (
        f'{_VALID}[[domains]]\ndomain = "example.net"\n',
        "domain_conflict [domain]: "
        "use either domains or the top-level domain, senders, spf and ips, not both",
    ),
    ("domains = [1]\n", "wrong_type [domains]: domains must be an array of tables"),
    ("domains = []\n", "no_domains [domains]: the array has no entry"),
    ("[[domains]]\n" * 51, "too_many_domains [domains]: more than 50 entries"),
    (
        '[[domains]]\ndomain = "example.net"\n' * 2,
        "duplicate_domain [domains[2].domain]: example.net is listed twice",
    ),
    (
        '[[domains]]\ndomain = "example.net"\nfetchh = 1\n',
        "unknown_key [domains[1].fetchh]: allowed keys: domain, senders, spf, ips",
    ),
]


@pytest.mark.parametrize(
    ("text", "expected"),
    _REFUSALS,
    ids=[f"{n} {expected.partition(': ')[0]}" for n, (_, expected) in enumerate(_REFUSALS)],
)
def test_each_refusal_says_exactly_this(tmp_path: Path, text: str | bytes, expected: str) -> None:
    """The user reads the detail on the error line, so a refusal is compared whole."""
    assert str(refusal(write(tmp_path, text))) == expected


def test_the_same_refusal_about_a_flag_names_the_flag() -> None:
    """``check_domain`` puts the name it was given in both of its own refusals."""
    with pytest.raises(ConfigError) as not_text:
        check_domain(42, key="--domain")
    with pytest.raises(ConfigError) as not_a_name:
        check_domain("localhost", key="--domain")

    assert str(not_text.value) == "invalid_domain [--domain]: the domain must be a string"
    assert str(not_a_name.value) == "invalid_domain [--domain]: not a plausible host name"


def test_two_unknown_keys_report_the_same_one_in_any_order(tmp_path: Path) -> None:
    """Top-level keys are visited in sorted order, as those of ``[fetch]`` are."""
    keys = ("zzz = 1", "aaa = 2")
    found = {
        refusal(write(tmp_path, f"{_VALID}{first}\n{second}\n")).key
        for first, second in (keys, keys[::-1])
    }

    assert found == {"aaa"}


# ---------------------------------------------------------------------------
# The domain (RF-02, RF-04)
# ---------------------------------------------------------------------------

# Every printable ASCII character, to ask which ones a name accepts in each place.
_PRINTABLE = string.ascii_letters + string.digits + string.punctuation + " "


def _accepted(pattern: str) -> str:
    """
    List the printable ASCII characters a domain accepts in one place.

    Args:
        pattern (str): A domain with ``{}`` in the place to ask about.

    Returns:
        str: The characters ``check_domain`` took there, in the order of ``_PRINTABLE``.
    """
    taken = ""
    for char in _PRINTABLE:
        try:
            check_domain(pattern.replace("{}", char))
        except ConfigError:
            continue
        taken += char
    return taken


@pytest.mark.parametrize(
    ("pattern", "extra"),
    [("x.{}b.com", ""), ("x.a{}.com", ""), ("x.{}.com", ""), ("x.a{}b.com", "-.")],
    ids=["first", "last", "only", "inside"],
)
def test_a_label_accepts_exactly_letters_digits_and_an_inner_hyphen(
    pattern: str, extra: str
) -> None:
    """Asked of every printable character, so no symbol gets in and no letter is left out."""
    assert _accepted(pattern) == string.ascii_letters + string.digits + extra


@pytest.mark.parametrize("raw", ["Example.COM.", "  example.com  ", "EXAMPLE.com", "example.com."])
def test_the_domain_is_normalized_like_ingest_does(tmp_path: Path, raw: str) -> None:
    """The loaded domain is the one ``ingest`` would use for the same text."""
    config = load_one(write(tmp_path, f'domain = "{raw}"\n'))

    assert config.domain == "example.com"
    assert config.domain == normalize_domain(raw)


def test_a_missing_domain_is_refused(tmp_path: Path) -> None:
    """Without a domain the tool has nothing to report on."""
    error = refusal(write(tmp_path, "[senders]\n"))

    assert error.reason is ConfigReason.MISSING_DOMAIN
    assert error.key == "domain"


@pytest.mark.parametrize(
    "line",
    [
        'domain = ""',
        'domain = "   "',
        "domain = 42",
        'domain = ["example.com"]',
        'domain = "https://example.com"',
        'domain = "example.com/path"',
        'domain = "user@example.com"',
        'domain = "example.com:25"',
        'domain = "a..com"',
        'domain = "ex ample.com"',
        'domain = "exam\\nple.com"',
        'domain = "exa\\u0000mple.com"',
        'domain = "localhost"',
        'domain = "com"',
        'domain = "-a.example.com"',
        'domain = "a-.example.com"',
        f'domain = "{"a" * 64}.com"',
        f'domain = "{".".join(["a" * 63] * 3 + ["b" * 62])}"',
    ],
    ids=[
        "empty",
        "blank",
        "integer",
        "list",
        "scheme",
        "path",
        "at-sign",
        "port",
        "empty-label",
        "space",
        "line-break",
        "control",
        "single-label",
        "tld-only",
        "leading-hyphen",
        "trailing-hyphen",
        "label-64",
        "name-254",
    ],
)
def test_a_domain_that_is_not_a_host_name_is_refused(tmp_path: Path, line: str) -> None:
    """Every shape that cannot be a DMARC domain fails the same label rule."""
    error = refusal(write(tmp_path, line + "\n"))

    assert error.reason is ConfigReason.INVALID_DOMAIN
    assert error.key == "domain"


def test_the_longest_valid_name_is_accepted(tmp_path: Path) -> None:
    """253 characters with labels of at most 63 is the edge that still loads."""
    name = ".".join(["a" * 63] * 3 + ["b" * 61])
    assert len(name) == 253

    assert load_one(write(tmp_path, f'domain = "{name}"\n')).domain == name


@pytest.mark.parametrize(
    "raw", ["faß.example", chr(0x212A) + "ample.com", "a" + chr(0x3002) + "b.example"]
)
def test_a_domain_that_changes_in_conversion_is_refused_with_the_punycode_advice(
    tmp_path: Path, raw: str
) -> None:
    """Reports carry the ``xn--`` form; a name that would change on the way is not guessed."""
    error = refusal(write(tmp_path, f'domain = "{raw}"\n'))

    assert error.reason is ConfigReason.NON_ASCII_DOMAIN
    assert error.key == "domain"
    assert "xn--" in error.detail


def test_an_internationalized_domain_in_the_file_is_stored_in_its_xn_form(tmp_path: Path) -> None:
    """The name is written as the person reads it and compared as reports spell it (RF-03)."""
    config = load_one(write(tmp_path, 'domain = "bücher.example"\n'))

    assert config.domain == "xn--bcher-kva.example"


# ---------------------------------------------------------------------------
# The domain rules on a bare value (ADR-7)
# ---------------------------------------------------------------------------


def test_check_domain_normalizes_like_the_loader() -> None:
    """A value from a flag gets the same normalization as the one from the file."""
    assert check_domain(" Example.COM. ") == "example.com"


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (42, ConfigReason.INVALID_DOMAIN),
        ("", ConfigReason.INVALID_DOMAIN),
        ("https://example.com", ConfigReason.INVALID_DOMAIN),
        ("a..com", ConfigReason.INVALID_DOMAIN),
        ("localhost", ConfigReason.INVALID_DOMAIN),
        ("a" * 64 + ".com", ConfigReason.INVALID_DOMAIN),
        ("faß.example", ConfigReason.NON_ASCII_DOMAIN),
        (chr(0x212A) + "ample.com", ConfigReason.NON_ASCII_DOMAIN),
    ],
    ids=[
        "integer",
        "empty",
        "scheme",
        "empty-label",
        "single-label",
        "label-64",
        "sharp-s",
        "kelvin-sign",
    ],
)
def test_check_domain_refuses_what_the_loader_refuses(value: object, reason: ConfigReason) -> None:
    """The same inputs fail with the same reasons, so the flag and the file agree."""
    with pytest.raises(ConfigError) as caught:
        check_domain(value)

    assert caught.value.reason is reason


# Written as code points so the source stays readable: the Kelvin sign lower-cases to an ASCII
# ``k``, and the Cyrillic letter looks exactly like the Latin ``a`` (the look-alike of ADR-2).
_KELVIN = chr(0x212A)
_CYRILLIC_A = chr(0x0430)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("bücher.example", "xn--bcher-kva.example"),
        ("BÜCHER.example", "xn--bcher-kva.example"),
        ("xn--bcher-kva.example", "xn--bcher-kva.example"),
        ("  bücher.example.  ", "xn--bcher-kva.example"),
        ("日本語.jp", "xn--wgv71a119e.jp"),
        ("mail.bücher.example", "mail.xn--bcher-kva.example"),
        ("bücher.xn--80ak6aa92e.com", "xn--bcher-kva.xn--80ak6aa92e.com"),
    ],
    ids=["lower", "upper", "xn-form", "spaces-and-dot", "cjk", "subdomain", "mixed-labels"],
)
def test_check_domain_converts_an_internationalized_name(value: str, expected: str) -> None:
    """The name is stored as reports spell it; the ``xn--`` form is left as it is."""
    assert check_domain(value) == expected


def test_both_spellings_of_one_name_are_the_same_domain() -> None:
    """What the person types and what reports carry compare equal after conversion (RF-03)."""
    assert check_domain("bücher.example") == check_domain("xn--bcher-kva.example")


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("faß.example", ConfigReason.NON_ASCII_DOMAIN),
        ("fa" + chr(0x3C2) + ".example", ConfigReason.NON_ASCII_DOMAIN),
        (_KELVIN + "ample.example", ConfigReason.NON_ASCII_DOMAIN),
        (chr(0x130) + "stanbul.example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" + chr(0x3002) + "b.example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" + chr(0x378) + ".example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" + chr(0x1F600) + ".example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" + chr(0xE000) + ".example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" + chr(0x200D) + "b.example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" + chr(0xA0) + "b.example", ConfigReason.NON_ASCII_DOMAIN),
        ("a" * 64 + "ü.example", ConfigReason.NON_ASCII_DOMAIN),
        ("ü" * 60 + ".example", ConfigReason.NON_ASCII_DOMAIN),
        ("ü..example", ConfigReason.INVALID_DOMAIN),
        ("ü b.example", ConfigReason.INVALID_DOMAIN),
        ("ü.", ConfigReason.INVALID_DOMAIN),
    ],
    ids=[
        "sharp-s",
        "final-sigma",
        "kelvin-sign",
        "dotted-capital-i",
        "ideographic-full-stop",
        "unassigned",
        "newer-than-unicode-3.2",
        "private-use",
        "joiner",
        "no-break-space",
        "label-64",
        "label-too-long-once-converted",
        "empty-label",
        "space-inside",
        "single-label",
    ],
)
def test_check_domain_refuses_a_name_that_cannot_be_converted_as_written(
    value: str, reason: ConfigReason
) -> None:
    """A name that would change, or fail, in conversion is refused, never guessed (ADR-2)."""
    with pytest.raises(ConfigError) as caught:
        check_domain(value, key="--domain")

    assert caught.value.reason is reason
    assert caught.value.key == "--domain"


def test_a_look_alike_from_another_script_converts_to_a_different_name() -> None:
    """A Cyrillic a in ``example`` is not the Latin one: it must not match the real domain."""
    assert check_domain(f"ex{_CYRILLIC_A}mple.com") == "xn--exmple-4nf.com"


def test_the_refusal_of_a_name_that_changes_gives_the_xn_advice() -> None:
    """The detail tells the person what to do, in the one form that is accepted as typed."""
    with pytest.raises(ConfigError) as caught:
        check_domain("faß.example")

    assert "xn--" in caught.value.detail


def test_an_internationalized_spf_key_is_converted_and_checked_against_the_domain(
    tmp_path: Path,
) -> None:
    """The ``[spf]`` keys go through the same rule, and must be within the converted domain."""
    text = 'domain = "bücher.example"\n[spf]\n"mail.bücher.example" = "Example Relay"\n'

    config = load_one(write(tmp_path, text))

    assert dict(config.spf) == {"mail.xn--bcher-kva.example": "Example Relay"}


def test_an_internationalized_spf_key_outside_the_domain_is_foreign(tmp_path: Path) -> None:
    """After conversion the key is not below the domain, so it is refused as any foreign key."""
    text = 'domain = "bücher.example"\n[spf]\n"mail.münchen.example" = "Example Relay"\n'

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.FOREIGN_SPF_DOMAIN


def test_check_domain_reports_the_key_it_was_given() -> None:
    """The refusal names the flag when the value came from one, and ``domain`` by default."""
    with pytest.raises(ConfigError) as default:
        check_domain("localhost")
    with pytest.raises(ConfigError) as flag:
        check_domain("localhost", key="--domain")

    assert default.value.key == "domain"
    assert flag.value.key == "--domain"


def test_check_domain_cleans_a_hostile_key() -> None:
    """The key is cleaned like any key of a ``ConfigError``: a flag name is still text."""
    with pytest.raises(ConfigError) as caught:
        check_domain("localhost", key="--do\nmain‮")

    assert caught.value.key == "--do main"


@pytest.mark.parametrize(
    ("key", "suggestion"),
    [("domian", "domain"), ("sender", "senders")],
    ids=["domain", "senders"],
)
def test_an_unknown_key_is_refused_and_a_close_one_is_suggested(
    tmp_path: Path, key: str, suggestion: str
) -> None:
    """A typo must not silently turn every sender into unknown (ADR-1)."""
    error = refusal(write(tmp_path, f'{_VALID}{key} = "x"\n'))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == key
    assert error.detail == f'did you mean "{suggestion}"?'


def test_an_unrelated_unknown_key_has_no_suggestion(tmp_path: Path) -> None:
    """Only a close match is offered; a guess that is far off would mislead."""
    error = refusal(write(tmp_path, f"{_VALID}colour = 1\n"))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.detail == "allowed keys: domain, senders, spf, ips, fetch, domains"


def test_an_unknown_table_is_refused_like_an_unknown_key(tmp_path: Path) -> None:
    """The format defines three top-level keys; a table of another name is not one of them."""
    error = refusal(write(tmp_path, f"{_VALID}[sender]\nresend = 'Example Mailer'\n"))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == "sender"


def test_a_hostile_unknown_key_is_cleaned_in_the_error(tmp_path: Path) -> None:
    """The key is arbitrary text from the file; the error must be safe to print (RF-05)."""
    hostile = "a\\nb\\u202ec\\u0085" + "x" * 300
    error = refusal(write(tmp_path, f'{_VALID}"{hostile}" = 1\n'))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == "a bc" + "x" * 96


# ---------------------------------------------------------------------------
# The selector map (RF-03, RF-04, RF-05)
# ---------------------------------------------------------------------------


def test_selectors_are_stored_lower_case_and_the_map_is_read_only(tmp_path: Path) -> None:
    """Lookups are case-insensitive because the stored keys are all lower case."""
    config = load_one(write(tmp_path, f'{_VALID}[senders]\nResend = "Example Mailer"\n'))

    assert dict(config.senders) == {"resend": "Example Mailer"}
    with pytest.raises(TypeError):
        config.senders["zoho"] = "x"  # type: ignore[index]  # the map is a read-only view


@pytest.mark.parametrize("first", ["Resend", "resend"])
def test_selectors_differing_only_by_case_are_a_duplicate(tmp_path: Path, first: str) -> None:
    """Keeping one silently would be a guess; the same one is named whichever comes first."""
    second = "resend" if first == "Resend" else "Resend"
    error = refusal(write(tmp_path, f'{_VALID}[senders]\n"{first}" = "One"\n"{second}" = "Two"\n'))

    assert error.reason is ConfigReason.DUPLICATE_SELECTOR
    assert error.key == "resend"


@pytest.mark.parametrize(
    "key",
    ['""', '"two words"', '"bad key!"', '"a\\n"', '"sélecteur"', '"a/b"'],
    ids=["empty", "space", "punctuation", "trailing-newline", "non-ascii", "slash"],
)
def test_a_selector_dkim_cannot_have_is_refused(tmp_path: Path, key: str) -> None:
    """Only letters, digits, ``.``, ``-`` and ``_`` are accepted; the whole key is matched."""
    error = refusal(write(tmp_path, f'{_VALID}[senders]\n{key} = "Example Mailer"\n'))

    assert error.reason is ConfigReason.INVALID_SELECTOR


def test_a_selector_accepts_exactly_letters_digits_dot_hyphen_and_underscore(
    tmp_path: Path,
) -> None:
    """Asked of every printable character: a literal TOML key needs no escape but its own quote."""
    taken = ""
    for char in _PRINTABLE.replace("'", ""):
        try:
            load_configs(write(tmp_path, f"{_VALID}[senders]\n'a{char}b' = 'x'\n"))
        except ConfigError as error:
            assert error.reason is ConfigReason.INVALID_SELECTOR
            continue
        taken += char

    assert taken == string.ascii_letters + string.digits + "-._"


def test_senders_that_is_not_a_table_is_refused(tmp_path: Path) -> None:
    """``senders = "x"`` is a type mistake, not an empty map."""
    error = refusal(write(tmp_path, f'{_VALID}senders = "x"\n'))

    assert error.reason is ConfigReason.WRONG_TYPE
    assert error.key == "senders"


@pytest.mark.parametrize(
    "value",
    ["42", '""', '"   "', f'"{"n" * (MAX_SERVICE_NAME + 1)}"', '["a"]', "{ x = 'y' }"],
    ids=["integer", "empty", "blank", "101-characters", "list", "nested-table"],
)
def test_a_service_name_that_is_not_a_usable_string_is_refused(tmp_path: Path, value: str) -> None:
    """The name is what the owner will read in the summary: it must be a short, real string."""
    error = refusal(write(tmp_path, f"{_VALID}[senders]\nresend = {value}\n"))

    assert error.reason is ConfigReason.INVALID_SERVICE_NAME
    assert error.key == "resend"


def test_a_dotted_key_is_read_as_a_nested_table_and_refused(tmp_path: Path) -> None:
    """``a.b = "x"`` is TOML for a table ``a``; nested forms are reserved for later (RF-04)."""
    error = refusal(write(tmp_path, f'{_VALID}[senders]\na.b = "x"\n'))

    assert error.reason is ConfigReason.INVALID_SERVICE_NAME
    assert error.key == "a"


def test_a_quoted_dotted_selector_is_accepted(tmp_path: Path) -> None:
    """The way to write a selector that contains a dot, as the README will say."""
    config = load_one(write(tmp_path, f'{_VALID}[senders]\n"a.b" = "Example Campaigns"\n'))

    assert dict(config.senders) == {"a.b": "Example Campaigns"}


@pytest.mark.parametrize(
    "escape",
    ["\\n", "\\r", "\\t", "\\u202e", "\\u0085", "\\u200b", "\\u2028"],
    ids=["line-feed", "carriage-return", "tab", "bidi-override", "c1", "zero-width", "separator"],
)
def test_a_forbidden_character_in_a_service_name_is_refused(tmp_path: Path, escape: str) -> None:
    """A name is written on purpose, so a control character is a mistake to fix, not to repair."""
    error = refusal(write(tmp_path, f'{_VALID}[senders]\nresend = "Example{escape}Mailer"\n'))

    assert error.reason is ConfigReason.FORBIDDEN_CHARACTER
    assert error.key == "resend"


def test_a_service_name_is_stripped_when_stored(tmp_path: Path) -> None:
    """Spaces around a name are padding, not part of it."""
    config = load_one(write(tmp_path, f'{_VALID}[senders]\nresend = "  Example Mailer  "\n'))

    assert dict(config.senders) == {"resend": "Example Mailer"}


@pytest.mark.parametrize("padding", ["", "  "], ids=["bare", "padded"])
def test_a_name_of_exactly_the_limit_is_accepted(tmp_path: Path, padding: str) -> None:
    """The limit is inclusive, and the spaces that are stripped do not count."""
    name = "n" * MAX_SERVICE_NAME

    config = load_one(write(tmp_path, f'{_VALID}[senders]\nresend = "{padding}{name}{padding}"\n'))

    assert config.senders["resend"] == name


@pytest.mark.parametrize("senders", ["", "[senders]\n"], ids=["absent", "empty"])
def test_an_absent_or_empty_senders_table_is_accepted(tmp_path: Path, senders: str) -> None:
    """A first run on a new domain is a legitimate case: every sender will be unknown."""
    config = load_one(write(tmp_path, _VALID + senders))

    assert dict(config.senders) == {}


# ---------------------------------------------------------------------------
# The [fetch] table (spec 003 ADR-7, spec 009 ADR-12)
# ---------------------------------------------------------------------------


def test_a_file_without_a_fetch_table_gives_empty_settings(tmp_path: Path) -> None:
    """Absent is not an error: every field stays ``None`` for the flags and defaults to fill."""
    config = load_one(write(tmp_path, _VALID))

    assert config.fetch == FetchSettings()


def test_the_four_keys_of_the_fetch_table_are_read(tmp_path: Path) -> None:
    """Host, user, port and folder come back as the file wrote them, stripped."""
    table = '[fetch]\nhost = " imap.example.com "\nuser = "reports"\nport = 143\nfolder = "DMARC"\n'

    config = load_one(write(tmp_path, _VALID + table))

    assert config.fetch == FetchSettings("imap.example.com", "reports", 143, "DMARC")


def test_a_fetch_table_may_hold_only_some_keys(tmp_path: Path) -> None:
    """The flags fill the rest, so a partial table is valid."""
    config = load_one(write(tmp_path, f'{_VALID}[fetch]\nhost = "imap.example.com"\n'))

    assert config.fetch == FetchSettings(host="imap.example.com")


def test_a_folder_name_may_hold_a_space(tmp_path: Path) -> None:
    """Only a host and a login are one word; a mailbox folder is not."""
    config = load_one(write(tmp_path, f'{_VALID}[fetch]\nfolder = "DMARC reports"\n'))

    assert config.fetch.folder == "DMARC reports"


def test_fetch_that_is_not_a_table_is_refused(tmp_path: Path) -> None:
    """``fetch = "x"`` is a mistake the loader names instead of ignoring."""
    error = refusal(write(tmp_path, 'fetch = "x"\n' + _VALID))

    assert error.reason is ConfigReason.WRONG_TYPE
    assert error.key == "fetch"


@pytest.mark.parametrize(
    "key", ["password", "Password", "passwd", "imap_pass", "secret", "my_SECRET", "token", "xToken"]
)
def test_a_key_that_would_hold_a_password_is_refused_by_name(tmp_path: Path, key: str) -> None:
    """The password never lives in the file; the refusal says where it goes."""
    error = refusal(write(tmp_path, f'{_VALID}[fetch]\n{key} = "hunter2"\n'))

    assert error.reason is ConfigReason.PASSWORD_NOT_ALLOWED
    assert error.key == f"fetch.{key}"
    assert error.detail == (
        "the password is never kept in the file: use the prompt or --password-file"
    )


def test_an_unknown_fetch_key_is_refused_and_a_close_one_is_suggested(tmp_path: Path) -> None:
    """The strict reading of the file reaches inside ``[fetch]``."""
    error = refusal(write(tmp_path, f'{_VALID}[fetch]\nhots = "imap.example.com"\n'))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == "fetch.hots"
    assert error.detail == 'did you mean "host"?'


@pytest.mark.parametrize("key", ["to", "since", "limit", "cafile"])
def test_the_other_flags_are_not_keys_of_the_table(tmp_path: Path, key: str) -> None:
    """A path or a date does not belong in a shared file (ADR-12)."""
    error = refusal(write(tmp_path, f"{_VALID}[fetch]\n{key} = 1\n"))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == f"fetch.{key}"


@pytest.mark.parametrize(
    "line",
    [
        "host = 1",
        'host = ""',
        'host = "   "',
        'host = "imap example.com"',
        'host = "imap\u00a0example.com"',
        f'host = "{"h" * 254}"',
        f'folder = "{"f" * 254}"',
        'user = ["a"]',
        'user = "a b"',
        'folder = ""',
        "folder = 7",
        'port = "993"',
        "port = 0",
        "port = 65536",
        "port = true",
        "port = 993.0",
    ],
)
def test_a_fetch_value_of_the_wrong_kind_is_refused(tmp_path: Path, line: str) -> None:
    """The same ranges the flags have: a string where a string goes, a port in 1..65535."""
    error = refusal(write(tmp_path, f"{_VALID}[fetch]\n{line}\n"))

    assert error.reason is ConfigReason.INVALID_FETCH_VALUE
    assert error.key == f"fetch.{line.split()[0]}"


@pytest.mark.parametrize("padding", ["", "  "], ids=["bare", "padded"])
@pytest.mark.parametrize("key", ["host", "user", "folder"])
def test_a_fetch_value_of_exactly_the_limit_is_accepted(
    tmp_path: Path, key: str, padding: str
) -> None:
    """253 characters, and the spaces around them are not part of the value."""
    value = "v" * 253

    config = load_one(write(tmp_path, f'{_VALID}[fetch]\n{key} = "{padding}{value}{padding}"\n'))

    assert getattr(config.fetch, key) == value


def test_the_edges_of_the_port_are_accepted(tmp_path: Path) -> None:
    """1 and 65535 are ports."""
    for port in (1, 65535):
        config = load_one(write(tmp_path, f"{_VALID}[fetch]\nport = {port}\n"))
        assert config.fetch.port == port


@pytest.mark.parametrize("key", ["host", "user", "folder"])
@pytest.mark.parametrize("escape", ["\\n", "\\u202e", "\\u0085", "\\u200b"])
def test_a_control_or_format_character_in_a_fetch_value_is_refused(
    tmp_path: Path, key: str, escape: str
) -> None:
    """A line break in a folder would end the IMAP command line and start another one."""
    error = refusal(write(tmp_path, f'{_VALID}[fetch]\n{key} = "a{escape}b"\n'))

    assert error.reason is ConfigReason.FORBIDDEN_CHARACTER
    assert error.key == f"fetch.{key}"


def test_the_fetch_table_is_checked_after_the_senders(tmp_path: Path) -> None:
    """The fixed order grows by one step: file, parse, keys, domain, senders, fetch."""
    text = f"{_VALID}[senders]\nresend = 42\n[fetch]\nport = 0\n"

    assert refusal(write(tmp_path, text)).reason is ConfigReason.INVALID_SERVICE_NAME


def test_two_bad_fetch_keys_report_the_same_one_in_any_order(tmp_path: Path) -> None:
    """Keys are visited in sorted order, not in the order of the file."""
    keys = ("zzz = 1", "aaa = 2")
    found = {
        refusal(write(tmp_path, f"{_VALID}[fetch]\n{first}\n{second}\n")).key
        for first, second in (keys, keys[::-1])
    }

    assert found == {"fetch.aaa"}


# ---------------------------------------------------------------------------
# Order and determinism (RF-07, RNF-05)
# ---------------------------------------------------------------------------


def test_a_file_with_two_problems_reports_the_same_one_in_any_order(tmp_path: Path) -> None:
    """The first problem found does not depend on the order of the lines (RF-07)."""
    lines = ['domain = "localhost"', "colour = 1", "[senders]", "resend = 42"]
    reasons = set()
    for ordered in (lines, [lines[1], lines[0], lines[2], lines[3]]):
        reasons.add(refusal(write(tmp_path, "\n".join(ordered) + "\n")).reason)

    assert reasons == {ConfigReason.UNKNOWN_KEY}


def test_the_domain_is_checked_before_the_senders(tmp_path: Path) -> None:
    """The fixed order: file, parse, keys, domain, senders."""
    error = refusal(write(tmp_path, 'domain = "localhost"\n[senders]\nresend = 42\n'))

    assert error.reason is ConfigReason.INVALID_DOMAIN


def test_two_bad_selectors_report_the_same_one_in_any_order(tmp_path: Path) -> None:
    """Selectors are visited in sorted order, not in the order of the file."""
    keys = ('"b" = 1', '"a" = 2')
    found = {
        refusal(write(tmp_path, f"{_VALID}[senders]\n{first}\n{second}\n")).key
        for first, second in (keys, keys[::-1])
    }

    assert found == {"a"}


def test_the_same_content_in_two_orders_gives_equal_configs(tmp_path: Path) -> None:
    """Equal values whatever the order of the keys (RNF-05)."""
    one = write(
        tmp_path,
        f'{_VALID}[senders]\nzoho = "Example Mail"\nresend = "Example Mailer"\n',
        "one.toml",
    )
    other = write(
        tmp_path,
        f'{_VALID}[senders]\nresend = "Example Mailer"\nzoho = "Example Mail"\n',
        "other.toml",
    )

    assert load_one(one) == load_one(other)
    assert list(load_one(one).senders) == ["resend", "zoho"]


@pytest.mark.parametrize(
    ("table", "keys", "stored"),
    [
        ("senders", ("Zoho", "resend"), ["resend", "zoho"]),
        ("spf", ("Z.example.com", "a.example.com"), ["a.example.com", "z.example.com"]),
        ("ips", ("2001:DB8:B::/48", "2001:db8:a::/48"), ["2001:db8:a::/48", "2001:db8:b::/48"]),
    ],
    ids=["senders", "spf", "ips"],
)
def test_each_map_is_stored_in_order_whatever_the_case_of_its_keys(
    tmp_path: Path, table: str, keys: tuple[str, str], stored: list[str]
) -> None:
    """A capital letter does not move a key: the order is the one of the lower-case text."""
    for first, second in (keys, keys[::-1]):
        text = f'{_VALID}[{table}]\n"{first}" = "One"\n"{second}" = "Two"\n'
        config = load_one(write(tmp_path, text))
        found = config.ranges if table == "ips" else getattr(config, table)
        assert [str(key) for key in found] == stored


@pytest.mark.parametrize(
    ("table", "keys", "named"),
    [
        ("senders", ("Resend", "resend"), "resend"),
        ("spf", ("Mail.example.com", "mail.example.com"), "spf.mail.example.com"),
        ("ips", ("2001:DB8::/32", "2001:db8::/32"), "ips.2001:db8::/32"),
    ],
    ids=["senders", "spf", "ips"],
)
def test_a_duplicate_names_the_same_key_in_any_order(
    tmp_path: Path, table: str, keys: tuple[str, str], named: str
) -> None:
    """Two keys equal but for case are visited in one order, so one of them is always the named."""
    for first, second in (keys, keys[::-1]):
        text = f'{_VALID}[{table}]\n"{first}" = "One"\n"{second}" = "Two"\n'
        assert refusal(write(tmp_path, text)).key == named


# ---------------------------------------------------------------------------
# The [spf] and [ips] tables (RF-09, ADR-8)
# ---------------------------------------------------------------------------


def test_a_file_without_the_new_tables_loads_with_both_maps_empty(tmp_path: Path) -> None:
    """Every file written before the amendment loads as before."""
    config = load_one(write(tmp_path, _VALID))

    assert config.spf == {}
    assert config.ranges == {}
    assert config.range_lengths == {}


def test_both_tables_are_read_normalized_and_read_only(tmp_path: Path) -> None:
    """Domains are lower case without the dot, ranges canonical, keys and names stripped."""
    text = (
        f'{_VALID}[spf]\n"Bounce.Example.COM." = "  Example Relay "\n'
        '[ips]\n" 192.0.2.0/24 " = "Example Office"\n"2001:DB8::/32" = "Example v6"\n'
        '"198.51.100.7" = "Example Host"\n'
    )
    config = load_one(write(tmp_path, text))

    assert dict(config.spf) == {"bounce.example.com": "Example Relay"}
    assert dict(config.ranges) == {
        ip_network("192.0.2.0/24"): "Example Office",
        ip_network("2001:db8::/32"): "Example v6",
        ip_network("198.51.100.7/32"): "Example Host",
    }
    assert config.range_lengths == {4: (32, 24), 6: (32,)}
    with pytest.raises(TypeError):
        config.spf["x.example.com"] = "x"  # type: ignore[index]  # read-only on purpose
    with pytest.raises(TypeError):
        config.ranges[ip_network("192.0.2.0/24")] = "x"  # type: ignore[index]  # read-only


def test_the_apex_domain_is_a_valid_spf_key(tmp_path: Path) -> None:
    """The configured domain itself is an SPF domain of the owner."""
    config = load_one(write(tmp_path, f'{_VALID}[spf]\n"example.com" = "Example Mail"\n'))

    assert dict(config.spf) == {"example.com": "Example Mail"}


@pytest.mark.parametrize(
    ("key", "reason"),
    [
        ("example.org", ConfigReason.FOREIGN_SPF_DOMAIN),
        ("notexample.com", ConfigReason.FOREIGN_SPF_DOMAIN),
        ("example.com.evil.net", ConfigReason.FOREIGN_SPF_DOMAIN),
        ("localhost", ConfigReason.INVALID_SPF_DOMAIN),
        ("a b.example.com", ConfigReason.INVALID_SPF_DOMAIN),
        ("https://x.example.com", ConfigReason.INVALID_SPF_DOMAIN),
        ("a..example.com", ConfigReason.INVALID_SPF_DOMAIN),
        ("faß.example.com", ConfigReason.NON_ASCII_DOMAIN),
    ],
)
def test_a_bad_spf_key_is_refused_with_its_reason_and_the_key(
    tmp_path: Path, key: str, reason: ConfigReason
) -> None:
    """A domain outside the owner's can never align, so it is a refusal, not a dead line."""
    error = refusal(write(tmp_path, f'{_VALID}[spf]\n"{key}" = "Example Relay"\n'))

    assert error.reason is reason
    assert error.key == f"spf.{key}"


def test_two_spellings_of_one_spf_domain_are_a_duplicate(tmp_path: Path) -> None:
    """Case and a trailing dot do not make a second domain."""
    text = f'{_VALID}[spf]\n"Mail.Example.com" = "A"\n"mail.example.com." = "B"\n'

    assert refusal(write(tmp_path, text)).reason is ConfigReason.DUPLICATE_KEY


@pytest.mark.parametrize(
    "key",
    [
        "192.0.2.1/24",
        "10.0.0.0/8",
        "0.0.0.0/0",
        "::/0",
        "2001:db8::/31",
        "2001:db8::/16",
        "not-an-ip",
        "192.0.2.0/33",
    ],
)
def test_a_bad_range_is_refused(tmp_path: Path, key: str) -> None:
    """Host bits, a prefix under the floor and plain text are all `INVALID_IP_RANGE`."""
    error = refusal(write(tmp_path, f'{_VALID}[ips]\n"{key}" = "Example Office"\n'))

    assert error.reason is ConfigReason.INVALID_IP_RANGE
    assert error.key == f"ips.{key}"


def test_the_floor_prefixes_are_accepted_and_one_wider_is_not(tmp_path: Path) -> None:
    """/16 for IPv4 and /32 for IPv6 are the widest allowed."""
    accepted = write(tmp_path, f'{_VALID}[ips]\n"10.1.0.0/16" = "A"\n"2001:db8::/32" = "B"\n')
    wider = write(tmp_path, f'{_VALID}[ips]\n"10.0.0.0/15" = "A"\n', "wider.toml")
    wider_v6 = write(tmp_path, f'{_VALID}[ips]\n"2001:db8::/31" = "A"\n', "wider6.toml")

    assert len(load_one(accepted).ranges) == 2
    assert refusal(wider).key == "ips.10.0.0.0/15"
    assert refusal(wider_v6).key == "ips.2001:db8::/31"


def test_an_ipv4_mapped_range_is_refused_because_it_could_never_match(tmp_path: Path) -> None:
    """The lookup reads a mapped address as IPv4, so a mapped range would be a dead line."""
    error = refusal(write(tmp_path, f'{_VALID}[ips]\n"::ffff:192.0.2.0/120" = "A"\n'))

    assert error.reason is ConfigReason.INVALID_IP_RANGE
    assert "IPv4" in error.detail


def test_two_spellings_of_one_range_are_a_duplicate(tmp_path: Path) -> None:
    """The canonical form decides, not the text."""
    text = f'{_VALID}[ips]\n"2001:DB8::/32" = "A"\n"2001:db8:0::/32" = "B"\n'

    assert refusal(write(tmp_path, text)).reason is ConfigReason.DUPLICATE_KEY


@pytest.mark.parametrize("table", ["spf", "ips"])
def test_a_table_that_is_not_a_table_is_refused(tmp_path: Path, table: str) -> None:
    """`spf = "x"` is a mistake the loader names."""
    error = refusal(write(tmp_path, f'{table} = "x"\n' + _VALID))

    assert error.reason is ConfigReason.WRONG_TYPE
    assert error.key == table


@pytest.mark.parametrize(("table", "key"), [("spf", "mail.example.com"), ("ips", "192.0.2.0/24")])
@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("1", ConfigReason.INVALID_SERVICE_NAME),
        ('""', ConfigReason.INVALID_SERVICE_NAME),
        ('"   "', ConfigReason.INVALID_SERVICE_NAME),
        (f'"{"x" * (MAX_SERVICE_NAME + 1)}"', ConfigReason.INVALID_SERVICE_NAME),
        ('"a\\u202eb"', ConfigReason.FORBIDDEN_CHARACTER),
    ],
)
def test_a_service_name_of_the_new_tables_follows_the_rules_of_senders(
    tmp_path: Path, table: str, key: str, value: str, reason: ConfigReason
) -> None:
    """The three tables share one name check."""
    error = refusal(write(tmp_path, f'{_VALID}[{table}]\n"{key}" = {value}\n'))

    assert error.reason is reason
    assert error.key == f"{table}.{key}"


def test_an_unquoted_dotted_key_gets_a_hint_about_quotes(tmp_path: Path) -> None:
    """TOML reads `a.b = "x"` as nested tables; the refusal says to quote the key."""
    error = refusal(write(tmp_path, f'{_VALID}[spf]\nmail.example.com = "Example Relay"\n'))

    assert error.reason is ConfigReason.INVALID_SERVICE_NAME
    assert "quotes" in error.detail


def test_the_new_tables_are_allowed_keys_and_a_typo_is_still_suggested(tmp_path: Path) -> None:
    """`ip` is not `ips`, and the refusal says which one was meant."""
    error = refusal(write(tmp_path, f'{_VALID}[ip]\n"192.0.2.0/24" = "A"\n'))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.detail == 'did you mean "ips"?'


def test_the_loader_checks_senders_then_spf_then_ranges_then_fetch(tmp_path: Path) -> None:
    """The first problem found follows the fixed order of the steps."""
    ranges_and_fetch = f'{_VALID}[fetch]\nport = 0\n[ips]\n"1.2.3.4/8" = "A"\n'
    spf_ranges_fetch = ranges_and_fetch + '[spf]\n"x.example.org" = "B"\n'
    all_four = spf_ranges_fetch + '[senders]\n"bad key" = "C"\n'

    assert refusal(write(tmp_path, all_four)).reason is ConfigReason.INVALID_SELECTOR
    assert refusal(write(tmp_path, spf_ranges_fetch)).reason is ConfigReason.FOREIGN_SPF_DOMAIN
    assert refusal(write(tmp_path, ranges_and_fetch)).reason is ConfigReason.INVALID_IP_RANGE


def test_the_same_content_in_two_orders_gives_equal_configs_with_the_new_tables(
    tmp_path: Path,
) -> None:
    """Equal values whatever the order of the keys and of the tables (RNF-05)."""
    one = write(
        tmp_path,
        f'{_VALID}[spf]\n"b.example.com" = "B"\n"a.example.com" = "A"\n'
        '[ips]\n"198.51.100.0/24" = "D"\n"192.0.2.0/24" = "C"\n',
        "one.toml",
    )
    other = write(
        tmp_path,
        f'{_VALID}[ips]\n"192.0.2.0/24" = "C"\n"198.51.100.0/24" = "D"\n'
        '[spf]\n"a.example.com" = "A"\n"b.example.com" = "B"\n',
        "other.toml",
    )

    assert load_one(one) == load_one(other)
    assert list(load_one(one).spf) == ["a.example.com", "b.example.com"]


# ---------------------------------------------------------------------------
# Several domains in one file (spec 010, RF-01, ADR-1, ADR-10)
# ---------------------------------------------------------------------------

# Two entries with maps of their own; the same selector is a different service in each.
_TWO_DOMAINS = (
    '[[domains]]\ndomain = "example.com"\n'
    '[domains.senders]\ns1 = "Example Mail"\n'
    '[domains.spf]\n"bounce.example.com" = "Example Bounces"\n'
    '[domains.ips]\n"192.0.2.0/24" = "Office"\n'
    '[[domains]]\ndomain = "example.net"\n'
    '[domains.senders]\ns1 = "Other Mail"\n'
    '[domains.spf]\n"bounce.example.net" = "Other Bounces"\n'
    '[domains.ips]\n"198.51.100.0/24" = "Branch"\n'
)


def test_a_file_of_two_domains_gives_two_configs_with_maps_of_their_own(
    tmp_path: Path,
) -> None:
    """Each entry keeps its senders, its SPF domains and its ranges (RF-01)."""
    first, second = load_configs(write(tmp_path, _TWO_DOMAINS))

    assert (first.domain, second.domain) == ("example.com", "example.net")
    assert dict(first.senders) == {"s1": "Example Mail"}
    assert dict(second.senders) == {"s1": "Other Mail"}
    assert dict(first.spf) == {"bounce.example.com": "Example Bounces"}
    assert dict(second.spf) == {"bounce.example.net": "Other Bounces"}
    assert list(first.ranges) == [ip_network("192.0.2.0/24")]
    assert list(second.ranges) == [ip_network("198.51.100.0/24")]
    with pytest.raises(TypeError):
        second.senders["zoho"] = "x"  # type: ignore[index]  # read-only on purpose
    with pytest.raises(TypeError):
        second.spf["x.example.net"] = "x"  # type: ignore[index]  # read-only on purpose
    with pytest.raises(TypeError):
        second.ranges[ip_network("192.0.2.0/24")] = "x"  # type: ignore[index]  # read-only


def test_the_entries_come_in_the_order_of_the_file_not_sorted(tmp_path: Path) -> None:
    """``example.net`` written first stays first (RNF-03)."""
    text = '[[domains]]\ndomain = "example.net"\n[[domains]]\ndomain = "example.com"\n'

    configs = load_configs(write(tmp_path, text))

    assert [config.domain for config in configs] == ["example.net", "example.com"]


def test_a_file_of_one_domain_is_a_tuple_of_one(tmp_path: Path) -> None:
    """The top-level form is read as before and means one domain (RF-01)."""
    configs = load_configs(write(tmp_path, f'{_VALID}[senders]\ns1 = "Example Mail"\n'))

    assert len(configs) == 1
    assert configs[0].domain == "example.com"
    assert dict(configs[0].senders) == {"s1": "Example Mail"}


def test_a_file_with_one_entry_is_a_tuple_of_one(tmp_path: Path) -> None:
    """One ``[[domains]]`` entry is a valid file of one domain."""
    configs = load_configs(write(tmp_path, '[[domains]]\ndomain = "example.com"\n'))

    assert [config.domain for config in configs] == ["example.com"]


def test_the_fetch_table_at_the_top_level_reaches_every_config(tmp_path: Path) -> None:
    """``[fetch]`` stays at the top level and is the same value in each config (ADR-1)."""
    text = _TWO_DOMAINS + '[fetch]\nhost = "imap.example.invalid"\nuser = "reports"\n'

    first, second = load_configs(write(tmp_path, text))

    assert first.fetch == second.fetch
    assert first.fetch == FetchSettings(host="imap.example.invalid", user="reports")


def test_an_invalid_fetch_table_refuses_a_file_of_several_domains(
    tmp_path: Path,
) -> None:
    """The ``[fetch]`` rules are the same whatever the form of the file."""
    error = refusal(write(tmp_path, _TWO_DOMAINS + "[fetch]\nport = 0\n"))

    assert error.reason is ConfigReason.INVALID_FETCH_VALUE


def test_an_internationalized_entry_is_converted_and_its_spf_keys_follow(
    tmp_path: Path,
) -> None:
    """The conversion of RF-03 reaches an entry and its own ``[spf]`` keys."""
    text = (
        '[[domains]]\ndomain = "bücher.example"\n'
        '[domains.spf]\n"mail.bücher.example" = "Example Mail"\n'
    )

    (config,) = load_configs(write(tmp_path, text))

    assert config.domain == "xn--bcher-kva.example"
    assert list(config.spf) == ["mail.xn--bcher-kva.example"]


@pytest.mark.parametrize(
    ("top_level", "key"),
    [
        ('domain = "example.com"\n', "domain"),
        ('[senders]\ns1 = "Example Mail"\n', "senders"),
        ('[spf]\n"bounce.example.net" = "Example Bounces"\n', "spf"),
        ('[ips]\n"192.0.2.0/24" = "Office"\n', "ips"),
    ],
)
def test_a_top_level_key_beside_domains_is_a_conflict_that_names_it(
    tmp_path: Path, top_level: str, key: str
) -> None:
    """One file is one form or the other, never a blend (RF-01)."""
    text = top_level + '[[domains]]\ndomain = "example.net"\n'

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.DOMAIN_CONFLICT
    assert error.key == key


def test_an_empty_array_of_domains_is_refused(tmp_path: Path) -> None:
    """No domain at all is a typed reason, not a run of nothing (RF-01)."""
    error = refusal(write(tmp_path, "domains = []\n"))

    assert error.reason is ConfigReason.NO_DOMAINS
    assert error.key == "domains"


@pytest.mark.parametrize(
    "text",
    [
        'domains = "example.com"\n',
        'domains = ""\n',
        "domains = 1\n",
        "domains = [1, 2]\n",
        'domains = [1, {domain = "example.com"}]\n',
        "[domains]\n",
        '[domains]\ndomain = "example.com"\n',
        'domains = ["example.com"]\n',
    ],
    ids=["text", "empty-text", "number", "numbers", "mixed", "empty-table", "table", "texts"],
)
def test_domains_that_is_not_an_array_of_tables_is_the_wrong_type(
    tmp_path: Path, text: str
) -> None:
    """Only ``[[domains]]`` (an array of tables) is the form (RF-01)."""
    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.WRONG_TYPE
    assert error.key == "domains"


def test_an_entry_without_a_domain_is_refused_with_its_place(tmp_path: Path) -> None:
    """The key names the entry, counted from 1 as the person counts the blocks."""
    text = '[[domains]]\ndomain = "example.com"\n[[domains]]\n[domains.senders]\ns1 = "A"\n'

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.MISSING_DOMAIN
    assert error.key == "domains[2].domain"


@pytest.mark.parametrize(
    ("first", "second", "named"),
    [
        ("example.com", "example.com", "example.com"),
        ("example.com", "EXAMPLE.com.", "example.com"),
        ("bücher.example", "xn--bcher-kva.example", "xn--bcher-kva.example"),
        ("xn--bcher-kva.example", "BÜCHER.example", "xn--bcher-kva.example"),
    ],
)
def test_two_entries_with_the_same_domain_are_a_duplicate(
    tmp_path: Path, first: str, second: str, named: str
) -> None:
    """After case, the trailing dot and the internationalized form, one name is one entry."""
    text = f'[[domains]]\ndomain = "{first}"\n[[domains]]\ndomain = "{second}"\n'

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.DUPLICATE_DOMAIN
    assert error.key == "domains[2].domain"
    assert named in error.detail


def _entries(count: int) -> str:
    """
    Build a file of ``count`` entries named ``d1.example``, ``d2.example`` and so on.

    Args:
        count (int): How many ``[[domains]]`` entries to write.

    Returns:
        str: The TOML text.
    """
    return "".join(f'[[domains]]\ndomain = "d{n}.example"\n' for n in range(1, count + 1))


def test_fifty_entries_are_accepted_and_fifty_one_are_not(tmp_path: Path) -> None:
    """The cap of ADR-10 is on the entries of the file."""
    assert len(load_configs(write(tmp_path, _entries(MAX_DOMAINS)))) == MAX_DOMAINS

    error = refusal(write(tmp_path, _entries(MAX_DOMAINS + 1), "many.toml"))

    assert error.reason is ConfigReason.TOO_MANY_DOMAINS
    assert error.key == "domains"


def test_the_cap_on_the_entries_comes_before_any_entry_is_read(tmp_path: Path) -> None:
    """Every entry is invalid, so reading even one would give another reason."""
    error = refusal(write(tmp_path, '[[domains]]\ndomain = "localhost"\n' * (MAX_DOMAINS + 1)))

    assert error.reason is ConfigReason.TOO_MANY_DOMAINS


def test_the_steps_inside_an_entry_follow_the_order_of_a_one_domain_file(tmp_path: Path) -> None:
    """Senders, then SPF, then ranges; a problem of an entry comes before one of ``[fetch]``."""
    ranges = '[[domains]]\ndomain = "example.com"\n[domains.ips]\n"1.2.3.4/8" = "A"\n'
    spf = ranges + '[domains.spf]\n"x.example.org" = "B"\n'
    senders = spf + '[domains.senders]\n"bad key" = "C"\n'
    fetch = "[fetch]\nport = 0\n"

    assert refusal(write(tmp_path, senders + fetch)).reason is ConfigReason.INVALID_SELECTOR
    assert refusal(write(tmp_path, spf + fetch)).reason is ConfigReason.FOREIGN_SPF_DOMAIN
    assert refusal(write(tmp_path, ranges + fetch)).reason is ConfigReason.INVALID_IP_RANGE


def test_an_unknown_key_in_an_entry_gets_the_suggestion_of_the_entry_keys(
    tmp_path: Path,
) -> None:
    """The strictness of the top level holds inside an entry, with the entry's place."""
    text = '[[domains]]\ndomain = "example.com"\n[[domains]]\ndomain = "example.net"\nsender = 1\n'

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == "domains[2].sender"
    assert error.detail == 'did you mean "senders"?'


def test_fetch_inside_an_entry_is_an_unknown_key(tmp_path: Path) -> None:
    """``[fetch]`` has no domain: it lives at the top level only."""
    text = '[[domains]]\ndomain = "example.com"\n[domains.fetch]\nhost = "imap.example.invalid"\n'

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.UNKNOWN_KEY
    assert error.key == "domains[1].fetch"


def test_an_spf_key_of_another_entry_is_foreign_to_this_one(tmp_path: Path) -> None:
    """Within-the-domain is checked against the entry's own domain (RF-01)."""
    text = (
        '[[domains]]\ndomain = "example.com"\n'
        '[[domains]]\ndomain = "example.net"\n'
        '[domains.spf]\n"bounce.example.com" = "Example Bounces"\n'
    )

    error = refusal(write(tmp_path, text))

    assert error.reason is ConfigReason.FOREIGN_SPF_DOMAIN
    assert error.key == "domains[2].spf.bounce.example.com"


@pytest.mark.parametrize(
    ("table", "reason", "key"),
    [
        ('senders = "x"\n', ConfigReason.WRONG_TYPE, "domains[2].senders"),
        (
            '[domains.senders]\n"bad key" = "A"\n',
            ConfigReason.INVALID_SELECTOR,
            "domains[2].bad key",
        ),
        (
            '[domains.ips]\n"192.0.2.1/24" = "A"\n',
            ConfigReason.INVALID_IP_RANGE,
            "domains[2].ips.192.0.2.1/24",
        ),
    ],
)
def test_a_refusal_inside_an_entry_names_the_entry_and_yields_no_partial_tuple(
    tmp_path: Path, table: str, reason: ConfigReason, key: str
) -> None:
    """The first entry is fine, the second is not: nothing is returned (RF-01)."""
    text = '[[domains]]\ndomain = "example.com"\n[[domains]]\ndomain = "example.net"\n' + table

    error = refusal(write(tmp_path, text))

    assert error.reason is reason
    assert error.key == key
