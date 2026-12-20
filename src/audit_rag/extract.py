"""Чтение PDF, DOCX и сканов в текст. Пустой разбор в поиск не идёт."""

from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

MIN_PRINTABLE = 24
PAGE_MARK = re.compile(r"<!--.*?-->", re.DOTALL)
WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}
DOCLING_SUFFIXES = {".pdf", ".docx"} | IMAGE_SUFFIXES
_DOCLING = None
TESSERACT_CANDIDATES = (
    os.environ.get("TESSERACT_CMD", "").strip(),
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    "tesseract",
)


@dataclass(frozen=True)
class ExtractedText:
    text: str
    mode: str


def extract_document(file_name: str, raw: bytes | None, body: str = "") -> ExtractedText:
    existing = (body or "").strip()
    if _enough(existing):
        return ExtractedText(existing, "native")
    suffix = Path(file_name).suffix.lower()
    payload = raw or b""
    if suffix in {".txt", ".md"}:
        text = payload.decode("utf-8", errors="replace").strip()
        return ExtractedText(text, "native")
    if suffix in DOCLING_SUFFIXES and payload:
        parsed = _docling_text(file_name, payload)
        if parsed is not None:
            return ExtractedText(parsed, _parse_mode(suffix, payload))
    if suffix == ".docx":
        return ExtractedText(_docx_text(payload), "native")
    if suffix == ".pdf":
        layer = _pdf_text_layer(payload)
        if _enough(layer):
            return ExtractedText(layer, "text_layer")
        ocr = _pdf_ocr(payload)
        return ExtractedText(ocr, "ocr")
    if suffix in IMAGE_SUFFIXES:
        return ExtractedText(_image_ocr(payload), "ocr")
    return ExtractedText(existing, "native")


def readable(text: str) -> bool:
    return _enough(text)


def parse_quality(text: str, mode: str) -> float:
    plain = _plain(text)
    letters = sum(1 for char in plain if char.isalnum())
    if letters < MIN_PRINTABLE:
        return 0.0
    visible = [char for char in plain if not char.isspace()]
    printable = sum(1 for char in visible if char.isalnum() or char in ".,;:!?-—–()[]«»\"'/\\%№#")
    ratio = printable / max(len(visible), 1)
    score = 0.55 + 0.45 * ratio
    if mode == "ocr":
        score -= 0.12
    elif mode == "text_layer":
        score -= 0.02
    if letters < 120:
        score -= 0.08
    return max(0.0, min(1.0, round(score, 3)))


def _plain(text: str) -> str:
    return PAGE_MARK.sub(" ", text or "")


def _enough(text: str) -> bool:
    return sum(1 for char in _plain(text) if char.isalnum()) >= MIN_PRINTABLE


def _parse_mode(suffix: str, raw: bytes) -> str:
    if suffix == ".docx":
        return "native"
    if suffix in IMAGE_SUFFIXES:
        return "ocr"
    if suffix == ".pdf" and _enough(_pdf_text_layer(raw)):
        return "text_layer"
    return "ocr"


def _docling_text(file_name: str, raw: bytes) -> str | None:
    converter = _docling_converter()
    if converter is None:
        return None
    try:
        from docling.datamodel.base_models import DocumentStream

        stream = DocumentStream(name=Path(file_name).name, stream=BytesIO(raw))
        result = converter.convert(stream)
        return (result.document.export_to_markdown() or "").strip()
    except Exception:
        return None


def _docling_converter():
    global _DOCLING
    if _DOCLING is False:
        return None
    if _DOCLING is not None:
        return _DOCLING
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
    except ImportError:
        _DOCLING = False
        return None
    pipeline = PdfPipelineOptions()
    pipeline.do_ocr = True
    tessdata = _tessdata_dir(_tesseract_cmd())
    if tessdata:
        os.environ["TESSDATA_PREFIX"] = tessdata
    pipeline.ocr_options = TesseractCliOcrOptions(
        lang=["rus", "eng"],
        tesseract_cmd=_tesseract_cmd() or "tesseract",
        path=tessdata or None,
    )
    _DOCLING = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=pipeline),
        }
    )
    return _DOCLING


def _pdf_text_layer(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(BytesIO(raw))
    except Exception:
        return ""
    pages: list[str] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            piece = page.extract_text() or ""
        except Exception:
            piece = ""
        pages.append(f"<!-- страница {index} -->\n{piece.strip()}")
    return "\n\n".join(pages).strip()


def _pdf_ocr(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return ""
    try:
        document = pdfium.PdfDocument(raw)
    except Exception:
        return ""
    pages: list[str] = []
    for index in range(len(document)):
        page = document[index]
        try:
            image = page.render(scale=2).to_pil()
            piece = _ocr_image(image)
        except Exception:
            piece = ""
        pages.append(f"<!-- страница {index + 1} -->\n{piece.strip()}")
    return "\n\n".join(pages).strip()


def _image_ocr(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        from PIL import Image
    except ImportError:
        return ""
    try:
        image = Image.open(BytesIO(raw))
        image.load()
    except Exception:
        return ""
    return _ocr_image(image)


def _docx_text(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            xml = archive.read("word/document.xml")
    except Exception:
        return ""
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return ""
    body = root.find("w:body", WORD_NS)
    if body is None:
        return ""
    lines: list[str] = []
    for child in list(body):
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            line = _docx_paragraph(child)
            if line:
                lines.append(line)
        elif tag == "tbl":
            lines.extend(_docx_table(child))
    return "\n".join(lines).strip()


def _docx_paragraph(node: ElementTree.Element) -> str:
    parts = [item.text or "" for item in node.findall(".//w:t", WORD_NS)]
    return "".join(parts).strip()


def _docx_table(node: ElementTree.Element) -> list[str]:
    rows: list[str] = []
    for row in node.findall("./w:tr", WORD_NS):
        cells = []
        for cell in row.findall("./w:tc", WORD_NS):
            texts = [_docx_paragraph(paragraph) for paragraph in cell.findall("./w:p", WORD_NS)]
            cells.append(" ".join(part for part in texts if part).strip())
        line = " | ".join(cells).strip(" |")
        if line:
            rows.append(line)
    return rows


def _ocr_image(image) -> str:
    command = _tesseract_cmd()
    if not command:
        return ""
    try:
        import pytesseract
    except ImportError:
        return ""
    pytesseract.pytesseract.tesseract_cmd = command
    tessdata = _tessdata_dir(command)
    if tessdata:
        os.environ["TESSDATA_PREFIX"] = tessdata
    languages = _ocr_languages(command)
    try:
        return pytesseract.image_to_string(image, lang=languages) or ""
    except Exception:
        if languages != "eng":
            try:
                return pytesseract.image_to_string(image, lang="eng") or ""
            except Exception:
                return ""
        return ""


def _tesseract_cmd() -> str:
    for candidate in TESSERACT_CANDIDATES:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file():
            return str(path)
        if candidate == "tesseract":
            from shutil import which

            found = which("tesseract")
            if found:
                return found
    return ""


def _tessdata_dir(command: str) -> str:
    local = Path(__file__).resolve().parents[2] / "tessdata"
    if _trained(local / "eng.traineddata") or _trained(local / "rus.traineddata"):
        return str(local)
    bundled = Path(command).parent / "tessdata"
    if bundled.is_dir():
        return str(bundled)
    return ""


def _trained(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 1000


def _ocr_languages(command: str) -> str:
    tessdata = Path(_tessdata_dir(command) or ".")
    has_rus = _trained(tessdata / "rus.traineddata")
    has_eng = _trained(tessdata / "eng.traineddata")
    if has_rus and has_eng:
        return "rus+eng"
    if has_rus:
        return "rus"
    return "eng"
