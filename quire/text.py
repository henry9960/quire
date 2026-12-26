"""Turn the bytes of old and careless files into the text their makers meant."""
from __future__ import annotations

import re
from html.entities import name2codepoint

# What browsers use when a page declares these.
_ALIAS = {**dict.fromkeys(("iso-8859-1", "iso8859-1", "latin-1", "latin1", "ascii", "us-ascii", "windows-1252"), "cp1252"),
          **dict.fromkeys(("shift_jis", "shift-jis", "sjis", "x-sjis", "windows-31j"), "cp932"),
          **dict.fromkeys(("gb2312", "gbk", "gb_2312-80", "x-gbk"), "gb18030"),
          **dict.fromkeys(("euc-kr", "ks_c_5601-1987", "korean"), "cp949"), "unicode": "utf-8", "utf8": "utf-8"}
# Characters 80 to 9F are invisible controls in Unicode, but quotes and dashes to whoever typed them.
_C1 = {i: bytes([i]).decode("cp1252", "ignore") or None for i in range(0x80, 0xA0)}


def xml_text(text: str) -> str:
    """Drop characters that XML cannot hold."""
    return re.sub("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(text or ""))


def drop_bad_references(text: str) -> str:
    """Drop references such as &#1; to characters that XML cannot hold. Some parsers let them through."""
    def keep(m):
        n = int(m.group(1)[1:], 16) if m.group(1)[0] in "xX" else int(m.group(1))
        return m.group(0) if n < 0x110000 and xml_text(chr(n)) else ""
    return re.sub(r"&#([xX][0-9a-fA-F]{1,9}|\d{1,9});?", keep, text)


def _utf8(data: bytes) -> str | None:
    """Text that is UTF-8 apart from the odd damaged byte, or None."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("utf-8-sig", "replace")
        bad = text.count("\ufffd") - data.count(b"\xef\xbf\xbd")
        good = sum(1 for _ in re.finditer(rb"[\xc2-\xf4][\x80-\xbf]+", data))
        return text if good >= 8 * bad else None


def looks_utf16(data: bytes) -> str | None:
    """'utf-16', 'utf-16-le' or 'utf-16-be' when the bytes are clearly that."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    head = data[:2000]
    if len(head) >= 8 and b"\0" in head:
        even, odd, half = head[0::2].count(0), head[1::2].count(0), len(head) / 2
        if odd > half * .7 and even < half * .05:
            return "utf-16-le"
        if even > half * .7 and odd < half * .05:
            return "utf-16-be"
    return None


def decode_page(data: bytes) -> str:
    """An HTML or XML page as text, without its XML declaration."""
    wide = looks_utf16(data)
    if wide:
        text = data.decode(wide, "replace")
    else:
        m = re.search(rb"""(?:encoding|charset)\s*=\s*["']?\s*([A-Za-z0-9_\-]+)""", data[:2048])
        name = m.group(1).decode("ascii").lower() if m else "utf-8"
        name = _ALIAS.get(name, name)
        text = _utf8(data) if name.startswith("utf-") else None
        if text is None:
            try:
                text = data.decode("cp1252" if name.startswith("utf-") else name, "replace")
            except (LookupError, UnicodeError):
                text = _utf8(data) or data.decode("cp1252", "replace")
    text = re.sub(r"^\s*<\?xml[^>]*>", "", text.lstrip("\ufeff"))
    return xml_text(text.translate(_C1) if re.search("[\x80-\x9f]", text) else text)


def decode_text(data: bytes) -> str:
    """A plain text file, which never says how it was written."""
    wide = looks_utf16(data)
    if wide:
        return data.decode(wide, "replace").lstrip("\ufeff")
    text = _utf8(data)
    if text is not None:
        return text
    sample = data[:200_000]
    high = sum(b >= 0x80 for b in sample)
    if high > .3 * len(sample.replace(b" ", b"").replace(b"\n", b"").replace(b"\r", b"")):  # not a Western language
        for name, want in (("cp932", "[\u3040-\u30ff]"), ("cp949", "[\uac00-\ud7a3]"), ("gb18030", "[\u4e00-\u9fff]"), ("cp1251", "[\u0400-\u04ff]")):
            t = sample.decode(name, "replace")
            foreign = sum(ord(c) > 127 for c in t)
            share = {"cp932": .15, "cp949": .85, "gb18030": .6, "cp1251": .9}[name]
            if t.count("\ufffd") <= foreign * .01 and len(re.findall(want, t)) >= foreign * share:
                return data.decode(name, "replace")
    return data.decode("cp1252", "replace")


def expand_entities(text: str) -> str:
    """Replace HTML named entities, which plain XML parsers reject, and drop any DOCTYPE."""
    def named(m):
        name = m.group(1)
        if name in ("amp", "lt", "gt", "quot", "apos"):
            return m.group(0)
        cp = name2codepoint.get(name)
        return f"&#{cp};" if cp else m.group(0)

    # Without a DOCTYPE no custom entity can be declared.
    m = re.search("<!DOCTYPE", text, re.I)
    if m:
        limit = m.end() + 65536
        close, subset = text.find(">", m.end(), limit), text.find("[", m.end(), limit)
        if 0 <= subset < close:
            end = text.find("]", subset, limit)
            close = text.find(">", end, limit) if end >= 0 else -1
        if close >= 0:
            text = text[:m.start()] + text[close + 1:]
    text = re.sub(r"&#(1[2-5]\d);", lambda m: _C1.get(int(m.group(1)), chr(int(m.group(1)))) or "", text)
    return re.sub(r"&([A-Za-z][A-Za-z0-9]{1,31});", named, text)
