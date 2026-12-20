from io import BytesIO
from zipfile import ZipFile

from audit_rag.extract import extract_document, parse_quality, readable


def _text_pdf(phrase: str) -> bytes:
    stream = f"BT /F1 12 Tf 40 700 Td ({phrase}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    chunks = [b"%PDF-1.4\n"]
    offsets = [0]
    position = len(chunks[0])
    for index, body in enumerate(objects, start=1):
        offsets.append(position)
        piece = f"{index} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
        chunks.append(piece)
        position += len(piece)
    xref = [b"xref\n0 6\n0000000000 65535 f \n"]
    for offset in offsets[1:]:
        xref.append(f"{offset:010d} 00000 n \n".encode("ascii"))
    trailer = (
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"
        + str(position).encode("ascii")
        + b"\n%%EOF\n"
    )
    return b"".join(chunks + xref + [trailer])


def _empty_pdf() -> bytes:
    return _text_pdf(" ")


def _docx_with_table() -> bytes:
    document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>Pismo po dogovoru 73 Kedr</w:t></w:r></w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Predel</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>9000000</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
  </w:body>
</w:document>
"""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
""",
        )
        archive.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
""",
        )
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def test_text_pdf_uses_text_layer() -> None:
    extracted = extract_document("dogovor.pdf", _text_pdf("Podpisannyy predel odnogo platezha 5000000 rub po dogovoru 17"))
    assert extracted.mode == "text_layer"
    assert "5000000" in extracted.text
    assert readable(extracted.text)
    assert parse_quality(extracted.text, extracted.mode) > 0.5


def test_empty_pdf_is_not_readable() -> None:
    extracted = extract_document("scan.pdf", _empty_pdf())
    assert extracted.mode == "ocr"
    assert parse_quality(extracted.text, extracted.mode) >= 0


def test_empty_text_is_not_readable() -> None:
    extracted = extract_document("empty.txt", b"   ", "")
    assert not readable(extracted.text)
    assert parse_quality(extracted.text, extracted.mode) == 0


def test_docx_reads_paragraph_and_table() -> None:
    extracted = extract_document("pismo.docx", _docx_with_table())
    assert extracted.mode == "native"
    assert "Kedr" in extracted.text
    assert "9000000" in extracted.text
    assert readable(extracted.text)


def test_plain_text_stays_native() -> None:
    extracted = extract_document("note.md", b"", "Podpisannyy predel odnogo platezha 5000000 rub.")
    assert extracted.mode == "native"
    assert "5000000" in extracted.text


def test_scan_image_uses_ocr() -> None:
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1200, 220), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    for candidate in (
        "arial.ttf",
        "DejaVuSans.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        try:
            font = ImageFont.truetype(candidate, 40)
            break
        except OSError:
            continue
    draw.text((24, 80), "Podpisannyy predel odnogo platezha 5000000 rub", fill="black", font=font)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    extracted = extract_document("scan.png", buffer.getvalue())
    assert extracted.mode == "ocr"
    assert readable(extracted.text)
    assert "5000000" in extracted.text.replace(" ", "")
