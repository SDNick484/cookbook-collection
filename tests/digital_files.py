"""Test helper: tiny PDF and EPUB cookbooks, built in memory so that nothing opaque is checked in. Every recipe
in them is invented.

`pdf(pages)` writes a PDF: a page is a list of lines (set down the page) or of (x, y, text). `epub(docs)` writes an
EPUB whose spine is `docs`, {name: XHTML body}."""
import hashlib
import io
import struct
import zipfile

_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def _rc4(key, data):
    s, j, out = list(range(256)), 0, bytearray()
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    i = j = 0
    for b in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(b ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def _content(page):
    if page and isinstance(page[0], str):
        page = [(72, 740 - 16 * i, ln) for i, ln in enumerate(page)]
    esc = [(x, y, t.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")) for x, y, t in page]
    return "".join(f"BT /F1 10 Tf {x} {y} Td ({t}) Tj ET\n" for x, y, t in esc).encode("latin-1")


def pdf(pages, labels="", info="", lock=None):
    """`labels` is the /PageLabels value. `lock` encrypts: 'open' needs no password to read (the kind that only
    forbids copying), 'password' needs one."""
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
    catalog = f"<< /Type /Catalog /Pages 2 0 R {'/PageLabels ' + labels if labels else ''} >>"
    objs = [catalog.encode(), f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", f"<< {info} >>".encode()]
    file_id, owner = b"0123456789abcdef", b"o" * 32
    key = hashlib.md5(_PAD + owner + struct.pack("<i", -64) + file_id).digest()[:5]
    for page in pages:
        n = len(objs) + 2  # the number of this page's content
        text = _content(page)
        if lock:
            text = _rc4(hashlib.md5(key + struct.pack("<I", n)[:3] + b"\0\0").digest()[:10], text)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {n} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text))
    trailer = f"<< /Size {len(objs) + 1} /Root 1 0 R /Info 4 0 R /ID [<{file_id.hex()}> <{file_id.hex()}>]"
    if lock:
        user = _rc4(key, _PAD) if lock == "open" else b"u" * 32
        trailer += f" /Encrypt << /Filter /Standard /V 1 /R 2 /P -64 /O <{owner.hex()}> /U <{user.hex()}> >>"
    out, places = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % p for p in places)
    return bytes(out + f"trailer\n{trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode())


CONTAINER = ('<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
             '<rootfile full-path="OEBPS/book.opf"/></rootfiles></container>')


def epub(docs, nav=None, ncx=None, spine=None, extra=None, hrefs=None):
    """`nav` and `ncx` are the body of the navigation document and of the NCX, `spine` the reading order (default:
    the order of `docs`), `extra` more members or replacements for these {full name: content}, `hrefs` the
    package's link to a document where it isn't the document's name."""
    items = [f'<item id="{n}" href="{(hrefs or {}).get(n, n)}" media-type="application/xhtml+xml"/>' for n in docs]
    files = {f"OEBPS/{n}": f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" '
                           f'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Not text</title></head>'
                           f'<body>{body}</body></html>' for n, body in docs.items()}
    refs = list(spine or docs)
    if nav is not None:
        items.append('<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>')
        files["OEBPS/nav.xhtml"] = f"<html><body>{nav}</body></html>"
        refs.insert(0, "nav")
    if ncx is not None:
        items.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
        files["OEBPS/toc.ncx"] = f'<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/">{ncx}</ncx>'
    files = {"META-INF/container.xml": CONTAINER,
             "OEBPS/book.opf": '<package xmlns="http://www.idpf.org/2007/opf"><manifest>' + "".join(items)
                               + "</manifest><spine>" + "".join(f'<itemref idref="{n}"/>' for n in refs)
                               + "</spine></package>", **files, **(extra or {})}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        for name, content in files.items():
            z.writestr(name, content)
    return buf.getvalue()


def encryption(*uris):
    return ('<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">' + "".join(
        '<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#"><CipherData>'
        f'<CipherReference URI="{u}"/></CipherData></EncryptedData>' for u in uris) + "</encryption>")
