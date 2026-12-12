# PDF For Physicists (物理友好)

A PDF reader for Windows, macOS and Linux, made for papers and notes. You can mark up, comment and draw on PDFs (mouse, touchscreen or stylus), edit the PDF's text and pages, **copy any equation as LaTeX**, and **make scanned photocopies copyable** with offline text recognition.

Underlines and highlights stay **perfectly straight lines**. Most PDF readers draw them glyph by glyph, so they zigzag around sub- and superscripts and inline fractions.

Everything you add is saved as standard PDF annotations, so Acrobat, Edge, Chrome and other readers show it too.

**Download (Windows 10/11, 64-bit):** [PDFForPhysicists-windows-setup.exe](https://github.com/yunyu97/pdf-for-physicists/releases/latest/download/PDFForPhysicists-windows-setup.exe). It installs for your user only, with no administrator rights needed. A one-minute demo is on [yunyu97.github.io](https://yunyu97.github.io).

Windows may show "Windows protected your PC" because the installer isn't code-signed. Click **More info → Run anyway**.

**macOS:** [Apple Silicon (M1–M4)](https://github.com/yunyu97/pdf-for-physicists/releases/latest/download/PDFForPhysicists-mac-apple-silicon.zip) or [Intel](https://github.com/yunyu97/pdf-for-physicists/releases/latest/download/PDFForPhysicists-mac-intel.zip). Unzip it and drag **PDF For Physicists** into Applications. The app isn't notarized by Apple yet, so the first time macOS says it can't check it: click **Done**, open **System Settings → Privacy & Security**, and click **Open Anyway**. Then it appears under right-click → **Open With** for PDFs. (The Linux AppImage does not run on a Mac.)

**Linux (x86-64):** download [PDFForPhysicists-linux-x86_64.AppImage](https://github.com/yunyu97/pdf-for-physicists/releases/latest/download/PDFForPhysicists-linux-x86_64.AppImage). It's a single file that runs without installing, on Ubuntu 22.04, Debian 12, Fedora 36 or newer and similar distributions.

```bash
chmod +x PDFForPhysicists-linux-x86_64.AppImage
./PDFForPhysicists-linux-x86_64.AppImage paper.pdf      # run it
./PDFForPhysicists-linux-x86_64.AppImage --install      # add to the app menu and "Open with" for PDFs
./PDFForPhysicists-linux-x86_64.AppImage --uninstall    # remove that again (then delete the file)
```

If it reports that FUSE is missing, install `libfuse2` (Ubuntu 22.04, Debian; `libfuse2t64` on Ubuntu 24.04+) or `fuse-libs` (Fedora), or run it with `--appimage-extract-and-run`.

Open a file with **Ctrl+O**, by dropping a PDF onto the window, or with right-click → **Open with → PDF For Physicists**.

## Tools

| Tool | Key | What it does |
|---|---|---|
| Select | V | Select text (Ctrl+C copies). Click an annotation to select it, drag to move it, **Delete** removes it, double-click edits its comment |
| Hand | Space (hold) | Pan. The middle mouse button also pans |
| Highlight / Underline / Strike | H / U / K | Drag across text, or click a single word |
| Note | N | Sticky-note comment |
| Text | T | Text box (drag a box, or click) |
| Pen / Marker | P / M | Freehand drawing. A stylus uses pressure; the stylus's eraser end erases |
| Line / Arrow / Rect / Ellipse | L / A / R / O | Shapes. Hold Shift to snap to 45° or draw a square/circle |
| Eraser | E | Drag over drawings and shapes to remove them |
| Equation→LaTeX | X | Hover to see the detected equation, click to convert it, or drag a box around any formula |
| Edit text | Y | Click a line of the PDF's text to retype it |

The Color and Width controls apply to the current tool, and each tool remembers its own settings. Right-clicking the page gives Copy, Highlight, Underline, Strike out, Copy equation as LaTeX, and Add comment.

**Links**: click a link with the Select or Hand tool, or Ctrl+click it with any tool. Web links open in your default browser. Links inside the document (citations, equation and section references, contents) jump to their target, which flashes briefly. **Alt+←** / **Alt+→**, the toolbar arrows, or the mouse's side buttons take you back and forward. Links to other PDFs or files ask first, and links that would run a program are blocked.

**Combining PDFs**: **File → Combine PDFs…** (Ctrl+Shift+M), or drop several PDFs onto the window at once. Add files, drag them (or use Up / Down) into the order you want, and click **Combine**. If a document is open, it starts the list with your annotations included. The result opens as a new document with one bookmark per file, with each file's own bookmarks nested underneath, and citation and reference links still work. Save it wherever you like.

**Printing**: **File → Print…** (Ctrl+P), or the printer button, opens the usual print dialog, where you choose the printer, all pages / a page range / the current page, and copies. Pages print with everything you added: highlights, straight underlines, drawings, notes and text boxes. Each page is fitted to the paper, and landscape pages are turned automatically. **File → Print preview…** shows the result first.

**Pages** (menu, or right-click a thumbnail): rotate, insert a blank page, insert pages from another PDF, delete, and move up or down. **File → Append PDF** merges another file onto the end. **File → Flatten** burns all annotations permanently into the pages.

## Straight underlines over equations

Underline, highlight and strike-out don't follow individual characters. For each visual row of the selection, the app finds the **baseline of the plain text** and draws one straight line across the whole row:

- Plain text means characters in a text font at the row's body size. Math fonts (CMMI, CMSY, CMEX, …) are excluded, and so are sub- and superscripts, fraction parts, sum limits and big operators.
- Pieces of inline math that MuPDF splits onto their own lines, such as numerators and limits, are attached to the row they sit in. They never start a new row.
- Display equations get one line at their main math baseline, which also lines up with their equation number.

The result is saved as a normal Underline annotation, so it stays straight in other PDF readers too.

## Scanned PDFs: Recognize text (OCR)

When you open a scan or photocopy, a yellow bar offers to make its text selectable. You can also use **Tools → Recognize text (OCR)…** (Ctrl+Shift+O) and choose this page, all scanned pages, or every page.

[RapidOCR](https://github.com/RapidAI/RapidOCR) (PP-OCR models, English and Chinese) reads the page offline, in a separate worker process, so the window never freezes. Each recognized word is written as invisible text exactly over the printed word, following any tilt of the scan. You can then select, copy, search, underline and highlight it. On a tilted scan, the straight line runs parallel to the tilted text. Save the file to keep the text layer, which other PDF readers can use too. Each page is one undo step.

A text-dense page takes about 10 s on a laptop CPU. Recognizing printed math gives plain text such as `sin2 θw`; use **Equation → LaTeX** for formulas.

## Equation → LaTeX

This uses [pix2tex](https://github.com/lukas-blecher/LaTeX-OCR) and runs **locally and offline** on the CPU. The model (about 120 MB in `models/`) runs in a separate worker process that starts the first time you convert an equation. Startup takes a few seconds, and each equation then takes about 1–15 seconds depending on its length. Long inline formulas are the weak spot: if the first reading is off, **Try again** re-reads it at another resolution, or you can fix the LaTeX by hand while watching the preview.

The dialog shows the original crop next to a rendered preview of the LaTeX, so you can check and fix the result before copying. You can copy it as `$…$`, `\[…\]`, an `equation` environment, `$$…$$`, or bare LaTeX.

## Limits

- **Editing text** replaces one line in place, in the document's own font when that font has every character you typed (otherwise in a close standard font). Paragraphs do not reflow.
- **Inserting pages** clears the undo history. MuPDF can't record page insertions in its undo journal; every other change can be undone.
- Password-protected PDFs are not supported yet.
- The equation reader needs about 1 GB of free memory while it runs.

## Build from source

To run from source, double-click `PDF For Physicists.bat` or run `.venv\Scripts\python run_pdfstudio.py paper.pdf`.

```powershell
python -m venv .venv
.venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\pip install -r requirements.txt pyinstaller
mkdir models
curl.exe -L -o models\weights.pth https://github.com/lukas-blecher/LaTeX-OCR/releases/download/v0.0.1/weights.pth
curl.exe -L -o models\image_resizer.pth https://github.com/lukas-blecher/LaTeX-OCR/releases/download/v0.0.1/image_resizer.pth
```

To build the app and the installer, install [Inno Setup 6](https://jrsoftware.org/isinfo.php), then run:

```powershell
.venv\Scripts\pyinstaller PDFForPhysicists.spec --noconfirm
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

The installer is written to `installer\PDFForPhysicists-windows-setup.exe`. Releases are built in the cloud by `.github/workflows/release.yml`, which uses the pinned versions in `requirements-lock.txt`, self-tests the equation reader, and test-installs the installer before attaching it to the release. The demo video is recorded in the cloud too: **Actions → Record demo → Run workflow** makes the inputs (`scripts/make_demo_inputs.py`), drives the real app (`scripts/record_demo.py`) and offers the video as a download.

## License and credits

PDF For Physicists is released under the **GNU AGPL-3.0** (see `LICENSE`), because it is built on [PyMuPDF](https://pymupdf.readthedocs.io) (AGPL-3.0).

| Component | Role | License |
|---|---|---|
| [pix2tex / LaTeX-OCR](https://github.com/lukas-blecher/LaTeX-OCR) | equation reading and model weights | MIT |
| [PySide6](https://doc.qt.io/qtforpython/) | user interface | LGPL-3.0 |
| PyTorch | runs the equation model | BSD |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) + ONNX Runtime | text recognition for scans (PP-OCR models) | Apache-2.0 / MIT |
| matplotlib | LaTeX preview | PSF-style |

The demo paper is Y. Li, G. Herrera and P. Huber, *New physics versus quenching factors in Coherent Neutrino Scattering*, JHEP 11 (2025) 022, used under CC BY 4.0.

The PDF For Physicists name and logo are © 2026 yunyu97.
