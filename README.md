# PDF Studio (Desktop PDF Separator + Combiner)

A functional desktop PDF editor built with **Python + PySide6** that supports importing multiple PDFs, visual page thumbnails, drag/drop reorder, merge, split, page deletion, rotation, and export dialogs.

## Features included in this first practical version

- Import one or many PDF files
- Visual workspace with page thumbnails
- Drag-and-drop page ordering in the workspace
- Multi-select pages
- Delete selected pages
- Rotate selected pages left/right
- Merge/export workspace to one PDF
- Split/export modes:
  - selected pages -> one PDF
  - page ranges -> one PDF (`1-3, 5, 8-10`)
  - every page -> separate PDFs
  - custom chunk size -> multiple PDFs
  - selected pages -> separate PDFs
- Save file dialog for merged export
- Folder picker + base filename for split exports
- Basic overwrite warning (single-file export)
- Undo/redo for page arrangement edits
- Last import/save folder is remembered
- Drag PDF files directly onto the app window

## Project structure

```text
jasonmok_pdf_application/
├─ pdf_studio/
│  ├─ __init__.py
│  ├─ main.py         # GUI and interaction logic
│  ├─ models.py       # dataclasses for workspace pages
│  └─ pdf_ops.py      # PDF processing and range parsing
├─ run.py             # app entrypoint
├─ requirements.txt
└─ README.md
```

## Install dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Run the app

```bash
python run.py
```

## How it works

- **GUI layer (`main.py`)**
  - Maintains a workspace list of pages from multiple PDFs.
  - Renders thumbnails in an icon grid.
  - Allows internal drag/drop reordering.
  - Handles user actions for delete, rotate, split, and export.

- **PDF service layer (`pdf_ops.py`)**
  - Reads metadata and page counts with `pypdf`.
  - Renders thumbnails with `PyMuPDF` for speed.
  - Merges arbitrary arranged pages into a new PDF.
  - Supports chunk and individual-page exports.
  - Parses page range input (e.g., `1-3,7,9-11`).

- **Data model (`models.py`)**
  - `PageRef` tracks source file, source page number, and rotation.

## Current limitations

- Password-protected PDFs are not supported in this version.
- Large documents can consume memory when rendering many thumbnails.
- Overwrite prompt is implemented for single merge output; batch split outputs currently assume generated names.
- No side-by-side full-page preview pane yet (thumbnail workspace only).
- Undo/redo tracks workspace state in memory (not persisted to disk).

## Future improvements

- Better virtualized thumbnail loading for very large PDFs
- Dedicated split settings panel instead of prompt dialogs
- More robust collision handling for split output filenames
- Optional dark/light theme toggle
- Optional extraction presets by original source file
- Background worker threads for heavy operations

## Package as executable (PyInstaller)

1. Install packager:

```bash
python -m pip install pyinstaller
```

2. Build single-folder app:

```bash
pyinstaller --name PDFStudio --windowed --noconfirm run.py
```

3. Output folder:

- Built app appears in `dist/PDFStudio/`.

4. Notes:

- On some systems, Qt plugins are bundled automatically.
- If plugin issues appear, build with a `.spec` file and include Qt plugin folders explicitly.

## Quick usage flow

1. Click **Import PDFs** (or drag PDF files into window).
2. Reorder pages by dragging thumbnails.
3. Select pages to rotate/delete as needed.
4. Click **Export merged PDF** or **Split / Extract**.
5. Pick filename/folder and save.
