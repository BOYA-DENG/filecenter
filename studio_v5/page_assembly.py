import logging
import sys
import tempfile
import uuid
from io import BytesIO
from pathlib import Path

import pymupdf as pdf
from PySide6.QtCore import QEventLoop, QMimeData, QPointF, QProcess, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QDrag, QPainter, QPen
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QMessageBox, QProgressDialog, QPushButton, QSpinBox, QSplitter,
    QVBoxLayout, QWidget,
)

OFFICE = {
    ".doc": "Word", ".docx": "Word", ".xls": "Excel", ".xlsx": "Excel",
    ".csv": "Excel", ".ppt": "PowerPoint", ".pptx": "PowerPoint",
}
IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
TEXT = {".txt", ".md", ".bib", ".tex"}
SUPPORTED = set(OFFICE) | IMAGES | TEXT | {".pdf"}


def office_pdf(source, destination):
    from pywintypes import com_error
    from win32com.client import DispatchEx, GetActiveObject

    family = OFFICE[source.suffix.lower()]
    application = family + ".Application"
    existing_powerpoint = False
    if family == "PowerPoint":
        try:
            GetActiveObject(application)
            existing_powerpoint = True
        except com_error:
            pass
    app = DispatchEx(application)
    try:
        old_security = app.AutomationSecurity
        app.AutomationSecurity = 3
        try:
            if family == "Word":
                app.DisplayAlerts = 0
                doc = app.Documents.Open(str(source), ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False)
                try:
                    doc.ExportAsFixedFormat(str(destination), 17)
                finally:
                    doc.Close(False)
            elif family == "Excel":
                app.DisplayAlerts = False
                app.EnableEvents = False
                book = app.Workbooks.Open(str(source), UpdateLinks=0, ReadOnly=True, AddToMru=False)
                try:
                    book.ExportAsFixedFormat(0, str(destination))
                finally:
                    book.Close(False)
            else:
                slides = app.Presentations.Open(str(source), True, False, False)
                try:
                    slides.SaveAs(str(destination), 32)
                finally:
                    slides.Close()
        finally:
            app.AutomationSecurity = old_security
    finally:
        if not existing_powerpoint:
            app.Quit()


class PageView(QGraphicsView):
    def __init__(self, owner, target):
        super().__init__()
        self.owner = owner
        self.target = target
        self.origin = None
        self.highlight = None
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#e7ecf0"))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setAcceptDrops(target)
        self.viewport().setAcceptDrops(target)
        if not target:
            self.setToolTip("\u62d6\u52a8\u8fd9\u4e00\u9875\u5230\u5de6\u9875\u7684\u4e0a\u8fb9\u7f18\u6216\u4e0b\u8fb9\u7f18")

    def fit_page(self):
        area = self.sceneRect()
        if not area.isEmpty():
            self.fitInView(area, Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_page()

    def mousePressEvent(self, event):
        if not self.target and event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self.sceneRect().contains(self.mapToScene(pos)) and self.owner.right.document is not None:
                self.origin = pos
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.origin = None
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.position().toPoint() - self.origin).manhattanLength() >= QApplication.startDragDistance():
                self.origin = None
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(self.owner.mime_key, b"page")
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.CopyAction)
            return
        super().mouseMoveEvent(event)

    def edge(self, pos):
        page = self.mapFromScene(self.sceneRect()).boundingRect().intersected(self.viewport().rect())
        if page.isEmpty():
            page = self.viewport().rect()
        if not page.left() - 16 <= pos.x() <= page.right() + 16:
            return None
        band = max(24, page.height() // 5)
        if pos.y() <= page.top() + band:
            return False
        if pos.y() >= page.bottom() - band:
            return True
        return None

    def dragEnterEvent(self, event):
        if self.owner.can_copy() and event.mimeData().hasFormat(self.owner.mime_key):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.highlight = self.edge(event.position()) if event.mimeData().hasFormat(self.owner.mime_key) and self.owner.can_copy() else None
        self.viewport().update()
        if self.highlight is None:
            event.ignore()
        else:
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.highlight = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.highlight = None
        self.viewport().update()
        edge = self.edge(event.position())
        if edge is not None and self.owner.can_copy() and event.mimeData().hasFormat(self.owner.mime_key):
            event.acceptProposedAction()
            self.owner.copy_page(edge)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.highlight is None:
            return
        page = self.mapFromScene(self.sceneRect()).boundingRect().intersected(self.viewport().rect())
        if page.isEmpty():
            page = self.viewport().rect()
        y = page.bottom() - 2 if self.highlight else page.top() + 3
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor("#157bc6"), 5))
        painter.drawLine(page.left() + 4, y, page.right() - 4, y)


class PagePane(QWidget):
    def __init__(self, owner, target):
        super().__init__()
        self.owner = owner
        self.document = None
        self.canvas = None
        self.selected = -1
        self.owned = False
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.names = QComboBox()
        self.names.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        row.addWidget(self.names, 1)
        label = "\u6253\u5f00\u76ee\u6807" if target else "\u6253\u5f00\u6765\u6e90"
        row.addWidget(owner.button(label, lambda: owner.pick(self)))
        layout.addLayout(row)
        controls = QHBoxLayout()
        self.number = QSpinBox()
        self.number.setRange(1, 1)
        self.prev = owner.button("\u4e0a\u4e00\u9875", self.number.stepDown)
        self.next = owner.button("\u4e0b\u4e00\u9875", self.number.stepUp)
        for widget in (self.prev, self.number, self.next):
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        self.view = PageView(owner, target)
        layout.addWidget(self.view, 1)
        self.number.valueChanged.connect(self.render)

    @property
    def index(self):
        return self.number.value() - 1

    def load(self, document, canvas=None, owned=False, page=0):
        if self.owned:
            self.document.close()
        self.document = document
        self.canvas = canvas
        self.owned = owned
        with QSignalBlocker(self.number):
            count = document.page_count if document is not None else 0
            self.number.setEnabled(bool(count))
            self.number.setRange(1, max(1, count))
            self.number.setSuffix(f" / {count}")
            self.number.setValue(page + 1)
        self.render()

    def render(self):
        scene = self.view.scene()
        scene.clear()
        count = self.document.page_count if self.document is not None else 0
        self.prev.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < count)
        if count:
            page = self.document[self.index]
            scale = min(2, 2300 / max(page.rect.width, page.rect.height))
            pixmap = self.owner.picture(page, scale)
            scene.addPixmap(pixmap)
            scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        else:
            scene.setSceneRect(0, 0, 0, 0)
        self.view.fit_page()


class PageAssembly(QWidget):
    def __init__(self, app, canvas_type, panel_types, files, left, right, home, picture):
        super().__init__()
        self.app = app
        self.canvas_type = canvas_type
        self.text_type, self.sheet_type, self.picture_type = panel_types
        self.home = home
        self.picture = picture
        self.mime_key = "application/x-workbench-page-" + uuid.uuid4().hex
        self.sources = [None]
        self.targets = {}
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("\u62d6\u52a8\u53f3\u9875\u5230\u5de6\u9875\u4e0a\u8fb9\u7f18\u6216\u4e0b\u8fb9\u7f18\uff0c\u770b\u5230\u63d2\u5165\u7ebf\u540e\u677e\u624b\u3002"))
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        panes = []
        for title, is_left in (("\u7ec4\u9875\u6587\u6863", True), ("\u6765\u6e90\u6587\u6863", False)):
            frame = QWidget()
            column = QVBoxLayout(frame)
            column.addWidget(QLabel(title))
            pane = PagePane(self, is_left)
            column.addWidget(pane)
            panes.append(pane)
            split.addWidget(frame)
        self.left, self.right = panes
        split.setSizes([600, 600])
        layout.addWidget(split, 1)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(self.button("\u65b0\u5efa\u7a7a\u767d", self.new_blank))
        self.before = self.button("\u63d2\u5230\u9875\u524d", lambda: self.copy_page(False))
        self.after = self.button("\u63d2\u5230\u9875\u540e", lambda: self.copy_page(True))
        self.blank = self.button("\u63d2\u5165\u7a7a\u767d\u9875", self.blank_page)
        self.delete = self.button("\u5220\u9664\u5f53\u524d\u9875", self.delete_page)
        self.stage = self.button("\u6682\u5b58\u5f53\u524d", self.stage_current)
        self.revert = self.button("\u56de\u5230\u4e0a\u6b21\u6682\u5b58", self.revert_current)
        self.encrypt = self.button("PDF \u52a0\u5bc6\u53e6\u5b58", self.encrypt_current)
        for button in (self.before, self.after, self.blank, self.delete, self.stage, self.revert, self.encrypt):
            row.addWidget(button)
        row.addStretch()
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.left.names.addItem("\u7a7a\u767d\u6587\u6863")
        self.right.names.addItem("\u9009\u62e9\u6765\u6e90")
        for source in files:
            self.add(source)
        for pane in panes:
            pane.names.currentIndexChanged.connect(lambda i, p=pane: self.select(p, i))
        self.select(self.left, 0)
        self.select(self.right, 0)
        # PDFs are immediate. Office previews are loaded when selected, with visible progress.
        if left >= 0 and isinstance(files[left], canvas_type):
            self.left.names.setCurrentIndex(left + 1)
        if right >= 0 and isinstance(files[right], (canvas_type, self.picture_type)):
            self.right.names.setCurrentIndex(right + 1)

    @staticmethod
    def button(label, action):
        button = QPushButton(label)
        button.clicked.connect(lambda checked=False: action())
        return button

    def label(self, source):
        if isinstance(source, Path):
            return source.name
        return source.path.name if source.path else source.title

    def add(self, source):
        if source not in self.sources:
            self.sources.append(source)
            for pane in (self.left, self.right):
                pane.names.addItem(self.label(source))
                pane.names.setItemData(len(self.sources)-1, str(getattr(source, "path", None) or source), Qt.ItemDataRole.ToolTipRole)
        return self.sources.index(source)

    def pick(self, pane):
        patterns = " ".join("*" + ext for ext in sorted(SUPPORTED))
        filename, _ = QFileDialog.getOpenFileName(self, "\u9009\u62e9\u6587\u6863", "", f"\u53ef\u5206\u9875\u6587\u6863 ({patterns})")
        if filename:
            path = Path(filename).resolve()
            opened = next((doc for doc in self.sources if getattr(doc, "path", None) == path or getattr(doc, "original_path", None) == path), path)
            pane.names.setCurrentIndex(self.add(opened))

    def select(self, pane, index):
        if index < 0:
            return
        source = self.sources[index]
        try:
            if source is None:
                pane.load(None)
            elif pane is self.left and source in self.targets:
                self.show_canvas(pane, self.targets[source])
            elif isinstance(source, self.canvas_type):
                if not source.locked:
                    source.commit()
                self.show_canvas(pane, source)
            elif pane is self.left and isinstance(source, Path) and source.suffix.lower() == ".pdf":
                self.app.open_pdf(source)
                self.show_canvas(pane, self.app.active())
            else:
                pane.load(self.preview(source), owned=True)
        except Exception as exc:
            self.alert(exc)
            with QSignalBlocker(pane.names):
                pane.names.setCurrentIndex(max(0, pane.selected))
            return
        pane.selected = index
        self.note.setText("")
        self.refresh()

    def show_canvas(self, pane, canvas, page=None):
        pane.load(canvas.doc, canvas, page=canvas.index if page is None else page)

    def preview(self, source):
        with tempfile.TemporaryDirectory(prefix="page-preview-") as directory:
            directory = Path(directory)
            destination = directory / "preview.pdf"
            if isinstance(source, self.picture_type):
                memory = BytesIO()
                source.im.save(memory, format="PNG")
                with pdf.open(stream=memory.getvalue(), filetype="png") as image:
                    return pdf.open(stream=image.convert_to_pdf(), filetype="pdf")
            ext = source.suffix.lower() if isinstance(source, Path) else source.ext
            if ext in TEXT:
                from PySide6.QtGui import QTextDocument
                printer = QPrinter()
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(str(destination))
                if isinstance(source, Path):
                    text = QTextDocument()
                    if ext == ".md":
                        text.setMarkdown(source.read_text(encoding="utf-8-sig"))
                    else:
                        text.setPlainText(source.read_text(encoding="utf-8-sig"))
                else:
                    text = source.editor.document()
                text.print_(printer)
            elif ext in IMAGES:
                from PIL import Image, ImageOps
                memory = BytesIO()
                with Image.open(source) as image:
                    ImageOps.exif_transpose(image).save(memory, format="PNG")
                with pdf.open(stream=memory.getvalue(), filetype="png") as image:
                    return pdf.open(stream=image.convert_to_pdf(), filetype="pdf")
            elif ext in OFFICE:
                if not isinstance(source, Path):
                    path = directory / ("source" + ext)
                    source.write(path)
                    source = path
                self.export_office(source, destination)
            elif ext == ".pdf":
                destination = source
            else:
                raise ValueError("\u6587\u4ef6\u683c\u5f0f\u4e0d\u652f\u6301\u5206\u9875\u3002")
            document = pdf.open(stream=destination.read_bytes(), filetype="pdf")
            if document.is_encrypted or not document.page_count:
                document.close()
                raise ValueError("\u6587\u4ef6\u6ca1\u6709\u53ef\u7528\u9875\u9762\uff0c\u6216\u8bbe\u7f6e\u4e86\u5bc6\u7801\u3002")
            return document

    def export_office(self, source, destination):
        dialog = QProgressDialog("\u6b63\u5728\u6309 Office \u6253\u5370\u7248\u5f0f\u751f\u6210\u9884\u89c8\u2026", "", 0, 0, self)
        dialog.setCancelButton(None)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        dialog.setMinimumDuration(0)
        process = QProcess(dialog)
        loop = QEventLoop()
        process.finished.connect(loop.quit)
        process.errorOccurred.connect(loop.quit)
        dialog.show()
        process.start(sys.executable, ["-B", "-X", "utf8", __file__, str(source), str(destination)])
        if process.state() != QProcess.ProcessState.NotRunning:
            loop.exec()
        error = bytes(process.readAllStandardError()).decode("utf-8", "replace").strip()
        dialog.close()
        dialog.deleteLater()
        if process.exitCode() or not destination.is_file():
            raise RuntimeError("\u65e0\u6cd5\u751f\u6210 Office \u9884\u89c8\u3002" + (("\n" + error.splitlines()[-1]) if error else ""))

    def new_blank(self):
        with QSignalBlocker(self.left.names):
            self.left.names.setCurrentIndex(0)
        self.select(self.left, 0)

    def target(self):
        if self.left.canvas is not None:
            return self.left.canvas
        source = self.sources[self.left.selected]
        name = (Path(self.label(source)).stem if source is not None else "\u7a7a\u767d\u6587\u6863") + "_\u7ec4\u9875.pdf"
        path = self.home / "assembly" / uuid.uuid4().hex / name
        with tempfile.TemporaryDirectory(prefix="assembly-start-") as directory:
            initial = Path(directory) / "initial.pdf"
            with pdf.open() as doc:
                if self.left.document is not None:
                    doc.insert_pdf(self.left.document)
                else:
                    doc.new_page()
                doc.save(initial)
            canvas = self.canvas_type(self.app, path, initial)
        self.app.tabs.setCurrentIndex(self.app.tabs.addTab(canvas, name))
        if source is not None:
            self.targets[source] = canvas
        else:
            idx = self.add(canvas)
            with QSignalBlocker(self.left.names):
                self.left.names.setCurrentIndex(idx)
            self.left.selected = idx
        self.show_canvas(self.left, canvas)
        return canvas

    def editable(self):
        return self.left.canvas is None or not self.left.canvas.locked

    def can_copy(self):
        return self.right.document is not None and self.editable()

    def refresh(self):
        for button in (self.before, self.after):
            button.setEnabled(self.can_copy())
        self.blank.setEnabled(self.editable())
        self.delete.setEnabled(self.editable() and self.left.document is not None)
        canvas = self.left.canvas
        self.stage.setEnabled(canvas is not None and self.editable() and canvas.dirty())
        self.encrypt.setEnabled(canvas is not None and self.editable())
        self.revert.setEnabled(canvas is not None and canvas.assembly_pending and canvas.dirty())

    def update_document(self, canvas):
        page = canvas.index
        if self.right.canvas is canvas:
            self.show_canvas(self.right, canvas, self.right.index)
        self.show_canvas(self.left, canvas, page)
        self.app.tabs.setTabText(self.app.tabs.indexOf(canvas), ("* " if canvas.dirty() else "") + canvas.path.name)
        self.refresh()

    def copy_page(self, after):
        if not self.can_copy():
            return
        try:
            index = self.left.index + int(after)
            with pdf.open() as clip:
                clip.insert_pdf(self.right.document, from_page=self.right.index, to_page=self.right.index)
                empty = self.left.document is None
                canvas = self.target()
                position = 0 if empty else index
                def change(doc):
                    doc.insert_pdf(clip, start_at=position)
                    if empty:
                        doc.delete_page(1)
                    return position
                canvas.assemble_pages(change)
            self.update_document(canvas)
            self.note.setText(f"\u5df2\u63d2\u5165\u7b2c {canvas.index + 1} \u9875")
        except Exception as exc:
            self.alert(exc)

    def blank_page(self):
        try:
            index = self.left.index
            blank_target = self.left.document is None
            canvas = self.target()
            if not blank_target:
                def change(doc):
                    size = doc[index].rect
                    doc.new_page(pno=index+1, width=size.width, height=size.height)
                    return index + 1
                canvas.assemble_pages(change)
            self.update_document(canvas)
            self.note.setText("\u5df2\u63d2\u5165\u7a7a\u767d\u9875")
        except Exception as exc:
            self.alert(exc)

    def delete_page(self):
        index = self.left.index
        note = f"\u5220\u9664\u7b2c {index + 1} \u9875\uff1f"
        if self.left.document.page_count == 1:
            note += "\n\u5220\u9664\u540e\u5c06\u4fdd\u7559\u4e00\u5f20\u7a7a\u767d\u9875\u3002"
        if QMessageBox.question(self, "\u5220\u9664\u5f53\u524d\u9875", note,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        try:
            canvas = self.target()
            def change(doc):
                if doc.page_count == 1:
                    size = doc[0].rect
                    doc.new_page(width=size.width, height=size.height)
                doc.delete_page(index)
                return min(index, doc.page_count - 1)
            canvas.assemble_pages(change)
            self.update_document(canvas)
            self.note.setText("\u5df2\u5220\u9664\u5f53\u524d\u9875")
        except Exception as exc:
            self.alert(exc)

    def encrypt_current(self):
        try:
            self.app.encrypt_pdf_copy(self.left.canvas, self.window())
        except Exception as exc:
            self.alert(exc)

    def stage_current(self):
        try:
            self.app.stage(self.left.canvas)
            self.refresh()
            self.note.setText("\u5df2\u6682\u5b58\u5f53\u524d\u6587\u6863\uff0c\u53ef\u5728\u5de5\u4f5c\u53f0\u603b\u4fdd\u5b58\u5230\u684c\u9762\u3002")
        except Exception as exc:
            self.alert(exc)

    def revert_current(self):
        canvas = self.left.canvas
        if not canvas.assembly_pending:
            return
        if QMessageBox.question(self, "\u56de\u6eaf\u7ec4\u9875",
                                "\u653e\u5f03\u4e0a\u6b21\u6682\u5b58\u540e\u7684\u7ec4\u9875\u4fee\u6539\uff1f\u5982\u679c\u5c1a\u672a\u6682\u5b58\uff0c\u5c06\u56de\u5230\u5f00\u59cb\u7ec4\u9875\u65f6\u3002",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        try:
            canvas.restore(canvas.saved if canvas.saved >= 0 else 0)
            self.update_document(canvas)
            self.note.setText("\u5df2\u56de\u5230\u6682\u5b58\u8282\u70b9")
        except Exception as exc:
            self.alert(exc)

    def alert(self, exc):
        logging.exception("Page assembly")
        QMessageBox.warning(self, "\u7ec4\u9875\u672a\u5b8c\u6210", str(exc))

    def close_previews(self):
        for pane in (self.left, self.right):
            if pane.owned:
                pane.document.close()
                pane.owned = False


if __name__ == "__main__":
    office_pdf(Path(sys.argv[1]), Path(sys.argv[2]))
