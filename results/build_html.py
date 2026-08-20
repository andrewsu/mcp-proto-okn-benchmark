"""Render the results documents to self-contained HTML.

Why this exists: a markdown file references its figures, and whether they appear
depends on how the reader's viewer resolves a relative path — which differs
between GitHub, editor previews and desktop markdown apps. This produces one
file with the figures *inside* it, so there is nothing left to resolve.

The figures are inlined as SVG rather than as base64 PNG. Inline SVG is legal in
HTML (unlike markdown, where it is stripped), is a third of the size, stays sharp
at any zoom or print resolution, and keeps the per-square tooltips.

The markdown remains the source. Rebuild after editing it:

    uv run python results/build_html.py
"""

from __future__ import annotations

import html
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: Only the constructs these documents actually use. A general markdown parser is
#: not needed and would be a dependency; anything unhandled would show up in the
#: rendered output rather than failing silently, which is the safe direction.
#: Applied to the text *outside* code spans. Code is lifted out first and put
#: back afterwards, because otherwise emphasis rewrites what it contains — the
#: asterisks in `runs-*-cross/conditions/*.json` were being read as italics and
#: silently deleted from a path a reader is meant to copy.
_INLINE = (
    (re.compile(r"\*\*([^*]+)\*\*"), r"<strong>\1</strong>"),
    (re.compile(r"(?<![\w*])\*([^*]+)\*(?![\w*])"), r"<em>\1</em>"),
)

_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

#: Every markdown document in this folder that gets a standalone HTML copy.
DOCUMENTS = ("SUMMARY.md", "QUESTIONS.md")

#: Where markdown that is *not* converted has to be read instead. GitHub Pages
#: serves a ``.md`` file as plain text, so a relative link to one hands the
#: reader raw source; on github.com the same file renders.
REPO = "https://github.com/pwrose/mcp-proto-okn-benchmark/blob/main/results"


def _link(m: re.Match[str]) -> str:
    """A link, repointed so it resolves from the published site.

    Documents in :data:`DOCUMENTS` get their HTML copy. Any other markdown
    target is sent to github.com, which renders it — a relative link would
    resolve to a file Pages serves as plain text.
    """
    label, target = m.group(1), m.group(2)
    if target in DOCUMENTS:
        target = target[: -len(".md")] + ".html"
    elif target.endswith(".md"):
        target = f"{REPO}/{target}"
    return f'<a href="{target}">{label}</a>'


def inline(text: str) -> str:
    """Escape, then apply the inline constructs outside code spans."""
    out = html.escape(text, quote=False)
    spans: list[str] = []

    def stash(m: re.Match[str]) -> str:
        spans.append(m.group(1))
        return f"\x00{len(spans) - 1}\x00"

    out = _CODE.sub(stash, out)
    out = _LINK.sub(_link, out)
    for pattern, repl in _INLINE:
        out = pattern.sub(repl, out)
    for i, code in enumerate(spans):
        out = out.replace(f"\x00{i}\x00", f"<code>{code}</code>")
    return out


def svg_for(src: str) -> str:
    """The figure named by an image reference, inlined and made responsive.

    The recorded ``width``/``height`` are dropped so the figure scales to the
    column; ``viewBox`` carries the aspect ratio, so nothing is distorted.
    """
    path = HERE / (Path(src).stem + ".svg")
    if not path.is_file():  # pragma: no cover - defensive
        raise SystemExit(f"no SVG beside {src}: expected {path}")
    body = path.read_text(encoding="utf-8")
    body = body[body.index("<svg") :]
    body = re.sub(r'\s(width|height)="\d+"', "", body, count=2)
    return body.replace("<svg", '<svg style="width:100%;height:auto"', 1)


def convert(md: str) -> str:
    """Markdown to HTML, one block at a time."""
    out: list[str] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]

        if not line.strip():
            i += 1
        elif line.startswith("```"):
            # a fenced block is verbatim: no inline substitution, and newlines
            # are load-bearing — a shell script joined into a paragraph is no
            # longer runnable, which is the whole point of printing it
            i += 1
            body = []
            while i < len(lines) and not lines[i].startswith("```"):
                body.append(html.escape(lines[i], quote=False))
                i += 1
            i += 1  # closing fence
            out.append("<pre><code>" + "\n".join(body) + "</code></pre>")
        elif line.startswith("!["):
            # a figure, plus the blockquote caption that follows it
            src = re.match(r"!\[[^\]]*\]\(([^)]+)\)", line).group(1)  # type: ignore[union-attr]
            out.append(f"<figure>\n{svg_for(src)}")
            i += 1
            while i < len(lines) and not lines[i].strip():
                i += 1
            if i < len(lines) and lines[i].startswith(">"):
                # a bare ">" separates paragraphs within the caption; joining the
                # whole block with spaces would run a long caption together
                paras: list[list[str]] = [[]]
                while i < len(lines) and lines[i].startswith(">"):
                    text = lines[i].lstrip(">").strip()
                    if text:
                        paras[-1].append(text)
                    elif paras[-1]:
                        paras.append([])
                    i += 1
                body = "".join(f"<p>{inline(' '.join(p))}</p>" for p in paras if p)
                out.append(f"<figcaption>{body}</figcaption>")
            out.append("</figure>")
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            out.append(f"<h{level}>{inline(line[level:].strip())}</h{level}>")
            i += 1
        elif line.startswith("---") and set(line.strip()) == {"-"}:
            out.append("<hr>")
            i += 1
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            head, body = rows[0], rows[2:] if len(rows) > 2 else []
            out.append("<table><thead><tr>")
            out += [f"<th>{inline(c)}</th>" for c in head]
            out.append("</tr></thead><tbody>")
            for row in body:
                out.append(
                    "<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>"
                )
            out.append("</tbody></table>")
        elif line.startswith("- "):
            out.append("<ul>")
            while i < len(lines) and (
                lines[i].startswith("- ") or lines[i].startswith("  ")
            ):
                item = [lines[i].lstrip("- ").strip()]
                i += 1
                while i < len(lines) and lines[i].startswith("  "):
                    item.append(lines[i].strip())
                    i += 1
                out.append(f"<li>{inline(' '.join(item))}</li>")
            out.append("</ul>")
        else:
            para = []
            while i < len(lines) and lines[i].strip() and lines[i][0] not in "|#!->":
                para.append(lines[i].strip())
                i += 1
            if para:
                out.append(f"<p>{inline(' '.join(para))}</p>")
            else:  # a line we do not model; emit it rather than lose it
                out.append(f"<p>{inline(line)}</p>")
                i += 1
    return "\n".join(out)


_CSS = """
:root { --ink:#0b0b0b; --muted:#52514e; --rule:#e1e0d9; --surface:#fcfcfb; }
* { box-sizing: border-box; }
body { margin:0 auto; padding:40px 24px 80px; max-width:1080px; background:#fff;
  color:var(--ink); font:16px/1.65 system-ui,-apple-system,Segoe UI,sans-serif; }
h1 { font-size:2rem; line-height:1.2; margin:0 0 1rem; text-wrap:balance; }
h2 { font-size:1.4rem; margin:3rem 0 .75rem; padding-top:.5rem; }
h3 { font-size:1.1rem; margin:2rem 0 .5rem; }
p { margin:0 0 1rem; }
hr { border:0; border-top:1px solid var(--rule); margin:2.5rem 0; }
a { color:#1c5cab; }
code { font:0.9em ui-monospace,Menlo,monospace; background:#f4f3ef;
  padding:.1em .35em; border-radius:3px; }
pre { background:#f7f6f2; border:1px solid var(--rule); border-radius:4px;
  padding:.9rem 1rem; overflow-x:auto; margin:0 0 1.25rem; }
pre code { background:none; padding:0; font-size:.82rem; line-height:1.5;
  white-space:pre; }
figure { margin:1.5rem 0 2rem; }
figure svg { display:block; border:1px solid var(--rule); border-radius:4px;
  background:var(--surface); }
figcaption { color:var(--muted); font-size:.875rem; line-height:1.55; margin-top:.7rem; }
figcaption p { margin:0 0 .55rem; }
figcaption p:last-child { margin-bottom:0; }
table { border-collapse:collapse; margin:0 0 1.5rem; font-size:.9rem;
  font-variant-numeric:tabular-nums; display:block; overflow-x:auto; }
th,td { border-bottom:1px solid var(--rule); padding:.45rem .8rem; text-align:left;
  white-space:nowrap; }
th { font-weight:600; border-bottom:1.5px solid #c3c2b7; }
ul { margin:0 0 1rem; padding-left:1.3rem; }
li { margin:0 0 .4rem; }
@media print { body { max-width:none; padding:0; } figure { break-inside:avoid; } }
"""


def build(name: str) -> None:
    """Render one document beside itself as HTML."""
    md = (HERE / name).read_text(encoding="utf-8")
    title = md.splitlines()[0].lstrip("# ").strip()
    page = (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n"
        f"{convert(md)}\n</body>\n</html>\n"
    )
    out = HERE / (Path(name).stem + ".html")
    out.write_text(page, encoding="utf-8")
    print(f"  wrote results/{out.name}  ({len(page) // 1024} KB, self-contained)")


#: Landing page for the published site. Pages serves the repository root, and
#: without an index a visitor to the site root gets a 404 rather than the study.
_INDEX = """<h1>What is an MCP server's tooling worth, and to which model?</h1>
<p>Three models &mdash; Opus 5, Sonnet 5, Haiku 4.5 &mdash; answering the same twelve
cross-graph questions over the Proto-OKN federation under three tool conditions:
324 episodes.</p>
<ul>
<li><a href="results/SUMMARY.html">The study</a> &mdash; methods, four figures, and what the
two ablations cost.</li>
<li><a href="results/QUESTIONS.html">Question by question</a> &mdash; which questions
discriminate between models, and which defeat all of them.</li>
</ul>
<p>The harness, the corpus and every recorded episode are in the
<a href="https://github.com/pwrose/mcp-proto-okn-benchmark">repository</a>.</p>
"""


def main() -> None:
    """Build an HTML copy of each results document, and the site index."""
    for name in DOCUMENTS:
        build(name)

    root = HERE.parent
    (root / ".nojekyll").write_text("")
    (root / "index.html").write_text(
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        "<title>What is an MCP server's tooling worth, and to which model?</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n{_INDEX}</body>\n</html>\n",
        encoding="utf-8",
    )
    print("  wrote index.html and .nojekyll at the repository root")


if __name__ == "__main__":
    main()
