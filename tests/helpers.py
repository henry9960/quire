"""Builds sample books in memory so the tests need no downloads."""
import io
import re
import zipfile

from PIL import Image


def png(color="navy", size=(300, 450), kind="PNG"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, kind)
    return out.getvalue()


def spoil(azw3: bytes) -> bytes:
    """An AZW3 like the ones Quire wrote up to 0.3.2, in which pieces name places that aren't in their page's shell."""
    return re.sub(rb"(?<=-//\*\[@aid=')\w+(?='\])", lambda m: b"Z" * len(m[0]), azw3)


OPF = """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">urn:uuid:12345678-1234-1234-1234-123456789abc</dc:identifier>
<dc:title>{title}</dc:title><dc:creator id="c1">{author}</dc:creator>
<meta refines="#c1" property="role">aut</meta><meta refines="#c1" property="file-as">Sort, Me</meta>
<dc:language>en-GB</dc:language><dc:subject>Classics</dc:subject><dc:date>1847-10-16</dc:date>
<dc:identifier>urn:isbn:9780141441146</dc:identifier>
</metadata><manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="css" href="css/main.css" media-type="text/css"/>
<item id="cover" href="img/cover.png" media-type="image/png" properties="cover-image"/>
<item id="pic" href="img/pic%20one.jpg" media-type="image/jpeg"/>
{items}</manifest><spine>{spine}</spine></package>"""


def epub(path, title="The Test Book", author="Zoë Ünïcode", chapters=5, paragraphs=60, extra=None):
    items, spine, files, nav = "", "", {}, ""
    for i in range(chapters):
        nxt = (i + 1) % chapters
        paras = "".join(
            f'<p id="p{i}-{k}">Paragraph {k} of chapter {i}: “naïve” café — 日本語テキスト {k * 7919 % 9973} &amp; more &lt;text&gt;. '
            f'<em>It goes on</em> for a while so that records split.</p>' for k in range(paragraphs))
        files[f"OEBPS/text/ch{i}.xhtml"] = (
            f'<?xml version="1.0"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head><title>c{i}</title>'
            f'<link rel="stylesheet" type="text/css" href="../css/main.css"/><style>h1 {{ color: #{i}{i}{i} }}</style></head>'
            f'<body class="c"><div id="wrap{i}"><h1 id="top{i}">Chapter {i}</h1>'
            f'<p><img src="../img/pic%20one.jpg" alt="pic"/><a href="ch{nxt}.xhtml#p{nxt}-{paragraphs - 1}">jump</a> '
            f'<a href="#p{i}-3">here</a> <a href="https://example.com/">web</a> <a href="ch{nxt}.xhtml">next</a></p>'
            f'{paras}<table><tr><td id="cell{i}">cell</td></tr></table><p></p></div></body></html>')
        items += f'<item id="ch{i}" href="text/ch{i}.xhtml" media-type="application/xhtml+xml"/>'
        spine += f'<itemref idref="ch{i}"/>'
        sub = f'<ol><li><a href="text/ch{i}.xhtml#p{i}-30">Section {i}.1</a></li></ol>' if paragraphs > 30 else ""
        nav += f'<li><a href="text/ch{i}.xhtml#top{i}">Chapter {i}</a>{sub}</li>'
    files |= extra or {}
    files = {k: v for k, v in files.items() if v is not None}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", OPF.format(title=title, author=author, items=items, spine=spine))
        z.writestr("OEBPS/nav.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                   f'<body><nav epub:type="toc"><ol>{nav}</ol></nav></body></html>')
        z.writestr("OEBPS/css/main.css", "@charset 'utf-8'; .c { background: url('../img/pic one.jpg') } p { margin: 0 }")
        z.writestr("OEBPS/img/cover.png", png())
        z.writestr("OEBPS/img/pic one.jpg", png("red", (64, 64), "JPEG"))
        for name, data in files.items():
            z.writestr(name, data)
    return path
