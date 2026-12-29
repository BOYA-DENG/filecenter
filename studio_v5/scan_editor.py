from pathlib import Path
import tempfile

import pymupdf as pdf
from PySide6.QtCore import QRectF, Qt, QSignalBlocker, QStandardPaths
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QInputDialog, QLabel, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from pdftools import parse_page_spec
from scan_ocr import build_page_layers, recognize


def button(label, action):
    widget=QPushButton(label)
    widget.clicked.connect(lambda checked=False:action())
    return widget


class PagePreview(QGraphicsView):
    def __init__(self, picture, pick=None):
        super().__init__()
        self.picture=picture
        self.pick=pick
        self.zoom=1
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#526274"))
        self.setMinimumWidth(370)

    def show_page(self,page,overlays=()):
        self.scene().clear()
        raster=self.picture(page,min(2,2200/max(page.rect.width,page.rect.height)))
        item=self.scene().addPixmap(raster)
        item.setScale(page.rect.width/raster.width())
        self.scene().setSceneRect(QRectF(0,0,page.rect.width,page.rect.height))
        self.boxes=[]
        for region in overlays:
            rect=region.rect(page)
            item=self.scene().addRect(QRectF(rect.x0,rect.y0,rect.width,rect.height),
                                      QPen(QColor("#127ea1"),0),QColor(46,151,193,35))
            self.boxes.append(item)
        self.fit_page()

    def mark(self,index):
        for i,item in enumerate(self.boxes):
            item.setPen(QPen(QColor("#d24d24" if i==index else "#127ea1"),0.8 if i==index else 0))
            item.setBrush(QColor(243,105,50,62) if i==index else QColor(46,151,193,35))

    def fit_page(self):
        box=self.sceneRect()
        if not box.isEmpty():
            self.fitInView(box,Qt.KeepAspectRatio)
            self.scale(self.zoom,self.zoom)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit_page()

    def wheelEvent(self,event):
        if event.modifiers() & Qt.ControlModifier:
            self.zoom=max(1,min(4,self.zoom*(1.2 if event.angleDelta().y()>0 else 1/1.2)))
            self.fit_page()
            return
        super().wheelEvent(event)

    def mousePressEvent(self,event):
        if self.pick is not None and event.button()==Qt.LeftButton:
            point=self.mapToScene(event.position().toPoint())
            matches=[(i,item.rect().width()*item.rect().height()) for i,item in enumerate(self.boxes)
                     if item.rect().contains(point)]
            if matches:
                self.pick(min(matches,key=lambda value:value[1])[0])
                event.accept()
                return
        super().mousePressEvent(event)


class CorrectionDialog(QDialog):
    def __init__(self, app, document, regions, source_path, image_size, picture):
        super().__init__(app)
        self.app=app
        self.document=document
        self.regions=regions
        self.source_path=source_path
        self.image_size=image_size
        self.picture=picture
        self.page_regions=[]
        self.setWindowTitle("\u626b\u63cf\u6587\u5b57\u6821\u5bf9")
        self.resize(1200,850)
        vertical=QVBoxLayout(self)
        legend=QLabel("\u70b9\u9875\u9762\u6846\u6216\u53f3\u4fa7\u5217\u8868\u6821\u5bf9\u5370\u5237\u6587\u5b57\u3002"
                     "\u4fdd\u7559\u624b\u5199\u7b7e\u540d\u3001\u5370\u7ae0\u3001LOGO \u548c\u590d\u6742\u80cc\u666f\u3002"
                     "\u53ef\u89c1\u56de\u586b\u7684\u906e\u76d6\u4e0d\u7b49\u4e8e\u8131\u654f\u3002")
        legend.setWordWrap(True)
        vertical.addWidget(legend)
        self.pages=QComboBox()
        self.indices=sorted(set(region.page for region in regions))
        self.pages.addItems([f"\u7b2c {index+1} \u9875" for index in self.indices])
        vertical.addWidget(self.pages)
        self.preview=PagePreview(picture,pick=lambda row:self.rows.setCurrentRow(row))
        self.rows=QListWidget()
        self.original=QPlainTextEdit()
        self.original.setReadOnly(True)
        self.original.setMaximumHeight(95)
        self.edited=QPlainTextEdit()
        self.edited.setPlaceholderText("\u4fee\u6539\u8bc6\u522b\u7ed3\u679c")
        side=QWidget()
        panel=QVBoxLayout(side)
        panel.addWidget(self.rows,3)
        panel.addWidget(QLabel("\u539f\u8bc6\u522b"))
        panel.addWidget(self.original)
        panel.addWidget(QLabel("\u6821\u5bf9\u540e"))
        panel.addWidget(self.edited,2)
        split=QSplitter(Qt.Horizontal)
        split.addWidget(self.preview)
        split.addWidget(side)
        split.setSizes([760,420])
        vertical.addWidget(split,1)
        actions=QHBoxLayout()
        actions.addWidget(button("\u5bfc\u51fa\u53ef\u641c\u7d22 PDF",lambda:self.export(False)))
        actions.addWidget(button("\u9884\u89c8\u53ef\u89c1\u56de\u586b",lambda:self.export(True)))
        actions.addStretch()
        actions.addWidget(button("\u5173\u95ed",self.reject))
        vertical.addLayout(actions)
        self.pages.currentIndexChanged.connect(self.show_page)
        self.rows.currentRowChanged.connect(self.select)
        self.edited.textChanged.connect(self.record)
        self.show_page(0)

    def show_page(self,index):
        page_index=self.indices[index]
        self.page_regions=[region for region in self.regions if region.page==page_index]
        with QSignalBlocker(self.rows):
            self.rows.clear()
            for region in self.page_regions:
                self.rows.addItem(self.label(region))
        self.preview.zoom=1
        self.preview.show_page(self.document[page_index],self.page_regions)
        self.rows.setCurrentRow(0)

    @staticmethod
    def label(region):
        mark="* " if region.edited!=region.original else ""
        return mark+" ".join(region.original.split())[:105]

    def select(self,row):
        if row<0:
            return
        region=self.page_regions[row]
        self.original.setPlainText(region.original)
        with QSignalBlocker(self.edited):
            self.edited.setPlainText(region.edited)
        self.preview.mark(row)

    def record(self):
        row=self.rows.currentRow()
        if row>=0:
            region=self.page_regions[row]
            region.edited=self.edited.toPlainText()
            self.rows.item(row).setText(self.label(region))

    def export(self,visible):
        try:
            with pdf.open(stream=self.document.tobytes(),filetype="pdf") as candidate:
                affected=build_page_layers(candidate,self.regions,visible)
                if visible:
                    self.preview_export(candidate,affected)
                else:
                    self.save(candidate,False)
        except (ValueError,RuntimeError,OSError) as exc:
            QMessageBox.warning(self,"\u5bfc\u51fa\u672a\u5b8c\u6210",str(exc))

    def preview_export(self,doc,pages):
        preview=QDialog(self)
        preview.setWindowTitle("\u53ef\u89c1\u56de\u586b\uff1a\u786e\u8ba4\u540e\u53e6\u5b58")
        preview.resize(800,820)
        layout=QVBoxLayout(preview)
        choose=QComboBox()
        choose.addItems([f"\u7b2c {p+1} \u9875" for p in pages])
        layout.addWidget(choose)
        view=PagePreview(self.picture)
        layout.addWidget(view,1)
        view.show_page(doc[pages[0]])
        choose.currentIndexChanged.connect(lambda i:view.show_page(doc[pages[i]]))
        actions=QHBoxLayout()
        def write(as_image):
            if self.save(doc,as_image,preview):
                preview.accept()
        actions.addWidget(button("\u53e6\u5b58 PDF",lambda:write(False)))
        if self.image_size is not None:
            actions.addWidget(button("\u53e6\u5b58 PNG",lambda:write(True)))
        actions.addStretch()
        actions.addWidget(button("\u8fd4\u56de\u6821\u5bf9",preview.reject))
        layout.addLayout(actions)
        preview.exec()

    def save(self, doc, as_image, parent=None):
        ext=".png" if as_image else ".pdf"
        desktop=Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        default=desktop/(self.source_path.stem+"_OCR"+ext)
        name,_=QFileDialog.getSaveFileName(parent or self,"\u53e6\u5b58 OCR \u526f\u672c",str(default),
                                           f"{ext[1:].upper()} (*{ext})",options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return False
        dest=Path(name)
        if not dest.suffix:
            dest=dest.with_suffix(ext)
        dest=dest.resolve()
        if dest.exists() or dest.suffix.lower()!=ext or self.app.shelf.parent in dest.parents:
            QMessageBox.warning(parent or self,"\u4fdd\u5b58\u8def\u5f84\u65e0\u6548",
                                "\u8bf7\u5728\u5de5\u4f5c\u53f0\u76ee\u5f55\u5916\u9009\u4e00\u4e2a\u65b0\u6587\u4ef6\u540d\u3002")
            return False
        with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".scan-export-") as folder:
            temporary=Path(folder)/("result"+ext)
            if as_image:
                page=doc[0]
                width,height=self.image_size
                pix=page.get_pixmap(matrix=pdf.Matrix(width/page.rect.width,height/page.rect.height),alpha=False)
                pix.save(temporary)
            else:
                doc.save(temporary,garbage=4,deflate=True)
                with pdf.open(temporary) as check:
                    if check.is_repaired or len(check)!=len(doc):
                        raise ValueError("\u5bfc\u51fa\u6821\u9a8c\u5931\u8d25\u3002")
            temporary.rename(dest)
        self.app.route(dest)
        self.app.statusBar().showMessage("\u5df2\u53e6\u5b58 "+str(dest))
        return True

    def reject(self):
        if any(region.edited!=region.original for region in self.regions):
            confirmation=QMessageBox.question(self,"\u5173\u95ed OCR \u6821\u5bf9",
                "\u5173\u95ed\u540e\u5c06\u6e05\u9664\u8fd9\u6b21\u4f1a\u8bdd\u7684\u6821\u5bf9\u8349\u7a3f\u3002\u5df2\u53e6\u5b58\u7684\u6587\u4ef6\u4f1a\u4fdd\u7559\u3002",
                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)
            if confirmation!=QMessageBox.Yes:
                return
        super().reject()


def open_scan_editor(app, source, is_picture, picture):
    with tempfile.TemporaryDirectory(dir=app.shelf.parent,prefix="scan-ocr-") as directory:
        folder=Path(directory)
        snapshot=folder/"snapshot.pdf"
        image_size=None
        if is_picture:
            image=source.im
            image_size=image.size
            input_file=folder/"snapshot.png"
            image.save(input_file,format="PNG")
            with pdf.open() as doc:
                page=doc.new_page(width=image.width/2,height=image.height/2)
                page.insert_image(page.rect,filename=str(input_file))
                doc.save(snapshot)
            indices=[0]
        else:
            first=source.index+1
            values,ok=QInputDialog.getText(app,"\u626b\u63cf\u6587\u5b57\u6821\u5bf9",
                    "\u9009\u62e9\u5c1a\u65e0\u6587\u5b57\u5c42\u7684\u9875\u7801\uff0c\u5982 1-3,5 \u6216\u5168\u90e8",text=str(first))
            if not ok:
                return
            indices=[page-1 for page in parse_page_spec(values,len(source.doc))]
            source.commit()
            existing=[index+1 for index in indices if source.doc[index].get_text().strip()]
            if existing:
                raise ValueError("\u4ee5\u4e0b\u9875\u5df2\u6709\u6587\u5b57\u5c42\uff1a"+", ".join(map(str,existing[:12]))
                                 +"\u3002\u8bf7\u6539\u9009\u7eaf\u626b\u63cf\u9875\uff0c\u907f\u514d\u4e24\u5c42\u6587\u5b57\u91cd\u53e0\u3002")
            source.doc.save(snapshot,garbage=3,deflate=True)
            input_file=snapshot
        regions=recognize(app,input_file,indices,folder)
        if regions is None:
            return
        if not regions:
            QMessageBox.information(app,"\u626b\u63cf\u6587\u5b57\u6821\u5bf9","\u672a\u8bc6\u522b\u5230\u53ef\u6821\u5bf9\u7684\u5370\u5237\u6587\u5b57\u3002")
            return
        with pdf.open(snapshot) as source_pdf:
            path=source.path or Path(getattr(source,"title","scan.png"))
            CorrectionDialog(app,source_pdf,regions,path,image_size,picture).exec()
