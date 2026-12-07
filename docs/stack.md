# The stack, and why

Every load-bearing technology in MailVigil, what it does, why it was chosen over the alternative,
and the handful of concepts worth learning first if it is new to you.

This is not exhaustive: the full version graph is pinned in `uv.lock`, and per-feature decisions
live in the `### ADR-N` blocks of `specs/*/design.md`. This page is the map: the *shape* of the
project and the reasoning behind each piece. The project is released (1.8.2, on PyPI): the
report-ingestion layer (`mailvigil.reports`), the configuration loader, the sender identification, the summary, the verdict and their texts are built
and tested (it reads `.eml` and `.mbox` too, spec 007), and `mailvigil summary` and `mailvigil
verdict` run them end to end, in English or Portuguese (`--lang`), as text or as one JSON document
(`--json`), with exit codes that are a public contract (spec 006); `verdict --html` writes one
static HTML page (spec 008). `mailvigil fetch` (spec 009) is the one command that reaches the
network: it saves the report mail of an IMAP mailbox as `.eml` files, for those commands to read.

The project is one small program with no runtime dependency:

```text
IMAP mailbox ──► mailvigil fetch ──► .eml files   (imaplib + ssl, TLS verified, read-only)
                                            │  the one step that reaches the network
report files (.zip, .gz, .xml)        mail files (.eml, .mbox)
        │                                   │  email   (bounded: size, lines, parts, depth)
        │                                   ▼
        │                          report attachments (bytes in memory)
        ▼                                   ▼
   zipfile / gzip   (size cap against zip bombs)
        ▼
   XML bytes ──► xml.parsers.expat (refuses DOCTYPE/ENTITY) ──► ElementTree tree
        │
        ▼
 Report and Record objects (ipaddress, sanitized text)   ◄── built
        │
        ▼
 sender named from a DKIM selector, an SPF domain or an address range ◄── a TOML file (tomllib)   ◄── built
        │
        ▼
 summary per sender and per situation ──► 80-column terminal text   ◄── built
        │
        ▼
 verdict (five rules) ──► 80-column text (--lang en|pt-BR) or JSON (--json)
        │                + exit code 0, 3 or 4                          ◄── built
        ▼
 one static HTML page (--html): inline SVG, no script, no network       ◄── built
```

---

## Language and packaging

### Python 3.12+

The whole tool. 3.12 is the floor so that anyone still on it can install MailVigil; it is tested
in CI on 3.12 to 3.15 (the newest stable release today), on Linux and on Windows, and reaches end
of life on 2028-10-31, when the floor gets reviewed.

**Why this:** a compiled language would add a build and a binary per platform for a tool that
reads a few small XML files. The standard library already has everything the job needs (zip, gzip,
XML, TOML, argument parsing), which is what makes "zero dependencies" possible.

**Learn:** type hints (`X | None`, `list[str]`, `Sequence[str]`), `pathlib.Path`, generators for
reading many files without loading all of them, and frozen dataclasses with `slots=True` (what the
report records are) next to `enum.StrEnum` (what the refusal reasons are).

**Docs:** [docs.python.org/3.12](https://docs.python.org/3.12/)

### uv

The Python package manager and virtual-environment tool (from Astral, the Ruff people). It
replaces `pip`, `pip-tools`, `virtualenv` and `pipx`. `uv sync` installs the locked graph, `uv
run` executes inside the environment, and `uv lock` resolves. `exclude-newer = "7 days"` in
`[tool.uv]` keeps a release younger than a week out of the lock, and the CI installs with
`uv sync --locked`, which fails on a lock that no longer matches `pyproject.toml`.

**Why this:** against Poetry, PDM and plain pip, uv is much faster, uses the standard
`pyproject.toml` (PEP 621) with a real lockfile (`uv.lock`), and needs no plugins. It also gives
end users `uv tool install mailvigil` for free.

**Learn:** `uv sync` (and `--locked`), `uv run <cmd>`, `uv add --dev <pkg>`, `uv lock --check` and
`exclude-newer` with a relative span; the split
between `[project.dependencies]` (empty here, on purpose) and `[dependency-groups] dev`.

**Docs:** [docs.astral.sh/uv](https://docs.astral.sh/uv/)

### Hatchling

The build backend: the program that turns the source tree into the sdist and the wheel when you
run `uv build`. Configured in `[build-system]` and `[tool.hatch.*]` of `pyproject.toml`.

**Why this:** against setuptools and Flit, Hatchling needs almost no configuration for a `src/`
layout, has no legacy `setup.py` baggage. The wheel
contains only `src/mailvigil`; the sdist adds the README and the license.

The build environment is pinned by `[tool.uv] build-constraint-dependencies` (Hatchling and its
dependencies, exact versions), because `uv build` does not resolve it in the lock. Dependabot does
not raise those pins: they are updated by hand, with the same 7-day wait as the lock.

**Learn:** the `src/` layout and why it stops you from importing the source tree by accident,
`[tool.hatch.build.targets.wheel] packages`, and how to read a wheel (`unzip -l dist/*.whl`).

**Docs:** [hatch.pypa.io](https://hatch.pypa.io/latest/)

### PyPI trusted publishing — OIDC

How the package reaches PyPI without a stored token: the release workflow (`release.yml`) proves
its identity to PyPI with a short-lived OIDC token. Publishing itself is always the maintainer's
act: a GitHub Release runs the workflow, and a manual run does the dry run on TestPyPI.

**Why this:** against an API token in a repository secret, there is nothing to leak or rotate.

**Learn:** what a trusted publisher is, the `id-token: write` permission, and GitHub
environments with a required reviewer.

**Docs:** [docs.pypi.org/trusted-publishers](https://docs.pypi.org/trusted-publishers/)

---

## The standard library, doing the work

### `zipfile` and `gzip`

Open the `.zip` and `.gz` files the providers send. The one XML member is read with a hard cap on
the decompressed size (5 MiB), so a small archive that expands into gigabytes (a zip bomb) is
refused instead of exhausting memory. Nothing is extracted to disk, and a member's name is never
used as a path. Only a member that is stored or deflated is opened: the LZMA decoder reserves the
memory its own header asks for before the cap counts a byte (ADR-10 of spec 002).

**Why this:** against a third-party archive library, these two are in the standard library and
already stream; the risk is in *how much* you read, which is our code either way. The cap counts
the bytes actually produced and ignores the size an archive declares, because a header can lie
(ADR-2 of spec 002).

**Learn:** `ZipFile.infolist()` to find the members (and why `ZipInfo.file_size` is not trusted),
`ZipFile.open()` as a stream, reading it in a loop up to `MAX_BYTES + 1` (a raw stream may return
fewer bytes than asked without having ended), `ZipInfo.compress_type`, `gzip.open()` and the
`BadZipFile` / `BadGzipFile` errors, and why a decompressor reading from memory can still raise an
`OSError`.

**Docs:** [zipfile](https://docs.python.org/3/library/zipfile.html),
[gzip](https://docs.python.org/3/library/gzip.html)

### `email` and `email.policy`

Reads the mail messages of an `.eml` file or of each message in an `.mbox`, and hands back the
attachments that look like a report as plain bytes. `mailvigil/reports/mail.py` feeds a
`BytesFeedParser` 64 KiB at a time and walks the parts with its own stack, so it never enters a
message attached to a message and never recurses.

**Why this:** the `email` package is in the standard library and parses what real mail clients
write (RFC 2047 and RFC 2231 file names, base64, quoted-printable). A message is a container the
sender controls, so the work is in the bounds: the parser splits every line into an object, and on
a large message of empty parts it spends hundreds of MiB before a check *after* parsing could run.
The module checks the size and the number of lines first, then counts parts as the parser creates
them, through a message factory that raises past the limit
(the policy's `message_factory` is the seam; ADR-1 and ADR-2 of spec 007). The header parser of the
default policy costs more than linear time, so the policy is a subclass of `compat32`, whose cost
grows with the header, and its `header_fetch_parse` refuses a header over 4 KiB before handing it
out (ADR-10 and ADR-11 of spec 007); an RFC 2047 file name is decoded with `email.header`. A report
that is not an attachment, or a message too big, costs one skipped entry and never the run.

**Learn:** `BytesFeedParser` (`feed`, `close`), `email.policy.Compat32` against `EmailPolicy`,
`header_fetch_parse` (headers are kept raw and handed out each time they are read),
`email.header.decode_header`,
`Message.get_filename()` and `get_payload(decode=True)`, how a `multipart/*` tree is shaped and
why walking it with a stack is safer than recursion, why a body can be larger than its own size on
disk (base64 adds a third).

**Docs:** [email](https://docs.python.org/3/library/email.html),
[email.policy](https://docs.python.org/3/library/email.policy.html),
[email.parser](https://docs.python.org/3/library/email.parser.html)

### `html.escape`, inline SVG and a content security policy

The HTML report (`verdict --html`, spec 008) is one string the program builds itself. Every node
goes through `mailvigil/htmlkit.py`, the only module that writes markup: `text()` escapes a `str`
with `html.escape(quote=True)` and returns it as a `Safe`, and `el()` accepts only `Safe` children,
so a report's organization name, domain or selector can reach the page only as the text of a node.
The charts (meters, the stacked bar, the day-by-day timeline) are inline `<svg>` drawn from the
numbers, and the page carries a `Content-Security-Policy` meta that allows no script, no network
and no external file, so a mistake in the escaping still could not run anything.

**Why this:** against Jinja2 or a charting library, the standard library costs nothing to install
and the page has nothing to load, which is what lets it open from disk and keeps "zero runtime
dependencies" true. The text is hostile (it comes from other people's mail), so the rule is built
into the types instead of left to the discipline of each line: `mypy` rejects a plain `str` where
markup is expected (ADR-1 and ADR-8 of spec 008). Inline SVG keeps the charts inside the same file
and lets them follow the colors of the page, light and dark.

**Learn:** the difference between escaping text and escaping an attribute value (`quote=True`), why
`</style>` and `<!--` in the data are an attack even inside text, what a CSP
`default-src 'none'` forbids and why a `<meta>` can carry it, `viewBox` and `preserveAspectRatio`
(a drawing that scales without redrawing), and `aria-label` plus `role="img"` so a chart is read
aloud as its numbers.

**Docs:** [html.escape](https://docs.python.org/3/library/html.html),
[SVG basics (MDN)](https://developer.mozilla.org/en-US/docs/Web/SVG/Tutorial/Getting_Started),
[Content Security Policy (MDN)](https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP)

### `typing.NewType`

`Safe = NewType("Safe", str)` marks a string that is already escaped markup. At run time it is the
`str` itself, so it costs nothing; for `mypy` it is a different type, which is the whole point.

**Why this:** a subclass of `str` would be a real object that code could build by mistake and that
every `+` turns back into a plain `str`; `NewType` makes the one safe constructor (`text()`) the
only way to a `Safe` that the type checker allows.

**Learn:** `NewType` against a type alias (an alias is the same type, a `NewType` is a new one for
the checker), and why `Safe("<b>")` is legal Python, so the rule that only `htmlkit.py` calls it is a
convention, held by review and by the hostile-input tests.

**Docs:** [typing.NewType](https://docs.python.org/3/library/typing.html#newtype)

### `xml.parsers.expat` and `xml.etree.ElementTree`

`expat` is the XML parser underneath the standard library; `mailvigil/reports/xmlsafe.py` drives it
directly, with handlers that raise as soon as the document declares a `DOCTYPE` or an `ENTITY`.
A `TreeBuilder` from `ElementTree` assembles the tree that `parser.py` walks to get each record:
source IP, count, SPF and DKIM results, alignment and DKIM selector. That module is the only place
that creates an XML parser. The same handlers count the depth and the elements and refuse a
document past 32 levels or 500,000 elements while it is read (ADR-8 of spec 002), because the
byte cap alone does not bound the cost of the tree.

**Why this:** against `lxml` (a C dependency) and `defusedxml` (a dependency just for this), the
standard parser is enough once the dangerous constructs are refused. Hooking `expat` instead of
searching the bytes for `<!DOCTYPE` matters: expat decodes the document first, so the check sees
what the parser sees, in UTF-8 or UTF-16. The byte search missed a UTF-16 document in testing
(ADR-1 of spec 002). A legitimate DMARC report has neither construct, so refusing them costs
nothing.

**Learn:** `expat.ParserCreate`, the `StartDoctypeDeclHandler` and `EntityDeclHandler` hooks,
`TreeBuilder` (`start`, `end`, `data`, `close`), `find` / `findall` / `findtext` on the result, why
entity expansion ("billion laughs") is an attack, and why refusing the construct is safer than
limiting it.

**Docs:** [xml.parsers.expat](https://docs.python.org/3/library/pyexpat.html),
[xml.etree.ElementTree](https://docs.python.org/3/library/xml.etree.elementtree.html),
[XML security notes](https://docs.python.org/3/library/xml.html#xml-vulnerabilities)

### `ipaddress`

Turns the `source_ip` text of each record into a canonical address, so `2001:DB8::1` and
`2001:db8:0::1` are the same sender. Text that is not an address is kept, sanitized, instead of
failing the whole report.

**Why this:** the alternative is comparing strings, which treats one IPv6 address written two ways
as two senders and would split a sender's volume in the summary. The module is in the standard
library and handles IPv4 and IPv6.

**Learn:** `ip_address()` and its `ValueError`, `str()` of the result as the canonical form,
`is_private` and the other classification properties.

**Docs:** [ipaddress](https://docs.python.org/3/library/ipaddress.html)

### `tomllib`

Reads the configuration file: the domain (or a `[[domains]]` array of them, each with its own maps,
spec 010), the DKIM selector, SPF domain and address range maps
(`[senders]`, `[spf]`, `[ips]`) to service names and the `[fetch]` table (host, user, port and
folder of the mailbox; never the password).
`mailvigil/config.py` reads the file as bytes (capped at 64 KiB), decodes it as strict UTF-8,
parses it with `tomllib.loads` and then checks the shape of the result by hand. Every refusal is a
`ConfigError` with a typed reason, never a stack trace.

**Why this:** TOML is read-only in the standard library since 3.11, and it is the format
`pyproject.toml` already taught every Python developer. No YAML parser to depend on, and no
include or variable syntax to defend against (ADR-1 and RNF-02 of spec 003).

**Learn:** `tomllib.loads` (text) against `tomllib.load` (binary file), `TOMLDecodeError` and the
line it carries, why a dotted key `a.b = "x"` is a nested table (so a selector with a dot is
quoted), and validating the shape of the loaded dict before using it.

**Docs:** [tomllib](https://docs.python.org/3/library/tomllib.html)

### The `idna` codec

A domain with letters outside ASCII has a second spelling made only of ASCII, the `xn--` form, and
the reports use that one. The `idna` codec of the standard library converts the first into the second.

`"bücher.example".encode("idna")` gives `b"xn--bcher-kva.example"`: the name as the reports carry it.
`config.check_domain` uses it so a person can type an internationalized domain as it is read, in
`domain`, in `--domain` and in an `[spf]` key (spec 010, RF-03). The codec is IDNA 2003, so the
code accepts a name only when decoding the result gives back what was typed (lower-cased): `faß`
would become `fass` and the Kelvin sign `k`, which are different names, and the report of a
different domain would be counted for the person. Characters the codec does not check (unassigned
in Unicode 3.2) are caught with `stringprep.in_table_a1` before it runs.

**Why this:** it is in the standard library, so the zero-dependency promise holds. The alternative,
IDNA 2008 (UTS 46), is thousands of lines of tables or a package. The trade-off is that a name the
two versions treat differently is refused, and the `xn--` form, accepted always, is the way out
(ADR-2 of spec 010).

**Learn:** the difference between a name and its ASCII-compatible form (punycode, the `xn--`
prefix), why mapping `ß` to `ss` changes which domain a name is, and why the check compares the
round trip instead of trusting the conversion. Look-alike letters from another script become a
different `xn--` name that matches no report, which is correct.

**Docs:** [encodings.idna](https://docs.python.org/3/library/codecs.html#module-encodings.idna),
[RFC 3490](https://www.rfc-editor.org/rfc/rfc3490)

### `argparse`

The command line: `--version` and the `summary`, `verdict` and `fetch` subcommands. `summary` and
`verdict` share `PATH...`, `--config`, `--domain`, `--recursive`, `--json`, `--top N` and `--lang`; `--html` and `--output FILE`
exist on `verdict` only, and `fetch` takes only `--lang` from the shared ones. `--lang` is parsed by a `type=` function that returns
the language's message catalog, so a code that does not exist is argparse's own usage error (exit
`2`) and the command never sees a string.

**Why this:** against click, typer and rich, argparse needs nothing installed. The CLI is small
enough that its verbosity does not hurt, and the output is plain text with no color codes.

**Learn:** `ArgumentParser` with `add_argument` (`action="version"`, `nargs="+"` for "one or more
paths"), `add_subparsers(dest="command")` for a command with its own flags, a parent parser
(`add_help=False`, passed as `parents=[shared]`) for the arguments two commands have in common, and
`parse_args(argv)` with an explicit `argv` (what makes the CLI testable) returning an exit code from
`main(argv) -> int`, and `type=` (a function that converts, and validates, an option's text).

**Docs:** [argparse](https://docs.python.org/3/library/argparse.html)

### `imaplib` and `ssl`

Talk to the mailbox for `mailvigil fetch`. `mailvigil/fetch/imap.py` is the only module that imports
them, and `cli_fetch.py` loads it inside `run_fetch`, so `summary` and `verdict` never load the network
code. It opens `IMAP4_SSL` on port 993 with `ssl.create_default_context()`, searches by subject (and
`SINCE`) and reads each message with `BODY.PEEK[]<0.N>`, so the message is not marked as read and a
server that sends more than announced is cut at the cap.

**Why this:** both are in the standard library, so the promise of zero runtime dependencies holds.
The work is in what the library does not do for you. Given no context, `IMAP4_SSL` builds an
*unverified* one, so a tool that asks for a password and says "TLS" would be open to anyone on the
path; `fetch` always passes `ssl.create_default_context()` and has no switch to relax it (ADR-2 of
spec 009). `--cafile` only adds an authority with `load_verify_locations`; passing the file as
`create_default_context(cafile=...)` would drop the system's trust instead (ADR-10). `imaplib`
also reads a literal of any announced size, so a mixin refuses it by its announced size and reads
in chunks under a deadline (ADR-3). The login is `LOGIN` for a printable-ASCII name and password,
and `AUTHENTICATE PLAIN` in UTF-8 when either has a character outside ASCII and the server offers
it (ADR-5, ADR-9); OAuth stays out because it needs an application registered with the provider. Every library failure becomes a typed `FetchReason`,
never a traceback.

**Learn:** the IMAP commands `LOGIN`, `AUTHENTICATE PLAIN`, `SELECT` (read-only), `UID SEARCH` and `UID FETCH`; what
`UIDVALIDITY` is and why a saved name carries it; `BODY.PEEK` against `BODY`;
`ssl.create_default_context()` against the unverified context `IMAP4_SSL` falls back to, and what
`check_hostname` does; why a timeout on a socket is not a deadline on a run.

**Docs:** [imaplib](https://docs.python.org/3/library/imaplib.html),
[ssl](https://docs.python.org/3/library/ssl.html),
[RFC 9051 (IMAP4rev2)](https://www.rfc-editor.org/rfc/rfc9051)

---

## Quality tools

### Ruff

The linter, the import sorter (it replaces flake8 and isort) and the code formatter (`ruff format`,
black-compatible; this project sets only the line length and target version, so formatting is
never a review topic). Rules `E F I UP B SIM C4 RUF S D` (`S` is the security family, from
flake8-bandit; `D` is pydocstyle with the Google convention, so the form of a docstring is part of
the gate), line length 100, `target-version = "py312"`.

**Why this:** against flake8 plus a pile of plugins, one fast tool configured in `pyproject.toml`.
Targeting `py312` makes the lint reject syntax newer than the floor, so it fails on your machine
instead of a user's. The formatter lives in the same tool: one dependency and one config in
`pyproject.toml` instead of a second tool to pin and keep in step, and a faster hook and CI step.
Markdown is excluded from the formatter (`exclude = ["*.md"]`), because it would otherwise rewrite
the Python code blocks in `specs/`, which are reading sketches, not code.

**Learn:** `ruff check --fix` and `ruff format` (the hook runs both; the gate runs
`ruff format --check .`), `select` / `ignore` in `[tool.ruff.lint]`, reading a rule with
`ruff rule <code>`, and the "magic trailing comma".

**Docs:** [docs.astral.sh/ruff](https://docs.astral.sh/ruff/) and
[the formatter](https://docs.astral.sh/ruff/formatter/)

### mypy (strict)

The static type checker, over `src/` with `strict = true`. Every function is annotated, `-> None`
included.

**Why this:** the verdict logic is arithmetic over untrusted XML fields, where a `None` or a
string where a number is expected becomes a wrong "safe to reject". Strict mode catches that
class of mistake before the tests do. Tests are not type-checked on purpose.

**Learn:** what `strict` turns on, `Optional` handling (`X | None`) and narrowing, and writing a
specific `# type: ignore[code]` with a reason.

**Docs:** [mypy.readthedocs.io](https://mypy.readthedocs.io/)

### pytest and pytest-cov

The test runner and the coverage measurement. Coverage is measured (`uv run pytest --cov`, branch
coverage on) but has no numeric target.

**Why this:** against `unittest`, plain `assert`, fixtures and `parametrize` keep tests short, and
`capsys` makes the CLI output easy to check. Reports used as fixtures are always synthetic.

**Learn:** fixtures and `tmp_path` (build a zip or gzip of a synthetic report in the test),
`pytest.mark.parametrize`, `pytest.raises`, `capsys`, and reading the coverage "Missing" column.

**Docs:** [docs.pytest.org](https://docs.pytest.org/)

### Hypothesis

Property-based testing, in the `dev` group only (it never reaches the wheel, so the zero-dependency
promise holds). `tests/test_properties.py` states invariants instead of one answer: whatever bytes a
report, a message or a configuration file holds, the reading raises only its typed refusal, and a
report that gets through reaches every output without raising (issue #67). The suite runs a small,
derandomized profile; the `thorough` profile (`HYPOTHESIS_PROFILE=thorough`) is for a long hunt.

**Why this:** the hand-written hostile tests feed the attacks someone thought of, and 100% coverage
cannot show what nobody thought of. A plain `random` loop has no shrinking, so a failure is hard to
read; Hypothesis reduces it to the smallest input that still fails.

**Learn:** `@given` and the strategies (`st.binary`, `st.text`, `st.composite`), shrinking, profiles
(`settings.register_profile`), and why a function-scoped fixture needs a suppressed health check.

**Docs:** [hypothesis.readthedocs.io](https://hypothesis.readthedocs.io/)

---

## Automation and supply chain

### GitHub Actions

The CI (`ci.yml`): quality on Python 3.12 to 3.15, on Linux and Windows, a `package` job (build, `twine check`, the
wheel must declare no runtime dependency, it must install and run in a clean environment) and a
`security` job (`pip-audit`). Actions are pinned by commit SHA with the version in a comment, on a
fixed `ubuntu-26.04` runner.

Two more workflows cover the supply chain: CodeQL (code scanning, run as a workflow rather than the
default setup) and dependency review on pull requests. A last one, `release.yml`, builds and
publishes to PyPI when the maintainer publishes a GitHub Release (see PyPI trusted publishing).

**Why this:** it is where the repository lives. The repository is public, so Actions minutes are
free and the CI runs on pull requests, on pushes to `main` and by hand. A `proteger-main` ruleset
requires a pull request, a linear history and the quality and package checks to pass; `pip-audit`,
CodeQL and dependency review are deliberately not required, so a new CVE cannot block the PR that
fixes it.

**Learn:** `on:` triggers, `permissions: contents: read`, `concurrency`, a matrix, and why a SHA
cannot be moved after publication but a tag can.

**Docs:** [docs.github.com/actions](https://docs.github.com/en/actions)

### Dependabot and `pip-audit`

Dependabot opens weekly PRs for `uv` and `github-actions` (7-day cooldown, minor and patch
grouped). A separate weekly workflow runs `pip-audit` over `uv.lock`, because Dependabot does not
always open a fix and the CI audit only runs on pull requests. In both audits the report goes
through `scripts/audit_severity.py`, which fails only on high, critical or unknown severity.

**Why this:** the package has no runtime dependency, so this guards the dev tooling and the CI.
`pip-audit` runs with `uvx`, so the project does not depend on it.

**Learn:** `dependabot.yml` (`cooldown`, `groups`), `uv export --frozen`, and what a CVE entry in
the output means.

**Docs:** [Dependabot options](https://docs.github.com/en/code-security/dependabot/working-with-dependabot/dependabot-options-reference),
[pip-audit](https://pypi.org/project/pip-audit/)

### Git hooks and Claude Code hooks

A versioned pre-commit hook (`.githooks/pre-commit`) runs the whole gate, and four Claude Code
hooks in `.claude/` format on edit, validate at the end of a turn, block edits to `uv.lock` and
warn about a missing environment.

**Why this:** the local hook fails a bad commit before it leaves the machine, so the CI is a second
check and not the first. The editor-side hooks make the agent fix lint and type errors before it
hands anything back.

**Learn:** `git config core.hooksPath`, and the hook events (`PreToolUse`, `PostToolUse`, `Stop`,
`SessionStart`) and the exit code `2` that blocks.

**Docs:** [Git hooks](https://git-scm.com/docs/githooks),
[Claude Code hooks](https://docs.claude.com/en/docs/claude-code/hooks)

---

## Smaller pieces

| Piece | Role |
|---|---|
| `twine` (via `uvx`) | `twine check --strict` in CI: the README renders on PyPI |
| `coverage` | the engine under pytest-cov; settings in `[tool.coverage.*]` |
| `json` | `render_json.py` turns the frozen summary, verdict and fetch outcome into a `dict` and `json.dumps` writes it with `ensure_ascii=True` (so no console encoding can corrupt it) and `allow_nan=False`. The key order is the order the dict is built in, and it is part of the contract documented in `docs/json-schema.md` (spec 006) |
| message catalog | `messages/` holds every sentence as frozen dataclasses, one `Messages` per language (`ENGLISH`, `PORTUGUESE`, and `PORTUGUESE_ASCII`, the same without accents, for a stream that cannot be trusted with them); the renderers take it as a last parameter and read every sentence from it. `Plural` stores the whole phrase for 1 and for any other count, so Portuguese agreement needs no rule. Tests check that both languages have the same fields and placeholders (ADR-3 and ADR-4 of spec 006) |
| `unicodedata` | drops control, format and line-separator characters from every text of a report, by Unicode category (ADR-6 of spec 002); `messages/fold.py` decomposes the Portuguese catalog (NFD) and drops the combining marks, which is how `PORTUGUESE_ASCII` is derived from the accented text (ADR-9 of spec 006) |
| `dataclasses`, `enum.StrEnum` | the immutable report model (`frozen=True, slots=True`), the refusal reasons and the verdict's answers, which are plain strings the message catalog translates |
| `enum.IntEnum` | `RuleId`, the number of each verdict rule (1 to 5): it sorts and prints as the number the table shows |
| integer thresholds | the verdict compares whole numbers only: rule 5 is `MAX_UNRECOGNIZED_PER_MILLE = 5` (0.5%), per mille so no float decides a verdict (ADR-4 of spec 005) |
| `io.BytesIO`, `bytearray` | an attachment taken out of a message is opened as `BytesIO` by the same zip and gzip code that opens a file; an mbox message is gathered in a `bytearray` that stops growing past the cap, so a mailbox with no separator never fills memory (ADR-3 and ADR-6 of spec 007) |
| `os.path.realpath` | tells that one file given twice, or once directly and once through its folder, is the same file, so it is read once |
| `difflib` | `get_close_matches` suggests the right key for a typo in the configuration (`domian` → `domain`) |
| `types.MappingProxyType` | the selector map of a `Config` is a read-only view, so a frozen dataclass does not hide a mutable dict (ADR-5 of spec 003) |
| `re` | the name pattern of an attachment (`provider!domain!begin!end…`), compiled with `re.ASCII` |
| `datetime` | the period of the summary: each report is a range of days with an exclusive end (one ending at midnight does not touch the next day), and overlapping ranges are merged so a day is counted once (ADR-3 of spec 004) |
| `collections.Counter` | counts the skipped files per reason for the "left out" section |
| integer arithmetic | `format_share` rounds a percentage to one decimal with `//`, never a float, and prints `<0.1%` so a small failing share is not rounded to zero (ADR-5 of spec 004). `share_tenths` is the integer under it: the verdict asks it whether a failed rule rounds to its own limit and then prints `>0.5%` (or `<80%`) instead of a number that reads as a pass beside `FAIL` (ADR-8 of spec 005) |
| `html.parser` | tests only: `tests/html_helpers.py` parses the page the renderer built and asserts on its structure (one `h1`, no `script`, no event handler, no link other than `#…`), because a test that compares strings would not notice a broken tag |
| `getpass` | asks for the IMAP password on the terminal without echoing it; the alternative is the first line of `--password-file`. There is no argument and no environment variable, so the password is in neither the process list nor the shell history |
| `os.replace` | `fetch/store.py` writes a message to a temporary file and renames it onto its final name, which is atomic on the same volume, so a run that dies never leaves a half-written `.eml` for the next run to count as saved |
| `hashlib` | the tag at the start of a saved file name is a hash of host, user and folder, so two mailboxes saved in one folder do not clash and the name carries no address |

---

## What is deliberately not in the stack

- **click, typer, rich** — nice CLIs, but each is a dependency; `argparse` and a few ANSI codes do the job.
- **defusedxml, lxml** — hardened or faster XML parsers; refusing `DOCTYPE`/`ENTITY` inside `expat` makes the standard parser safe enough for this input.
- **Jinja2, a charting library (matplotlib, Plotly), a JavaScript chart** — each is a dependency, and a script on the page would break "no script, no network"; the charts are inline SVG built from the numbers.
- **gettext / Babel** — the CLI text exists in two languages (English and Portuguese), a small dictionary is simpler than a translation toolchain.
- **Elasticsearch, Splunk, Kibana, a web dashboard served by the tool** — out of scope: that is parsedmarc's territory, and a server breaks "offline, nothing to run" (reasons in `specs/README.md`). `--json` feeds them from outside.
- **Sending e-mail** — out of scope: SMTP credentials and deliverability for no unmet need, since exit codes and `--json` compose with `cron`.
- **OAuth 2 / XOAUTH2 for IMAP, `--insecure`, STARTTLS** — `fetch` logs in with a password over implicit TLS; OAuth needs a registered application and a token endpoint, and an option that skips the certificate check would make the tool unsafe to run from `cron` (spec 009).
- **Docker / GHCR** — a pure-Python wheel installs with `pipx` or `uv tool`; an image adds a release surface for no gain.
- **Pydantic** — would validate the report records, but it is a dependency and the shape is small enough to check by hand.
