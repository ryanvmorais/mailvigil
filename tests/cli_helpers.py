"""
Helpers shared by the tests that run the commands through ``main(argv)``.

They write synthetic files in a folder the test owns: a configuration that names the selector of
the synthetic reports, and one daily report of ``example.com`` for each day of a window. Domains
and addresses are invented (``example.com``, ``example.net``; ``192.0.2.0/24``; RNF-06).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from mailvigil.verdict import MIN_DAYS_SPANNED, MIN_MESSAGES

# Seconds in a day; the synthetic reports are one per day.
_DAY = 86400

# The first second of the synthetic window.
_START = 1790000000

#: The days a "long" window spans: exactly the minimum the first rule asks for.
LONG = MIN_DAYS_SPANNED

# Messages per daily report that put the whole window over the volume rule with room to spare.
_PER_DAY = -(-MIN_MESSAGES // LONG) + 10

ReportXml = Callable[..., bytes]
RecordXml = Callable[..., str]


def write_config(path: Path) -> Path:
    """
    Write a configuration file that names the selector of the synthetic reports.

    Args:
        path (Path): Where to write the file.

    Returns:
        Path: The file written.
    """
    path.write_text(
        'domain = "example.com"\n\n[senders]\ns1 = "Example Mail"\n',
        encoding="utf-8",
    )
    return path


def write_window(
    folder: Path,
    make_report_xml: ReportXml,
    make_record_xml: RecordXml,
    *,
    days: int,
    count: int = _PER_DAY,
    failing: bool = False,
    policy: str = "none",
    domain: str = "example.com",
    reporter: str = "Example Mail",
    host: str = "example.net",
    first_day: int = 0,
) -> Path:
    """
    Write one daily report of a domain for each day of a window.

    Args:
        folder (Path): The folder to fill; created when it does not exist, so the windows of
            several domains can share one.
        make_report_xml (ReportXml): The report factory of ``conftest.py``.
        make_record_xml (RecordXml): The record factory of ``conftest.py``.
        days (int): How many consecutive days to cover, one report each.
        count (int, optional): The messages in each report. Default: enough for the volume rule.
        failing (bool, optional): ``True`` makes every message fail the DMARC evaluation while the
            ``s1`` signature itself passes, so the configuration of ``write_config`` recognizes the
            sender. Default: ``False``.
        policy (str, optional): The ``p`` the reports publish. Default: ``none``.
        domain (str, optional): The domain the reports are about. Default: ``example.com``.
        reporter (str, optional): The organization that sends the reports. Default:
            ``Example Mail``.
        host (str, optional): The receiver part of the file names, so two organizations can
            write the same days into one folder. Default: ``example.net``.
        first_day (int, optional): The day of the window the first report covers, counted from
            the first day of every window. Default: 0.

    Returns:
        Path: The folder.
    """
    folder.mkdir(exist_ok=True)
    result = "fail" if failing else "pass"
    record = make_record_xml(
        count=count,
        dkim_evaluated=result,
        spf_evaluated=result,
        dkim=((domain, "s1", "pass"),),
        spf=((domain, result),),
    )
    for day in range(first_day, first_day + days):
        begin = _START + day * _DAY
        end = begin + _DAY - 1
        name = f"{host}!{domain}!{begin}!{end}.xml"
        report = make_report_xml(
            reporter=reporter,
            report_id=f"r{day}",
            begin=begin,
            end=end,
            records=[record],
            p=policy,
            domain=domain,
        )
        (folder / name).write_bytes(report)
    return folder


def write_senders(
    folder: Path,
    make_report_xml: ReportXml,
    make_record_xml: RecordXml,
    *,
    domain: str = "example.com",
) -> Path:
    """
    Write one report of a domain with three senders, for the tests of ``--top``.

    Args:
        folder (Path): The folder to fill; created when it does not exist.
        make_report_xml (ReportXml): The report factory of ``conftest.py``.
        make_record_xml (RecordXml): The record factory of ``conftest.py``.
        domain (str, optional): The domain the report is about. Default: ``example.com``.

    Returns:
        Path: The folder.
    """
    folder.mkdir(parents=True, exist_ok=True)
    records = [
        make_record_xml(
            ip=f"192.0.2.{last}", count=count, dkim=(), spf=((domain, "pass"),), header_from=domain
        )
        for last, count in ((1, 30), (2, 20), (3, 10))
    ]
    report = make_report_xml(domain=domain, records=records)
    (folder / f"example.net!{domain}!1790000000!1790086399.xml").write_bytes(report)
    return folder


def write_domains_config(path: Path, domains: Sequence[str]) -> Path:
    """
    Write a ``[[domains]]`` file in which every domain names the selector of the synthetic reports.

    Args:
        path (Path): Where to write the file.
        domains (Sequence[str]): The domains, in the order of the file.

    Returns:
        Path: The file written.
    """
    path.write_text(
        "".join(
            f'[[domains]]\ndomain = "{domain}"\n[domains.senders]\ns1 = "Example Mail"\n'
            for domain in domains
        ),
        encoding="utf-8",
    )
    return path
