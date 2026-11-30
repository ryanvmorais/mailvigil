"""
Tests of ``htmlkit``, the one module that builds markup (spec 008, RF-06, ADR-1 and ADR-7).

Isolation: nothing touches the disk except the ``mypy`` check, which writes one snippet under
``tmp_path``. The markup is judged twice, as the spec says: the small functions are compared with
exact strings, and the source of every module of the page is read with ``ast`` so that no other
file can build a tag or call ``escape`` (the type is the first defense, the scan is the proof).
"""

from __future__ import annotations

import ast
from html.parser import HTMLParser
from pathlib import Path

import pytest
from mypy import api as mypy_api

from mailvigil.htmlkit import _ATTRS, _TAGS, Safe, document, el, finish, fragment, raw, text

# Found from this file, not from the working directory, so the scan runs from any folder.
_SOURCE = Path(__file__).resolve().parent.parent / "src" / "mailvigil"

# The two allowlists, written out: a tag or an attribute that joins one (or leaves it) has to be
# written here too, so the change is seen in the review.
_TAGS_TEXT = """
header main section footer div span p h1 h2 h3 ul li dl dt dd table thead tbody tfoot tr th td
strong code i b details summary br svg g defs pattern path rect polygon line circle
"""
_ATTRS_TEXT = """
class id role tabindex scope colspan open style href aria-label aria-labelledby aria-hidden
focusable width height viewBox preserveAspectRatio x y x1 y1 x2 y2 cx cy r rx ry d points transform
fill fill-rule stroke stroke-width stroke-linecap stroke-linejoin stroke-dasharray patternUnits
patternTransform
"""
_ALLOWED_TAGS = frozenset(_TAGS_TEXT.split())
_ALLOWED_ATTRS = frozenset(_ATTRS_TEXT.split())

# The SVG shapes, written self-closed when they hold nothing.
_SHAPES = frozenset({"path", "rect", "polygon", "line", "circle"})

# ---------------------------------------------------------------------------
# text() and el()
# ---------------------------------------------------------------------------


def test_text_escapes_the_five_characters() -> None:
    assert text("<>&\"'") == "&lt;&gt;&amp;&quot;&#x27;"


def test_text_leaves_plain_text_alone() -> None:
    assert text("example.com 2001:db8::25") == "example.com 2001:db8::25"


def test_el_builds_a_non_void_element() -> None:
    assert el("p", text("a"), text("b"), class_="x") == '<p class="x">ab</p>'


def test_el_builds_a_void_element_with_no_closing_tag() -> None:
    assert el("br") == "<br>"


def test_el_builds_a_childless_svg_shape_self_closed() -> None:
    assert el("path", d="M0 0") == '<path d="M0 0"/>'


def test_el_writes_the_attributes_in_the_order_given() -> None:
    assert el("rect", x="1", y="2") == '<rect x="1" y="2"/>'


def test_el_maps_python_names_to_attribute_names() -> None:
    assert el("div", aria_label="a", class_="b") == '<div aria-label="a" class="b"></div>'


def test_el_keeps_the_camel_case_of_svg_attributes() -> None:
    assert el("svg", viewBox="0 0 1 1") == '<svg viewBox="0 0 1 1"></svg>'


def test_el_escapes_attribute_values() -> None:
    markup = el("div", aria_label='" onmouseover="x\' <b>&')
    assert markup == ('<div aria-label="&quot; onmouseover=&quot;x&#x27; &lt;b&gt;&amp;"></div>')


def test_a_shape_that_holds_something_is_closed_after_it() -> None:
    assert el("rect", text("a"), x="1") == '<rect x="1">a</rect>'


@pytest.mark.parametrize("target", ["#main", "#AZaz09_-", "#-"])
def test_el_allows_a_fragment_link(target: str) -> None:
    assert el("span", href=target) == f'<span href="{target}"></span>'


def test_the_allowlists_are_exactly_the_ones_written_here() -> None:
    assert _TAGS == _ALLOWED_TAGS
    assert _ATTRS == _ALLOWED_ATTRS


@pytest.mark.parametrize("name", sorted(_ALLOWED_TAGS))
def test_every_allowed_tag_is_written_in_its_own_form(name: str) -> None:
    if name == "br":
        expected = "<br>"
    elif name in _SHAPES:
        expected = f"<{name}/>"
    else:
        expected = f"<{name}></{name}>"
    assert el(name) == expected


@pytest.mark.parametrize("name", sorted(_ALLOWED_ATTRS))
def test_every_allowed_attribute_is_written_with_its_value(name: str) -> None:
    attrs = {name.replace("-", "_"): "#x"}
    assert el("div", **attrs) == f'<div {name}="#x"></div>'


@pytest.mark.parametrize(
    "name",
    [
        "script",
        "iframe",
        "object",
        "embed",
        "form",
        "link",
        "base",
        "meta",
        "style",
        "html",
        "img",
        "input",
        "a",
        "SCRIPT",
        "p onclick=x",
        "",
    ],
)
def test_el_refuses_a_tag_outside_the_allowlist(name: str) -> None:
    with pytest.raises(ValueError) as caught:
        el(name)
    assert str(caught.value) == f"tag not allowed: {name!r}"


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("onclick", "onclick"),
        ("onerror", "onerror"),
        ("onload", "onload"),
        ("OnClick", "OnClick"),
        ("srcdoc", "srcdoc"),
        ("formaction", "formaction"),
        ("xlink_href", "xlink-href"),
        ("src", "src"),
        ("unknown", "unknown"),
        ("data_a_b", "data-a-b"),
        # Only one underscore at the end is dropped: a second spelling of ``class`` would let one
        # element carry the attribute twice.
        ("class__", "class-"),
        ("_class", "-class"),
        ("CLASS", "CLASS"),
    ],
)
def test_el_refuses_an_attribute_outside_the_allowlist(name: str, written: str) -> None:
    attrs = {name: "#a"}
    with pytest.raises(ValueError) as caught:
        el("div", **attrs)
    assert str(caught.value) == f"attribute not allowed: {written!r}"


@pytest.mark.parametrize(
    "target",
    [
        "https://example.com",
        "javascript:alert(1)",
        "//example.com",
        "//main",
        "main",
        "page.html",
        "#a b",
        "#a:b",
        "#a/b",
        "#a.b",
        "#a\n",
        "x#a",
        '#a"',
        "#",
        "",
    ],
)
def test_el_refuses_a_link_that_leaves_the_page(target: str) -> None:
    with pytest.raises(ValueError) as caught:
        el("span", href=target)
    assert str(caught.value) == (
        f"attribute not allowed: href must be a '#fragment', got {target!r}"
    )


def test_fragment_joins_the_parts_in_order() -> None:
    assert fragment(text("a"), el("br"), text("b")) == "a<br>b"


def test_fragment_of_nothing_is_empty() -> None:
    assert fragment() == ""


def test_raw_returns_the_constant_unchanged() -> None:
    assert raw("<path/>") == "<path/>"


# ---------------------------------------------------------------------------
# document() and finish()
# ---------------------------------------------------------------------------


class _Collector(HTMLParser):
    """Collect the start tags and the text of a document, to judge it parsed."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data: str) -> None:
        self.chunks.append(data)


def _parse(markup: str) -> _Collector:
    collector = _Collector()
    collector.feed(markup)
    return collector


def _page(**changes: str) -> str:
    """
    Build a small document, changing only the parts a test names.

    Args:
        **changes (str): Replacements for ``lang``, ``title``, ``policy`` or ``body``.

    Returns:
        str: The document.
    """
    values = {
        "lang": "en",
        "title": "MailVigil",
        "policy": "default-src 'none'",
        "body": "ok",
    }
    values.update(changes)
    return document(
        lang=values["lang"],
        title=values["title"],
        policy=values["policy"],
        css=raw("body{margin:0}"),
        body=text(values["body"]),
    )


def test_document_starts_with_the_doctype_and_names_the_language() -> None:
    page = _page(lang="pt-BR")
    assert page.startswith('<!doctype html><html lang="pt-BR">')


def test_document_head_has_the_charset_first_and_the_policy_before_the_style() -> None:
    """The charset is read before any text, and the policy before the style it governs."""
    head = _page().split("<head>", 1)[1].split("</head>", 1)[0]
    assert head == (
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src &#x27;none&#x27;">'
        "<title>MailVigil</title>"
        "<style>body{margin:0}</style>"
    )


def test_document_passes_the_stylesheet_through_unescaped() -> None:
    page = document(lang="en", title="t", policy="p", css=raw('a>b{content:"x"}'), body=text(""))
    assert '<style>a>b{content:"x"}</style>' in page


@pytest.mark.parametrize("hostile", ["'\"><script>x", "</title><script>x", "a & b &lt;"])
def test_document_escapes_the_language_the_title_and_the_policy(hostile: str) -> None:
    parsed = _parse(_page(lang=hostile, title=hostile, policy=hostile))
    assert [tag for tag, _ in parsed.tags] == [
        "html",
        "head",
        "meta",
        "meta",
        "meta",
        "title",
        "style",
        "body",
    ]
    assert parsed.tags[0][1] == {"lang": hostile}
    assert parsed.tags[4][1] == {"http-equiv": "Content-Security-Policy", "content": hostile}
    assert "".join(parsed.chunks) == f"{hostile}body{{margin:0}}ok"


def test_document_puts_the_body_inside_the_body_element() -> None:
    page = _page(body="hello")
    assert page.endswith("<body>hello</body></html>")


def test_finish_returns_ascii_with_numeric_references() -> None:
    page = finish(text("café \U0001f600"))
    assert page == "caf&#233; &#128512;\n"
    assert page.isascii()


def test_finish_does_not_raise_on_a_lone_surrogate() -> None:
    page = finish(text("a\ud800b"))
    assert page.isascii()
    assert page.startswith("a") and page.endswith("b\n")


def test_finish_ends_in_exactly_one_newline() -> None:
    assert finish(Safe("a")) == "a\n"
    assert finish(Safe("a\n")) == "a\n"
    assert finish(Safe("a\n\n")) == "a\n"
    # Only the line ends are cut: a space is the author's.
    assert finish(Safe("a \n")) == "a \n"


# ---------------------------------------------------------------------------
# The type is the first defense (ADR-1)
# ---------------------------------------------------------------------------


def test_mypy_rejects_a_plain_str_where_markup_is_expected(tmp_path: Path) -> None:
    """Every function that takes markup refuses a ``str``, and only ``text`` makes one of it."""
    good = [
        "from mailvigil.htmlkit import document, el, finish, fragment, raw, text",
        "ok = text('x')",
        "el('p', ok)",
        "fragment(ok)",
        "finish(ok)",
        "document(lang='en', title='t', policy='p', css=raw('a'), body=ok)",
    ]
    bad = [
        "el('p', 'x')",
        "fragment('x')",
        "finish('x')",
        "document(lang='en', title='t', policy='p', css='a', body=ok)",
        "document(lang='en', title='t', policy='p', css=raw('a'), body='x')",
        "el('p', 'a' + ok)",
        "el('p', f'{ok}')",
    ]
    snippet = tmp_path / "snippet.py"
    snippet.write_text("\n".join([*good, *bad]) + "\n", encoding="utf-8")
    stdout, _, status = mypy_api.run(
        ["--strict", "--cache-dir", str(tmp_path / "cache"), str(snippet)]
    )
    assert status == 1
    reported = [line for line in stdout.splitlines() if ": error: " in line]
    lines = [int(line.split("snippet.py:", 1)[1].split(":", 1)[0]) for line in reported]
    assert lines == list(range(len(good) + 1, len(good) + len(bad) + 1))
    assert all('expected "Safe"' in line for line in reported)


# ---------------------------------------------------------------------------
# The source guards (RF-06)
# ---------------------------------------------------------------------------


def _page_modules() -> list[Path]:
    return [*sorted(_SOURCE.glob("html*.py")), _SOURCE / "render_html.py"]


def _outside_the_kit() -> list[Path]:
    return [path for path in _page_modules() if path.name != "htmlkit.py"]


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _called_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


# The names that make markup of a ``str``, which no other module may reach another way.
_MAKERS = frozenset({"Safe", "raw"})


def _raw_calls(tree: ast.Module) -> list[str]:
    """
    List what each call to ``raw`` is given.

    Args:
        tree (ast.Module): The parsed source.

    Returns:
        list[str]: The name of the constant, ``literal``, or ``variable`` for anything else.
    """
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _called_name(node) == "raw":
            argument = node.args[0] if len(node.args) == 1 and not node.keywords else None
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                found.append("literal")
            elif isinstance(argument, ast.Name) and argument.id.lstrip("_").isupper():
                found.append(argument.id)
            else:
                found.append("variable")
    return found


def _makes_markup(tree: ast.Module) -> list[int]:
    """
    Find the ways around ``text``: the escape of the standard library, a ``Safe`` made by hand, and
    the import of either maker under another name (or of the whole kit, which hides the name).

    Args:
        tree (ast.Module): The parsed source.

    Returns:
        list[int]: The lines, sorted.
    """
    lines = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = {alias.name for alias in node.names}
            if "mailvigil.htmlkit" in modules or any(m.split(".")[0] == "html" for m in modules):
                lines.add(node.lineno)
        if isinstance(node, ast.ImportFrom):
            renamed = any(a.name in _MAKERS and a.asname not in (None, a.name) for a in node.names)
            whole = any(a.name in {"htmlkit", "*"} for a in node.names)
            if renamed or whole or (node.module or "").split(".")[0] == "html":
                lines.add(node.lineno)
        if isinstance(node, ast.Call) and _called_name(node) in {"escape", "Safe"}:
            lines.add(node.lineno)
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Name)
            and node.value.id in _MAKERS
        ):
            lines.add(node.lineno)
    return sorted(lines)


def _tags_as_text(tree: ast.Module) -> list[int]:
    """
    Find the strings with a ``<`` that are not docstrings.

    Args:
        tree (ast.Module): The parsed source.

    Returns:
        list[int]: The lines, sorted.
    """
    docstrings = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and "<" in node.value
    )


def test_the_modules_of_the_page_are_exactly_these() -> None:
    assert [path.name for path in _page_modules()] == [
        "html_charts.py",
        "html_style.py",
        "htmlkit.py",
        "render_html.py",
    ]


def test_raw_is_called_once_with_the_stylesheet() -> None:
    calls = {path.name: _raw_calls(_tree(path)) for path in sorted(_SOURCE.rglob("*.py"))}
    assert {name: found for name, found in calls.items() if found} == {
        "render_html.py": ["STYLESHEET"]
    }


@pytest.mark.parametrize("path", _outside_the_kit(), ids=lambda path: path.name)
def test_only_the_kit_makes_a_safe_or_escapes(path: Path) -> None:
    assert _makes_markup(_tree(path)) == []


@pytest.mark.parametrize("path", _outside_the_kit(), ids=lambda path: path.name)
def test_no_other_module_writes_a_tag_as_text(path: Path) -> None:
    assert _tags_as_text(_tree(path)) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("raw('<a>')", "literal"),
        ("raw(_PATH)", "_PATH"),
        ("htmlkit.raw(value)", "variable"),
        ("raw(f'{value}')", "variable"),
        ("raw(markup='<a>')", "variable"),
        ("raw(1)", "variable"),
        ("raw()", "variable"),
    ],
)
def test_the_guard_of_raw_sees_what_it_is_given(source: str, expected: str) -> None:
    assert _raw_calls(ast.parse(source)) == [expected]


@pytest.mark.parametrize(
    "source",
    [
        "import html",
        "import html.entities",
        "import mailvigil.htmlkit",
        "from html import unescape",
        "from html.entities import html5",
        "from mailvigil import htmlkit",
        "from mailvigil.htmlkit import *",
        "from mailvigil.htmlkit import Safe as Markup",
        "from mailvigil.htmlkit import raw as constant",
        "Safe(value)",
        "htmlkit.Safe(value)",
        "escape(value)",
        "kit.escape(value)",
        "make = Safe",
        "make = raw",
    ],
)
def test_the_guard_of_the_markup_sees_each_way_around_text(source: str) -> None:
    assert _makes_markup(ast.parse(f"x = 1\n{source}\n")) == [2]


def test_the_guard_of_the_markup_lets_the_kit_be_used() -> None:
    source = "from mailvigil.htmlkit import Safe, el, raw, text\ndef f() -> Safe: return el('p')\n"
    assert _makes_markup(ast.parse(source)) == []


@pytest.mark.parametrize("source", ["'<b>'", "f'<b>{x}</b>'", "'\\x3cb>'", "('a', '<')"])
def test_the_guard_of_the_tags_sees_one_written_as_text(source: str) -> None:
    assert set(_tags_as_text(ast.parse(f"x = 1\ny = {source}\n"))) == {2}


def test_the_guard_of_the_tags_leaves_docstrings_alone() -> None:
    assert _tags_as_text(ast.parse('def f():\n    "a <b> tag"\n    return "b"\n')) == []
