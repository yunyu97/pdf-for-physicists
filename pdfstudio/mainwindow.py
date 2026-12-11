"""Main window: menus, toolbars, docks and wiring."""
from __future__ import annotations

import os

import pymupdf
from PySide6.QtCore import QObject, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QIcon, QKeySequence, QPainter,
                           QPixmap, QGuiApplication)
from PySide6.QtWidgets import (QApplication, QDialog, QColorDialog, QDockWidget, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                               QPushButton, QVBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QStackedWidget, QTabWidget, QToolBar, QToolButton,
                               QWidget, QSizePolicy, QSpinBox)

from . import annots as A
from . import editing as E
from .docmodel import PdfDoc
from .icons import tool_icon
from .latex import LatexDialog, LatexEngine
from .pageview import TOOLS, DocView, ToolState
from .panels import CommentsPanel, ThumbPanel, TocPanel

APP = "PDF For Physicists"
SIZE_TOOLS = {"pen": "Width", "marker": "Width", "line": "Width", "arrow": "Width",
              "rect": "Width", "ellipse": "Width", "textbox": "Font size"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("PdfStudio", "PdfStudio")  # keep earlier settings
        self.tools = ToolState(self.settings)
        self.doc: PdfDoc | None = None
        self.view: DocView | None = None
        self.latex = LatexEngine(self)
        self.setAcceptDrops(True)
        self.resize(1300, 900)
        self.setWindowIcon(tool_icon("app"))

        self.stack = QStackedWidget()
        from .icons import asset
        logo = asset("logo.png").replace("\\", "/")
        self.welcome = QLabel(f"<div style='color:#333; font-size:15px' align='center'>"
                              f"<img src='{logo}' width='300' height='300'>"
                              "<p>Open a PDF with <b>Ctrl+O</b> or drop it here.<br>"
                              "Drop several PDFs to combine them into one.</p></div>")
        self.welcome.setAlignment(Qt.AlignCenter)
        self.welcome.setStyleSheet("background:#dcdcff;")
        self.stack.addWidget(self.welcome)
        # yellow bar offered when a scanned PDF is opened
        self.scan_bar = QWidget()
        self.scan_bar.setStyleSheet("background:#fff3c4; border-bottom:1px solid #e6cf73;")
        hb = QHBoxLayout(self.scan_bar)
        hb.setContentsMargins(12, 6, 8, 6)
        self.scan_label = QLabel()
        hb.addWidget(self.scan_label, 1)
        b1 = QPushButton("Recognize text")
        b1.clicked.connect(lambda: self.ocr_pages(self._scan_pages()))
        b2 = QPushButton("Not now")
        b2.clicked.connect(self.scan_bar.hide)
        hb.addWidget(b1)
        hb.addWidget(b2)
        self.scan_bar.hide()
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.scan_bar)
        cl.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self._ocr = None

        self._build_docks()
        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)
        self.page_label = QLabel()
        self.statusBar().addPermanentWidget(self.page_label)
        self._set_tool("select")
        self._update_enabled()
        self._update_title()
        g = self.settings.value("geometry")
        if g is not None:
            self.restoreGeometry(g)
        s = self.settings.value("state")
        if s is not None:
            self.restoreState(s)

    # ----------------------------------------------------------- building
    def _build_docks(self):
        self.thumbs = ThumbPanel()
        self.toc = TocPanel()
        self.side_tabs = QTabWidget()
        self.side_tabs.addTab(self.thumbs, "Pages")
        self.side_tabs.addTab(self.toc, "Contents")
        d = QDockWidget("Navigation", self)
        d.setObjectName("nav")
        d.setWidget(self.side_tabs)
        d.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        self.addDockWidget(Qt.LeftDockWidgetArea, d)
        self.nav_dock = d
        self.thumbs.setMinimumWidth(170)

        self.comments = CommentsPanel()
        c = QDockWidget("Comments", self)
        c.setObjectName("comments")
        c.setWidget(self.comments)
        c.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        self.addDockWidget(Qt.RightDockWidgetArea, c)
        self.comments_dock = c
        self.comments.setMinimumWidth(230)

        self.thumbs.pageActivated.connect(lambda p: self.view and self.view.goto_page(p))
        self.thumbs.pageMenu.connect(self._page_menu)
        self.toc.pageActivated.connect(lambda p, y: self.view and self.view.jump(p, y))
        self.comments.annotActivated.connect(self._goto_annot)
        self.comments.annotEdit.connect(lambda p, x: self.view and self.view.edit_annot_comment(p, x))
        self.comments.annotDelete.connect(lambda p, x: self.doc and A.delete_annots(self.doc, p, [x]))

    def _act(self, text, slot, shortcut=None, tip=None, icon=None):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(tip)
        if icon:
            a.setIcon(tool_icon(icon))
        a.triggered.connect(slot)
        return a

    def _build_actions(self):
        self.a_open = self._act("&Open…", self.open_dialog, QKeySequence.Open, icon="open")
        self.a_save = self._act("&Save", self.save, QKeySequence.Save, icon="save")
        self.a_save_as = self._act("Save &As…", self.save_as, QKeySequence.SaveAs)
        self.a_print = self._act("&Print…", self.print_doc, QKeySequence.Print,
                                 tip="Print with your highlights, notes and drawings (Ctrl+P)", icon="print")
        self.a_preview = self._act("Print pre&view…", self.print_preview)
        self.a_append = self._act("Append PDF…", self.append_pdf)
        self.a_ocr = self._act("Recognize text (OCR)…", self.ocr_dialog, "Ctrl+Shift+O",
                               tip="Make scanned pages selectable and copyable")
        self.a_combine = self._act("Co&mbine PDFs…", lambda: self.combine_pdfs(), "Ctrl+Shift+M",
                                   tip="Merge several PDFs into one, in the order you choose")
        self.a_flatten = self._act("Flatten annotations into pages…", self.flatten)
        self.a_close = self._act("&Close", self.close_doc, QKeySequence.Close)
        self.a_quit = self._act("E&xit", self.close, QKeySequence.Quit)
        self.a_undo = self._act("&Undo", lambda: self.doc and self.doc.undo(), QKeySequence.Undo, icon="undo")
        self.a_redo = self._act("&Redo", lambda: self.doc and self.doc.redo(), "Ctrl+Y", icon="redo")
        self.a_back = self._act("Back", lambda: self.view and self.view.back(), "Alt+Left",
                                tip="Back to where you were before following a link (Alt+Left)",
                                icon="back")
        self.a_fwd = self._act("Forward", lambda: self.view and self.view.forward(), "Alt+Right",
                               tip="Forward (Alt+Right)", icon="forward")
        self.a_copy = self._act("&Copy", lambda: self.view and self.view.copy(), QKeySequence.Copy)
        self.a_selall = self._act("Select all on page", lambda: self.view and self.view.select_all_on_page(),
                                  QKeySequence.SelectAll)
        self.a_find = self._act("&Find…", self._focus_find, QKeySequence.Find)
        self.a_author = self._act("Author name…", self._set_author)
        self.a_zin = self._act("Zoom &in", lambda: self.view and self.view.set_zoom(self.view.zoom * 1.2),
                               QKeySequence.ZoomIn, icon="zoomin")
        self.a_zout = self._act("Zoom &out", lambda: self.view and self.view.set_zoom(self.view.zoom / 1.2),
                                QKeySequence.ZoomOut, icon="zoomout")
        self.a_fitw = self._act("Fit &width", lambda: self.view and self.view.fit_width(), "Ctrl+2")
        self.a_fitp = self._act("Fit &page", lambda: self.view and self.view.fit_page(), "Ctrl+1")
        self.a_actual = self._act("Actual size", lambda: self.view and self.view.set_zoom(96 / 72), "Ctrl+0")
        self.a_rot_r = self._act("Rotate page right", lambda: self._rotate(90), "Ctrl+R")
        self.a_rot_l = self._act("Rotate page left", lambda: self._rotate(-90), "Ctrl+Shift+R")
        self.a_del_page = self._act("Delete page(s)", self._delete_pages)
        self.a_ins_blank = self._act("Insert blank page after", self._insert_blank)
        self.a_ins_pdf = self._act("Insert pages from PDF after…", self._insert_pdf)
        self.a_pg_up = self._act("Move page up", lambda: self._move_page(-1))
        self.a_pg_down = self._act("Move page down", lambda: self._move_page(1))
        self.a_next = self._act("Next page", lambda: self.view and self.view.goto_page(self.view.current_page() + 1),
                                "PgDown")
        self.a_prev = self._act("Previous page", lambda: self.view and self.view.goto_page(self.view.current_page() - 1),
                                "PgUp")
        self.addAction(self.a_next)
        self.addAction(self.a_prev)
        for a in (self.a_next, self.a_prev):
            a.setShortcutContext(Qt.WindowShortcut)

        self.tool_group = QActionGroup(self)
        self.tool_actions = {}
        for name, (label, key, tip) in TOOLS.items():
            a = QAction(tool_icon(name), label, self)
            a.setCheckable(True)
            a.setToolTip(f"{tip}  ({key})")
            if key and key != "Space":
                a.setShortcut(QKeySequence(key))
            a.triggered.connect(lambda _=False, n=name: self._set_tool(n))
            self.tool_group.addAction(a)
            self.tool_actions[name] = a

        self.doc_actions = [self.a_print, self.a_preview, self.a_ocr, self.a_save, self.a_save_as, self.a_append, self.a_flatten, self.a_close,
                            self.a_copy, self.a_selall, self.a_find, self.a_zin, self.a_zout,
                            self.a_fitw, self.a_fitp, self.a_actual, self.a_rot_r, self.a_rot_l,
                            self.a_del_page, self.a_ins_blank, self.a_ins_pdf, self.a_pg_up,
                            self.a_pg_down] + list(self.tool_actions.values())

    def _build_menus(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        f.addAction(self.a_open)
        self.recent_menu = f.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        f.addAction(self.a_combine)
        f.addSeparator()
        for a in (self.a_save, self.a_save_as):
            f.addAction(a)
        f.addSeparator()
        f.addAction(self.a_print)
        f.addAction(self.a_preview)
        f.addSeparator()
        f.addAction(self.a_append)
        f.addAction(self.a_flatten)
        f.addSeparator()
        f.addAction(self.a_close)
        f.addAction(self.a_quit)

        e = mb.addMenu("&Edit")
        for a in (self.a_undo, self.a_redo):
            e.addAction(a)
        e.addSeparator()
        for a in (self.a_copy, self.a_selall, self.a_find):
            e.addAction(a)
        e.addSeparator()
        e.addAction(self.a_author)

        v = mb.addMenu("&View")
        for a in (self.a_zin, self.a_zout, self.a_fitw, self.a_fitp, self.a_actual):
            v.addAction(a)
        v.addSeparator()
        v.addAction(self.a_back)
        v.addAction(self.a_fwd)
        v.addSeparator()
        v.addAction(self.nav_dock.toggleViewAction())
        v.addAction(self.comments_dock.toggleViewAction())

        t = mb.addMenu("&Tools")
        for name, a in self.tool_actions.items():
            t.addAction(a)
            if name in ("hand", "strikeout", "textbox", "eraser"):
                t.addSeparator()
        t.addSeparator()
        t.addAction(self.a_ocr)

        p = mb.addMenu("&Pages")
        for a in (self.a_rot_r, self.a_rot_l, None, self.a_ins_blank, self.a_ins_pdf, self.a_del_page,
                  None, self.a_pg_up, self.a_pg_down):
            p.addSeparator() if a is None else p.addAction(a)

        h = mb.addMenu("&Help")
        h.addAction(self._act("Keyboard && tools…", self._help))

    def _build_toolbars(self):
        tb = QToolBar("File")
        tb.setObjectName("filetb")
        tb.setIconSize(QSize(20, 20))
        for a in (self.a_open, self.a_save, self.a_print, None, self.a_undo, self.a_redo, None,
                  self.a_back, self.a_fwd, None, self.a_zout):
            tb.addSeparator() if a is None else tb.addAction(a)
        self.zoom_box = QSpinBox()
        self.zoom_box.setRange(25, 800)
        self.zoom_box.setSuffix(" %")
        self.zoom_box.setSingleStep(10)
        self.zoom_box.setKeyboardTracking(False)
        self.zoom_box.valueChanged.connect(lambda v: self.view and self.view.set_zoom(v / 100))
        tb.addWidget(self.zoom_box)
        tb.addAction(self.a_zin)
        tb.addSeparator()
        self.page_box = QSpinBox()
        self.page_box.setMinimum(1)
        self.page_box.setKeyboardTracking(False)
        self.page_box.valueChanged.connect(lambda v: self.view and self.view.current_page() != v - 1
                                           and self.view.goto_page(v - 1))
        tb.addWidget(QLabel(" Page "))
        tb.addWidget(self.page_box)
        self.page_total = QLabel(" / 0 ")
        tb.addWidget(self.page_total)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.find_box = QLineEdit()
        self.find_box.setPlaceholderText("Find in document  (Enter = next)")
        self.find_box.setClearButtonEnabled(True)
        self.find_box.setMaximumWidth(260)
        self.find_box.returnPressed.connect(self._find)
        self.find_box.textChanged.connect(lambda _: setattr(self, "_find_dirty", True))
        tb.addWidget(self.find_box)
        self.addToolBar(Qt.TopToolBarArea, tb)
        self.addToolBarBreak()

        tt = QToolBar("Tools")
        tt.setObjectName("tooltb")
        tt.setIconSize(QSize(22, 22))
        tt.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        for name, a in self.tool_actions.items():
            tt.addAction(a)
            if name in ("hand", "strikeout", "textbox", "eraser"):
                tt.addSeparator()
        tt.addSeparator()
        self.color_btn = QToolButton()
        self.color_btn.setToolTip("Color for the current tool")
        self.color_btn.clicked.connect(self._pick_color)
        self.color_btn.setText("Color")
        self.color_btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tt.addWidget(self.color_btn)
        self.width_label = QLabel(" Width ")
        self.width_label_act = tt.addWidget(self.width_label)
        self.width_box = QDoubleSpinBox()
        self.width_box.setRange(0.25, 72)
        self.width_box.setSingleStep(0.5)
        self.width_box.setDecimals(2)
        self.width_box.valueChanged.connect(lambda v: self.tools.set_width(v))
        self.width_act = tt.addWidget(self.width_box)
        self.addToolBar(Qt.TopToolBarArea, tt)
        self._find_dirty = True

    # ------------------------------------------------------------- tools
    def _set_tool(self, name):
        self.tools.tool = name
        self.tool_actions[name].setChecked(True)
        has_color = name in ("highlight", "underline", "strikeout", "note", "textbox", "pen",
                             "marker", "line", "arrow", "rect", "ellipse")
        self.color_btn.setEnabled(has_color)
        self._update_color_icon()
        sz = SIZE_TOOLS.get(name)
        self.width_label_act.setVisible(bool(sz))
        self.width_act.setVisible(bool(sz))
        if sz:
            self.width_label.setText(f" {sz} ")
            self.width_box.blockSignals(True)
            self.width_box.setValue(self.tools.width(name))
            self.width_box.blockSignals(False)
        if self.view:
            self.view.set_cursor_for_tool()
            if name != "select":
                self.view.set_selected_annot(None)
            # a text selection + markup tool = mark it right away
            if name in ("highlight", "underline", "strikeout") and self.view.sel_chars:
                self.view.mark_selection(name)
        self.status_label.setText(TOOLS[name][2])

    def _update_color_icon(self):
        pm = QPixmap(22, 22)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(self.tools.color())
        p.setPen(QColor(80, 80, 80))
        p.drawRoundedRect(2, 2, 18, 18, 4, 4)
        p.end()
        self.color_btn.setIcon(QIcon(pm))

    def _pick_color(self):
        c = QColorDialog.getColor(self.tools.color(), self, "Color")
        if c.isValid():
            self.tools.set_color(c)
            self._update_color_icon()

    def _set_author(self):
        name, ok = QInputDialog.getText(self, "Author", "Name shown on your comments:",
                                        text=self.tools.author)
        if ok and name.strip():
            self.tools.author = name.strip()
            self.settings.setValue("author", self.tools.author)

    # -------------------------------------------------------------- docs
    def open_dialog(self):
        start = self.settings.value("lastdir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", start, "PDF files (*.pdf)")
        if path:
            self.open(path)

    def open(self, path, data=None, untitled=False):
        if not self._maybe_save():
            return
        try:
            doc = PdfDoc(path, data=data, untitled=untitled)
        except Exception as e:
            QMessageBox.critical(self, APP, f"Could not open {os.path.basename(path)}:\n{e}")
            return
        self._close_view()
        self.doc = doc
        self.view = DocView(doc, self.tools)
        self.stack.addWidget(self.view)
        self.stack.setCurrentWidget(self.view)
        self.view.pageChanged.connect(self._on_page)
        self.view.status.connect(self._flash)
        self.view.latexRequested.connect(self._latex)
        self.view.editTextRequested.connect(self._edit_text)
        self.view.linkActivated.connect(self._open_link)
        self.view.historyChanged.connect(self._update_history)
        doc.changed.connect(self._on_changed)
        self.thumbs.set_doc(doc)
        self.toc.set_doc(doc)
        self.side_tabs.setCurrentIndex(1 if not self.toc.is_empty() and False else 0)
        self.comments.set_doc(doc)
        self.settings.setValue("lastdir", os.path.dirname(path))
        if not untitled:
            self._add_recent(path)
        self._update_title()
        self._update_enabled()
        self.view.set_cursor_for_tool()
        self.page_box.setMaximum(doc.page_count)
        self.page_total.setText(f" / {doc.page_count} ")
        QTimer.singleShot(0, self._initial_zoom)
        self.view.setFocus()

    def _initial_zoom(self):
        if self.view:
            self.view.fit_width()
            if self.view.zoom > 2.2:
                self.view.set_zoom(2.2)
            self.view.goto_page(0)
            self._on_page(0)
        QTimer.singleShot(300, self._check_scanned)

    # ------------------------------------------------------------- OCR
    def _scan_pages(self):
        from .ocr import page_needs_ocr
        return [p for p in range(self.doc.page_count) if page_needs_ocr(self.doc.page(p))]

    def _check_scanned(self):
        if not self.doc:
            return
        from .ocr import page_needs_ocr
        sample = range(min(self.doc.page_count, 6))
        scans = sum(1 for p in sample if page_needs_ocr(self.doc.page(p)))
        if scans and scans >= len(sample) / 2:
            self.scan_label.setText("<b>This PDF looks like a scan</b>: its text can't be selected or "
                                    "copied. Recognize the text to make it selectable (offline).")
            self.scan_bar.show()
        else:
            self.scan_bar.hide()

    def ocr_dialog(self):
        if not self.doc:
            return
        from PySide6.QtWidgets import QInputDialog
        cur = self.view.current_page()
        scans = self._scan_pages()
        items = [f"This page ({cur + 1})",
                 f"All scanned pages ({len(scans)} without text)",
                 f"All pages ({self.doc.page_count})"]
        choice, ok = QInputDialog.getItem(self, "Recognize text (OCR)",
                                          "Add a selectable text layer to:", items,
                                          1 if scans else 0, False)
        if not ok:
            return
        pages = [cur] if choice == items[0] else scans if choice == items[1] else \
            list(range(self.doc.page_count))
        if not pages:
            QMessageBox.information(self, APP, "Every page already has selectable text.")
            return
        self.ocr_pages(pages)

    def ocr_pages(self, pages):
        from PySide6.QtWidgets import QProgressDialog
        from .ocr import OcrEngine, render_for_ocr
        if not self.doc or not pages or self._ocr is not None:
            return
        self.scan_bar.hide()
        if getattr(self, "_ocr_engine", None) is None:
            self._ocr_engine = OcrEngine(self)
        eng = self._ocr_engine
        prog = QProgressDialog("Starting the text reader…", "Cancel", 0, len(pages), self)
        prog.setWindowTitle("Recognize text")
        prog.setMinimumDuration(0)
        prog.setAutoReset(False)
        prog.setAutoClose(False)
        prog.setValue(0)
        st = {"todo": list(pages), "done": 0, "words": 0, "pages": len(pages), "cancel": False}
        doc = self.doc

        def next_page():
            if st["cancel"] or not st["todo"] or self.doc is not doc:
                finish()
                return
            pno = st["todo"].pop(0)
            prog.setLabelText(f"Reading page {pno + 1}  ({st['done'] + 1} of {st['pages']})…")
            img, z = render_for_ocr(doc.page(pno))
            eng.request(pno, img, z)

        def page_done(pno, words, zoom):
            from .ocr import add_text_layer
            if self.doc is doc and not st["cancel"] and pno >= 0:
                with doc.op("recognize text", [pno]):
                    st["words"] += add_text_layer(doc.page(pno), words, zoom)
                st["done"] += 1
                prog.setValue(st["done"])
            next_page()

        def failed(msg):
            st["cancel"] = True
            finish()
            low = " Close some programs to free memory, then try again." if "memory" in msg.lower() else ""
            QMessageBox.warning(self, APP, f"Text recognition stopped: {msg}{low}")

        def cancel():
            if self._ocr is not None:
                st["cancel"] = True
                eng.stop()        # stop the current page right away
                finish()

        def finish():
            if self._ocr is None:
                return
            self._ocr = None
            eng.pageDone.disconnect(page_done)
            eng.failed.disconnect(failed)
            prog.canceled.disconnect(cancel)
            prog.close()
            n = st["done"]
            if n:
                self._flash(f"Recognized text on {n} page{'s' if n != 1 else ''} "
                            f"({st['words']} words). It is now selectable and searchable; "
                            "save to keep it.")

        eng.pageDone.connect(page_done)
        eng.failed.connect(failed)
        prog.canceled.connect(cancel)
        self._ocr = (None, eng, None, prog, st)
        next_page()

    def _close_view(self):
        self.scan_bar.hide()
        if self._ocr is not None:
            self._ocr[4]["cancel"] = True
            self._ocr[1].stop()
            self._ocr[3].close()
            self._ocr = None
        if self.view:
            self.stack.removeWidget(self.view)
            self.view.deleteLater()
            self.view = None
        if self.doc:
            try:
                self.doc.doc.close()
            except Exception:
                pass
        self.doc = None
        self.thumbs.set_doc(None)
        self.toc.set_doc(None)
        self.comments.set_doc(None)

    def close_doc(self):
        if self._maybe_save():
            self._close_view()
            self.stack.setCurrentWidget(self.welcome)
            self._update_title()
            self._update_enabled()

    def save(self):
        if not self.doc:
            return False
        if self.doc.untitled:          # e.g. a combined PDF: ask where to save it
            return self.save_as()
        try:
            self.doc.save()
        except Exception as e:
            QMessageBox.critical(self, APP, f"Could not save:\n{e}\n\nTry Save As….")
            return False
        self._flash("Saved")
        self._update_title()
        return True

    def print_doc(self):
        if not self.doc:
            return
        from .printing import print_dialog
        n = print_dialog(self.doc, self.view.current_page(), self)
        if n:
            self._flash(f"Sent {n} page{'s' if n != 1 else ''} to the printer")

    def print_preview(self):
        if self.doc:
            from .printing import print_preview
            print_preview(self.doc, self)

    def save_as(self):
        if not self.doc:
            return False
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF as", self.doc.path, "PDF files (*.pdf)")
        if not path:
            return False
        try:
            self.doc.save(path)
        except Exception as e:
            QMessageBox.critical(self, APP, f"Could not save:\n{e}")
            return False
        self._add_recent(path)
        self._update_title()
        return True

    def _maybe_save(self):
        if not self.doc or not self.doc.dirty:
            return True
        r = QMessageBox.question(self, APP, f"Save changes to {os.path.basename(self.doc.path)}?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def closeEvent(self, e):
        if not self._maybe_save():
            e.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("state", self.saveState())
        self.latex.stop()
        if getattr(self, "_ocr_engine", None) is not None:
            self._ocr_engine.stop()
        e.accept()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(".pdf")
                                         for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        pdfs = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile().lower().endswith(".pdf")]
        if len(pdfs) == 1:
            self.open(pdfs[0])
        elif len(pdfs) > 1:            # several PDFs: offer to combine them
            self.combine_pdfs(pdfs, include_current=False)

    # ---------------------------------------------------------- combine
    def combine_pdfs(self, files=(), include_current=True):
        from .combine import CombineDialog, Source, combine
        current = None
        if include_current and self.doc:
            # the open document as it is now, including your annotations
            current = Source(os.path.basename(self.doc.path), data=self.doc.doc.tobytes())
        start = os.path.dirname(self.doc.path) if self.doc else self.settings.value("lastdir", "")
        dlg = CombineDialog(self, current=current, files=files, start_dir=start)
        if dlg.exec() != QDialog.Accepted:
            return
        srcs = dlg.sources()
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            data = combine(srcs, bookmarks=dlg.bookmarks.isChecked())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP, f"Could not combine the PDFs:\n{e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        first = next((sr.path for sr in srcs if sr.path), self.doc.path if self.doc else "")
        folder = os.path.dirname(first) if first else os.path.expanduser("~")
        self.open(os.path.join(folder, "Combined.pdf"), data=data, untitled=True)
        if self.doc and self.doc.untitled:
            self.nav_dock.show()
            if not self.toc.is_empty():
                self.side_tabs.setCurrentWidget(self.toc)
            self._flash(f"Combined {len(srcs)} PDFs into {self.doc.page_count} pages. "
                        "Save it with Ctrl+S.")

    def _add_recent(self, path):
        rec = [p for p in (self.settings.value("recent") or []) if p != path]
        rec.insert(0, path)
        self.settings.setValue("recent", rec[:10])

    def _fill_recent(self):
        self.recent_menu.clear()
        for p in self.settings.value("recent") or []:
            if os.path.exists(p):
                self.recent_menu.addAction(os.path.basename(p), lambda p=p: self.open(p)).setToolTip(p)

    # ------------------------------------------------------------ status
    def _on_changed(self, pages):
        self.thumbs.invalidate(pages)
        if pages is None:
            self.page_box.setMaximum(self.doc.page_count)
            self.page_total.setText(f" / {self.doc.page_count} ")
            self.thumbs.rebuild()
        self.comments.refresh_later()
        self._find_dirty = True
        self._update_title()
        self._update_enabled()

    def _on_page(self, pno):
        self.thumbs.set_current(pno)
        self.page_box.blockSignals(True)
        self.page_box.setValue(pno + 1)
        self.page_box.blockSignals(False)
        if self.view:
            self.zoom_box.blockSignals(True)
            self.zoom_box.setValue(round(self.view.zoom * 100))
            self.zoom_box.blockSignals(False)

    def _flash(self, msg):
        self.statusBar().showMessage(msg, 4000)
        if self.view:
            self.zoom_box.blockSignals(True)
            self.zoom_box.setValue(round(self.view.zoom * 100))
            self.zoom_box.blockSignals(False)

    def _update_title(self):
        if self.doc:
            star = "• " if self.doc.dirty else ""
            new = " (not saved yet)" if getattr(self.doc, "untitled", False) else ""
            self.setWindowTitle(f"{star}{os.path.basename(self.doc.path)}{new} — {APP}")
        else:
            self.setWindowTitle(APP)

    def _update_enabled(self):
        on = self.doc is not None
        for a in self.doc_actions:
            a.setEnabled(on)
        self.a_undo.setEnabled(on and self.doc.can_undo())
        self.a_redo.setEnabled(on and self.doc.can_redo())
        self.find_box.setEnabled(on)
        self._update_history()

    def _update_history(self):
        v = self.view
        self.a_back.setEnabled(bool(v and v.back_stack))
        self.a_fwd.setEnabled(bool(v and v.fwd_stack))

    def _open_link(self, t):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from . import links as L
        if t.kind == "web":
            url = QUrl(t.url)
            if url.scheme().lower() not in ("http", "https", "mailto"):
                if QMessageBox.question(self, APP, f"Open this link?\n\n{t.url}") != QMessageBox.Yes:
                    return
            QDesktopServices.openUrl(url)
            self._flash(f"Opened {t.url}")
        elif t.kind == "file":
            if not os.path.exists(t.path):
                QMessageBox.information(self, APP, f"The linked file was not found:\n{t.path}")
                return
            if t.path.lower().endswith(".pdf"):
                if QMessageBox.question(self, APP, f"Open the linked PDF?\n\n{t.path}") == QMessageBox.Yes:
                    self.open(t.path)
                    if self.view and t.page > 0:
                        QTimer.singleShot(50, lambda: self.view.goto_page(t.page))
            elif L.is_safe_file(t.path):
                if QMessageBox.question(self, APP, f"Open the linked file?\n\n{t.path}") == QMessageBox.Yes:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(t.path))
            else:
                QMessageBox.warning(self, APP, "This link tries to run a program, which "
                                    f"was blocked for safety:\n{t.path}")

    # ------------------------------------------------------------ search
    def _focus_find(self):
        self.find_box.setFocus()
        self.find_box.selectAll()

    def _find(self):
        if not self.view:
            return
        q = self.find_box.text().strip()
        if not q:
            self.view.set_search([])
            return
        back = bool(QGuiApplication.keyboardModifiers() & Qt.ShiftModifier)
        if self._find_dirty or getattr(self, "_last_q", None) != q:
            self._last_q = q
            self._find_dirty = False
            hits = []
            ql = " ".join(q.lower().split())
            for pno in range(self.doc.page_count):
                pt = self.doc.text(pno)
                s, idx = [], []
                prev = None
                for c in pt.chars:
                    if prev is not None and c.line != prev.line and s and s[-1] != " ":
                        s.append(" ")
                        idx.append(None)
                    ch = " " if not c.c.strip() else c.c.lower()
                    if ch == " " and s and s[-1] == " ":
                        prev = c
                        continue
                    s.append(ch)
                    idx.append(c)
                    prev = c
                text = "".join(s)
                start = 0
                while True:
                    i = text.find(ql, start)
                    if i < 0:
                        break
                    chars = [c for c in idx[i:i + len(ql)] if c is not None]
                    rects = {}
                    for c in chars:
                        r = rects.get(c.line)
                        rects[c.line] = c.rect if r is None else r | c.rect
                    hits.append((pno, list(rects.values())))
                    start = i + 1
            # start from the current page
            self.view.set_search(hits)
            cur = self.view.current_page()
            first = next((k for k, h in enumerate(hits) if h[0] >= cur), 0)
            self.view.search_idx = first - 1
            if not hits:
                self._flash(f"“{q}” not found")
                return
        self.view.next_hit(-1 if back else 1)

    # ------------------------------------------------------------- pages
    def _target_pages(self):
        sel = self.thumbs.selected_pages() if self.thumbs.hasFocus() else []
        return sel or [self.view.current_page()]

    def _rotate(self, delta):
        if self.doc:
            E.rotate_pages(self.doc, self._target_pages(), delta)

    def _delete_pages(self):
        if not self.doc:
            return
        pages = self._target_pages()
        if len(pages) >= self.doc.page_count:
            QMessageBox.information(self, APP, "A PDF needs at least one page.")
            return
        names = ", ".join(str(p + 1) for p in pages)
        if QMessageBox.question(self, APP, f"Delete page {names}? (Undo can bring it back.)") \
                == QMessageBox.Yes:
            E.delete_pages(self.doc, pages)

    def _confirm_insert(self):
        if not self.doc.can_undo():
            return True
        return QMessageBox.question(
            self, APP, "Inserting pages clears the Undo history (a limit of the PDF engine). "
            "Continue?") == QMessageBox.Yes

    def _insert_blank(self):
        if self.doc and self._confirm_insert():
            E.insert_blank(self.doc, self._target_pages()[-1])

    def _insert_pdf(self):
        if not self.doc:
            return
        if not self._confirm_insert():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Insert pages from", os.path.dirname(self.doc.path),
                                              "PDF files (*.pdf)")
        if path:
            try:
                E.insert_pdf(self.doc, path, self._target_pages()[-1])
            except Exception as e:
                QMessageBox.critical(self, APP, f"Could not insert:\n{e}")

    def append_pdf(self):
        if not self.doc:
            return
        if not self._confirm_insert():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Append PDF", os.path.dirname(self.doc.path),
                                              "PDF files (*.pdf)")
        if path:
            try:
                E.insert_pdf(self.doc, path, self.doc.page_count - 1)
            except Exception as e:
                QMessageBox.critical(self, APP, f"Could not append:\n{e}")

    def _move_page(self, step):
        if self.doc:
            p = self._target_pages()[0]
            E.move_page(self.doc, p, p + step)
            self.view.goto_page(p + step)

    def _page_menu(self, pno, gpos):
        m = QMenu(self)
        m.addAction(self.a_rot_r)
        m.addAction(self.a_rot_l)
        m.addSeparator()
        m.addAction(self.a_ins_blank)
        m.addAction(self.a_ins_pdf)
        m.addAction(self.a_del_page)
        m.addSeparator()
        m.addAction(self.a_pg_up)
        m.addAction(self.a_pg_down)
        self.thumbs.setFocus()
        m.exec(gpos)

    def flatten(self):
        if not self.doc:
            return
        if QMessageBox.question(
                self, APP, "Burn all comments and drawings permanently into the pages?\n\n"
                "They will look the same everywhere but can no longer be edited "
                "(Undo still works until you close the file).") == QMessageBox.Yes:
            E.flatten(self.doc)

    # ------------------------------------------------------------ misc
    def _goto_annot(self, pno, xref):
        if not self.view:
            return
        r = A.annot_display_rect(self.doc, pno, xref)
        if r is not None:
            self.view.scroll_to_rect(pno, r)
        self._set_tool("select")
        self.view.set_selected_annot((pno, xref))

    def _latex(self, pno, rect):
        page = self.doc.page(pno)
        rect = pymupdf.Rect(rect)

        def render(z):
            # Without annotations, so your own markup doesn't confuse OCR.
            if page.rotation == 0:
                return page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False, annots=False,
                                       colorspace=pymupdf.csGRAY, clip=rect).tobytes("png")
            full = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False, annots=False,
                                   colorspace=pymupdf.csGRAY)
            r = pymupdf.IRect(rect * z) & pymupdf.IRect(0, 0, full.width, full.height)
            return pymupdf.Pixmap(full, r.width, r.height, r).tobytes("png")

        dlg = LatexDialog(self.latex, render, self.settings, self)
        dlg.exec()

    def _edit_text(self, pno, chars, p):
        try:
            E.edit_line(self.doc, pno, chars, self)
        except Exception as e:
            QMessageBox.warning(self, APP, str(e))

    def _help(self):
        rows = "".join(f"<tr><td><b>{v[0]}</b></td><td>{v[1]}</td><td>{v[2]}</td></tr>"
                       for v in TOOLS.values())
        QMessageBox.information(self, "Tools", f"""
<table cellspacing=6>{rows}</table>
<p><b>Ctrl+wheel</b> zoom · <b>Space</b>+drag or middle-drag pan · <b>Delete</b> removes the
selected annotation · <b>Double-click</b> an annotation to edit its comment ·
<b>Right-click</b> for more · <b>Shift+Enter</b> in Find goes backwards.</p>
<p><b>Links:</b> click with Select/Hand, or Ctrl+click with any tool. Web links open in your
browser. <b>Alt+Left / Alt+Right</b> (or the mouse side buttons) go back and forward.</p>
<p>Stylus: pressure changes pen width; the eraser end of the pen erases.</p>""")
