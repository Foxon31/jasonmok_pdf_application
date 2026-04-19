from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class PageRef:
    """A page in the current workspace ordering."""

    source_path: Path
    source_name: str
    page_index: int
    page_label: str
    rotation: int = 0

    def copy(self) -> "PageRef":
        return PageRef(
            source_path=self.source_path,
            source_name=self.source_name,
            page_index=self.page_index,
            page_label=self.page_label,
            rotation=self.rotation,
        )
