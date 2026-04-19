from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, QSize, QTimer, Signal
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QIcon, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSlider,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
    QHeaderView,
    QSplitter,
    QInputDialog,
)

from .models import ExportBatch, PageRef
from .pdf_ops import PdfProcessingError, PdfService, parse_page_ranges


class PageListWidget(QListWidget):
    orderChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setSelectionMode(QListWidget.ExtendedSelection)
        self.setDragDropMode(QListWidget.InternalMove)
        self.setMovement(QListWidget.Snap)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.Adjust)
        self.setSpacing(14)
        self.setWordWrap(True)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDropIndicatorShown(True)
        self.setDragDropOverwriteMode(False)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListWidget.Batched)
        self.setBatchSize(24)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setAutoScroll(True)
        self.setAutoScrollMargin(28)

    def update_thumbnail_metrics(self, zoom_level: float) -> None:
        icon_width = max(96, int(595 * zoom_level))
        icon_height = max(136, int(842 * zoom_level))
        icon_size = QSize(icon_width, icon_height)
        self.setIconSize(icon_size)
        self.setGridSize(QSize(icon_width + 28, icon_height + 88))
        self.doItemsLayout()

    def dropEvent(self, event: QDropEvent) -> None:
        super().dropEvent(event)
        if event.isAccepted():
            self.orderChanged.emit()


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
        self.export_batches: list[ExportBatch] = []
        self.undo_stack: list[list[PageRef]] = []
        self.redo_stack: list[list[PageRef]] = []
        self._refreshing_batch_table = False
        self._thumbnail_generation = 0
        self._zoom_refresh_timer = QTimer(self)
        self._zoom_refresh_timer.setSingleShot(True)
        self._zoom_refresh_timer.timeout.connect(lambda: self.refresh_page_view(keep_scroll=True))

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

        right = QVBoxLayout()
        workspace_splitter = QSplitter(Qt.Vertical)

        workspace_panel = QWidget()
        workspace_layout = QVBoxLayout(workspace_panel)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.addWidget(QLabel("Workspace pages (drag to reorder)"))

        self.page_list = PageListWidget()
        self.page_list.update_thumbnail_metrics(self.zoom_level)
        self.page_list.orderChanged.connect(self.on_page_reordered)
        workspace_layout.addWidget(self.page_list)

        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel("Thumbnail zoom"))
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(12, 45)
        self.zoom_slider.setValue(int(self.zoom_level * 100))
        self.zoom_slider.valueChanged.connect(self.on_zoom_changed)
        zoom_row.addWidget(self.zoom_slider)
        workspace_layout.addLayout(zoom_row)

        batch_panel = QGroupBox("Batch Export Queue")
        batch_layout = QVBoxLayout(batch_panel)
        batch_layout.addWidget(QLabel("Capture the current page selection into named PDF outputs and export them to one folder."))

        self.batch_table = QTableWidget(0, 3)
        self.batch_table.setHorizontalHeaderLabels(["File name", "Pages", "Summary"])
        self.batch_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.batch_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.batch_table.verticalHeader().setVisible(False)
        self.batch_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.batch_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.batch_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.batch_table.itemChanged.connect(self.on_batch_item_changed)
        batch_layout.addWidget(self.batch_table)

        batch_button_row = QHBoxLayout()
        self.btn_add_batch = QPushButton("Add Selection As File")
        self.btn_add_batch.clicked.connect(self.add_batch_from_selection)
        self.btn_replace_batch = QPushButton("Replace Selected Batch")
        self.btn_replace_batch.clicked.connect(self.replace_selected_batch_pages)
        self.btn_remove_batch = QPushButton("Remove Batch")
        self.btn_remove_batch.clicked.connect(self.remove_selected_batch)
        batch_button_row.addWidget(self.btn_add_batch)
        batch_button_row.addWidget(self.btn_replace_batch)
        batch_button_row.addWidget(self.btn_remove_batch)
        batch_layout.addLayout(batch_button_row)

        folder_form = QFormLayout()
        folder_row = QHBoxLayout()
        self.batch_output_dir = QLineEdit()
        self.batch_output_dir.setPlaceholderText("Choose one output folder for all batch files")
        initial_batch_dir = self.settings.value("batch_output_dir", self.settings.value("last_save_dir", str(Path.home())))
        self.batch_output_dir.setText(str(initial_batch_dir))
        browse_output_dir = QPushButton("Browse")
        browse_output_dir.clicked.connect(self.choose_batch_output_dir)
        folder_row.addWidget(self.batch_output_dir)
        folder_row.addWidget(browse_output_dir)
        folder_form.addRow("Output folder", folder_row)
        batch_layout.addLayout(folder_form)

        workspace_splitter.addWidget(workspace_panel)
        workspace_splitter.addWidget(batch_panel)
        workspace_splitter.setStretchFactor(0, 4)
        workspace_splitter.setStretchFactor(1, 2)
        right.addWidget(workspace_splitter, stretch=1)

        action_row = QHBoxLayout()
        self.btn_merge = QPushButton("Export merged PDF")
        self.btn_merge.clicked.connect(self.export_merged)
        self.btn_split = QPushButton("Split / Extract")
        self.btn_split.clicked.connect(self.export_split)
        self.btn_export_batches = QPushButton("Export Batch Queue")
        self.btn_export_batches.clicked.connect(self.export_batch_queue)
        action_row.addWidget(self.btn_merge)
        action_row.addWidget(self.btn_split)
        action_row.addWidget(self.btn_export_batches)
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

    def refresh_page_view(self, keep_scroll: bool = False) -> None:
        self._thumbnail_generation += 1
        generation = self._thumbnail_generation
        selected_pages = self.selected_page_keys()
        scroll_x = self.page_list.horizontalScrollBar().value() if keep_scroll else 0
        scroll_y = self.page_list.verticalScrollBar().value() if keep_scroll else 0

        self.page_list.update_thumbnail_metrics(self.zoom_level)
        self.page_list.clear()
        for idx, page_ref in enumerate(self.workspace_pages, start=1):
            item = QListWidgetItem()
            item.setText(self.page_text(idx, page_ref))
            item.setTextAlignment(Qt.AlignHCenter)
            item.setData(Qt.UserRole, page_ref)
            item.setSizeHint(self.page_list.gridSize())
            self.page_list.addItem(item)

        self.restore_selection(selected_pages)
        if keep_scroll:
            self.page_list.horizontalScrollBar().setValue(scroll_x)
            self.page_list.verticalScrollBar().setValue(scroll_y)
        QTimer.singleShot(0, lambda: self.render_visible_thumbnails(generation, 0))

    def page_text(self, index: int, page_ref: PageRef) -> str:
        return f"#{index}\n{page_ref.source_name}\nPage {page_ref.page_index + 1}"

    def page_key(self, page_ref: PageRef) -> tuple[str, int, int]:
        return (str(page_ref.source_path.resolve()), page_ref.page_index, page_ref.rotation)

    def selected_page_keys(self) -> set[tuple[str, int, int]]:
        keys: set[tuple[str, int, int]] = set()
        for item in self.page_list.selectedItems():
            page_ref = item.data(Qt.UserRole)
            if page_ref is not None:
                keys.add(self.page_key(page_ref))
        return keys

    def restore_selection(self, page_keys: set[tuple[str, int, int]]) -> None:
        if not page_keys:
            return
        for i in range(self.page_list.count()):
            item = self.page_list.item(i)
            page_ref = item.data(Qt.UserRole)
            if page_ref is not None and self.page_key(page_ref) in page_keys:
                item.setSelected(True)

    def render_visible_thumbnails(self, generation: int, start_index: int) -> None:
        if generation != self._thumbnail_generation:
            return

        end_index = min(start_index + 12, self.page_list.count())
        for index in range(start_index, end_index):
            item = self.page_list.item(index)
            if item is None:
                continue
            page_ref = item.data(Qt.UserRole)
            if page_ref is None:
                continue
            try:
                png_bytes = self.pdf_service.render_page_thumbnail(page_ref, zoom=self.zoom_level)
                image = QImage.fromData(png_bytes)
                pixmap = QPixmap.fromImage(image)
                if page_ref.rotation:
                    from PySide6.QtGui import QTransform

                    pixmap = pixmap.transformed(QTransform().rotate(page_ref.rotation))
                pixmap = pixmap.scaled(
                    self.page_list.iconSize(),
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )
                item.setIcon(QIcon(pixmap))
            except PdfProcessingError:
                item.setIcon(self.style().standardIcon(self.style().SP_FileIcon))

        if end_index < self.page_list.count():
            QTimer.singleShot(0, lambda: self.render_visible_thumbnails(generation, end_index))

    def collect_pages_from_ui(self) -> list[PageRef]:
        pages: list[PageRef] = []
        for i in range(self.page_list.count()):
            item = self.page_list.item(i)
            page_ref = item.data(Qt.UserRole)
            pages.append(page_ref)
        return pages

    def on_page_reordered(self) -> None:
        reordered_pages = self.collect_pages_from_ui()
        if reordered_pages == self.workspace_pages:
            return
        self.undo_stack.append([page.copy() for page in self.workspace_pages])
        self.redo_stack.clear()
        self.workspace_pages = reordered_pages
        self.refresh_page_labels()
        self.statusBar().showMessage("Pages reordered")

    def refresh_page_labels(self) -> None:
        for index in range(self.page_list.count()):
            item = self.page_list.item(index)
            page_ref = item.data(Qt.UserRole)
            if page_ref is not None:
                item.setText(self.page_text(index + 1, page_ref))

    def on_zoom_changed(self, value: int) -> None:
        self.zoom_level = value / 100.0
        self.page_list.update_thumbnail_metrics(self.zoom_level)
        for index in range(self.page_list.count()):
            item = self.page_list.item(index)
            if item is not None:
                item.setSizeHint(self.page_list.gridSize())
        self._zoom_refresh_timer.start(120)

    def selected_indexes(self) -> list[int]:
        return sorted(index.row() for index in self.page_list.selectionModel().selectedIndexes())

    def selected_pages(self) -> list[PageRef]:
        pages = self.collect_pages_from_ui()
        return [pages[i].copy() for i in self.selected_indexes()]

    def unique_batch_name(self, base_name: str = "selection") -> str:
        existing = {batch.name.casefold() for batch in self.export_batches}
        candidate = base_name.strip() or "selection"
        if candidate.casefold() not in existing:
            return candidate
        suffix = 2
        while f"{candidate}_{suffix:02}".casefold() in existing:
            suffix += 1
        return f"{candidate}_{suffix:02}"

    def batch_summary(self, pages: list[PageRef]) -> str:
        source_names = sorted({page.source_name for page in pages})
        if not source_names:
            return "No pages"
        if len(source_names) == 1:
            return f"{source_names[0]}"
        preview = ", ".join(source_names[:2])
        if len(source_names) > 2:
            preview += f" +{len(source_names) - 2} more"
        return preview

    def refresh_batch_table(self) -> None:
        self._refreshing_batch_table = True
        self.batch_table.blockSignals(True)
        current_row = self.batch_table.currentRow()
        self.batch_table.setRowCount(len(self.export_batches))
        for row, batch in enumerate(self.export_batches):
            name_item = QTableWidgetItem(batch.name)
            name_item.setData(Qt.UserRole, row)
            pages_item = QTableWidgetItem(str(len(batch.pages)))
            pages_item.setFlags(pages_item.flags() & ~Qt.ItemIsEditable)
            summary_item = QTableWidgetItem(self.batch_summary(batch.pages))
            summary_item.setFlags(summary_item.flags() & ~Qt.ItemIsEditable)
            self.batch_table.setItem(row, 0, name_item)
            self.batch_table.setItem(row, 1, pages_item)
            self.batch_table.setItem(row, 2, summary_item)
        self.batch_table.blockSignals(False)
        self._refreshing_batch_table = False
        if self.export_batches:
            row_to_select = min(max(current_row, 0), len(self.export_batches) - 1)
            self.batch_table.selectRow(row_to_select)

    def selected_batch_index(self) -> int | None:
        row = self.batch_table.currentRow()
        if 0 <= row < len(self.export_batches):
            return row
        return None

    def add_batch_from_selection(self) -> None:
        selected = self.selected_pages()
        if not selected:
            QMessageBox.information(self, "No selection", "Select pages in the workspace first.")
            return
        batch = ExportBatch(name=self.unique_batch_name(), pages=selected)
        self.export_batches.append(batch)
        self.refresh_batch_table()
        self.batch_table.selectRow(len(self.export_batches) - 1)
        self.statusBar().showMessage(f"Added batch '{batch.name}'")

    def replace_selected_batch_pages(self) -> None:
        batch_index = self.selected_batch_index()
        if batch_index is None:
            QMessageBox.information(self, "No batch", "Select a batch row to replace.")
            return
        selected = self.selected_pages()
        if not selected:
            QMessageBox.information(self, "No selection", "Select pages in the workspace first.")
            return
        self.export_batches[batch_index].pages = selected
        self.refresh_batch_table()
        self.batch_table.selectRow(batch_index)
        self.statusBar().showMessage(f"Updated batch '{self.export_batches[batch_index].name}'")

    def remove_selected_batch(self) -> None:
        batch_index = self.selected_batch_index()
        if batch_index is None:
            return
        removed = self.export_batches.pop(batch_index)
        self.refresh_batch_table()
        self.statusBar().showMessage(f"Removed batch '{removed.name}'")

    def on_batch_item_changed(self, item: QTableWidgetItem) -> None:
        if self._refreshing_batch_table or item.column() != 0:
            return
        row = item.row()
        if not (0 <= row < len(self.export_batches)):
            return
        updated_name = item.text().strip()
        if not updated_name:
            updated_name = self.unique_batch_name("selection")
        self.export_batches[row].name = updated_name
        if item.text() != updated_name:
            self._refreshing_batch_table = True
            self.batch_table.blockSignals(True)
            item.setText(updated_name)
            self.batch_table.blockSignals(False)
            self._refreshing_batch_table = False

    def choose_batch_output_dir(self) -> None:
        initial_dir = self.batch_output_dir.text().strip() or self.settings.value("batch_output_dir", str(Path.home()))
        output_dir = QFileDialog.getExistingDirectory(self, "Select batch export folder", initial_dir)
        if not output_dir:
            return
        self.batch_output_dir.setText(output_dir)
        self.settings.setValue("batch_output_dir", output_dir)

    def sanitize_output_name(self, name: str) -> str:
        sanitized = "".join("_" if ch in '<>:"/\\|?*' else ch for ch in name.strip())
        sanitized = sanitized.rstrip(". ")
        return sanitized or "selection"

    def export_batch_queue(self) -> None:
        if not self.export_batches:
            QMessageBox.information(self, "No batch files", "Add one or more batch rows first.")
            return

        output_dir_text = self.batch_output_dir.text().strip()
        if not output_dir_text:
            self.choose_batch_output_dir()
            output_dir_text = self.batch_output_dir.text().strip()
            if not output_dir_text:
                return

        output_dir = Path(output_dir_text)
        output_dir.mkdir(parents=True, exist_ok=True)
        self.batch_output_dir.setText(str(output_dir))
        self.settings.setValue("batch_output_dir", str(output_dir))
        self.settings.setValue("last_save_dir", str(output_dir))

        export_targets: list[tuple[ExportBatch, Path]] = []
        seen_names: set[str] = set()
        for batch in self.export_batches:
            sanitized_name = self.sanitize_output_name(batch.name)
            candidate_key = sanitized_name.casefold()
            if candidate_key in seen_names:
                QMessageBox.warning(self, "Duplicate names", "Batch file names must be unique before exporting.")
                return
            if not batch.pages:
                QMessageBox.warning(self, "Empty batch", f"'{batch.name}' has no pages assigned.")
                return
            seen_names.add(candidate_key)
            export_targets.append((batch, output_dir / f"{sanitized_name}.pdf"))

        existing_targets = [target for _, target in export_targets if target.exists()]
        if existing_targets:
            overwrite = QMessageBox.question(
                self,
                "Overwrite files?",
                f"{len(existing_targets)} output file(s) already exist in {output_dir}.\nOverwrite them?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if overwrite != QMessageBox.Yes:
                return

        progress = QProgressDialog("Exporting batch queue...", "Cancel", 0, len(export_targets), self)
        progress.setWindowModality(Qt.WindowModal)
        for index, (batch, target) in enumerate(export_targets, start=1):
            if progress.wasCanceled():
                break
            progress.setValue(index - 1)
            progress.setLabelText(f"Exporting {target.name}...")
            try:
                self.pdf_service.merge_pages(batch.pages, target)
            except Exception as exc:
                QMessageBox.critical(self, "Batch export error", f"Could not export {target.name}.\n\n{exc}")
                self.statusBar().showMessage("Batch export failed")
                return
        progress.setValue(len(export_targets))

        if progress.wasCanceled():
            self.statusBar().showMessage("Batch export canceled")
            return

        self.statusBar().showMessage(f"Exported {len(export_targets)} files to {output_dir}")
        QMessageBox.information(self, "Batch export complete", f"Exported {len(export_targets)} files to\n{output_dir}")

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

    def closeEvent(self, event) -> None:
        self.pdf_service.close()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
