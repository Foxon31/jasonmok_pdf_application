from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, Qt, QSettings, QSize
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QIcon, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSlider,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
    QInputDialog,
)

from .models import PageRef
from .pdf_ops import PdfProcessingError, PdfService, parse_page_ranges


class PageListWidget(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setSelectionMode(QListWidget.ExtendedSelection)
        self.setDragDropMode(QListWidget.InternalMove)
        self.setMovement(QListWidget.Snap)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.Adjust)
        self.setSpacing(10)
        self.setWordWrap(True)
        self.setAcceptDrops(True)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PDF Separator + Combiner")
        self.resize(1300, 840)
        self.setAcceptDrops(True)

        self.pdf_service = PdfService()
        self.settings = QSettings("PDFStudio", "PDFStudioApp")
        self.zoom_level = 0.22

        self.workspace_pages: list[PageRef] = []
        self.undo_stack: list[list[PageRef]] = []
        self.redo_stack: list[list[PageRef]] = []

        self._build_ui()
        self._build_toolbar()

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QHBoxLayout(root)

        left = QVBoxLayout()
        self.file_list = QListWidget()
        self.file_list.setMaximumWidth(300)
        self.file_list.setAlternatingRowColors(True)
        left.addWidget(QLabel("Imported files"))
        left.addWidget(self.file_list)

        self.page_list = PageListWidget()
        self.page_list.model().rowsMoved.connect(self.on_page_reordered)
        right = QVBoxLayout()
        right.addWidget(QLabel("Workspace pages (drag to reorder)"))
        right.addWidget(self.page_list)

        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel("Thumbnail zoom"))
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(12, 45)
        self.zoom_slider.setValue(int(self.zoom_level * 100))
        self.zoom_slider.valueChanged.connect(self.on_zoom_changed)
        zoom_row.addWidget(self.zoom_slider)
        right.addLayout(zoom_row)

        action_row = QHBoxLayout()
        self.btn_merge = QPushButton("Export merged PDF")
        self.btn_merge.clicked.connect(self.export_merged)
        self.btn_split = QPushButton("Split / Extract")
        self.btn_split.clicked.connect(self.export_split)
        action_row.addWidget(self.btn_merge)
        action_row.addWidget(self.btn_split)
        right.addLayout(action_row)

        layout.addLayout(left)
        layout.addLayout(right, stretch=1)

        self.setCentralWidget(root)
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Import PDFs to begin")

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Actions")
        toolbar.setIconSize(QSize(16, 16))
        self.addToolBar(toolbar)

        import_action = QAction("Import PDFs", self)
        import_action.triggered.connect(self.import_files)
        toolbar.addAction(import_action)

        delete_action = QAction("Delete Selected", self)
        delete_action.setShortcut(QKeySequence.Delete)
        delete_action.triggered.connect(self.delete_selected_pages)
        toolbar.addAction(delete_action)

        rotate_left = QAction("Rotate Left", self)
        rotate_left.triggered.connect(lambda: self.rotate_selected(-90))
        toolbar.addAction(rotate_left)

        rotate_right = QAction("Rotate Right", self)
        rotate_right.triggered.connect(lambda: self.rotate_selected(90))
        toolbar.addAction(rotate_right)

        undo = QAction("Undo", self)
        undo.setShortcut(QKeySequence.Undo)
        undo.triggered.connect(self.undo)
        toolbar.addAction(undo)

        redo = QAction("Redo", self)
        redo.setShortcut(QKeySequence.Redo)
        redo.triggered.connect(self.redo)
        toolbar.addAction(redo)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = []
        for url in event.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.suffix.lower() == ".pdf":
                paths.append(p)
        if paths:
            self.load_pdf_paths(paths)

    def import_files(self) -> None:
        initial_dir = self.settings.value("last_import_dir", str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select PDF files",
            initial_dir,
            "PDF Files (*.pdf)",
        )
        if not files:
            return

        self.settings.setValue("last_import_dir", str(Path(files[0]).parent))
        self.load_pdf_paths([Path(x) for x in files])

    def load_pdf_paths(self, paths: list[Path]) -> None:
        self.push_undo_state()
        progress = QProgressDialog("Importing PDFs...", "Cancel", 0, len(paths), self)
        progress.setWindowModality(Qt.WindowModal)

        for i, path in enumerate(paths):
            if progress.wasCanceled():
                break
            progress.setValue(i)
            try:
                pages = self.pdf_service.build_pages(path)
            except PdfProcessingError as exc:
                QMessageBox.warning(self, "Import error", str(exc))
                continue

            self.workspace_pages.extend(pages)
            self.file_list.addItem(f"{path.name} ({len(pages)} pages)")

        progress.setValue(len(paths))
        self.refresh_page_view()
        self.statusBar().showMessage(f"Loaded {len(self.workspace_pages)} workspace pages")

    def refresh_page_view(self) -> None:
        self.page_list.clear()
        for idx, page_ref in enumerate(self.workspace_pages, start=1):
            item = QListWidgetItem()
            item.setText(f"#{idx}\n{page_ref.source_name}\nPage {page_ref.page_index + 1}")
            item.setData(Qt.UserRole, page_ref)
            try:
                png_bytes = self.pdf_service.render_page_thumbnail(page_ref, zoom=self.zoom_level)
                image = QImage.fromData(png_bytes)
                pixmap = QPixmap.fromImage(image)
                if page_ref.rotation:
                    from PySide6.QtGui import QTransform

                    pixmap = pixmap.transformed(QTransform().rotate(page_ref.rotation))
                item.setIcon(QIcon(pixmap))
            except PdfProcessingError:
                item.setIcon(self.style().standardIcon(self.style().SP_FileIcon))
            self.page_list.addItem(item)

    def collect_pages_from_ui(self) -> list[PageRef]:
        pages: list[PageRef] = []
        for i in range(self.page_list.count()):
            item = self.page_list.item(i)
            page_ref = item.data(Qt.UserRole)
            pages.append(page_ref)
        return pages

    def on_page_reordered(self) -> None:
        self.workspace_pages = self.collect_pages_from_ui()
        self.refresh_page_view()

    def on_zoom_changed(self, value: int) -> None:
        self.zoom_level = value / 100.0
        self.refresh_page_view()

    def selected_indexes(self) -> list[int]:
        return sorted(index.row() for index in self.page_list.selectionModel().selectedIndexes())

    def delete_selected_pages(self) -> None:
        indexes = self.selected_indexes()
        if not indexes:
            return
        self.push_undo_state()
        for i in reversed(indexes):
            self.workspace_pages.pop(i)
        self.refresh_page_view()
        self.statusBar().showMessage(f"Deleted {len(indexes)} pages")

    def rotate_selected(self, delta: int) -> None:
        indexes = self.selected_indexes()
        if not indexes:
            return
        self.push_undo_state()
        for i in indexes:
            self.workspace_pages[i].rotation = (self.workspace_pages[i].rotation + delta) % 360
        self.refresh_page_view()
        self.statusBar().showMessage(f"Rotated {len(indexes)} pages")

    def export_merged(self) -> None:
        if not self.workspace_pages:
            QMessageBox.information(self, "No pages", "Please import PDFs first.")
            return

        initial_dir = self.settings.value("last_save_dir", str(Path.home()))
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save merged PDF",
            str(Path(initial_dir) / "merged_output.pdf"),
            "PDF Files (*.pdf)",
        )
        if not save_path:
            return

        path = Path(save_path)
        self.settings.setValue("last_save_dir", str(path.parent))
        if path.exists() and not self.confirm_overwrite(path):
            return

        pages = self.collect_pages_from_ui()
        try:
            self.pdf_service.merge_pages(pages, path)
            self.statusBar().showMessage(f"Saved merged PDF to {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Export error", str(exc))

    def export_split(self) -> None:
        if not self.workspace_pages:
            QMessageBox.information(self, "No pages", "Please import PDFs first.")
            return

        options = [
            "Selected pages -> one PDF",
            "Range expression -> one PDF",
            "Every page -> separate PDFs",
            "Chunk size -> multiple PDFs",
            "Selected pages -> separate PDFs",
        ]
        choice, ok = QInputDialog.getItem(self, "Split mode", "Choose export mode", options, editable=False)
        if not ok:
            return

        pages = self.collect_pages_from_ui()
        selected = [pages[i] for i in self.selected_indexes()]

        output_dir = QFileDialog.getExistingDirectory(self, "Select output folder")
        if not output_dir:
            return

        output_dir_path = Path(output_dir)
        self.settings.setValue("last_save_dir", str(output_dir_path))

        base_name, ok_name = QInputDialog.getText(self, "Base file name", "Output base name", text="pdf_export")
        if not ok_name or not base_name.strip():
            return

        try:
            if choice == options[0]:
                if not selected:
                    QMessageBox.information(self, "No selection", "Select at least one page first.")
                    return
                self.pdf_service.merge_pages(selected, output_dir_path / f"{base_name}.pdf")
            elif choice == options[1]:
                expr, ok_expr = QInputDialog.getText(self, "Page ranges", "Example: 1-3, 5, 8-10")
                if not ok_expr:
                    return
                idxs = parse_page_ranges(expr, len(pages))
                if not idxs:
                    QMessageBox.warning(self, "Invalid range", "No valid pages matched your range.")
                    return
                ranged = [pages[i] for i in idxs]
                self.pdf_service.merge_pages(ranged, output_dir_path / f"{base_name}.pdf")
            elif choice == options[2]:
                self.pdf_service.export_individual_pages(pages, output_dir_path, base_name)
            elif choice == options[3]:
                chunk_size, ok_chunk = QInputDialog.getInt(self, "Chunk size", "Pages per PDF", value=5, minValue=1)
                if not ok_chunk:
                    return
                self.pdf_service.export_chunks(pages, output_dir_path, base_name, chunk_size)
            else:
                if not selected:
                    QMessageBox.information(self, "No selection", "Select at least one page first.")
                    return
                self.pdf_service.export_individual_pages(selected, output_dir_path, base_name)
        except Exception as exc:
            QMessageBox.critical(self, "Split/export error", str(exc))
            return

        self.statusBar().showMessage(f"Export complete in {output_dir_path}")
        QMessageBox.information(self, "Done", f"Export complete in\n{output_dir_path}")

    def confirm_overwrite(self, path: Path) -> bool:
        result = QMessageBox.question(
            self,
            "Overwrite file?",
            f"{path.name} already exists. Overwrite?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return result == QMessageBox.Yes

    def push_undo_state(self) -> None:
        self.undo_stack.append([p.copy() for p in self.workspace_pages])
        self.redo_stack.clear()

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append([p.copy() for p in self.workspace_pages])
        self.workspace_pages = self.undo_stack.pop()
        self.refresh_page_view()
        self.statusBar().showMessage("Undo")

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append([p.copy() for p in self.workspace_pages])
        self.workspace_pages = self.redo_stack.pop()
        self.refresh_page_view()
        self.statusBar().showMessage("Redo")


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
