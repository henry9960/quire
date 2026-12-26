"""Write the metadata.opf kept beside each book, in the layout calibre also reads."""
from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

from .epub import xml_text


def opf_document(b: dict) -> bytes:
    e = lambda t: escape(xml_text(t))  # noqa: E731
    rows = [f'<dc:identifier opf:scheme="uuid" id="uuid_id">{e(b["uuid"])}</dc:identifier>',
            f'<dc:title>{e(b["title"])}</dc:title>']
    for a in b["authors"] or ["Unknown"]:
        rows.append(f'<dc:creator opf:role="aut" opf:file-as={quoteattr(xml_text(b["author_sort"]))}>{e(a)}</dc:creator>')
    rows.append(f'<dc:language>{e(b["language"] or "und")}</dc:language>')
    for tag, key in (("publisher", "publisher"), ("date", "pubdate"), ("description", "description")):
        if b[key]:
            rows.append(f"<dc:{tag}>{e(b[key])}</dc:{tag}>")
    rows += [f"<dc:subject>{e(t)}</dc:subject>" for t in b["tags"]]
    rows += [f"<dc:identifier opf:scheme={quoteattr(xml_text(k).upper())}>{e(v)}</dc:identifier>"
             for k, v in b["identifiers"].items()]
    meta = [("calibre:title_sort", b["title_sort"]), ("calibre:timestamp", b["added"])]
    if b["series"]:
        meta += [("calibre:series", b["series"]),
                 ("calibre:series_index", f"{b['series_index'] if b['series_index'] is not None else 1:g}")]
    if b["rating"]:
        meta.append(("calibre:rating", str(b["rating"] * 2)))
    if b["status"]:
        meta.append(("quire:status", b["status"]))
    rows += [f"<meta name={quoteattr(k)} content={quoteattr(xml_text(v))}/>" for k, v in meta]
    guide = '<guide><reference type="cover" title="Cover" href="cover.jpg"/></guide>' if b["cover"] else ""
    return ('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
            'unique-identifier="uuid_id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:opf="http://www.idpf.org/2007/opf">\n  ' + "\n  ".join(rows) + f"\n</metadata>{guide}</package>\n").encode("utf-8")
