"""
PDF -> LLM-ready text.

Strategy (validated against 3 real UW-Madison syllabus PDFs, see project
memory samples.md):

1. Primary path: extract each page's real text layer via PyMuPDF and render
   the whole document as Markdown (pymupdf4llm) so that tables -- which
   syllabi use constantly for weekly schedules and grade thresholds --
   survive as proper Markdown tables instead of being flattened into
   unreadable runs of text.
2. We explicitly disable pymupdf4llm's built-in "OCR embedded images"
   behavior. Decorative icon fonts / logos on born-digital pages don't need
   OCR and running Tesseract on them only adds noisy garbage glyphs and
   latency for no benefit.
3. Fallback path: if a *specific page* has no extractable text at all (a
   genuinely scanned page), we do NOT run traditional OCR. Instead we
   render just that page to an image and hand it to a vision-capable LLM
   (Claude) as part of the extraction prompt -- this is both cheaper and
   more robust to irregular layouts than Tesseract, and it's a rare path
   since most real syllabi are born-digital.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import pymupdf as fitz  # PyMuPDF (module still exposed as `fitz` upstream)
import pymupdf4llm
from pymupdf4llm.ocr import OCRMode


@dataclass
class ExtractedPage:
    page_number: int  # 1-indexed
    has_text_layer: bool
    image_png: bytes | None = None  # only set when has_text_layer is False


@dataclass
class ExtractionResult:
    markdown: str
    # Pages that had no extractable text at all and need the vision fallback.
    scanned_pages: list[ExtractedPage]


def _page_has_text(page: fitz.Page, min_chars: int = 20) -> bool:
    return len(page.get_text("text").strip()) >= min_chars


def extract(pdf_bytes: bytes) -> ExtractionResult:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        scanned_pages: list[ExtractedPage] = []
        for i, page in enumerate(doc):
            if not _page_has_text(page):
                pix = page.get_pixmap(dpi=200)
                scanned_pages.append(
                    ExtractedPage(
                        page_number=i + 1,
                        has_text_layer=False,
                        image_png=pix.tobytes("png"),
                    )
                )

        # pymupdf4llm gives us Markdown with tables preserved. `use_ocr=NEVER`
        # turns off its own image-OCR pass entirely (see module docstring)
        # -- for pages with no text layer at all, the caller uses
        # `scanned_pages` instead. `force_text=True` (library default) still
        # emits the real text layer for pages with a text-over-image
        # background, so born-digital pages lose nothing.
        markdown = pymupdf4llm.to_markdown(
            doc,
            write_images=False,
            embed_images=False,
            use_ocr=OCRMode.NEVER,
        )
        return ExtractionResult(markdown=markdown, scanned_pages=scanned_pages)
    finally:
        doc.close()


def extract_from_path(path: str) -> ExtractionResult:
    with open(path, "rb") as f:
        return extract(f.read())
