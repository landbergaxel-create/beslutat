"""Hjälpfunktioner för att städa text från API:erna."""
import html
import re

_BR = re.compile(r"<\s*br\s*/?\s*>", re.IGNORECASE)
_BLOCK_END = re.compile(r"</\s*(p|div|li|h\d)\s*>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")


def html_till_text(s: str | None) -> str:
    """Gör om HTML (ev. entity-kodad) till ren text med radbrytningar bevarade."""
    if not s:
        return ""
    s = html.unescape(s)
    s = _BR.sub("\n", s)
    s = _BLOCK_END.sub("\n\n", s)
    s = _TAG.sub("", s)
    s = html.unescape(s)
    rader = [re.sub(r"[ \t\r\f\v]+", " ", r).strip() for r in s.split("\n")]
    s = "\n".join(rader)
    return re.sub(r"\n{3,}", "\n\n", s).strip()
