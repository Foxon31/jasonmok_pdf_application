from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import fitz
from pypdf import PdfReader, PdfWriter

from .models import PageRef


class PdfProcessingError(Exception):
    pass


@dataclass
class PdfMeta:
    path: Path
    page_count: int


class PdfService:
    """Handles PDF import, preview rendering, and export operations."""

    def inspect(self, path: Path) -> PdfMeta:
        try:
            reader = PdfReader(str(path))
            return PdfMeta(path=path, page_count=len(reader.pages))
        except Exception as exc:
            raise PdfProcessingError(f"Could not read PDF: {path.name}") from exc

    def build_pages(self, path: Path) -> list[PageRef]:
        meta = self.inspect(path)
        pages: list[PageRef] = []
        for i in range(meta.page_count):
            pages.append(
                PageRef(
                    source_path=path,
                    source_name=path.name,
                    page_index=i,
                    page_label=f"{i + 1}",
                )
            )
        return pages

    def render_page_thumbnail(self, page: PageRef, zoom: float = 0.22) -> bytes:
        try:
            with fitz.open(page.source_path) as doc:
                p = doc[page.page_index]
                matrix = fitz.Matrix(zoom, zoom)
                pix = p.get_pixmap(matrix=matrix, alpha=False)
                return pix.tobytes("png")
        except Exception as exc:
            raise PdfProcessingError(
                f"Could not render thumbnail for {page.source_name} page {page.page_index + 1}."
            ) from exc

    def merge_pages(self, pages: Sequence[PageRef], out_path: Path) -> None:
        writer = PdfWriter()
        for page_ref in pages:
            reader = PdfReader(str(page_ref.source_path))
            source_page = reader.pages[page_ref.page_index]
            new_page = source_page
            if page_ref.rotation % 360 != 0:
                new_page = source_page.rotate(page_ref.rotation)
            writer.add_page(new_page)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("wb") as f:
            writer.write(f)

    def export_chunks(
        self,
        pages: Sequence[PageRef],
        output_dir: Path,
        base_name: str,
        chunk_size: int,
    ) -> list[Path]:
        if chunk_size <= 0:
            raise PdfProcessingError("Chunk size must be greater than zero.")
        outputs: list[Path] = []
        for i in range(0, len(pages), chunk_size):
            chunk = pages[i : i + chunk_size]
            out = output_dir / f"{base_name}_part_{i // chunk_size + 1:03}.pdf"
            self.merge_pages(chunk, out)
            outputs.append(out)
        return outputs

    def export_individual_pages(
        self,
        pages: Iterable[PageRef],
        output_dir: Path,
        base_name: str,
    ) -> list[Path]:
        outputs: list[Path] = []
        for i, page_ref in enumerate(pages, start=1):
            out = output_dir / f"{base_name}_page_{i:03}.pdf"
            self.merge_pages([page_ref], out)
            outputs.append(out)
        return outputs


def parse_page_ranges(text: str, max_page: int) -> list[int]:
    """Parse user ranges like 1-3, 5, 8-10 (1-based)."""
    if not text.strip():
        return []

    indexes: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue

        if "-" in part:
            left, right = [x.strip() for x in part.split("-", maxsplit=1)]
            start = int(left)
            end = int(right)
            if start > end:
                start, end = end, start
            for p in range(start, end + 1):
                if 1 <= p <= max_page:
                    indexes.add(p - 1)
        else:
            p = int(part)
            if 1 <= p <= max_page:
                indexes.add(p - 1)
    return sorted(indexes)
