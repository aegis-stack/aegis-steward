"""Text-only PDFs, hand-built: one page per entry, a line per line of its
text, blank where the text is empty (a "scan": a page with no text layer).

No PDF library: the demo seed's letters and statements and the tests'
fixtures need text a reader can pull back out, nothing drawn.
"""

_LEADING = 14


def _escaped(line: str) -> str:
    """A PDF string literal's body: backslashes and parentheses escaped."""
    return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _stream(text: str) -> bytes:
    if not text:
        return b""
    shown = " T* ".join(f"({_escaped(line)}) Tj" for line in text.split("\n"))
    return f"BT /F1 11 Tf {_LEADING} TL 72 740 Td {shown} ET".encode("latin-1")


def pdf_bytes(texts: list[str]) -> bytes:
    pages = [(3 + 2 * i, 4 + 2 * i) for i in range(len(texts))]
    font = 3 + 2 * len(texts)
    body = b"%PDF-1.4\n"
    offsets: list[int] = []

    def add(obj: bytes) -> None:
        nonlocal body
        offsets.append(len(body))
        body += obj

    kids = " ".join(f"{p} 0 R" for p, _ in pages)
    add(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    add(
        f"2 0 obj << /Type /Pages /Kids [{kids}] /Count {len(pages)} >> endobj\n".encode()
    )
    for (page, content), text in zip(pages, texts, strict=True):
        stream = _stream(text)
        add(
            f"{page} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >> "
            "endobj\n".encode()
        )
        add(
            f"{content} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )
    add(
        f"{font} 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n".encode()
    )
    xref = len(body)
    body += f"xref\n0 {font + 1}\n0000000000 65535 f \n".encode()
    body += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    body += (
        f"trailer << /Size {font + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return body
