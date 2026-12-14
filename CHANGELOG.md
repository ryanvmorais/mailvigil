# Changelog

All notable changes to MailVigil are written here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/2.0.0/) and the versions follow
[Semantic Versioning](https://semver.org/); what counts as a breaking change is in
[docs/stability.md](docs/stability.md).

The `v0.1` to `v0.11` milestones are the steps the project was built in, each
designed as a spec under [`specs/`](specs/). None of them was released on its own: `1.0.0` is the
first release and contains `v0.1` to `v0.9`, `v0.10` (several domains) arrived in `1.6.0`, and
`v0.11` (the note on one reporting organization) in `1.8.0`.

## [Unreleased]

### Changed

- The README title shows the logo in white on a blue square, the colour of the MailVigil site.
- The README links to the English page of DMARC Fácil instead of the Portuguese one.
- **The HTML page uses one scale of five text sizes** (12, 14, 16, 18 and 34 px), with a body
  text of 16 px instead of 15. The titles and paragraphs no longer end on one word alone on their
  line.

### Fixed

- **The HTML page keeps its meters and bars in Windows high contrast.** They are drawn as
  backgrounds, which high contrast replaced with the system colour, so the five rules and the
  message bar showed empty.
- **A screen reader pauses between a rule's name and its result on the HTML page.** It read the
  two as one word ("period coveredPASS").
- **`fetch` finds a folder whose name has a `&` right after a character outside ASCII**, such as
  `Café&Bar`. The `&` was encoded together with that character instead of as `&-` (RFC 3501), so
  a server could answer that there is no such folder.
- **A path that does not exist is listed as "not found"** ("não existe" with `--lang pt-BR`) among
  the skipped files of the text, and counted apart. It said "could not be read", which points at
  permissions rather than at a mistyped name. The JSON keeps the reason `unreadable`.

## [1.8.2] - 2026-11-27

### Fixed

- **`fetch` downloads at most 256 MiB in one run.** The report address is published in DNS, so
  anyone can fill the mailbox with large mail under the report subject; a run stops downloading
  where the next message would pass 256 MiB and counts the rest in "left for the next run", as it
  does at `--limit`.
- **`fetch` keeps its deadline while a server sends slowly.** The time left was looked at once per
  line, so a server that sent a few bytes at a time could hold one read open well past it; it is
  now looked at before every receive from the socket.
- **`fetch` refuses an answer the IMAP library cannot read as a protocol error.** Such an answer
  ended the run as an internal error, or, during the login, as a usage error about `--user`.
- **`fetch` scrubs the password after taking the control characters out of a server's text**, not
  before, so an echo with such a character inside the password is scrubbed as well.
- **A report that never arrived leaves a hole even when the reports run from noon to noon.** A day
  inside the period now needs more than half of it covered; exactly half made both days a missing
  report touches count as covered. The first and the last day of the period still count with half,
  so a complete run loses no day.
- **The policy line comes from the latest report that counted a message.** A late report without
  messages decided it; it still does when no report has any. The earlier `p` values are at most
  five, the latest ones, and building the list no longer slows down with many distinct values.
- **The page names at most ten SPF domains per failing source** and counts the rest, so a report
  that lists thousands cannot make the page long.
- **The text summary cuts a long source address in the detail line**, so the count of failing
  messages after it stays in view.
- **`--output` does not carry the setuid, setgid or sticky bit of the file it replaces**, and on
  Windows a read-only file that cannot be replaced no longer leaves a temporary file behind.
- **A usage error and the detail of a refused configuration are cleaned of control characters and
  cut** before they reach standard error, as every other echo of the command line is.

## [1.8.1] - 2026-11-27

### Changed

- The README (and `README.pt-BR.md`) puts the quick start before the comparison with other tools,
  corrects the parsedmarc and hosted-service cells against their official documentation, with
  the date of that check, and no longer shows the development-tool badges (deps, lint, style,
  types) at the top.

### Fixed

- **The memory a run may keep counts what its reports hold, not how many records they have
  (GHSA-vhr2-5m35-wqhq).** A report whose records list many authentication results, or hold long
  texts, could keep far more memory than its number of records suggested. Past 1 GB of kept reports
  (about a million real records) the run stops with one line and exit code `1`, as before, and the
  line now gives the limit in megabytes. In an XML report, attributes and namespace declarations
  count against the limit of elements.
- **A mail with long `Content-Type` or `Content-Disposition` headers is read in time in line with
  its size (GHSA-vhr2-5m35-wqhq).** Mail is read with the `compat32` policy of the standard library,
  whose cost grows with the header, and an attachment name encoded by RFC 2047 is still decoded. A
  `.gz` report with more than 8 gzip members is refused as `not_an_archive`.
- **Two reports with the same reporting organization and report id but a different content are both
  kept (GHSA-vhr2-5m35-wqhq).** Only a copy of a report already read (same organization, id, period,
  published policy and records) counts as a duplicate, so a report can no longer take the place of
  another that shares its name and id.

## [1.8.0] - 2026-11-14

### Added

- **`verdict` notes when a `ready` answer rests on one reporting organization** (#186). When
  the five rules, applied to every report except that organization's, would not answer `ready`,
  the notes name it, give its share of the messages and say what the answer would be without its
  reports (or that every report came from it). Only the largest such organization is named. The
  answer and the exit code do not change. In `--json` it is a note of the new `kind`
  `reporter_reliance` (see [docs/json-schema.md](docs/json-schema.md)); a consumer must accept a
  note `kind` it does not know.

### Changed

- The README (and `README.pt-BR.md`) says, among the limits, that a `ready` resting on one
  reporting organization carries this note, and the terminal demo shows it.

## [1.7.2] - 2026-11-14

### Changed

- The README (and `README.pt-BR.md`) says that the figures trust the reports, which are not signed,
  and that `[spf]` names everyone a shared provider sends for when the name's SPF record includes
  it.

### Fixed

- **`fetch` reads at most a fixed amount per command.** Each answer of the server may hold the
  message asked for plus 4 MB; past that the run ends as `protocol_error` instead of keeping what
  the server sends until the deadline.
- **A login that fails part way shows no text from the server or the library**, only its reason.
- **`fetch --host` refuses an empty name, a space or a control character** as a usage error (exit
  `2`), as the `host` of `[fetch]` already did; a host name the TLS library cannot use is
  `host_unreachable` instead of an error that named `--user`.
- **`fetch` no longer asks for the password where the terminal would show it.** It ends with the
  usage error that points to `--password-file`.
- **`fetch` downloads again a message whose name is taken by a link or a folder**, and a folder it
  creates for `--to` is readable by its owner only.
- **A domain or a selector in a report changes case only in its ASCII letters**, so a look-alike
  name outside ASCII is never counted as a configured one.
- **`verdict --html --output` keeps the mode of the file it replaces**, as a `>` redirect does; a
  new file still gets the permission the umask allows.

## [1.7.1] - 2026-11-14

### Fixed

- **Report files that could not be read no longer stop the run (GHSA-wrrw-x2x3-vvp7).** A zip
  member compressed with a method other than stored or deflate is refused as `not_an_archive`, an
  XML report that declares an encoding the parser cannot use as `malformed_xml`, and a mail with a
  header over 4 KiB as `message_too_complex`; each is listed with the other skipped files and the
  reports around it are read as usual. A refused attachment in an `.mbox` no longer stops the
  reading of the messages after it.
- **A run whose reports hold more than 1,000,000 records stops (GHSA-wrrw-x2x3-vvp7)** with one
  line and exit code `1`, instead of taking more and more memory.

### Changed

- The README (and `README.pt-BR.md`) opens "What it does" with the question the verdict answers and its five
  rules, then a table of the three commands (what each tells you, what it reads, whether it uses the
  network) and what you can rely on, instead of a table of build milestones.

## [1.7.0] - 2026-10-31

### Changed

- **The Portuguese text has its accents** (#149). `--lang pt-BR` prints `não`, `domínio` and
  `relatório` where it printed `nao`, `dominio` and `relatorio`. The accents go to a stream that
  carries them: any UTF-8 stream on Linux and macOS, and a terminal on Windows. A pipe or a file on
  Windows, and any other encoding, get the same text without accents, letter for letter, so the
  layout never moves and nothing is shown wrong. The `--html` page always has the accents (it is
  ASCII with character references). `--json`, the English text, the exit codes and the dependency
  list do not change; the wording is not part of the public contract (`docs/stability.md`).

## [1.6.0] - 2026-10-31

### Added

- **Several domains in one run, in text** (#79). The configuration file takes an array of tables,
  `[[domains]]`, each with its own `domain`, `[domains.senders]`, `[domains.spf]` and
  `[domains.ips]`; `--domain` can be repeated, with a file to pick domains from it and without one
  to cover each value with empty maps. `summary` and `verdict` print one block per domain, set apart
  by a rule line, and `verdict` ends with a line that counts the answers. The exit code of `verdict`
  is the worst answer (`4`, else `3`, else `0`). The reports are read once whatever the number of
  domains, and a domain with no report yet is `too early` instead of refusing the run.
- **`--json` and `--html` with several domains** (#79). `--json` prints one envelope with a
  `domains` list (`verdict` adds `answer`, the worst answer); `--html` writes one
  `mailvigil-<domain>.html` per domain into the folder given to `--output`. One domain is unchanged.

### Changed

- **An internationalized domain can be written as it is read** (#79). `bücher.example` in
  `--domain`, in `domain` and in the `[spf]` keys is converted to its `xn--` form
  (`xn--bcher-kva.example`) and compared with the reports as they spell it. A name the conversion
  would change (`faß.example`, a final sigma, the Kelvin sign, an unassigned character) is refused
  with the advice to write its `xn--` form, never guessed.

## [1.5.0] - 2026-10-30

### Added

- **A sender can be named by SPF domain or by address range, not only by DKIM selector** (#78).
  `[spf]` maps an SPF domain that passed (your domain or a subdomain, matched exactly) to a service
  name; `[ips]` maps a CIDR block or a single address (IPv4 or IPv6, no wider than `/16` or `/32`) to
  one, and only counts on a record that also passed DKIM or SPF under your domain. The order is
  selector, SPF domain, address range. A file without the new tables loads exactly as before; an
  older MailVigil refuses a file that uses them. The rows and failing sources that are not
  recognized now list the SPF domains that passed under your domain, so you know what to write
  in `[spf]`: `--json` gains `spf_domains` on `senders`, `failing` and the verdict's
  `unrecognized_failing` entries and `spf_domains` and `ip_ranges` counts in `config` (additive,
  same `schema_version`).

### Changed

- The "no selectors are configured" note now appears only when no selector, SPF domain or address
  range is mapped, and the next-step sentence names `[senders]`, `[spf]` and `[ips]`.

## [1.4.0] - 2026-10-30

### Added

- **`--top N` trims the long lists of `--json` and of the HTML page, and says what it left out.** A
  domain under heavy spoofing can have tens of thousands of failing sources (10.6 MB of JSON and
  3.9 MB of page for 20,000, on synthetic data). With `--json`, `--top N` keeps the first `N` entries of
  each list (`senders` and `failing`, or `recognized_failing` and `unrecognized_failing`) and adds a
  last key, `top`, with the limit and how many entries each list left out. Without `--top` the
  document is the same bytes as before. The answer and the exit code do not depend on it.

### Changed

- **The senders table of the `verdict --html` page stops at 50 rows.** A line after the table says
  how many senders and messages are not listed and that `mailvigil summary --json` lists them all;
  the total row still counts everything. `--top N` moves the stop. A page with up to 50 senders is
  unchanged.

## [1.3.1] - 2026-10-30

### Fixed

- **A damaged zip attachment inside an `.eml` or `.mbox` no longer stops the run
  (GHSA-j72g-pr5x-vf6p).** It is refused as
  `not_an_archive`, listed with the other skipped files, and the reports around it are read as
  usual.

## [1.3.0] - 2026-10-30

### Added

- **`fetch --config FILE` reads the mailbox from a `[fetch]` table.** The table takes `host`, `user`,
  `port` and `folder`, so a scheduled job stops repeating them; a flag wins over the file, and `fetch`
  reads a file only when `--config` names it. The password is not a key: `password` is refused with
  its own reason (`invalid_fetch_value` and `password_not_allowed` are new). A run with no host or
  user still ends with exit code `2`.

- **`fetch --json` prints the outcome of a run as one JSON document.** A script that runs `fetch`
  from `cron` had to parse the text to read the six numbers. With `--json`, a finished run prints
  `schema_version`, `command` and the six numbers (`matched`, `saved`, `already`, `too_large`,
  `skipped`, `left`) and nothing else: no folder, host or user. A refused run still prints no
  document, one line goes to standard error and the exit code is `1`. `--lang` is accepted and
  changes nothing. The `domain` key is no longer promised in every document: `summary` and
  `verdict` keep it, `fetch` has none (`docs/json-schema.md`).

## [1.2.0] - 2026-10-30

### Added

- **`--recursive` searches the subfolders of a folder, and a report renamed on download is no longer
  silent.** `summary` and `verdict` read a folder one level deep, only for the providers' names, so
  reports kept in a folder per month were not found. `--recursive` goes down up to 8 levels, in name
  order, and never enters a linked folder. A `.zip`, `.gz` or `.xml` file that a folder search did
  not read because of its name is now counted: "passed over by name" in the left-out block of the
  summary (only when there is one), in the left-out sentence of the verdict and the HTML page, and
  as the new `passed_over` integer in the two `--json` documents (`left_out.passed_over` in the
  verdict). The "no report found" message names the option.

- **`fetch --cafile FILE` trusts a private certificate authority.** A mail server behind a company
  or home-lab authority was refused with `certificate_invalid`, and the only way out was to change
  the machine's trust store. The PEM file now adds its authorities to the system's, and the
  certificate and the host name are still checked, so the option can only add trust, never skip a
  check. A file that is missing, cannot be read or holds no certificate is refused before the
  password is asked for, with the new reason `cafile_unusable`.

## [1.1.2] - 2026-10-30

### Changed

- **A report built to be expensive for its size is refused.** An XML nested more than 32 levels deep
  or holding more than 500,000 elements is skipped with the new reason `xml_too_complex`, while it
  is read. A real report has about six levels and, at the 5 MiB cap, about 230,000 elements, so
  none is refused. The worst case drops from 213 MB of memory to 1 MB (nesting) and from 108 MB to
  42 MB (empty elements). The reason shows up in the skipped files of the text and of `--json`.

## [1.1.1] - 2026-10-30

### Changed

- **`fetch` accepts a user name or password outside ASCII.** It was refused before. Such a login now
  goes by `AUTHENTICATE PLAIN` in UTF-8, only when the server offers it (`AUTH=PLAIN`); otherwise
  the run is refused as before. A login in plain ASCII still uses `LOGIN`, and nothing else
  changes. A control character in the password is still refused.

## [1.1.0] - 2026-10-30

### Added

- **Portuguese README.** `README.pt-BR.md` is the whole README in Brazilian Portuguese, with the
  sample output of `--lang pt-BR`; the English README links to it.

- **`verdict --html --output FILE`.** Writes the page to a file itself, as ASCII bytes, replacing a
  file already there, so it no longer depends on the shell: Windows PowerShell 5.1 turns `>` into
  UTF-16. It needs `--html`; without `--output` nothing changes.

- **A logo for the tool.** An envelope with an open eye, `docs/images/mailvigil-dmarc-analyzer-logo.svg`,
  shown at the top of both READMEs.

### Changed

- **The HTML report header.** `verdict --html` now opens with the new symbol, in the accent colour
  of the page, where it had a shield outline. The page still loads nothing: the symbol is an inline
  SVG.
- **Faster reading of reports.** Cleaning a text skips the per-character walk when it is plain
  printable ASCII, and the fields of a record are read by direct lookups instead of path searches.
  On 300 files of 100 records the read went from about 11,400 to about 17,600 records per second.
  The cleaning, the refusals and the output are unchanged.
- **License metadata.** The package now declares its license as the SPDX expression `Apache-2.0`
  (PEP 639) instead of the deprecated table and classifier. The license itself is unchanged.

## [1.0.0] - 2026-10-29

### Added

The first release. It gathers the milestones `v0.1` to `v0.9` built as specs under `specs/`.

- **Reading reports.** `summary`, `verdict` and the other commands read DMARC aggregate reports
  from files and folders: `.xml`, `.gz` and `.zip`, and also `.eml` and `.mbox` mail, where the
  report attachment is taken out in memory. Duplicates, reports of another domain and files that
  are refused are counted, never dropped silently.
- **Hostile input.** A report is untrusted: the decompressed size is capped (zip bombs), XML with
  `DOCTYPE` or `ENTITY` is refused, mail is bounded in size, lines, parts and depth, and a count or
  a period out of range is refused as an invalid field.
- **Configuration.** A strict TOML file with the domain and a map from DKIM selector to service
  name. A signature names a service only when it passes under your own domain.
- **`mailvigil summary`.** The messages per sender and per situation (ok, fragile, failing), the
  failing sources, the period and the policy published, in 80 columns of ASCII text.
- **`mailvigil verdict`.** One of `READY`, `TOO EARLY` and `NOT READY` for `p=reject`, with the five
  rules, what each measured against what it needs, notes (a fragile sender, a partial policy,
  a reporter that went quiet, old data) and the next step. The criterion: 28 days covered, reports on
  80% of the days, 100 messages, no failure from a recognized sender, at most 0.5% of the messages
  failing from unrecognized sources.
- **Exit codes for scripts.** `0` ready or finished, `1` refused, `2` usage, `3` too early, `4` not
  ready, `70` internal error, `130` Ctrl+C and `141` closed pipe.
- **`--json`.** One document for `summary` and for `verdict`, with a `schema_version`
  ([docs/json-schema.md](docs/json-schema.md)).
- **`--lang en|pt-BR`.** Every sentence of the tool in English or Brazilian Portuguese.
- **`verdict --html`.** One self-contained page, with no script and no network: the verdict, each
  rule against its limit and the messages day by day.
- **`mailvigil fetch`.** Downloads the report messages of an IMAP mailbox into a folder, as `.eml`
  files. It is opt-in and the only command that uses the network: always over TLS with the
  certificate checked, read-only (it changes, moves and deletes nothing and does not mark mail as
  read), with the password asked on the terminal or read from a file.

[Unreleased]: https://github.com/ryanvmorais/mailvigil/compare/v1.8.2...HEAD
[1.8.2]: https://github.com/ryanvmorais/mailvigil/compare/v1.8.1...v1.8.2
[1.8.1]: https://github.com/ryanvmorais/mailvigil/compare/v1.8.0...v1.8.1
[1.8.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.7.2...v1.8.0
[1.7.2]: https://github.com/ryanvmorais/mailvigil/compare/v1.7.1...v1.7.2
[1.7.1]: https://github.com/ryanvmorais/mailvigil/compare/v1.7.0...v1.7.1
[1.7.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.3.1...v1.4.0
[1.3.1]: https://github.com/ryanvmorais/mailvigil/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.1.2...v1.2.0
[1.1.2]: https://github.com/ryanvmorais/mailvigil/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/ryanvmorais/mailvigil/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/ryanvmorais/mailvigil/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/ryanvmorais/mailvigil/releases/tag/v1.0.0
