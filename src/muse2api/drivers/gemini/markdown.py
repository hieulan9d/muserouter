"""Gemini reply HTML -> markdown.

Rewrites Gemini's own wrappers into plain HTML nodes, then leaves the rendering to the
converter shared with the muse driver.
"""

from __future__ import annotations

from ..browser import html_markdown as hm

_UNWRAP = {"response-element", "code-block", "table-block", "link-block"}
_DROP_TAGS = {"source-footnote", "sources-carousel-inline", "gem-icon-button", "gem-popover"}
_DROP_CLASSES = {"code-block-decoration", "table-footer", "hide-from-message-actions"}


def _lines(text: str) -> list[hm._Node | str]:
    """Inside a paragraph Gemini shows a raw newline as a line break."""
    out: list[hm._Node | str] = []
    for i, line in enumerate(text.split("\n")):
        if i:
            out.append(hm._Node("br", {}))
        out.append(line)
    return out


def _simplify(children: list[hm._Node | str], *, in_p: bool = False) -> list[hm._Node | str]:
    out: list[hm._Node | str] = []
    for child in children:
        if isinstance(child, str):
            out.extend(_lines(child) if in_p else [child])
            continue
        classes = set(child.attrs.get("class", "").split())
        if child.tag in _DROP_TAGS or classes & _DROP_CLASSES:
            continue
        if tex := child.attrs.get("data-math"):
            # The rendered KaTeX below this node repeats the formula as loose glyphs.
            if "math-block" in classes:
                block = hm._Node("p", {})
                block.children = [f"$${tex}$$"]
                out.append(block)
            else:
                out.append(f"${tex}$")
            continue
        child.children = _simplify(child.children, in_p=in_p or child.tag == "p")
        if child.tag in _UNWRAP:
            out.extend(child.children)
        else:
            out.append(child)
    return out


def reply_to_markdown(html: str) -> str:
    if not html:
        return ""
    builder = hm._TreeBuilder()
    builder.feed(html)
    builder.close()
    text = "\n\n".join(hm._blocks(_simplify(builder.root.children)))
    return text.translate(hm._ZERO_WIDTH).strip()
