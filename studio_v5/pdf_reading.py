from bisect import bisect_right

import pymupdf as pdf
from PySide6.QtCore import QEvent, QRectF, QSize, QTimer, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView


def selected_characters(page, box):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    transform = page.rotation_matrix
    lines = []
    areas = []
    for block in page.get_text("rawdict", flags=flags, sort=True)["blocks"]:
        for line in block["lines"]:
            text = []
            for span in line["spans"]:
                for character in span["chars"]:
                    rect = pdf.Rect(character["bbox"])*transform
                    if (rect.tl+rect.br)/2 in box:
                        text.append(character["c"])
                        if character["c"].strip():
                            areas.append(rect)
            if text:
                lines.append("".join(text))
    return "\n".join(lines).strip(), areas


class TextSelection:
    def __init__(self, canvas):
        self.canvas = canvas
        self.generation = 0
        self.clear()

    def clear(self):
        self.generation+=1
        self.pages = range(0)
        self.page_only = None
        self.regions = {}

    def select_all(self, entire, index):
        self.generation+=1
        self.pages = range(len(self.canvas.doc)) if entire else range(index,index+1)
        self.page_only = None if entire else index
        self.regions = {}

    def select_box(self, regions):
        self.generation+=1
        self.pages = range(0)
        self.page_only = None
        self.regions = {}
        for index, rect in regions:
            text, areas = selected_characters(self.canvas.doc[index], rect)
            if text:
                self.regions[index] = (text, areas)

    def areas(self, index):
        if index in self.regions:
            return self.regions[index][1]
        if index in self.pages:
            page = self.canvas.doc[index]
            return [pdf.Rect(word[:4])*page.rotation_matrix for word in page.get_text("words")]
        return ()

    def copy(self):
        if self.regions:
            text = "\n\n".join(self.regions[i][0] for i in sorted(self.regions))
        else:
            text = "\n\n".join(self.canvas.doc[i].get_text(sort=True).strip() for i in self.pages).strip()
        if not text:
            self.canvas.app.statusBar().showMessage("\u6ca1\u6709\u9009\u4e2d\u53ef\u590d\u5236\u7684\u6587\u5b57\u3002\u626b\u63cf\u9875\u53ef\u5148\u8fd0\u884c OCR\u3002")
            return False
        QApplication.clipboard().setText(text)
        self.canvas.app.clip.clear()
        self.canvas.app.statusBar().showMessage(f"\u5df2\u590d\u5236 {len(text)} \u4e2a\u5b57\u7b26",4000)
        return True

    @property
    def active(self):
        return bool(self.pages or self.regions)

    def overlay(self, view, indices, offset):
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        for index in indices:
            dx, dy = offset(index)
            for rect in self.areas(index):
                path.addRect(QRectF(rect.x0+dx,rect.y0+dy,rect.width,rect.height))
        item = view.scene().addPath(path,QPen(Qt.NoPen),QColor(39,127,211,92))
        item.setAcceptedMouseButtons(Qt.NoButton)
        item.setZValue(2)
        return item


class ContinuousReader(QGraphicsView):
    def __init__(self, canvas, picture):
        super().__init__(canvas.viewport())
        self.canvas = canvas
        self.picture = picture
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#495569"))
        self.setAlignment(Qt.AlignHCenter|Qt.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.pages = []
        self.ends = []
        self.images = {}
        self.anchor = self.band = self.highlight = None
        self.selection_view = None
        self.factor = 1.0
        self.updating = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.paint_visible)
        self.verticalScrollBar().valueChanged.connect(self.schedule)
        canvas.viewport().installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if watched is self.canvas.viewport() and event.type()==QEvent.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched,event)

    def rebuild(self):
        self.updating = True
        try:
            self.scene().clear()
            self.images.clear()
            self.highlight = self.anchor = self.band = None
            self.selection_view = None
            dimensions = [(page.rect.width,page.rect.height) for page in self.canvas.doc]
            width = max(w for w,_ in dimensions)
            self.pages = []
            y = 14
            for w,h in dimensions:
                self.pages.append(QRectF((width-w)/2,y,w,h))
                y+=h+18
            self.ends = [box.bottom() for box in self.pages]
            self.scene().setSceneRect(-6,0,width+12,y)
            self.set_scale()
            self.scroll_to(self.canvas.index)
        finally:
            self.updating = False
        self.paint_visible(track=False)

    def set_scale(self):
        if self.pages:
            scale = max(.08,(self.viewport().width()-20)/self.sceneRect().width())*self.factor
            self.setTransform(QTransform.fromScale(scale,scale))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.pages and not self.updating:
            self.updating = True
            try:
                self.set_scale()
                self.scroll_to(self.canvas.index)
            finally:
                self.updating = False
            self.paint_visible(track=False)

    def scroll_to(self,index):
        if 0<=index<len(self.pages):
            self.verticalScrollBar().setValue(round((self.pages[index].top()-10)*self.transform().m22()))

    def go(self,index):
        if not self.pages:
            return
        self.canvas.index = index
        self.updating = True
        try:
            self.timer.stop()
            self.scroll_to(index)
        finally:
            self.updating = False
        self.paint_visible(track=False)
        self.canvas.reading_page_changed()

    def schedule(self):
        if not self.updating:
            self.timer.start(20)

    def visible(self):
        if not self.pages:
            return range(0)
        rect = self.mapToScene(self.viewport().rect()).boundingRect()
        first = min(len(self.pages)-1,bisect_right(self.ends,rect.top()))
        last = first
        while last+1<len(self.pages) and self.pages[last+1].top()<=rect.bottom():
            last+=1
        return range(first,last+1)

    def paint_visible(self,track=True):
        if not self.isVisible() or self.updating or not self.pages:
            return
        visible = self.visible()
        keep = range(max(0,visible.start-1),min(len(self.pages),visible.stop+1))
        for index in list(self.images):
            if index not in keep:
                self.scene().removeItem(self.images.pop(index))
        for index in keep:
            if index not in self.images:
                page = self.canvas.doc[index]
                scale = min(2.0,2000/max(page.rect.width,page.rect.height))
                item = self.scene().addPixmap(self.picture(page,scale))
                item.setScale(1/scale)
                item.setPos(self.pages[index].topLeft())
                item.setZValue(-1)
                self.images[index]=item
        self.show_selection()
        if track:
            if (self.verticalScrollBar().maximum()>0 and
                    self.verticalScrollBar().value()==self.verticalScrollBar().maximum()):
                current=len(self.pages)-1
            else:
                view=self.mapToScene(self.viewport().rect()).boundingRect()
                anchor=view.top()+view.height()*.22
                current=max(visible.start,min(visible.stop-1,bisect_right(self.ends,anchor)))
            if current!=self.canvas.index:
                self.canvas.index=current
                self.canvas.reading_page_changed()

    def show_selection(self):
        visible = self.visible()
        state = (self.canvas.text_selection.generation,visible.start,visible.stop)
        if state==self.selection_view:
            return
        self.selection_view=state
        if self.highlight is not None:
            self.scene().removeItem(self.highlight)
            self.highlight=None
        if self.canvas.text_selection.active:
            self.highlight=self.canvas.text_selection.overlay(self,visible,
                lambda index:(self.pages[index].x(),self.pages[index].y()))

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton:
            self.setFocus()
            self.anchor=self.mapToScene(event.position().toPoint())
            self.band=self.scene().addRect(QRectF(),QPen(QColor("#267fbc"),0),QColor(39,127,211,45))
            self.band.setZValue(4)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.LeftButton:
            point=self.mapToScene(event.position().toPoint())
            index=bisect_right(self.ends,point.y())
            if index<len(self.pages) and self.pages[index].contains(point):
                local=point-self.pages[index].topLeft()
                if self.canvas.edit_from_reader(index,local):
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self,event):
        if self.anchor is not None:
            self.band.setRect(QRectF(self.anchor,self.mapToScene(event.position().toPoint())).normalized())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if self.anchor is not None and event.button()==Qt.LeftButton:
            region=QRectF(self.anchor,self.mapToScene(event.position().toPoint())).normalized()
            self.scene().removeItem(self.band)
            self.anchor=self.band=None
            clips=[]
            for index in range(bisect_right(self.ends,region.top()),len(self.pages)):
                page=self.pages[index]
                if page.top()>region.bottom():
                    break
                hit=page.intersected(region).translated(-page.x(),-page.y())
                if not hit.isEmpty():
                    clips.append((index,pdf.Rect(hit.left(),hit.top(),hit.right(),hit.bottom())))
            self.canvas.text_selection.select_box(clips)
            self.show_selection()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def zoom_by(self, factor):
        self.factor=max(.45,min(4,self.factor*factor))
        self.set_scale()
        self.go(self.canvas.index)

    def wheelEvent(self,event):
        if event.modifiers() & Qt.ControlModifier:
            self.zoom_by(1.2 if event.angleDelta().y()>0 else 1/1.2)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self,event):
        if event.matches(QKeySequence.SelectAll):
            self.canvas.select_pdf_text(False)
        elif event.matches(QKeySequence.Copy):
            self.canvas.text_selection.copy()
        elif event.key()==Qt.Key_Escape:
            self.canvas.text_selection.clear()
            self.show_selection()
        else:
            super().keyPressEvent(event)
