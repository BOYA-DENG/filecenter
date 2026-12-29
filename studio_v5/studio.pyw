import sys,os,json,shutil,time,traceback,logging,uuid,subprocess,tempfile
from pathlib import Path
from collections import OrderedDict
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
sys.path.insert(1,str(ROOT.parent))
os.environ["PYTHONDONTWRITEBYTECODE"]="1"
from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtWidgets import *
import pymupdf as pdf
from filecenter import APP_VERSION
from pdf_editor import catalog,choose_font,lines,edit_line,save_pdf,key
from batch import OPS,compare
from hub import Panel,Matrix,Sheet,Text,Library,Picture,Media
HOME=Path(os.environ["LOCALAPPDATA"])/"FileCenterStudio"
HOME.mkdir(exist_ok=True,parents=True)
logging.basicConfig(filename=HOME/"errors.log",encoding="utf8",level=logging.ERROR)
settings=QSettings(str(HOME/"state.ini"),QSettings.IniFormat)
def error(t,v,tb):
    logging.error("Failure",exc_info=(t,v,tb))
    QMessageBox.warning(None,"\u64cd\u4f5c\u672a\u5b8c\u6210",str(v)[:600])
sys.excepthook=error
def btn(label,fn):
    b=QPushButton(label);b.clicked.connect(lambda checked=False:fn());return b
def label_text(l):
    return "".join(s["text"] for s in l["spans"])
def picture(page,scale):
    pix=page.get_pixmap(matrix=pdf.Matrix(scale,scale),alpha=False)
    return QPixmap.fromImage(QImage(pix.samples,pix.width,pix.height,pix.stride,QImage.Format_RGB888).copy())
def point(q):return pdf.Point(q.x(),q.y())
def qrect(r):return QRectF(r.x0,r.y0,r.width,r.height)
def serial(f,data):
    tmp=f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
    tmp.replace(f)

from page_assembly import PageAssembly
import pdf_marks
import pdf_finish
import pdf_image_edit
import scan_editor
import image_tools
from pdf_reading import ContinuousReader, TextSelection
import inline_text as inline
class HistoryList(QListWidget):
    def mousePressEvent(self,event):
        self.drag_origin=None
        item=self.itemAt(event.position().toPoint())
        if event.button()==Qt.LeftButton and item and not event.modifiers():
            self.drag_origin=(self.row(item),event.position().toPoint())
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if getattr(self,"drag_origin",None) and event.buttons() & Qt.LeftButton:
            first,origin=self.drag_origin
            position=event.position().toPoint()
            if (position-origin).manhattanLength()>=QApplication.startDragDistance():
                last=self.indexAt(position).row()
                if last<0:
                    last=0 if position.y()<self.visualItemRect(self.item(0)).top() else self.count()-1
                low,high=sorted((first,last))
                selection=QItemSelection(self.model().index(low,0),self.model().index(high,0))
                self.selectionModel().select(selection,QItemSelectionModel.ClearAndSelect)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        self.drag_origin=None
        super().mouseReleaseEvent(event)


class Box(QGraphicsTextItem):
    def __init__(self,view,text,line):
        super().__init__()
        self.v=view;self.line=line
        self.setPlainText(text)
        self.document().setDocumentMargin(0)
        self.setToolTip('单击编辑，Alt 拖动，Esc 退出输入，拖动右下角调宽。')
        self.setFlags(QGraphicsItem.ItemIsSelectable|QGraphicsItem.ItemIsMovable|QGraphicsItem.ItemIsFocusable|QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(3)
        self.mask=None
        self.resize_start=None
    def paint(self,p,o,w):
        r=self.boundingRect()
        p.fillRect(r,QColor(255,255,255,245))
        super().paint(p,o,w)
        p.setPen(QPen(QColor("#1685d1"),0))
        p.drawRect(r)
        if self.isSelected():p.fillRect(QRectF(r.right()-5,r.bottom()-5,5,5),QColor("#1685d1"))
    def mouseDoubleClickEvent(self,e):
        self.setTextInteractionFlags(Qt.TextEditorInteraction)
        self.setFocus()
        super().mouseDoubleClickEvent(e)
    def mousePressEvent(self,e):
        r=self.boundingRect()
        if e.pos().x()>r.right()-7 and e.pos().y()>r.bottom()-7:
            self.manual=True;self.resize_start=True;e.accept();return
        super().mousePressEvent(e)
    def mouseMoveEvent(self,e):
        if self.resize_start:
            self.setTextWidth(max(12,e.pos().x()));self.v.props();return
        super().mouseMoveEvent(e)
    def mouseReleaseEvent(self,e):
        self.resize_start=None;super().mouseReleaseEvent(e);self.v.props()
    def keyPressEvent(self,e):
        if e.key()==Qt.Key_Escape:
            self.setTextInteractionFlags(Qt.NoTextInteraction)
            self.clearFocus()
            self.setSelected(True)
            return
        if e.matches(QKeySequence.Paste):
            c=self.textCursor();c.insertText(QApplication.clipboard().text());self.setTextCursor(c)
        elif e.matches(QKeySequence.Undo):self.v.app.undo(-1)
        elif e.matches(QKeySequence.Redo):self.v.app.undo(1)
        else:super().keyPressEvent(e)
        self.v.props()
    def focusOutEvent(self,e):
        self.saved_cursor=self.textCursor()
        super().focusOutEvent(e)
    def focusInEvent(self,e):
        super().focusInEvent(e)
        if getattr(self,"saved_cursor",None):
            self.setTextCursor(self.saved_cursor);self.saved_cursor=None
    def itemChange(self,change,value):
        if change==QGraphicsItem.ItemPositionChange and self.scene() and self.v.snap and QApplication.mouseButtons() & Qt.LeftButton:
            r=self.boundingRect()
            for axis in (0,1):
                pos=value.y() if axis else value.x()
                length=r.height() if axis else r.width()
                best=min(((abs(pos+off-t),t-off,t) for t in self.v.guides[axis] for off in (0,length/2,length)),default=(10,0,0))
                if best[0]<3/self.v.zoom:
                    if axis:value.setY(best[1])
                    else:value.setX(best[1])
                    self.v.guide(axis,best[2])
        return super().itemChange(change,value)

class Canvas(QGraphicsView):
    def __init__(self,app,path,recovery=None):
        super().__init__()
        self.app=app;self.path=path;self.index=0;self.zoom=1.15
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.BoundingRectViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#495569"))
        self.setRenderHint(QPainter.Antialiasing)
        self.setAcceptDrops(False)
        self.cache=OrderedDict();self.guidelines={};self.snap=True;self.paintStyle=None
        self.mark=None;self.pan=None;self.cells=[];self.hit=-1
        self.text_selection=TextSelection(self)
        self.text_pick=False
        self.text_anchor=self.text_band=self.text_overlay=None
        self.read_revision=None
        self.continuous=False
        self.reading_edit=False
        self.page_flip=False
        self.reader=ContinuousReader(self,picture)
        self.folder=HOME/uuid.uuid4().hex
        self.folder.mkdir()
        self.file=self.folder/"working.pdf"
        shutil.copyfile(recovery or path,self.file)
        self.doc=pdf.open(self.file)
        if self.doc.is_encrypted or not self.doc.is_pdf or not len(self.doc):raise ValueError("\u4ec5\u652f\u6301\u53ef\u6b63\u5e38\u6253\u5f00\u7684 PDF")
        self.locked=self.doc.get_sigflags()>0
        self.saved=0 if not recovery else -1
        self.assembly_pending = False
        self.states=[];self.current=-1
        self.index=min(len(self.doc)-1,int(settings.value("pages/"+self.id(),0)))
        self.snapshot("\u6253\u5f00")
        self.render()
        self.scene().selectionChanged.connect(self.props)
        self.timer=QTimer(self);self.timer.timeout.connect(self.draft);self.timer.start(15000)
    def id(self):
        import hashlib
        return hashlib.sha256(str(self.path).encode()).hexdigest()
    def boxes(self):return [x for x in self.scene().items() if isinstance(x,Box)]
    def chosen(self):return [x for x in self.scene().selectedItems() if isinstance(x,Box)]
    def modified(self):return [b for b in self.boxes() if inline.changed(b)]
    def dirty(self):return self.assembly_pending or self.saved!=self.current or bool(self.modified())
    def draft(self):
        if not self.dirty():
            (self.folder/"session.json").unlink(missing_ok=True);return
        serial(self.folder/"session.json",dict(path=str(self.path),file=str(self.file if self.assembly_pending else self.states[self.current][0]),page=self.index,boxes=[self.describe(b) for b in self.modified()]))
    def write_working_pdf(self,full=False):
        if self.doc.is_dirty:
            if not full and self.doc.can_save_incrementally():self.doc.saveIncr()
            else:
                tmp=self.folder/"full.pdf"
                self.doc.save(tmp,garbage=3,deflate=True);self.doc.close();tmp.replace(self.file);self.doc=pdf.open(self.file)
    def snapshot(self,title,full=False):
        self.write_working_pdf(full)
        f=self.folder/(uuid.uuid4().hex+".pdf")
        shutil.copyfile(self.file,f)
        self.assembly_pending = False
        if self.current>=0 and self.saved>self.current:self.saved=-1
        self.states=self.states[:self.current+1]+[(f,self.index,time.strftime("%H:%M:%S ")+title)]
        self.current+=1;self.cache.clear()
    def restore(self,n):
        if not 0<=n<len(self.states):return
        f,i,_=self.states[n];self.doc.close();shutil.copyfile(f,self.file);self.doc=pdf.open(self.file)
        self.assembly_pending = False
        self.index=i;self.current=n;self.cache.clear();self.render();self.draft()
    def transition(self,title,fn,*,full=False):
        if self.locked:raise ValueError("\u7b7e\u540d\u6587\u6863\u53ea\u8bfb")
        try:
            fn();self.snapshot(title,full)
        except Exception:
            self.doc.close();shutil.copyfile(self.states[self.current][0],self.file);self.doc=pdf.open(self.file)
            raise
        self.render();self.draft()
    def assemble_pages(self, change):
        if self.locked:
            raise ValueError("\u7b7e\u540d\u6587\u6863\u53ea\u8bfb")
        self.commit()
        previous_page = self.index
        updated = pdf.open(stream=self.doc.tobytes(), filetype="pdf")
        try:
            self.index = change(updated)
            if updated.page_count == 0:
                raise ValueError("Page assembly produced an empty PDF")
            tmp = self.folder / "assembly-writing.pdf"
            updated.save(tmp)
        except Exception:
            self.index = previous_page
            raise
        finally:
            updated.close()
        self.doc.close()
        try:
            tmp.replace(self.file)
        except Exception:
            self.index = previous_page
            raise
        finally:
            self.doc = pdf.open(self.file)
            tmp.unlink(missing_ok=True)
        self.assembly_pending = True
        self.cache.clear()
        self.render()
        self.draft()

    def render(self):
        revision=(self.doc,self.current)
        if self.read_revision!=revision:
            self.text_selection.clear()
        self.read_revision=revision
        self.text_anchor=self.text_band=self.text_overlay=None
        self.guidelines={};self.selecting=None;self.cells=[];self.scene().clear()
        p=self.doc[self.index];self.rows=lines(p)
        self.guides=[[p.rect.width/2],[p.rect.height/2]]
        for l in self.rows:
            r=pdf.Rect(l["bbox"])*p.rotation_matrix
            self.guides[0].extend([r.x0,r.x1]);self.guides[1].extend([r.y0,r.y1])
        self.scene().setSceneRect(qrect(p.rect))
        self.bg=self.scene().addPixmap(QPixmap());self.bg.setZValue(-10)
        self.redraw()
        self.show_text_selection()
        if self.continuous:
            self.reader.rebuild()
        settings.setValue("pages/"+self.id(),self.index)
        if self.app.active() is self:self.app.sync()
    def redraw(self):
        p=self.doc[self.index];s=min(4200/max(p.rect.width,p.rect.height),max(1.2,round(self.zoom*1.25,1)))
        k=(self.index,s)
        if k not in self.cache:
            self.cache[k]=picture(p,s)
            while len(self.cache)>3:self.cache.popitem(last=False)
        self.bg.setPixmap(self.cache[k]);self.bg.setScale(1/s)
        self.setTransform(QTransform.fromScale(self.zoom,self.zoom))
        self.app.statusBar().showMessage(f"\u7b2c {self.index+1} / {len(self.doc)} \u9875     {self.zoom:.0%}     \u53cc\u51fb\u7f16\u8f91 \u00b7 \u62d6\u52a8\u53f3\u4e0b\u89d2\u8c03\u5bbd \u00b7 Ctrl + \u6eda\u8f6e\u7f29\u653e \u00b7 \u7a7a\u683c\u62d6\u52a8")
    def magnify(self,k):
        self.zoom=max(.2,min(6,self.zoom*k));self.redraw()
    def wheelEvent(self,e):
        delta=e.angleDelta().y()
        if e.modifiers() & Qt.ControlModifier:
            self.magnify(1.2 if delta>0 else 1/1.2);e.accept()
            return
        bar=self.verticalScrollBar()
        if self.page_flip and ((delta<0 and bar.value()==bar.maximum()) or (delta>0 and bar.value()==0)):
            self.go(self.index+(1 if delta<0 else -1))
            e.accept()
            return
        super().wheelEvent(e)

    def go(self,i):
        if 0<=i<len(self.doc):
            if self.continuous:
                self.reader.go(i)
            else:
                self.commit()
                self.index=i
                self.render()
                if self.page_flip:
                    self.fit_page()
                self.verticalScrollBar().setValue(0)

    def fit_page(self):
        area=self.sceneRect()
        if not area.isEmpty():
            self.zoom=min(self.viewport().width()/area.width(),self.viewport().height()/area.height())*.97
            self.redraw()

    def set_reading(self,continuous,fit=True):
        self.reading_edit=False
        if continuous:
            if self.continuous:
                self.reader.setFocus()
                return
            self.commit()
            self.continuous=True
            self.read_policies=(self.horizontalScrollBarPolicy(),self.verticalScrollBarPolicy())
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.reader.setGeometry(self.viewport().rect())
            self.reader.show()
            self.reader.raise_()
            self.reader.rebuild()
            self.reader.setFocus()
        else:
            if self.continuous:
                self.continuous=False
                self.reader.hide()
                self.reader.timer.stop()
                self.setHorizontalScrollBarPolicy(self.read_policies[0])
                self.setVerticalScrollBarPolicy(self.read_policies[1])
                self.render()
            self.page_flip=fit
            if fit:
                self.fit_page()
            self.setFocus()
        self.app.update_reading_tools(self)

    def reading_page_changed(self):
        settings.setValue("pages/"+self.id(),self.index)
        if self.app.active() is self:
            self.app.sync_read_page(self)
            self.app.statusBar().showMessage(f"\u7b2c {self.index+1} / {len(self.doc)} \u9875  \u00b7  \u8fde\u7eed\u9605\u8bfb")

    def select_pdf_text(self,entire):
        self.commit()
        self.scene().clearSelection()
        self.text_selection.select_all(entire,self.index)
        if self.continuous:
            self.reader.show_selection()
            self.reader.setFocus()
        else:
            self.scene().clearFocus()
            self.show_text_selection()
            self.setFocus()
        editable=self.selected_page_rows()
        if editable:
            self.show_page_style(editable[0])
        label="\u6574\u4efd PDF" if entire else "\u5f53\u524d\u9875"
        hint="\uff0c\u53ef\u5728\u53f3\u4fa7\u4fee\u6539\u5b57\u4f53\u548c\u6837\u5f0f" if editable else ""
        self.app.statusBar().showMessage(f"\u5df2\u9009\u62e9{label}\u7684\u6587\u5b57{hint}\uff0cCtrl+C \u590d\u5236\u3002")

    def selected_page_rows(self):
        if self.text_selection.page_only!=self.index or self.locked or self.doc[self.index].rotation:
            return []
        return lines(self.doc[self.index]) if self.continuous else self.rows

    def show_page_style(self,row):
        first=next((box for box in self.boxes() if box.line==row),None) if not self.continuous else None
        if first:
            self.app.showprops(first)
        else:
            data=self.line_data(row)
            self.app.show_text_fields(data["style"],data["width"],data["x"],data["y"],0)
            self.app.original.setText("\u5f53\u524d\u9875\u6587\u5b57 \u00b7 \u5b57\u4f53\u3001\u5b57\u53f7\u3001\u989c\u8272\u548c\u6bb5\u843d\u6837\u5f0f")

    def check_page_font(self,face,rows):
        if face:
            edits={tuple(box.line["bbox"]):box.toPlainText() for box in self.boxes() if box.line and not self.continuous}
            text="\n".join(edits.get(tuple(row["bbox"]),label_text(row)) for row in rows)
            choose_font(self.doc[self.index],None,face,text)

    def page_style_boxes(self):
        if self.continuous:
            self.open_reading_edit(self.index)
        self.scene().clearFocus()
        self.scene().clearSelection()
        existing=[b for b in self.boxes() if b.line]
        return [next((b for b in existing if b.line==line),None) or self.put(self.line_data(line))
                for line in self.rows]

    def open_reading_edit(self,index):
        zoom=self.reader.transform().m11()
        self.index=index
        self.set_reading(False,fit=False)
        self.reading_edit=True
        self.zoom=max(.2,min(6,zoom))
        self.redraw()

    def finish_reading_edit(self):
        if self.reading_edit:
            self.set_reading(True)

    def edit_from_reader(self,index,q):
        page=self.doc[index]
        if self.locked or page.rotation:
            return False
        line=next((row for row in lines(page) if point(q) in pdf.Rect(row["bbox"])),None)
        if line is None:
            return False
        self.set_text_pick(False)
        self.open_reading_edit(index)
        b=self.put(self.line_data(line))
        self.ensureVisible(b,30,30)
        self.focus_box(b,q)
        self.app.statusBar().showMessage("Ctrl+Enter \u63d0\u4ea4\u540e\u8fd4\u56de\u8fde\u7eed\u9605\u8bfb")
        return True

    def show_text_selection(self):
        if self.text_overlay is not None:
            self.scene().removeItem(self.text_overlay)
            self.text_overlay=None
        if self.text_selection.active:
            self.text_overlay=self.text_selection.overlay(self,(self.index,),lambda _: (0,0))

    def set_text_pick(self,on):
        self.text_pick=on
        if on:
            self.scene().clearFocus()
            self.setFocus()
            self.app.statusBar().showMessage("\u62d6\u51fa\u77e9\u5f62\u6846\u9009\u9875\u9762\u6587\u5b57\u3002")
        else:
            self.text_selection.clear()
            self.show_text_selection()
            if self.continuous:
                self.reader.show_selection()

    def drop_history(self,selected):
        protected={self.current,self.saved}
        chosen=set(selected)-protected
        removed=[entry for i,entry in enumerate(self.states) if i in chosen]
        if not removed:
            return
        if any(path.parent!=self.folder or path.suffix!=".pdf" or len(path.stem)!=32
               or any(c not in "0123456789abcdef" for c in path.stem) for path,_,_ in removed):
            raise ValueError("\u8bb0\u5f55\u4e0d\u5728\u5f53\u524d\u6587\u6863\u7684\u5de5\u4f5c\u76ee\u5f55\u4e2d\u3002")
        previous=(self.states,self.current,self.saved)
        self.states=[entry for i,entry in enumerate(self.states) if i not in chosen]
        self.current-=sum(i<self.current for i in chosen)
        self.saved-=sum(i<self.saved for i in chosen)
        try:
            self.draft()
        except Exception:
            self.states,self.current,self.saved=previous
            raise
        for path,_,_ in removed:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logging.exception("Remove PDF history snapshot")
        self.app.refresh_history(self)
    def guide(self,axis,t):
        if axis in self.guidelines:self.scene().removeItem(self.guidelines[axis])
        r=self.sceneRect()
        self.guidelines[axis]=self.scene().addLine(*((0,t,r.width(),t) if axis else (t,0,t,r.height())),QPen(QColor("#e15a30"),0,Qt.DashLine))
    def describe(self,b):
        return dict(text=b.toPlainText(),line=b.line,x=b.x(),y=b.y(),width=b.textWidth(),style=b.style.copy(),runs=inline.runs(b))
    def put(self,data):
        b=Box(self,data["text"],data.get("line"));b.style=data["style"]
        b.setPos(data["x"],data["y"]);b.setTextWidth(data["width"])
        if b.line:
            b.mask=self.scene().addRect(qrect(pdf.Rect(b.line["bbox"])),QPen(Qt.NoPen),QBrush(Qt.white))
        self.scene().addItem(b);self.style(b);inline.init_text(b,data);b.setSelected(True)
        def mark():
            i=self.app.tabs.indexOf(self)
            if i>=0:self.app.tabs.setTabText(i,("* " if self.dirty() else "")+self.path.name)
        b.document().contentsChanged.connect(mark)
        return b
    def style(self,b):
        face,size,color,gap,spacing,align=b.style
        f=QFont(face.split(" / ")[-1] if face else "Microsoft YaHei")
        if face in catalog():
            local=choose_font(self.doc[self.index],None,face,"")
            f.setFamily(local.name.replace(" Regular","").replace(" Bold",""))
            f.setBold(bool(local.flags["bold"]));f.setItalic(bool(local.flags["italic"]))
        f.setPointSizeF(size*72/QGuiApplication.primaryScreen().logicalDotsPerInch())
        f.setLetterSpacing(QFont.AbsoluteSpacing,gap)
        b.setFont(f);b.setDefaultTextColor(QColor(color))
        opt=b.document().defaultTextOption();opt.setAlignment([Qt.AlignLeft,Qt.AlignHCenter,Qt.AlignRight][align]);b.document().setDefaultTextOption(opt)
        cursor=QTextCursor(b.document());cursor.select(QTextCursor.Document)
        fmt=QTextBlockFormat();fmt.setLineHeight(spacing,QTextBlockFormat.FixedHeight.value);cursor.mergeBlockFormat(fmt)
    def props(self):
        if self.chosen() and self.app.active() is self:self.app.showprops(self.chosen()[0])
    def place(self,b,q,extend):
        c=b.textCursor()
        pos=b.document().documentLayout().hitTest(b.mapFromScene(q),Qt.FuzzyHit)
        if b.line and not inline.changed(b):
            pos=inline.original_position(b,q.x())
        c.setPosition(max(0,min(pos,b.document().characterCount()-1)),QTextCursor.KeepAnchor if extend else QTextCursor.MoveAnchor)
        b.setTextCursor(c);self.props()
    def focus_box(self,b,q,extend=False):
        self.scene().clearSelection()
        b.setTextInteractionFlags(Qt.TextEditorInteraction);b.setSelected(True);b.setFocus()
        self.place(b,q,extend)

    def start_edit(self,b,q,e):
        self.focus_box(b,q,bool(e.modifiers() & Qt.ShiftModifier))
        self.selecting=b;e.accept();return True
    def mouseDoubleClickEvent(self,e):
        if e.button()==Qt.LeftButton and not self.text_pick and not self.app.ink.currentIndex() and not self.app.redact.isChecked():self.edit_at(e,True)
    def line_data(self,line):
        page=self.doc[self.index]
        s=line["spans"][0];size=s["size"];x,y=s["origin"]
        label=inline.match(s["font"])
        style=[label,size,f'#{s["color"]:06x}',0,size*1.2,0]
        width=min(page.rect.width-x,max(20,line["bbox"][2]-x+size*.6))
        return dict(line=line,text=label_text(line),style=style,x=x,y=y-size,width=width)

    def edit_at(self,e,blank=False):
        q=self.mapToScene(e.pos());p=self.doc[self.index]
        if point(q) not in p.rect:return
        b=self.itemAt(e.pos())
        if isinstance(b,Box):return self.start_edit(b,q,e)
        if p.rotation and not blank:return
        if p.rotation:raise ValueError("\u65cb\u8f6c\u9875\u9762\u8bf7\u7528\u7ecf\u5178\u7f16\u8f91\u5668\u7f16\u8f91\uff0c\u6216\u5148\u65cb\u56de\u6b63\u5411")
        l=next((v for v in self.rows if point(q) in pdf.Rect(v["bbox"])),None)
        if not l and not blank:return
        if l:
            for b in self.boxes():
                if b.line==l:return self.start_edit(b,q,e)
        self.scene().clearSelection()
        if l:
            data=self.line_data(l)
        else:
            data=dict(text="",style=["",14,"#161f32",0,17,0],x=q.x(),y=q.y(),width=min(200,p.rect.width-q.x()))
        b=self.put(data)
        if self.paintStyle:
            b.style=self.paintStyle.copy();self.paintStyle=None;self.style(b);inline.format_all(b)
        return self.start_edit(b,q,e)
    def mousePressEvent(self,e):
        if self.pan is not None:
            self.pan=e.pos();return
        if self.text_pick and e.button()==Qt.LeftButton:
            self.scene().clearFocus()
            self.text_anchor=self.mapToScene(e.pos())
            self.text_band=self.scene().addRect(QRectF(),QPen(QColor("#267fbc"),0),QColor(39,127,211,45))
            self.text_band.setZValue(4)
            return
        if e.button()==Qt.LeftButton and self.text_selection.active:
            self.text_selection.clear()
            self.show_text_selection()
        if self.app.move_text.isChecked() and e.button()==Qt.LeftButton and not self.app.redact.isChecked():
            box=self.itemAt(e.pos())
            if isinstance(box,Box):
                box.setTextInteractionFlags(Qt.NoTextInteraction)
            super().mousePressEvent(e)
            return
        if self.app.ink.currentIndex() and e.button()==Qt.LeftButton and not self.app.redact.isChecked():
            self.stroke=[self.mapToScene(e.pos())];self.preview_items=[];return
        if self.app.redact.isChecked():
            self.mark=self.mapToScene(e.pos());self.rubber=self.scene().addRect(QRectF(),QPen(Qt.red),QColor(200,20,30,90));return
        if e.button()==Qt.LeftButton and not e.modifiers() & (Qt.ControlModifier|Qt.AltModifier):
            b=self.itemAt(e.pos())
            if isinstance(b,Box) and b.isSelected() and (b.boundingRect().bottomRight()-b.mapFromScene(self.mapToScene(e.pos()))).manhattanLength()<6:pass
            elif self.edit_at(e):return
        elif e.modifiers() & Qt.AltModifier and isinstance(self.itemAt(e.pos()),Box):
            self.itemAt(e.pos()).setTextInteractionFlags(Qt.NoTextInteraction)
        super().mousePressEvent(e)
    def mouseMoveEvent(self,e):
        if self.text_anchor is not None:
            self.text_band.setRect(QRectF(self.text_anchor,self.mapToScene(e.pos())).normalized())
            return
        if getattr(self,"selecting",None):
            self.place(self.selecting,self.mapToScene(e.pos()),True);return
        if getattr(self,"stroke",None):
            pt=self.mapToScene(e.pos())
            if self.app.ink.currentIndex()==4:
                self.preview_items.append(self.scene().addLine(QLineF(self.stroke[-1],pt),QPen(Qt.blue,1)))
            else:
                if self.preview_items:self.scene().removeItem(self.preview_items.pop())
                self.preview_items.append(self.scene().addRect(QRectF(self.stroke[0],pt).normalized(),QPen(Qt.blue,0)))
            self.stroke.append(pt);return
        if self.pan is not None and e.buttons():
            delta=e.pos()-self.pan;self.pan=e.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()-delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()-delta.y());return
        if self.mark is not None:
            self.rubber.setRect(QRectF(self.mark,self.mapToScene(e.pos())).normalized());return
        super().mouseMoveEvent(e)
    def mouseReleaseEvent(self,e):
        if self.text_anchor is not None and e.button()==Qt.LeftButton:
            bounds=QRectF(self.text_anchor,self.mapToScene(e.pos())).normalized()
            self.scene().removeItem(self.text_band)
            self.text_anchor=self.text_band=None
            self.text_selection.select_box([(self.index,pdf.Rect(bounds.left(),bounds.top(),bounds.right(),bounds.bottom()))])
            self.show_text_selection()
            return
        if getattr(self,"selecting",None):
            self.selecting=None;self.props();return
        if getattr(self,"stroke",None):
            for item in self.preview_items:self.scene().removeItem(item)
            r=QRectF(self.stroke[0],self.mapToScene(e.pos())).normalized().intersected(self.sceneRect())
            mode=self.app.ink.currentIndex();self.app.ink.setCurrentIndex(0)
            try:
                if mode==9 and r.isEmpty() and self.sceneRect().contains(self.stroke[0]):
                    r=QRectF(self.stroke[0],QSizeF(.5,.5))
                if mode in (4,9) or (mode and r.width()>1 and r.height()>1):self.draw_action(mode,r)
            finally:self.stroke=None
            return
        for g in self.guidelines.values():self.scene().removeItem(g)
        self.guidelines={}
        if self.mark is not None:
            r=self.rubber.rect();self.scene().removeItem(self.rubber);self.mark=None
            self.app.redact.setChecked(False)
            if r.width()>1 and r.height()>1 and QMessageBox.question(self,"\u8131\u654f","\u79fb\u9664\u6846\u5185\u5185\u5bb9\uff0c\u53e6\u5b58\u4e3a\u72ec\u7acb\u7684\u7eaf\u56fe\u50cf PDF\uff1f")==QMessageBox.Yes:
                self.commit();self.sanitize(r)
            return
        super().mouseReleaseEvent(e)
    def page_action(self,kind):
        self.commit()
        i=self.index
        if kind=="delete" and (len(self.doc)<2 or QMessageBox.question(self,"\u5220\u9664\u9875",f"\u5220\u9664\u7b2c {i+1} \u9875\uff1f")!=QMessageBox.Yes):return
        if kind=="import":
            name=QFileDialog.getOpenFileName(self,"\u63d2\u5165 PDF","","PDF (*.pdf)")[0]
            if not name:return
        def change():
            d=self.doc;p=d[i]
            if kind in ("rotate","rotate_left"):p.set_rotation((p.rotation+(90 if kind=="rotate" else -90))%360)
            if kind=="delete":d.delete_page(i);self.index=min(i,len(d)-1)
            if kind=="blank":
                d.new_page(pno=i+1,width=p.rect.width,height=p.rect.height);self.index+=1
            if kind=="import":
                with pdf.open(name) as other:d.insert_pdf(other,start_at=i+1)
                self.index+=1
            if kind=="prev" and i>0:d.move_page(i,i-1);self.index-=1
            if kind=="next" and i+1<len(d):d.move_page(i+1,i);self.index+=1
        self.transition("\u9875\u9762\u6574\u7406",change,full=True)
    def page_range(self, title):
        from pdftools import parse_page_spec
        source,ok=QInputDialog.getText(self,title,"\u9875\u7801\uff08\u4f8b\uff1a1-3,5\uff0c\u6216\u5168\u90e8\uff09",text=str(self.index+1))
        if ok and source.strip():
            return [page-1 for page in parse_page_spec(source,len(self.doc))]
        return []

    def extract_pages(self):
        pages=self.page_range("\u63d0\u53d6\u9875\u9762")
        if not pages:return
        desktop=Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        default=desktop/(self.path.stem+"_\u63d0\u53d6.pdf")
        name,_=QFileDialog.getSaveFileName(self,"\u4fdd\u5b58\u63d0\u53d6\u9875",str(default),"PDF (*.pdf)",options=QFileDialog.DontConfirmOverwrite)
        if not name:return
        target=Path(name)
        if not target.suffix:target=target.with_suffix(".pdf")
        target=target.resolve()
        if target.suffix.lower()!=".pdf" or target.exists() or HOME in target.parents:
            raise ValueError("\u8bf7\u5728\u5de5\u4f5c\u53f0\u5185\u90e8\u76ee\u5f55\u4ee5\u5916\u9009\u62e9\u4e00\u4e2a\u65b0\u7684 PDF \u8def\u5f84\u3002")
        self.commit()
        with tempfile.TemporaryDirectory(dir=target.parent,prefix=".extract-") as folder:
            temporary=Path(folder)/"pages.pdf"
            with pdf.open(stream=self.doc.tobytes(),filetype="pdf") as result:
                result.select(pages)
                save_pdf(result,temporary)
            temporary.rename(target)
        self.app.open_pdf(target)

    def replace_page(self):
        name,_=QFileDialog.getOpenFileName(self,"\u9009\u62e9\u6765\u6e90 PDF","","PDF (*.pdf)")
        if not name:return
        with pdf.open(name) as source:
            if source.needs_pass or not len(source):
                raise ValueError("\u6765\u6e90 PDF \u5fc5\u987b\u53ef\u76f4\u63a5\u6253\u5f00\u5e76\u5305\u542b\u9875\u9762\u3002")
            index,ok=QInputDialog.getInt(self,"\u66ff\u6362\u5f53\u524d\u9875",
                                        f"\u7528\u6765\u6e90 PDF \u7684\u7b2c\u51e0\u9875\u66ff\u6362\u5f53\u524d\u7b2c {self.index+1} \u9875\uff1f",
                                        1,1,len(source))
            if not ok:return
            self.commit()
            def change():
                self.doc.insert_pdf(source,from_page=index-1,to_page=index-1,start_at=self.index)
                self.doc.delete_page(self.index+1)
            self.transition("\u66ff\u6362\u5f53\u524d\u9875",change)

    def reverse_pages(self):
        if len(self.doc)<2:return
        self.commit()
        def change():
            self.doc.select(list(reversed(range(len(self.doc)))))
            self.index=len(self.doc)-1-self.index
        self.transition("\u9875\u9762\u5012\u5e8f",change)

    def add_watermark(self):
        from pdftools import parse_page_spec
        d=QDialog(self)
        d.setWindowTitle("\u6dfb\u52a0\u6587\u5b57\u6c34\u5370")
        form=QFormLayout(d)
        text=QLineEdit();text.setMaxLength(140)
        text.setPlaceholderText("\u4f8b\uff1a\u4ec5\u4f9b\u5185\u90e8\u4f7f\u7528")
        pages=QLineEdit(str(self.index+1))
        pages.setPlaceholderText("1-3,5")
        opacity=QSpinBox();opacity.setRange(5,90);opacity.setValue(18);opacity.setSuffix("%")
        angle=QSpinBox();angle.setRange(-90,90);angle.setValue(35);angle.setSuffix("\u00b0")
        for label,widget in [("\u6587\u5b57",text),("\u9875\u7801\uff08\u6216\u5168\u90e8\uff09",pages),
                             ("\u4e0d\u900f\u660e\u5ea6",opacity),("\u89d2\u5ea6",angle)]:
            form.addRow(label,widget)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("\u6dfb\u52a0")
        buttons.button(QDialogButtonBox.Cancel).setText("\u53d6\u6d88")
        buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        text.textChanged.connect(lambda value:buttons.button(QDialogButtonBox.Ok).setEnabled(bool(value.strip())))
        buttons.accepted.connect(d.accept);buttons.rejected.connect(d.reject);form.addRow(buttons)
        if d.exec()!=QDialog.Accepted:return
        value=text.text().strip()
        selection=[page-1 for page in parse_page_spec(pages.text().strip() or str(self.index+1),len(self.doc))]
        self.commit()
        font=choose_font(self.doc[self.index],None,"",value)
        self.transition("\u6dfb\u52a0\u6c34\u5370",
                        lambda:pdf_marks.add_watermarks(self.doc,selection,value,opacity.value()/100,angle.value(),font),full=True)

    def remove_watermark(self):
        pages=self.page_range("\u79fb\u9664\u6c34\u5370")
        if not pages:return
        if not any(any(pdf_marks.watermarks(self.doc[i])) for i in pages):
            QMessageBox.information(self,"\u79fb\u9664\u6c34\u5370","\u9009\u5b9a\u9875\u9762\u6ca1\u6709\u8bc6\u522b\u5230\u53ef\u5355\u72ec\u79fb\u9664\u7684\u6c34\u5370\u3002")
            return
        self.commit()
        self.transition("\u79fb\u9664\u6c34\u5370",lambda:pdf_marks.remove_watermarks(self.doc,pages),full=True)

    def draw_action(self,mode,r):
        if mode==9:
            pdf_image_edit.edit_image_region(self,pdf.Rect(r.left(),r.top(),r.right(),r.bottom()))
            return
        self.commit()
        page=self.doc[self.index]
        if mode==6:
            if page.rotation:
                raise ValueError("\u8bf7\u5148\u5c06\u9875\u9762\u65cb\u56de\u6b63\u5411\uff0c\u518d\u63d2\u5165\u6587\u672c\u6846\u3002")
            self.scene().clearSelection()
            box=self.put(dict(text="",style=["",14,"#161f32",0,17,0],
                              x=r.left(),y=r.top(),width=r.width()))
            box.setTextInteractionFlags(Qt.TextEditorInteraction)
            box.setFocus()
            self.props()
            return
        box=pdf.Rect(r.left(),r.top(),r.right(),r.bottom())*page.derotation_matrix
        if mode==7:
            text,ok=QInputDialog.getMultiLineText(self,"\u4fbf\u7b7e","\u8f93\u5165\u6279\u6ce8")
            if not ok or not text.strip():return
            self.transition("\u6dfb\u52a0\u4fbf\u7b7e",lambda:page.add_text_annot(box.tl,text,icon="Note"))
            return
        if mode==5:
            name=QFileDialog.getOpenFileName(self,"\u63d2\u5165\u56fe\u7247","","\u56fe\u7247 (*.png *.jpg *.jpeg *.bmp)")[0]
            if not name:return
        def change():
            if mode==5:
                page.insert_image(box,filename=name,rotate=page.rotation);return
            if mode==4:
                if len(self.stroke)<2:return
                annot=page.add_ink_annot([[tuple(point(pt)*page.derotation_matrix) for pt in self.stroke]])
            else:annot={1:page.add_highlight_annot,2:page.add_underline_annot,3:page.add_rect_annot,8:page.add_strikeout_annot}[mode](box)
            if mode!=1:
                annot.set_colors(stroke=QColor(self.app.color.text()).getRgbF()[:3]);annot.update()
        self.transition("\u6279\u6ce8\u4e0e\u63d2\u56fe",change)



    def sanitize(self,r):
        name=QFileDialog.getSaveFileName(self,"\u5bfc\u51fa\u8131\u654f\u526f\u672c",str(self.path.with_name(self.path.stem+"_redacted.pdf")),"PDF (*.pdf)")[0]
        if not name:return
        if Path(name).exists():raise ValueError("\u8bf7\u9009\u62e9\u672a\u4f7f\u7528\u7684\u65b0\u6587\u4ef6\u540d")
        out=pdf.open()
        for p in self.doc:
            pix=p.get_pixmap(dpi=180)
            if p.number==self.index:
                box=pdf.Rect(r.left(),r.top(),r.right(),r.bottom())*pdf.Matrix(2.5,2.5)
                pix.set_rect(box.irect,(0,0,0))
            pg=out.new_page(width=p.rect.width,height=p.rect.height)
            pg.insert_image(pg.rect,stream=pix.tobytes("png"))
        out.save(name,garbage=4,deflate=True)
    def keyPressEvent(self,e):
        if isinstance(self.scene().focusItem(),Box) and self.scene().focusItem().textInteractionFlags() & Qt.TextEditable:
            return super().keyPressEvent(e)
        k=e.key()
        if e.matches(QKeySequence.SelectAll):
            self.select_pdf_text(False)
            return
        if k==Qt.Key_Escape and (self.text_pick or self.text_selection.active):
            self.set_text_pick(False)
            self.app.update_reading_tools(self)
            return
        if k in (Qt.Key_PageUp,Qt.Key_PageDown) and not self.chosen():
            self.go(self.index+(1 if k==Qt.Key_PageDown else -1))
            return
        if k==Qt.Key_Space:self.pan=QPoint();self.setCursor(Qt.OpenHandCursor);return
        if e.matches(QKeySequence.Copy):
            if self.text_selection.active:
                self.text_selection.copy()
                return
            self.app.clip=[self.describe(b) for b in self.chosen()];return
        if e.matches(QKeySequence.Paste):
            self.scene().clearSelection()
            for d in self.app.clip:self.put(dict(d,line=None,x=d["x"]+10,y=d["y"]+10))
            return
        if k==Qt.Key_Delete:
            for b in self.chosen():
                if b.line:
                    c=b.textCursor();c.select(QTextCursor.Document);c.removeSelectedText();b.setTextCursor(c)
                else:self.scene().removeItem(b)
            return
        arrows={Qt.Key_Left:(-1,0),Qt.Key_Right:(1,0),Qt.Key_Up:(0,-1),Qt.Key_Down:(0,1)}
        if k in arrows:
            dx,dy=arrows[k];step=10 if e.modifiers() & Qt.ShiftModifier else 1
            for b in self.chosen():b.moveBy(dx*step,dy*step)
            self.props();return
        super().keyPressEvent(e)
    def keyReleaseEvent(self,e):
        if e.key()==Qt.Key_Space:self.pan=None;self.unsetCursor()
        super().keyReleaseEvent(e)


    def commit(self):
        boxes=self.modified()
        if not boxes:return
        def apply():
            p=self.doc[self.index]
            if p.rotation:raise ValueError("\u8bf7\u5148\u65cb\u56de\u6b63\u5411")
            if any(a.type[0]==pdf.PDF_ANNOT_REDACT for a in p.annots()):raise ValueError("\u672c\u9875\u5df2\u6709\u5f85\u5904\u7406\u7684\u8131\u654f\u6807\u8bb0")
            fonts=inline.resolve_box_fonts(p,boxes)
            old=[]
            for b in boxes:
                if not b.line:continue
                old.append(b.line)
                rect=pdf.Rect(b.line["bbox"]);s=b.line["spans"][0]
                mid=s["origin"][1]-s["size"]*.35
                p.add_redact_annot((rect.x0,mid-.1,rect.x1,mid+.1),fill=False)
            if old:
                p.apply_redactions(images=0,graphics=0)
                if sorted(label_text(l) for l in self.rows if l not in old)!=sorted(label_text(l) for l in lines(p)):
                    raise ValueError("\u4fee\u6539\u53ef\u80fd\u5f71\u54cd\u76f8\u90bb\u6587\u5b57\uff0c\u5df2\u53d6\u6d88")
            inline.write_boxes(p,boxes,fonts)
        self.transition("\u7f16\u8f91\u6587\u5b57",apply)
    def save(self,copy=False):
        if not copy:return self.app.stage(self)
        self.commit()
        if self.locked:raise ValueError("\u7b7e\u540d\u6587\u6863\u53ea\u8bfb")
        dest=self.path
        if dest and dest.parent.parent==self.app.shelf:
            dest=Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))/dest.name
        if copy:
            name=QFileDialog.getSaveFileName(self,"\u53e6\u5b58\u4e3a",str(dest.with_name(dest.stem+"_edited.pdf")),"PDF (*.pdf)")[0]
            if not name:return False
            dest=Path(name)
        if dest.suffix.lower()!=".pdf":raise ValueError("\u8bf7\u4f7f\u7528 .pdf \u6269\u5c55\u540d")
        if dest.exists() and not copy and QMessageBox.question(self,"\u4fdd\u5b58","\u5907\u4efd\u540e\u8986\u76d6\u5f53\u524d\u6587\u4ef6\uff1f")!=QMessageBox.Yes:return False
        if self.app.shelf in dest.resolve().parents:raise ValueError("请在暂存区外另存文件")
        save_pdf(self.doc,dest);self.path=dest
        if self.assembly_pending:
            self.snapshot("\u7ec4\u9875\u53e6\u5b58")
        self.saved=self.current;self.draft();self.app.sync()
        return True
    def tables(self):
        self.commit();p=self.doc[self.index]
        self.cells=[pdf.Rect(c) for t in p.find_tables().tables for c in t.cells if c]
        for cell in self.cells:self.scene().addRect(qrect(cell*p.rotation_matrix),QPen(QColor("#00ad94"),0,Qt.DashLine))
        self.app.statusBar().showMessage(f"\u8bc6\u522b\u5230 {len(self.cells)} \u4e2a\u5355\u5143\u683c\uff0c\u53cc\u51fb\u6587\u672c\u540e\u53ef\u9009\u5355\u5143\u683c\u5c45\u4e2d")
    def locate(self,replace=False):
        self.commit()
        term,ok=QInputDialog.getText(self,"\u67e5\u627e","\u67e5\u627e\u5185\u5bb9",text=getattr(self,"last",""))
        if not ok or not term:return
        self.last=term
        if replace:
            new,ok=QInputDialog.getText(self,"\u5168\u6587\u66ff\u6362","\u66ff\u6362\u4e3a\uff08\u6309\u884c\u5339\u914d\uff0c\u533a\u5206\u5927\u5c0f\u5199\uff09")
            if not ok:return
            count=sum(label_text(l).count(term) for p in self.doc for l in lines(p))
            if not count or QMessageBox.question(self,"\u5168\u6587\u66ff\u6362",f"\u5c06\u66ff\u6362 {count} \u5904\uff0c\u7ee7\u7eed\uff1f")!=QMessageBox.Yes:return
            def apply():
                base=self.doc
                for i in range(len(base)):
                    todo=[l for l in lines(base[i]) if term in label_text(l)]
                    for l in todo:
                        source=next(row for row in lines(base[i]) if row["bbox"]==l["bbox"] and label_text(row)==label_text(l))
                        base=edit_line(base,i,None,source,label_text(source).replace(term,new),source["spans"][0]["size"],None,None)
                self.doc.close();self.file.write_bytes(base.tobytes(garbage=3,deflate=True));self.doc=pdf.open(self.file)
            self.transition("\u5168\u6587\u66ff\u6362",apply);return
        hits=[(p.number,r) for p in self.doc for r in p.search_for(term)]
        if not hits:return QMessageBox.information(self,"\u67e5\u627e","\u6ca1\u6709\u5339\u914d\u9879")
        self.hit=(self.hit+1)%len(hits)
        i,r=hits[self.hit];self.go(i)
        mark=self.scene().addRect(qrect(r*self.doc[i].rotation_matrix),QPen(Qt.NoPen),QColor(255,180,0,115))
        self.centerOn(mark);self.app.statusBar().showMessage(f"{self.hit+1} / {len(hits)}   Ctrl+F \u7ee7\u7eed")
    def diff(self):
        self.commit()
        out=self.folder/uuid.uuid4().hex;out.mkdir()
        compare([getattr(self,"original_path",self.path),self.file],out)
        self.app.open_pdf(out/"changes.pdf")
    def shutdown(self,keep=False):
        self.reader.hide();self.reader.timer.stop()
        self.timer.stop();self.doc.close()
        if keep:return
        # Recovery snapshots are private to this tab.
        if self.folder.parent==HOME and len(self.folder.name)==32:
            for f in self.folder.iterdir():
                if f.is_file() and f.suffix in (".pdf",".json",".tmp"):f.unlink()
            if not any(self.folder.iterdir()):self.folder.rmdir()

class Jobs(QWidget):
    def __init__(self, open_document):
        super().__init__()
        self.open_document = open_document
        self.paths=[];self.pending=[];self.steps=[];self.proc=None
        layout=QVBoxLayout(self)
        top=QHBoxLayout();layout.addLayout(top)
        top.addWidget(btn("\u6dfb\u52a0\u6587\u4ef6",self.add));top.addWidget(btn("\u6dfb\u52a0\u6587\u4ef6\u5939",self.folder));top.addWidget(btn("\u6e05\u7a7a\u8f93\u5165",self.clear))
        self.output=QLineEdit(str(Path.home()/"Documents"/"FileCenter Results"))
        top.addWidget(QLabel("\u8f93\u51fa\u76ee\u5f55"));top.addWidget(self.output);top.addWidget(btn("\u6d4f\u89c8",self.browse))
        intro=QLabel("文件处理中心  /  批处理与工作流")
        intro.setStyleSheet("font-size:19px;font-weight:bold;padding:5px;color:#168eb5")
        layout.insertWidget(0,intro)
        info=QLabel("打开 PDF 进入编辑器，双击页面编辑文字。格式转换、图片批注与页面整理请点「经典工具」。")
        layout.insertWidget(1,info)
        self.inputs=QListWidget();self.inputs.setDragDropMode(QAbstractItemView.InternalMove);self.inputs.setSelectionMode(QAbstractItemView.ExtendedSelection);layout.addWidget(self.inputs)
        grid=QGridLayout();layout.addLayout(grid)
        self.op=QComboBox();self.op.addItems(OPS)
        self.a=QLineEdit();self.b=QLineEdit();self.font=QFontComboBox()
        self.size=QSpinBox();self.size.setRange(1,200);self.size.setValue(11)
        self.lang=QComboBox();self.lang.addItems(["en-zh","zh-en","ja-zh","zh-ja","ja-en","en-ja"])
        for i,(title,wd) in enumerate(zip(["\u64cd\u4f5c","\u53c2\u6570 / \u67e5\u627e","\u66ff\u6362\u4e3a","\u5b57\u4f53","\u5b57\u53f7","\u7ffb\u8bd1\u65b9\u5411"],[self.op,self.a,self.b,self.font,self.size,self.lang])):
            grid.addWidget(QLabel(title),i//3,2*(i%3));grid.addWidget(wd,i//3,2*(i%3)+1)
        self.removeAction=QShortcut(QKeySequence.Delete,self.inputs)
        self.removeAction.setContext(Qt.WidgetShortcut)
        self.removeAction.activated.connect(lambda:[self.inputs.takeItem(self.inputs.row(i)) for i in self.inputs.selectedItems()])
        self.hint=QLabel();layout.addWidget(self.hint);self.op.currentIndexChanged.connect(self.help);self.help()
        self.flow=QListWidget();self.flow.setMaximumHeight(95);layout.addWidget(self.flow)
        row=QHBoxLayout();layout.addLayout(row)
        for t,fun in [("\u8ffd\u52a0\u6b65\u9aa4",self.append),("\u6e05\u9664\u6b65\u9aa4",self.reset),("\u4fdd\u5b58\u6d41\u7a0b",self.export),("\u8bfb\u53d6\u6d41\u7a0b",self.load),("\u52a0\u5165\u961f\u5217",self.submit),("\u6682\u505c / \u7ee7\u7eed",self.pause),("\u53d6\u6d88\u5f53\u524d",self.cancel),("\u6e05\u7a7a\u7b49\u5f85",self.pending.clear),("\u6253\u5f00\u7ed3\u679c",lambda:os.startfile(self.output.text()))]:
            row.addWidget(btn(t,fun))
        self.progress=QProgressBar();layout.addWidget(self.progress)
        self.events=QPlainTextEdit();self.events.setReadOnly(True);layout.addWidget(self.events)
    def help(self):
        self.hint.setText({"PDF 提取页":"参数填写页码范围，例如 1-3,6","PDF 等分拆页":"参数填写每份页数，默认 1","\u56fe\u7247\u88c1\u526a":"\u5de6,\u4e0a,\u53f3,\u4e0b\uff0c\u4f8b\u5982 10,10,300,400","\u56fe\u7247\u538b\u7f29":"JPEG \u8d28\u91cf 1 \u81f3 95\uff0c\u9ed8\u8ba4 82","\u53bb\u7eaf\u8272\u80cc\u666f":"\u4ee5\u5de6\u4e0a\u50cf\u7d20\u4e3a\u79cd\u5b50\uff0c\u5bb9\u5dee\u9ed8\u8ba4 45","\u56fe\u7247\u7f29\u653e":"\u6700\u5927\u5bbdx\u9ad8\uff0c\u4f8b\u5982 1200x800","\u6279\u91cf\u91cd\u547d\u540d":"\u53c2\u6570\u586b\u5199\u524d\u7f00\uff0c\u751f\u6210\u7f16\u53f7\u526f\u672c","Word \u5206\u8282\u62c6\u5206":"\u6309\u663e\u5f0f\u5206\u9875\u7b26\u548c\u5206\u8282\u7b26\u62c6\u5206","Excel \u5408\u5e76":"\u6bcf\u5f20\u8868\u5206\u522b\u590d\u5236\u4e3a\u4e00\u4e2a\u5de5\u4f5c\u8868\uff0c\u4fdd\u7559\u5355\u5143\u683c\u503c\u548c\u516c\u5f0f\uff0c\u4e0d\u590d\u5236\u6837\u5f0f","PPT \u66ff\u6362\u5b57\u4f53":"\u53c2\u6570\u586b\u5199\u539f\u5b57\u4f53\u540d\uff0c\u7559\u7a7a\u66ff\u6362\u5168\u90e8\u663e\u5f0f\u5b57\u4f53","\u7ffb\u8bd1 PDF":"生成独立译文，完成后打开新标签页。点击「左右对照」可核对原文。","PDF \u8bc6\u522b\u6587\u5b57":"\u6309 240 DPI \u751f\u6210\u5e26\u6587\u5b57\u5c42\u7684\u56fe\u50cf\u526f\u672c","Word \u5bf9\u6bd4":"\u5bf9\u6bd4\u6b63\u6587\u3001\u56fe\u7247\u6458\u8981\u4e0e\u5e38\u7528\u7248\u5f0f\u5c5e\u6027"}.get(self.op.currentText(),"\u7ed3\u679c\u5199\u5165\u65b0\u76ee\u5f55\u3002\u53ef\u62d6\u52a8\u6587\u4ef6\u8c03\u6574\u987a\u5e8f\u3002\u591a\u6b65\u6d41\u7a0b\u5c06\u4e0a\u4e00\u6b65\u7ed3\u679c\u4f5c\u4e3a\u8f93\u5165\u3002"))
    def add(self):
        self.inputs.addItems(QFileDialog.getOpenFileNames(self,"\u9009\u62e9\u6587\u4ef6")[0])
    def folder(self):
        path=QFileDialog.getExistingDirectory(self,"\u9009\u62e9\u6587\u4ef6\u5939")
        if path:self.inputs.addItems([str(p) for p in Path(path).rglob("*") if p.is_file()])
    def clear(self):self.inputs.clear()
    def browse(self):
        path=QFileDialog.getExistingDirectory(self,"\u9009\u62e9\u8f93\u51fa\u76ee\u5f55")
        if path:self.output.setText(path)
    def options(self):
        return dict(op=self.op.currentText(),a=self.a.text(),b=self.b.text(),font=self.font.currentFont().family(),size=self.size.value(),lang=self.lang.currentText())
    def append(self):
        self.steps.append(self.options());self.flow.addItem(self.op.currentText()+"   "+self.a.text())
    def reset(self):self.steps.clear();self.flow.clear()
    def export(self):
        path=QFileDialog.getSaveFileName(self,"\u4fdd\u5b58\u6d41\u7a0b","","JSON (*.json)")[0]
        if path:serial(Path(path),self.steps or [self.options()])
    def load(self):
        path=QFileDialog.getOpenFileName(self,"\u8bfb\u53d6\u6d41\u7a0b","","JSON (*.json)")[0]
        if path:
            steps=json.loads(Path(path).read_text(encoding="utf8"))
            if not steps or not all(s["op"] in OPS for s in steps):raise ValueError("\u65e0\u6548\u6d41\u7a0b")
            self.reset();self.steps=steps
            for s in steps:self.flow.addItem(s["op"])
    def submit(self):
        paths=[self.inputs.item(i).text() for i in range(self.inputs.count())]
        if not paths:raise ValueError("\u8bf7\u6dfb\u52a0\u6587\u4ef6")
        job=dict(paths=paths,steps=list(self.steps) or [self.options()],out=str(Path(self.output.text())/(time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:5])))
        self.pending.append(job);self.events.appendPlainText("\u6392\u961f  "+job["out"]);self.start()
    def start(self):
        if self.proc or not self.pending:return
        self.job=self.pending.pop(0);self.jobfile=HOME/(uuid.uuid4().hex+".json")
        serial(self.jobfile,self.job)
        self.proc=QProcess(self);self.paused=False
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.read)
        self.proc.finished.connect(self.finish)
        self.proc.errorOccurred.connect(self.failed)
        self.proc.start(sys.executable,["-X","utf8","-B",str(ROOT/"batch.py"),str(self.jobfile)])
    def failed(self,reason):
        if reason==QProcess.FailedToStart:
            self.events.appendPlainText(self.proc.errorString())
            self.finish(1,None)
    def read(self):
        for line in bytes(self.proc.readAllStandardOutput()).decode("utf8","replace").splitlines():
            if line.split(" ")[0].isdigit():self.progress.setValue(int(line.split(" ")[0]))
            elif line.startswith(("Traceback","Error","RuntimeError","ValueError")):logging.error("%s",line)
            self.events.appendPlainText(line)
    def finish(self,code,status):
        if code:logging.error("Worker exit %s",code)
        self.events.appendPlainText(("\u5b8c\u6210  " if code==0 else "\u4e2d\u6b62\u6216\u5931\u8d25\uff0c\u7ed3\u679c\u53ef\u80fd\u4e0d\u5b8c\u6574  ")+self.job["out"])
        job = self.job
        self.jobfile.unlink(missing_ok=True);self.proc.deleteLater();self.proc=None
        last_op = job["steps"][-1]["op"]
        if code == 0 and last_op in OPS[3:6]:
            folder = Path(job["out"]) / f"{len(job['steps']):02d}_{last_op}"
            for result in sorted(folder.glob("*_translated.*")):
                try:
                    self.open_document(result)
                except Exception as exc:
                    logging.exception("Open translation %s", result)
                    self.events.appendPlainText(f"\u8bd1\u6587\u5df2\u4fdd\u5b58\uff0c\u6253\u5f00\u5931\u8d25\uff1a{result} ({exc})")
        self.start()
    def pause(self):
        if self.proc:
            import psutil
            p=psutil.Process(self.proc.processId())
            if self.paused:p.resume()
            else:p.suspend()
            self.paused=not self.paused;self.events.appendPlainText("\u6682\u505c" if self.paused else "\u7ee7\u7eed")
    def cancel(self):
        if self.proc:self.proc.kill()



class ReadPage(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.local=QGraphicsScene(self)
        self.setInteractive(False)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setBackgroundBrush(QColor("#dde3ea"))
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.factor=1
    def adjust(self,factor):
        self.factor=max(.25,min(6,factor))
        if self.scene() and self.sceneRect().width():
            k=max(1,self.viewport().width()-18)/self.sceneRect().width()*self.factor
            self.setTransform(QTransform.fromScale(k,k))
    def resizeEvent(self,e):
        super().resizeEvent(e)
        self.adjust(self.factor)
    def wheelEvent(self,e):
        if e.modifiers() & Qt.ControlModifier:
            self.adjust(self.factor*(1.2 if e.angleDelta().y()>0 else 1/1.2));e.accept()
        else:super().wheelEvent(e)

class Reader(QWidget):
    def __init__(self,files,index):
        super().__init__()
        self.files=files
        layout=QVBoxLayout(self)
        self.names=QComboBox()
        self.names.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for i,f in enumerate(files):
            self.names.addItem(f.path.name if f.path else f.title)
            self.names.setItemData(i,str(f.path or f.title),Qt.ToolTipRole)
        layout.addWidget(self.names)
        row=QHBoxLayout();layout.addLayout(row)
        self.number=QSpinBox()
        self.prev=btn("上一页",self.number.stepDown)
        self.next=btn("下一页",self.number.stepUp)
        self.fit=btn("适宽",lambda:self.page.adjust(1))
        self.info=QLabel()
        for control in [self.prev,self.number,self.next,self.fit,self.info]:
            row.addWidget(control)
        row.addStretch()
        self.stack=QStackedWidget();layout.addWidget(self.stack)
        self.page=ReadPage();self.text=QTextEdit();self.grid=QTableView()
        self.text.setReadOnly(True)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for item in [self.page,self.text,self.grid]:self.stack.addWidget(item)
        self.number.valueChanged.connect(self.display)
        self.names.setCurrentIndex(index)
        self.names.currentIndexChanged.connect(self.load)
        self.load(index)
    def load(self,i):
        f=self.files[i];self.source=f
        self.names.setToolTip(str(f.path or f.title))
        pdfmode=isinstance(f,Canvas)
        for item in [self.prev,self.number,self.next]:item.setVisible(pdfmode)
        self.fit.setVisible(isinstance(f,(Canvas,Picture)))
        self.info.setText("")
        if pdfmode:
            with QSignalBlocker(self.number):
                self.number.setRange(1,len(f.doc));self.number.setSuffix(f" / {len(f.doc)}")
                self.number.setValue(f.index+1)
            self.display()
        elif isinstance(f,Picture):
            self.show_scene(f.scene)
        elif isinstance(f,Sheet):
            self.stack.setCurrentWidget(self.grid);self.grid.setModel(f.model)
            self.info.setText("工作表  "+f.ws.title)
            self.grid.verticalScrollBar().setValue(f.grid.verticalScrollBar().value())
            self.grid.horizontalScrollBar().setValue(f.grid.horizontalScrollBar().value())
        else:
            self.stack.setCurrentWidget(self.text)
            if f.ext==".docx" and f.path and hasattr(f,"index"):
                self.info.setText("Word 正文和表格文字")
                self.text.setPlainText("\\n".join(f.editor.toPlainText() if j==f.index and not f.editor.isReadOnly() else p.text for j,p in enumerate(f.paras)))
                c=self.text.textCursor();c.movePosition(QTextCursor.NextBlock,QTextCursor.MoveAnchor,max(0,f.index))
                self.text.setTextCursor(c)
            else:
                self.text.setHtml(f.editor.toHtml())
                self.text.verticalScrollBar().setValue(f.editor.verticalScrollBar().value())
    def show_scene(self,scene):
        self.stack.setCurrentWidget(self.page)
        self.page.setScene(scene);self.page.setSceneRect(scene.sceneRect())
        self.page.adjust(1);self.page.verticalScrollBar().setValue(0)
    def display(self):
        f=self.source;n=self.number.value()-1
        self.prev.setEnabled(n>0);self.next.setEnabled(n+1<len(f.doc))
        if n==f.index and not f.continuous:
            self.show_scene(f.scene())
            return
        p=f.doc[n];scale=min(3,4200/max(p.rect.width,p.rect.height))
        pix=picture(p,scale)
        scene=self.page.local;scene.clear();scene.addPixmap(pix)
        scene.setSceneRect(QRectF(pix.rect()));self.show_scene(scene)

class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_VERSION)
        self.setWindowIcon(QIcon(str(ROOT.parent/"filecenter.ico")))
        self.resize(1390,900)
        self.clip=[];self.busy=False
        self.tabs=QTabWidget();self.tabs.setTabsClosable(True);self.tabs.setMovable(False)
        self.setCentralWidget(self.tabs)
        self.jobs=Jobs(self.route);self.tabs.addTab(self.jobs,"\u6279\u5904\u7406\u4e0e\u5de5\u4f5c\u6d41")
        self.tabs.tabBar().setTabButton(0,QTabBar.RightSide,None)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.build_tools()
        self.tabs.currentChanged.connect(self.sync)
        self.left=QDockWidget("\u9875\u9762",self);self.right=QDockWidget("\u6587\u5b57\u5c5e\u6027\u4e0e\u5386\u53f2",self)
        self.addDockWidget(Qt.LeftDockWidgetArea,self.left);self.addDockWidget(Qt.RightDockWidgetArea,self.right)
        box=QWidget();l=QVBoxLayout(box)
        self.thumbs=QListWidget();self.thumbs.setIconSize(QSize(112,130))
        self.thumbs.itemClicked.connect(lambda item:self.call("go",item.data(Qt.UserRole)))
        self.page=QSpinBox();self.page.editingFinished.connect(lambda:self.call("go",self.page.value()-1))
        l.addWidget(self.page);l.addWidget(self.thumbs)
        row=QHBoxLayout();row.addWidget(btn("\u4e0a\u4e00\u9875",lambda:self.step(-1)));row.addWidget(btn("\u4e0b\u4e00\u9875",lambda:self.step(1)));l.addLayout(row)
        l.addWidget(btn("\u9002\u5408\u7a97\u53e3",self.fit));self.left.setWidget(box);box.setMaximumWidth(185)
        right=QWidget();v=QVBoxLayout(right);right.setMaximumWidth(312)
        self.original=QLabel("单击文字编辑，双击空白处新增");self.original.setWordWrap(True);v.addWidget(self.original)
        self.face=QComboBox();self.face.setEditable(True);self.face.addItems(["\u6cbf\u7528\u539f\u5b57\u4f53",*catalog()])
        self.face.setInsertPolicy(QComboBox.NoInsert);self.face.completer().setFilterMode(Qt.MatchContains)
        self.face.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);self.face.setMinimumContentsLength(16);v.addWidget(self.face)
        self.face.activated.connect(lambda *_:self.switch_face())
        self.face.lineEdit().returnPressed.connect(lambda:self.switch_face() if self.face.hasFocus() else None)
        allfont=QPushButton("整框换字体");allfont.clicked.connect(lambda:self.switch_face(True));v.addWidget(allfont)
        self.face.setToolTip("拖选后换字体，未选中时设置接下来输入的字体。按 Alt 拖动文本框。")
        self.fields=[]
        grid=QGridLayout();v.addLayout(grid)
        for i,k in enumerate(["\u5b57\u53f7","\u5b57\u8ddd","\u884c\u8ddd","\u5bbd\u5ea6","\u6a2a\u5750\u6807","\u7eb5\u5750\u6807","\u9ad8\u5ea6"]):
            f=QDoubleSpinBox();f.setRange(-100 if i==1 else 0,20000);f.setDecimals(2)
            if i==6:f.setReadOnly(True)
            self.fields.append(f);grid.addWidget(QLabel(k),i//2,2*(i%2));grid.addWidget(f,i//2,2*(i%2)+1)
        self.color=QLineEdit("#161f32");grid.addWidget(self.color,3,3);grid.addWidget(btn("\u989c\u8272",self.pick),3,2)
        self.align=QComboBox();self.align.addItems(["\u5de6\u5bf9\u9f50","\u5c45\u4e2d","\u53f3\u5bf9\u9f50"]);v.addWidget(self.align)
        r=QHBoxLayout();r.addWidget(btn("\u5e94\u7528\u5c5e\u6027",self.apply));r.addWidget(btn("\u683c\u5f0f\u5237",self.brush));v.addLayout(r)
        r=QHBoxLayout()
        for i,title in enumerate(["\u6c34\u5e73\u5c45\u4e2d","\u5782\u76f4\u5c45\u4e2d","\u5355\u5143\u683c\u5c45\u4e2d"]):r.addWidget(btn(title,lambda i=i:self.center(i)))
        v.addLayout(r)
        self.snap=QCheckBox("\u8f85\u52a9\u7ebf\u5438\u9644");self.snap.setChecked(True);self.snap.toggled.connect(self.setsnap);v.addWidget(self.snap)
        v.addWidget(btn("\u63d0\u4ea4\u6587\u672c\u6846   Ctrl+Enter",lambda:self.call("commit")))
        v.addWidget(btn("\u653e\u5f03\u672a\u63d0\u4ea4\u6587\u672c\u6846",self.discard))
        v.addWidget(QLabel("\u5386\u53f2\u8bb0\u5f55   \u00b7   \u53cc\u51fb\u6062\u590d"))
        self.history=HistoryList()
        self.history.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.history.setSelectionRectVisible(True)
        self.history.setDragEnabled(False)
        self.history.itemDoubleClicked.connect(lambda item:self.rollback(self.history.row(item)))
        self.history.itemSelectionChanged.connect(self.update_history_delete)
        v.addWidget(self.history)
        self.history_delete=btn("\u5220\u9664\u9009\u4e2d\u8bb0\u5f55",self.delete_history)
        self.history_delete.setEnabled(False)
        v.addWidget(self.history_delete)
        self.right.setWidget(right)
        self.annotations=pdf_finish.AnnotationPanel(self)
        self.addDockWidget(Qt.RightDockWidgetArea,self.annotations)
        self.tabifyDockWidget(self.right,self.annotations)
        self.annotations.hide()
        self.setAcceptDrops(True);self.theme();self.sync();self.panel(Matrix)

    def build_tools(self):
        self.shelf=HOME/"shelf"
        self.shelf.mkdir(exist_ok=True)
        self.ink=QComboBox(self)
        self.ink.hide()
        self.ink.addItems(["\u9009\u62e9","\u9ad8\u4eae","\u4e0b\u5212\u7ebf","\u77e9\u5f62","\u624b\u7ed8","\u56fe\u7247","\u6587\u672c\u6846","\u4fbf\u7b7e","\u5220\u9664\u7ebf","\u7f16\u8f91\u9875\u5185\u56fe\u7247"])
        self.tool_rules=[]
        self.drawing_actions={}
        header=self.addToolBar("\u5de5\u4f5c\u53f0")
        header.setMovable(False)
        header.setFloatable(False)
        self.tool_tabs=QTabBar()
        self.tool_tabs.setObjectName("toolCategories")
        self.tool_tabs.setExpanding(False)
        header.addWidget(self.tool_tabs)
        header.addSeparator()

        def action(bar,text,func,rule=None,shortcuts=()):
            item=QAction(text,self)
            item.triggered.connect(lambda checked=False:func())
            if shortcuts:
                item.setShortcuts([QKeySequence(s) for s in shortcuts])
                self.addAction(item)
            bar.addAction(item)
            if rule:self.tool_rules.append((item,rule))
            return item

        action(header,"\u6253\u5f00\u6587\u4ef6",self.open_files,shortcuts=("Ctrl+O",))
        action(header,"\u6682\u5b58\u5f53\u524d",lambda:self.call("save"),"save",("Ctrl+S",))
        action(header,"\u6682\u5b58\u533a",self.browse_stage)
        action(header,"\u603b\u4fdd\u5b58\u5230\u684c\u9762",self.publish)
        self.addToolBarBreak()
        self.tool_bars=[]

        def section(label):
            bar=self.addToolBar(label)
            bar.setObjectName(label)
            bar.setMovable(False)
            bar.setFloatable(False)
            bar.hide()
            self.tool_bars.append(bar)
            self.tool_tabs.addTab(label)
            return bar

        def item(text,func,rule=None,shortcuts=()):
            return action(bar,text,func,rule,shortcuts)

        def call(text,name,rule="edit",*args):
            return item(text,lambda:self.call(name,*args),rule)

        def draw(label,mode):
            button=item(label,lambda:self.activate_drawing(mode),"edit")
            button.setCheckable(True)
            self.drawing_actions[mode]=button

        bar=section("\u6587\u4ef6")
        self.recent=QMenu(self);self.recent.aboutToShow.connect(self.rebuild)
        recent=QToolButton()
        recent.setText("\u6700\u8fd1")
        recent.setMenu(self.recent)
        recent.setPopupMode(QToolButton.InstantPopup)
        bar.addWidget(recent)
        item("\u53e6\u5b58",lambda:self.call("save",True),"save",("Ctrl+Shift+S",))
        item("PDF \u52a0\u5bc6\u53e6\u5b58",self.encrypt_pdf_copy,"edit")
        bar.addSeparator()
        item("\u65b0\u5efa Word",lambda:self.attach(Text(self)))
        item("\u65b0\u5efa\u8868\u683c",lambda:self.attach(Sheet(self)))
        item("\u65b0\u5efa\u7b14\u8bb0",lambda:self.attach(Text(self,None,".md")))
        item("\u6253\u5f00\u56fe\u7247\u6216\u97f3\u89c6\u9891",self.open_files)
        item("\u4f7f\u7528\u8bf4\u660e",self.guide)

        bar=section("\u7f16\u8f91\u4e0e\u63d2\u5165")
        draw("\u7f16\u8f91\u9875\u5185\u56fe\u7247",9)
        item("\u626b\u63cf\u6587\u5b57\u6821\u5bf9",self.open_scan_editor,"scan")
        item("\u56fe\u7247\u548c\u626b\u63cf\u5de5\u5177",self.open_image_tools,"scan")
        bar.addSeparator()
        draw("\u9009\u62e9\u4e0e\u7f16\u8f91",0)
        self.pick_text=item("\u6846\u9009\u6587\u5b57",self.toggle_text_pick,"pdf")
        self.pick_text.setCheckable(True)
        item("\u5168\u9009\u672c\u9875",lambda:self.call("select_pdf_text",False),"pdf")
        item("\u5168\u9009\u5168\u6587",lambda:self.call("select_pdf_text",True),"pdf")
        item("\u590d\u5236\u6587\u5b57",lambda:self.active().text_selection.copy(),"pdf")
        bar.addSeparator()
        self.bold_action=item("\u52a0\u7c97",self.toggle_bold,"edit",("Ctrl+B",))
        self.bold_action.setToolTip("\u5207\u6362\u6240\u9009\u6587\u5b57\u7684\u7c97\u4f53 (Ctrl+B)")
        draw("\u63d2\u5165\u6587\u672c\u6846",6)
        self.move_text=item("\u79fb\u52a8\u6587\u672c\u6846",self.move_text_mode,"edit")
        self.move_text.setCheckable(True)
        draw("\u63d2\u5165\u56fe\u7247",5)
        item("\u5e94\u7528\u7f16\u8f91",lambda:self.call("commit"),"edit",("Ctrl+Return",))
        bar.addSeparator()
        call("\u6dfb\u52a0\u6c34\u5370","add_watermark")
        call("\u79fb\u9664\u6c34\u5370","remove_watermark")
        bar.addSeparator()
        item("\u64a4\u9500",lambda:self.undo(-1),"undo",("Ctrl+Z",))
        item("\u91cd\u505a",lambda:self.undo(1),"undo",("Ctrl+Y","Ctrl+Shift+Z"))
        item("\u67e5\u627e",lambda:self.call("locate"),"find",("Ctrl+F",))
        item("\u66ff\u6362",lambda:self.call("locate",True),"find",("Ctrl+H",))

        bar=section("\u9875\u9762")
        self.continuous_action=item("\u8fde\u7eed\u9605\u8bfb",lambda:self.call("set_reading",True),"pdf")
        self.single_action=item("\u6574\u9875\u5207\u6362",lambda:self.call("set_reading",False),"pdf")
        self.continuous_action.setCheckable(True)
        self.single_action.setCheckable(True)
        bar.addSeparator()
        item("\u5de6\u53f3\u5bf9\u7167\u4e0e\u7ec4\u9875",self.compare_files,shortcuts=("F8",))
        item("\u524d\u540e\u5bf9\u6bd4",lambda:self.call("diff"),"pdf")
        bar.addSeparator()
        item("\u9875\u7801\u4e0e\u9875\u7709\u9875\u811a",lambda:pdf_finish.page_furniture(self.active()),"edit")
        item("\u4e66\u7b7e",lambda:pdf_finish.bookmarks(self.active()),"pdf")
        item("\u88c1\u8fb9\u7ea0\u504f\u4e0e\u5c3a\u5bf8",lambda:pdf_finish.layout_dialog(self.active()),"edit")
        bar.addSeparator()
        for label,key in [("\u63d2\u5165\u7a7a\u767d\u9875","blank"),("\u5bfc\u5165 PDF","import"),("\u5220\u9664\u5f53\u524d\u9875","delete")]:
            call(label,"page_action","edit",key)
        call("\u63d0\u53d6\u9875\u9762","extract_pages","pdf")
        call("\u66ff\u6362\u5f53\u524d\u9875","replace_page")
        bar.addSeparator()
        for label,key in [("\u5411\u524d\u79fb","prev"),("\u5411\u540e\u79fb","next"),("\u5de6\u65cb\u8f6c","rotate_left"),("\u53f3\u65cb\u8f6c","rotate")]:
            call(label,"page_action","edit",key)
        call("\u9875\u9762\u5012\u5e8f","reverse_pages")
        bar.addSeparator()
        item("\u5408\u5e76 PDF",lambda:self.select_batch_operation("PDF \u5408\u5e76"))
        item("\u62c6\u5206 PDF",lambda:self.select_batch_operation("PDF \u7b49\u5206\u62c6\u9875"))

        bar=section("\u6279\u6ce8")
        for label,mode in [("\u9ad8\u4eae",1),("\u4e0b\u5212\u7ebf",2),("\u5220\u9664\u7ebf",8),("\u77e9\u5f62\u6846",3),("\u624b\u7ed8",4),("\u6dfb\u52a0\u4fbf\u7b7e",7)]:
            draw(label,mode)
        item("\u9000\u51fa\u6807\u6ce8",lambda:self.select_drawing(0),"edit")
        bar.addSeparator()
        item("\u6279\u6ce8\u7ba1\u7406",self.show_annotations,"pdf")

        bar=section("\u8f6c\u6362\u4e0e\u5de5\u5177")
        item("\u8f6c\u6362\u77e9\u9635",lambda:self.panel(Matrix))
        item("\u6279\u5904\u7406\u4e0e OCR",lambda:self.tabs.setCurrentIndex(0))
        item("\u6587\u4ef6\u4e0e\u6587\u732e",lambda:self.panel(Library))
        call("\u8bc6\u522b\u8868\u683c","tables","pdf")
        self.redact=item("\u6846\u9009\u8131\u654f",self.redact_mode,"pdf")
        self.redact.setCheckable(True)
        item("\u7ecf\u5178\u5de5\u5177",self.legacy)
        item("\u5168\u5c4f",lambda:self.showNormal() if self.isFullScreen() else self.showFullScreen(),shortcuts=("F11",))
        self.dark=item("\u6df1\u8272",self.theme);self.dark.setCheckable(True)
        item("\u8bca\u65ad",self.diagnose)

        def show_group(index):
            self.select_drawing(0)
            for i,toolbar in enumerate(self.tool_bars):
                toolbar.setVisible(i==index)

        self.ink.currentIndexChanged.connect(lambda index:
            [button.setChecked(index==mode and not self.move_text.isChecked()) for mode,button in self.drawing_actions.items()])
        self.tool_tabs.currentChanged.connect(show_group)
        show_group(0)

    def open_image_tools(self):
        source=self.tabs.currentWidget()
        is_pdf=isinstance(source,Canvas)
        if isinstance(source,Picture) or (is_pdf and not source.locked):
            if is_pdf:
                source.commit()
            image_tools.ImageTools(self,source,is_pdf,0).exec()

    def open_scan_editor(self):
        source=self.tabs.currentWidget()
        if isinstance(source,Picture) or (isinstance(source,Canvas) and not source.locked):
            scan_editor.open_scan_editor(self,source,isinstance(source,Picture),picture)

    def activate_drawing(self,mode):
        canvas=self.active()
        if canvas is not None:
            if canvas.continuous:
                canvas.set_reading(False,fit=False)
            canvas.set_text_pick(False)
            self.update_reading_tools(canvas)
        self.select_drawing(mode)

    def toggle_text_pick(self):
        canvas=self.active()
        if canvas is not None:
            self.select_drawing(0)
            canvas.set_text_pick(self.pick_text.isChecked())
            if canvas.continuous:
                canvas.reader.setFocus()

    def update_reading_tools(self,canvas):
        self.continuous_action.setChecked(bool(canvas and canvas.continuous))
        self.single_action.setChecked(bool(canvas and not canvas.continuous))
        self.pick_text.setChecked(bool(canvas and canvas.text_pick))

    def select_drawing(self,mode):
        self.move_text.setChecked(False)
        self.redact.setChecked(False)
        self.ink.setCurrentIndex(mode)
        for key,button in self.drawing_actions.items():
            button.setChecked(key==mode)
        if mode==9:
            self.statusBar().showMessage("\u5355\u51fb\u9009\u4e2d\u4e00\u5f20\u56fe\uff0c\u6216\u6309\u4f4f\u5de6\u952e\u62d6\u51fa\u8981\u4fee\u6539\u7684\u56fe\u7247\u533a\u57df\u3002")
        elif mode:
            self.statusBar().showMessage("\u5728\u9875\u9762\u4e0a\u6309\u4f4f\u5de6\u952e\u62d6\u51fa\u8303\u56f4\u3002")

    def show_annotations(self):
        self.annotations.show()
        self.annotations.raise_()
        self.annotations.refresh(force=True)

    def select_batch_operation(self,operation):
        if self.jobs.steps and QMessageBox.question(
                self,"\u5207\u6362\u6279\u5904\u7406\u64cd\u4f5c",
                "\u6279\u5904\u7406\u4e2d\u5df2\u6709\u5de5\u4f5c\u6d41\u6b65\u9aa4\u3002\u8981\u6e05\u9664\u5f53\u524d\u6b65\u9aa4\uff0c\u5207\u6362\u5230\u9009\u4e2d\u7684\u64cd\u4f5c\u5417\uff1f",
                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
            return
        if self.jobs.steps:
            self.jobs.reset()
        self.jobs.op.setCurrentText(operation)
        self.tabs.setCurrentWidget(self.jobs)

    def move_text_mode(self):
        checked=self.move_text.isChecked()
        self.activate_drawing(0)
        self.move_text.setChecked(checked)
        self.redact.setChecked(False)
        self.ink.setCurrentIndex(0)
        self.drawing_actions[0].setChecked(not self.move_text.isChecked())
        if self.move_text.isChecked():
            self.statusBar().showMessage("\u6309\u4f4f\u6587\u672c\u6846\u76f4\u63a5\u62d6\u52a8\uff0c\u6216\u62d6\u52a8\u53f3\u4e0b\u89d2\u8c03\u5bbd\u3002")

    def redact_mode(self):
        checked=self.redact.isChecked()
        self.activate_drawing(0)
        self.redact.setChecked(checked)
        self.move_text.setChecked(False)
        self.ink.setCurrentIndex(0)

    def theme(self):
        dark=self.dark.isChecked()
        bg,fg,card,edge=("#172331","#edf4fb","#233448","#41556c") if dark else ("#edf2f7","#182f47","#ffffff","#d2dce6")
        self.setStyleSheet(f"""QMainWindow,QDockWidget,QWidget{{background:{bg};color:{fg};font: 10pt 'Microsoft YaHei UI'}}
        QToolBar{{spacing:3px;padding:5px}} QLineEdit,QSpinBox,QDoubleSpinBox,QListWidget,QPlainTextEdit,QComboBox,QPushButton,QToolButton{{background:{card};border:1px solid {edge};border-radius:4px;padding:5px}}
        QToolButton:hover,QPushButton:hover,QToolButton:checked,QTabBar::tab:selected,QListWidget::item:selected{{background:#136d9c;color:white}}
        QTabBar::tab{{padding:8px 14px}}
        QTabBar#toolCategories::tab{{border-bottom:3px solid transparent;font-weight:600}}
        QTabBar#toolCategories::tab:selected{{background:{card};color:{fg};border-bottom:3px solid #199f95}}
        QDockWidget::title{{padding:6px}} QProgressBar::chunk{{background:#199f95}} """)
    def panel(self,cls):
        for i in range(1,self.tabs.count()):
            if isinstance(self.tabs.widget(i),cls):
                self.tabs.setCurrentIndex(i);return self.tabs.widget(i)
        return self.attach(cls(self))
    def attach(self,p):
        self.tabs.setCurrentIndex(self.tabs.addTab(p,p.title))
        return p
    def route(self,path):
        path=Path(path).resolve()
        if not path.is_file():raise FileNotFoundError(path)
        ext=path.suffix.lower()
        if ext==".pdf":return self.open_pdf(path)
        for i in range(1,self.tabs.count()):
            if path in (self.tabs.widget(i).path,getattr(self.tabs.widget(i),"original_path",None)):
                self.tabs.setCurrentIndex(i);return
        if ext in (".docx",".txt",".md",".bib",".tex"):widget=Text(self,path)
        elif ext in (".xlsx",".csv"):widget=Sheet(self,path)
        elif ext in (".png",".jpg",".jpeg",".bmp",".webp",".tif",".tiff"):widget=Picture(self,path)
        elif ext in (".mp4",".mkv",".avi",".mov",".mp3",".wav",".flac",".m4a",".webm",".aac"):widget=Media(self,path)
        else:
            m=self.panel(Matrix);m.files.addItem(str(path));m.filter.setCurrentText(__import__("filecenter").type_of(path) or "全部");return
        self.attach(widget)
        settings.setValue("recent",([str(path)]+[n for n in settings.value("recent",[],type=list) if n!=str(path)])[:12])
    def encrypt_pdf_copy(self, canvas=None, parent=None):
        canvas = self.active() if canvas is None else canvas
        if canvas is None or canvas.locked:
            return False
        parent = parent or self
        dialog = QDialog(parent)
        dialog.setWindowTitle("PDF \u52a0\u5bc6\u53e6\u5b58")
        form = QFormLayout(dialog)
        first = QLineEdit()
        second = QLineEdit()
        for field in (first, second):
            field.setEchoMode(QLineEdit.Password)
            field.setInputMethodHints(Qt.ImhHiddenText | Qt.ImhNoPredictiveText)
        form.addRow("\u6253\u5f00\u5bc6\u7801", first)
        form.addRow("\u786e\u8ba4\u5bc6\u7801", second)
        hint = QLabel()
        hint.setWordWrap(True)
        form.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("\u9009\u62e9\u4fdd\u5b58\u4f4d\u7f6e")
        buttons.button(QDialogButtonBox.Cancel).setText("\u53d6\u6d88")
        form.addRow(buttons)

        def accept_password():
            value = first.text()
            if not value.strip() or "\x00" in value or len(value.encode("utf-8")) > 40:
                hint.setText("\u8bf7\u8f93\u5165\u975e\u7a7a\u5bc6\u7801\uff0c\u6700\u591a 40 \u4e2a UTF-8 \u5b57\u8282\u3002")
            elif value != second.text():
                hint.setText("\u4e24\u6b21\u8f93\u5165\u7684\u5bc6\u7801\u4e0d\u4e00\u81f4\u3002")
            else:
                dialog.accept()

        buttons.accepted.connect(accept_password)
        buttons.rejected.connect(dialog.reject)
        first.setFocus()
        if dialog.exec() != QDialog.Accepted:
            dialog.deleteLater()
            return False
        password = first.text()
        first.clear()
        second.clear()
        dialog.deleteLater()

        desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        default = desktop / (canvas.path.stem + "_\u52a0\u5bc6.pdf")
        name, _ = QFileDialog.getSaveFileName(parent, "\u4fdd\u5b58\u52a0\u5bc6\u526f\u672c", str(default), "PDF (*.pdf)", options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return False
        target = Path(name)
        if not target.suffix:
            target = target.with_suffix(".pdf")
        target = target.resolve()
        if target.suffix.lower() != ".pdf" or HOME in target.parents:
            QMessageBox.warning(parent, "\u4fdd\u5b58\u4f4d\u7f6e\u65e0\u6548", "\u8bf7\u5728\u5de5\u4f5c\u53f0\u5185\u90e8\u76ee\u5f55\u4ee5\u5916\u9009\u62e9 .pdf \u6587\u4ef6\u3002")
            return False
        if target.exists():
            QMessageBox.warning(parent, "\u6587\u4ef6\u5df2\u5b58\u5728", "\u8bf7\u9009\u62e9\u4e00\u4e2a\u65b0\u6587\u4ef6\u540d\u3002")
            return False

        from pdftools import encrypt_pdf
        canvas.commit()
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".pdf-encrypt-") as folder:
            encrypted = Path(folder) / "encrypted.pdf"
            encrypt_pdf(canvas.file, password, encrypted)
            with pdf.open(encrypted) as check:
                if not check.needs_pass or not check.authenticate(password) or check.is_repaired or len(check) != len(canvas.doc):
                    raise ValueError("\u52a0\u5bc6\u526f\u672c\u6821\u9a8c\u5931\u8d25\uff0c\u6587\u4ef6\u672a\u5bfc\u51fa\u3002")
            # Windows rename fails if another process has created the destination.
            encrypted.rename(target)
        self.statusBar().showMessage("\u52a0\u5bc6\u526f\u672c\u5df2\u4fdd\u5b58  " + str(target))
        QMessageBox.information(parent, "\u52a0\u5bc6\u5b8c\u6210", "\u5df2\u4fdd\u5b58\u52a0\u5bc6\u526f\u672c\uff1a\n" + str(target))
        return True

    def guide(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(ROOT/"manual.html"))):
            raise ValueError("请打开桌面的《文件处理中心使用说明》")
    def stage(self,a):
        if isinstance(a,Canvas):
            if a.locked:raise ValueError("签名文档只读")
            a.commit()
        old=a.path
        if old and old.parent.parent==self.shelf:
            dest=old
            if not a.dirty() and dest.exists():
                self.statusBar().showMessage("没有新修改，文件已在暂存区");return True
        else:
            name=old.name if old else a.title
            if not old and Path(name).suffix.lower()!=a.ext:name=Path(name).with_suffix(a.ext).name
            dest=self.shelf/uuid.uuid4().hex/name
        with tempfile.TemporaryDirectory(dir=self.shelf,prefix="writing-") as td:
            tmp=Path(td)/dest.name
            if isinstance(a,Canvas):save_pdf(a.doc,tmp)
            else:
                a.write(tmp)
                if hasattr(a,"verify"):a.verify(tmp)
            dest.parent.mkdir(exist_ok=True)
            tmp.replace(dest)
        if old and old!=dest:a.original_path=old
        a.path=dest
        if isinstance(a,Canvas):
            if a.assembly_pending:
                a.snapshot("\u7ec4\u9875\u6682\u5b58")
            a.saved=a.current;a.draft()
        else:
            a.changed=False;a.title=dest.name
        i=self.tabs.indexOf(a)
        self.tabs.setTabText(i,dest.name);self.tabs.setTabToolTip(i,"暂存区 · "+str(dest))
        self.statusBar().showMessage("已暂存  "+dest.name+"    需要导出时请点「总保存到桌面」")
        return True
    def staged(self):
        items=[]
        for folder in self.shelf.iterdir():
            if not folder.is_dir() or len(folder.name)!=32:continue
            for f in folder.iterdir():
                if not f.is_file() or f.name==".sent":continue
                stamp=str(f.stat().st_mtime_ns)
                marker=folder/".sent"
                sent=marker.exists() and marker.read_text("utf8")==stamp
                items.append((f,sent,stamp))
        return sorted(items,key=lambda item:int(item[2]),reverse=True)
    def browse_stage(self):
        d=QDialog(self);d.setWindowTitle("暂存区");d.resize(680,420)
        v=QVBoxLayout(d);v.addWidget(QLabel("双击文件继续编辑。总保存会导出所有待导出文件。"))
        view=QListWidget();v.addWidget(view)
        empty=QLabel("暂存区为空。编辑文件后请点「暂存当前」。");v.addWidget(empty)

        def refresh():
            view.clear()
            for f,sent,stamp in self.staged():
                date=time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(int(stamp)/1e9))
                item=QListWidgetItem(("已导出" if sent else "待导出")+"    "+date+"    "+f.name)
                item.setData(Qt.UserRole,str(f));item.setData(Qt.UserRole+1,stamp)
                item.setToolTip(str(f));view.addItem(item)
            empty.setVisible(view.count()==0)

        def resume():
            if view.currentItem():
                self.route(Path(view.currentItem().data(Qt.UserRole)));d.accept()

        def clear_selected():
            item=view.currentItem()
            if not item:return
            f=Path(item.data(Qt.UserRole))
            stamp=item.data(Qt.UserRole+1)
            if self.clear_staged(d,f,stamp):
                back.setFocus();refresh()

        view.itemDoubleClicked.connect(lambda *_:resume())
        controls=QHBoxLayout();v.addLayout(controls)
        reopen=btn("继续编辑",resume)
        clear=btn("清空当前",clear_selected)
        controls.addWidget(reopen);controls.addWidget(clear);controls.addStretch()
        back=btn("返回",d.reject);controls.addWidget(back)
        def enable_actions():
            enabled=view.currentItem() is not None
            reopen.setEnabled(enabled);clear.setEnabled(enabled)
        view.currentItemChanged.connect(lambda *_:enable_actions())
        back.setFocus();refresh();enable_actions();d.exec();d.deleteLater()

    def clear_staged(self,parent,path,stamp):
        folder=path.parent
        opened=[i for i in range(1,self.tabs.count()) if getattr(self.tabs.widget(i),"path",None)==path]
        if any(self.tabs.widget(i).dirty() for i in opened):
            QMessageBox.information(parent,"清空当前","这个文件还有未暂存的修改。请先返回编辑页，暂存或放弃修改。")
            return False
        prompt=f"将暂存文件「{path.name}」移到回收站？"
        if opened:prompt+="\\n对应的标签页也会关闭。"
        if QMessageBox.question(parent,"清空当前",prompt,QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
            return False
        try:
            if (folder.parent!=self.shelf or folder.resolve()!=self.shelf.resolve()/folder.name
                or len(folder.name)!=32 or any(c not in "0123456789abcdef" for c in folder.name)
                or path.is_symlink() or path.name==".sent"
                or set(folder.iterdir())-{path,folder/".sent"}
                or str(path.stat().st_mtime_ns)!=stamp):
                raise ValueError("暂存项已变化，请关闭暂存区后重新打开。")
            item=QFile(str(folder))
            if not item.moveToTrash():
                raise OSError(item.errorString())
        except (OSError,ValueError) as exc:
            QMessageBox.warning(parent,"清空失败",str(exc))
            return False
        for i in reversed(opened):self.close_tab(i)
        self.statusBar().showMessage("已移到回收站  "+path.name)
        return True

    def publish(self):
        for i in range(1,self.tabs.count()):
            a=self.tabs.widget(i)
            if isinstance(a,(Canvas,Text,Sheet,Picture)) and a.dirty():
                try:self.stage(a)
                except Exception:
                    self.tabs.setCurrentIndex(i);raise
        pending=[(f,t) for f,sent,t in self.staged() if not sent]
        if not pending:
            QMessageBox.information(self,"总保存","没有待导出的修改。");return
        desktop=Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        target=desktop/time.strftime("工作台成果-%Y%m%d-%H%M%S")
        if target.exists():target=desktop/(target.name+"-"+uuid.uuid4().hex[:6])
        with tempfile.TemporaryDirectory(dir=desktop,prefix=".filecenter-") as td:
            folder=Path(td)/"ready";folder.mkdir()
            for f,stamp in pending:
                dest=folder/f.name;n=2
                while dest.exists():
                    dest=folder/(f.stem+" ("+str(n)+")"+f.suffix);n+=1
                shutil.copyfile(f,dest)
                if str(f.stat().st_mtime_ns)!=stamp or f.stat().st_size!=dest.stat().st_size:
                    raise ValueError("暂存文件发生变化，请重新总保存")
            folder.rename(target)
        for f,stamp in pending:(f.parent/".sent").write_text(stamp,"utf8")
        self.statusBar().showMessage(f"已导出 {len(pending)} 个文件到 {target}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
    def compare_files(self):
        files=[self.tabs.widget(i) for i in range(self.tabs.count()) if isinstance(self.tabs.widget(i),(Canvas,Text,Sheet,Picture))]
        d=QDialog(self)
        d.setWindowTitle("\u5de6\u53f3\u5bf9\u7167\u4e0e\u7ec4\u9875")
        layout=QVBoxLayout(d)
        bar=QHBoxLayout();layout.addLayout(bar)
        stack=QStackedWidget();layout.addWidget(stack)
        def is_blank(widget):
            if not isinstance(widget,Canvas) or widget.locked or widget.dirty() or len(widget.doc)!=1:
                return False
            page=widget.doc[0]
            return not page.get_bboxlog() and not any(page.annots()) and not any(page.widgets())

        if len(files) >= 2:
            current=self.tabs.currentWidget()
            right=files.index(current) if current in files else len(files)-1
            left=max(0,right-1)
            right=right or 1
            if is_blank(files[right]) and not is_blank(files[left]):
                left,right=right,left
            reading=QWidget()
            row=QVBoxLayout(reading)
            split=QSplitter(Qt.Horizontal);split.setChildrenCollapsible(False);split.setHandleWidth(7)
            for i in (left,right):split.addWidget(Reader(files,i))
            split.setSizes([600,600]);row.addWidget(split)
            stack.addWidget(reading)
            def read_mode():
                for i in (0,1):
                    reader=split.widget(i)
                    page=reader.number.value()
                    reader.load(reader.names.currentIndex())
                    if isinstance(reader.source,Canvas):
                        reader.number.setValue(page)
                stack.setCurrentWidget(reading)
            read_button=btn("\u5bf9\u7167\u9605\u8bfb",read_mode)
            bar.addWidget(read_button)
            swap=btn("\u4ea4\u6362\u5de6\u53f3",lambda:split.insertWidget(0,split.widget(1)))
            bar.addWidget(swap)
        else:
            left=0 if files and is_blank(files[0]) else -1
            right=0 if files and left<0 else -1
        assembly=None
        def open_assembly():
            nonlocal assembly
            if assembly is None:
                readers=[split.widget(i) for i in (0,1)] if len(files)>=2 else None
                pair=[reader.names.currentIndex() for reader in readers] if readers else [left,right]
                assembly=PageAssembly(self, Canvas, (Text, Sheet, Picture), files, *pair, HOME, picture)
                stack.addWidget(assembly)
                if readers:
                    for reader,pane in zip(readers,(assembly.left,assembly.right)):
                        if isinstance(reader.source,Canvas) and pane.canvas is reader.source:
                            pane.number.setValue(reader.number.value())
            stack.setCurrentWidget(assembly)
        bar.addWidget(btn("\u62d6\u9875\u7ec4\u9875",open_assembly))
        bar.addStretch()
        bar.addWidget(btn("\u8fd4\u56de\u5de5\u4f5c\u53f0",d.reject))
        if len(files) >= 2:
            stack.currentChanged.connect(lambda _:swap.setEnabled(stack.currentWidget() is reading))
        else:
            open_assembly()
        shortcut=QShortcut(QKeySequence("F8"),d);shortcut.activated.connect(d.reject)
        d.setWindowState(Qt.WindowMaximized)
        try:d.exec()
        finally:
            if assembly is not None:
                assembly.close_previews()
            d.deleteLater()

    def legacy(self):
        exe=ROOT.parent/"dist/filecenter_gui.exe"
        if exe.is_file():
            subprocess.Popen([str(exe)],cwd=exe.parent)
        else:
            subprocess.Popen([sys.executable,str(ROOT.parent/"filecenter_gui.pyw")],cwd=ROOT.parent)
    def active(self):
        w=self.tabs.currentWidget()
        return w if isinstance(w,Canvas) else None
    def call(self,name,*args):
        widget=self.tabs.currentWidget()
        if isinstance(widget,Panel):
            if name=="save" and not hasattr(widget,"write"):return
            if hasattr(widget,name):return getattr(widget,name)(*args)
        elif self.active():
            canvas=self.active()
            if canvas.continuous and name=="locate":
                canvas.set_reading(False,fit=False)
            result=getattr(canvas,name)(*args)
            if name=="commit":canvas.finish_reading_edit()
            return result
    def setsnap(self,on):
        if self.active():self.active().snap=on
    def step(self,n):
        if self.active():self.active().go(self.active().index+n)
    def fit(self):
        a=self.active()
        if a:
            if a.continuous:
                a.reader.zoom_by(1/a.reader.factor)
            else:
                a.fit_page()
    def rebuild(self):
        self.recent.clear()
        for name in settings.value("recent",[],type=list):
            self.recent.addAction(name,lambda checked=False,n=name:self.route(Path(n)))
    def open_files(self):
        for name in QFileDialog.getOpenFileNames(self,"打开文件","","所有文件 (*.*)")[0]:self.route(Path(name))
    def open_pdf(self,path,recovery=None):
        path=Path(path).resolve()
        for i in range(1,self.tabs.count()):
            if path in (self.tabs.widget(i).path,getattr(self.tabs.widget(i),"original_path",None)) and not recovery:
                self.tabs.setCurrentIndex(i);return
        a=Canvas(self,path,recovery["file"] if recovery else None)
        self.tabs.setCurrentIndex(self.tabs.addTab(a,path.name))
        if recovery:
            a.go(recovery["page"])
            for b in recovery["boxes"]:
                if b["line"]:
                    b["line"]=next((l for l in a.rows if list(l["bbox"])==list(b["line"]["bbox"])),None)
                a.put(b)
        if HOME not in path.parents:
            recent=[str(path)]+[n for n in settings.value("recent",[],type=list) if n!=str(path)]
            settings.setValue("recent",recent[:12])
        self.fit()
    def recover(self):
        for f in HOME.glob("*/session.json"):
            try:
                data=json.loads(f.read_text(encoding="utf8"))
                if Path(data["file"]).resolve().parent!=f.parent.resolve():continue
            except (OSError,ValueError,KeyError):
                logging.exception("Recovery manifest");continue
            if not Path(data["file"]).exists():continue
            if (f.parent/"original.txt").exists() and Path((f.parent/"original.txt").read_text("utf8")).exists():continue
            if QMessageBox.question(self,"\u6062\u590d\u8349\u7a3f","\u6062\u590d\u4e0a\u6b21\u672a\u4fdd\u5b58\u7684\u4fee\u6539\uff1f\n"+data["path"])==QMessageBox.Yes:
                self.open_pdf(data["path"],data);f.rename(f.with_suffix(".recovered"))
    def sync(self,*args):
        a=self.active()
        self.select_drawing(0)
        self.update_reading_tools(a)
        widget=self.tabs.currentWidget()
        edit=a is not None and not a.locked
        enabled={"edit":edit, "pdf":a is not None, "scan":edit or isinstance(widget,Picture),
                 "save":edit or hasattr(widget,"write"),
                 "undo":edit or hasattr(widget,"undo"),
                 "find":a is not None or hasattr(widget,"locate")}
        for action,rule in self.tool_rules:
            action.setEnabled(enabled[rule])
        self.left.setVisible(bool(a));self.right.setVisible(bool(a))
        if self.annotations.isVisible():
            self.annotations.refresh()
        if not a:
            self.statusBar().showMessage("所有批处理结果写入独立目录  ·  单击定位，拖选换字体  ·  Esc 退出输入  ·  Ctrl + Enter 提交")
            return
        self.tabs.setTabText(self.tabs.currentIndex(),("* " if a.dirty() else "")+a.path.name)
        self.sync_read_page(a,force=True)
        self.refresh_history(a)
        self.snap.setChecked(a.snap)
        selected=a.selected_page_rows()
        if selected:a.show_page_style(selected[0])

    def sync_read_page(self,a,force=False):
        self.page.setRange(1,len(a.doc))
        self.page.setValue(a.index+1)
        if self.annotations.isVisible():
            self.annotations.refresh()
        if not force:
            for row in range(self.thumbs.count()):
                if self.thumbs.item(row).data(Qt.UserRole)==a.index:
                    self.thumbs.setCurrentRow(row)
                    return
        self.thumbs.clear()
        start=max(0,min(a.index-3,len(a.doc)-7))
        for i in range(start,min(len(a.doc),start+7)):
            p=a.doc[i]
            item=QListWidgetItem(QIcon(picture(p,122/max(p.rect.width,p.rect.height))),str(i+1))
            item.setData(Qt.UserRole,i);self.thumbs.addItem(item)
        self.thumbs.setCurrentRow(a.index-start)
    def refresh_history(self,a):
        selected={item.data(Qt.UserRole) for item in self.history.selectedItems()}
        with QSignalBlocker(self.history):
            self.history.clear()
            for i,(snapshot,_,name) in enumerate(a.states):
                if i==a.current:
                    name+="  \u00b7  \u5f53\u524d"
                if i==a.saved:
                    name+=("  \u00b7  \u5df2\u6682\u5b58" if a.path.parent.parent==self.shelf else "  \u00b7  \u5df2\u4fdd\u5b58")
                item=QListWidgetItem(name)
                item.setData(Qt.UserRole,str(snapshot))
                self.history.addItem(item)
                item.setSelected(str(snapshot) in selected)
            self.history.setCurrentRow(a.current,QItemSelectionModel.NoUpdate)
        self.update_history_delete()

    def update_history_delete(self):
        a=self.active()
        selected=[self.history.row(item) for item in self.history.selectedItems()]
        self.history_delete.setEnabled(bool(a and selected))

    def delete_history(self):
        a=self.active()
        if a is None:
            return
        selected=[self.history.row(item) for item in self.history.selectedItems()]
        chosen=[i for i in selected if i not in (a.current,a.saved)]
        if not chosen:
            self.statusBar().showMessage("\u5f53\u524d\u7248\u672c\u548c\u5df2\u4fdd\u5b58\u7248\u672c\u4fdd\u7559\uff0c\u8bf7\u9009\u62e9\u5176\u4ed6\u5386\u53f2\u8bb0\u5f55\u3002",5500)
            return
        message=f"\u5220\u9664\u9009\u4e2d\u7684 {len(chosen)} \u6761\u5386\u53f2\u8bb0\u5f55\uff1f"
        if len(chosen)!=len(selected):
            message+="\n\u5f53\u524d\u7248\u672c\u548c\u4e0a\u6b21\u6682\u5b58\u7248\u672c\u4f1a\u4fdd\u7559\u3002"
        if QMessageBox.question(self,"\u5220\u9664\u5386\u53f2\u8bb0\u5f55",message,
                                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes:
            a.drop_history(chosen)
            self.statusBar().showMessage(f"\u5df2\u5220\u9664 {len(chosen)} \u6761\u5386\u53f2\u8bb0\u5f55",4000)
    def toggle_bold(self):
        canvas=self.active()
        if canvas is None or canvas.locked:return
        whole=bool(canvas.selected_page_rows())
        with QSignalBlocker(canvas.scene()):
            boxes=canvas.page_style_boxes() if whole else canvas.chosen()
            if not whole and boxes:
                canvas.setFocus()
                boxes[0].setFocus()
            changed=inline.toggle_bold(boxes,whole)
        if changed:
            self.showprops(boxes[0])
        else:
            self.statusBar().showMessage("\u8bf7\u5148\u5728\u6587\u672c\u6846\u5185\u9009\u4e2d\u6587\u5b57\uff0c\u6216\u5168\u9009\u672c\u9875\u3002",4000)

    def switch_face(self,whole=False):
        a=self.active()
        if not a or a.locked:return
        selected=a.selected_page_rows()
        if not (selected or a.chosen()):return
        label=self.face.currentText()
        if label==inline.DEFAULT:label=""
        if label and label not in catalog():raise ValueError("请从字体列表选择")
        if selected:
            a.check_page_font(label,selected)
            with QSignalBlocker(a.scene()):
                boxes=a.page_style_boxes()
                for b in boxes:inline.apply_face(b,label,True)
            self.showprops(boxes[0])
            return
        b=a.chosen()[0];a.setFocus();b.setTextInteractionFlags(Qt.TextEditorInteraction);b.setFocus();b.setSelected(True)
        try:inline.apply_face(b,label,whole)
        finally:self.showprops(b)
    def showprops(self,b):
        face,size,color,gap,spacing,align=b.style
        face,raw,size,color=inline.current(b)
        self.show_text_fields([face,size,color,gap,spacing,align],b.textWidth(),b.x(),b.y(),b.boundingRect().height())
        self.original.setText("当前字体  "+(face or raw or "默认中文字体")+"  /  原字体  "+(raw or "新增文字"))

    def show_text_fields(self,style,width,x,y,height):
        face,size,color,gap,spacing,align=style
        self.face.setCurrentIndex(max(0,self.face.findText(face)))
        self.face.setEditText(face or inline.DEFAULT);self.color.setText(color);self.align.setCurrentIndex(align)
        for wd,value in zip(self.fields,[size,gap,spacing,width,x,y,height]):wd.setValue(value)
        self.page_style_defaults=(face,self.fields[0].value(),color,self.fields[1].value(),self.fields[2].value(),align)
    def pick(self):
        c=QColorDialog.getColor(QColor(self.color.text()),self)
        if c.isValid():self.color.setText(c.name())
    def apply(self):
        a=self.active()
        if not a or a.locked:return
        selected=a.selected_page_rows()
        if not (selected or a.chosen()):return
        size,gap,step,width,x,y,_=[v.value() for v in self.fields]
        if min(size,step,width)<=0 or not QColor(self.color.text()).isValid():raise ValueError("\u8bf7\u68c0\u67e5\u5b57\u53f7\u3001\u884c\u8ddd\u3001\u5bbd\u5ea6\u548c\u989c\u8272")
        face=self.face.currentText()
        if face=="\u6cbf\u7528\u539f\u5b57\u4f53":face=""
        if face and face not in catalog():raise ValueError("\u8bf7\u4ece\u5b57\u4f53\u5217\u8868\u9009\u62e9")
        if selected:
            values=(face,size,self.color.text(),gap,step,self.align.currentIndex())
            edits={i:value for i,(old,value) in enumerate(zip(self.page_style_defaults,values)) if old!=value}
            if edits:
                a.check_page_font(edits.get(0),selected)
                with QSignalBlocker(a.scene()):
                    for box in a.page_style_boxes():
                        inline.apply_page_style(box,edits)
                self.page_style_defaults=values
            return
        for b in a.chosen():
            f,_,sz,col=inline.current(b)
            restyle=(face,size,self.color.text(),gap)!=(f,round(sz,self.fields[0].decimals()),col,b.style[3])
            if restyle:b.style[:4]=[face,size,self.color.text(),gap]
            b.style[4:]=[step,self.align.currentIndex()]
            if abs(width-b.textWidth())>.05:b.manual=True
            if len(a.chosen())==1:b.setPos(x,y);b.setTextWidth(width)
            a.style(b)
            if restyle:inline.format_all(b)
    def brush(self):
        a=self.active()
        if a and a.chosen():
            b=a.chosen()[0];f,_,sz,col=inline.current(b);a.paintStyle=[f,sz,col,*b.style[3:]];self.statusBar().showMessage("\u8bf7\u53cc\u51fb\u76ee\u6807\u6587\u5b57\u5e94\u7528\u683c\u5f0f")
    def center(self,mode):
        a=self.active()
        if not a:return
        for b in a.chosen():
            r=b.sceneBoundingRect();area=a.sceneRect()
            if mode==2:
                area=next((qrect(c) for c in a.cells if qrect(c).contains(r.center())),None)
                if not area:raise ValueError("\u8bf7\u5148\u8bc6\u522b\u8868\u683c\u5e76\u9009\u62e9\u5355\u5143\u683c\u5185\u7684\u6587\u672c\u6846")
            if mode!=1:b.setX(area.center().x()-r.width()/2);b.style[-1]=1;a.style(b)
            if mode!=0:b.setY(area.center().y()-r.height()/2)
        a.props()
    def discard(self):
        if self.active() and QMessageBox.question(self,"\u653e\u5f03\u7f16\u8f91","\u4e22\u5f03\u5f53\u524d\u9875\u5c1a\u672a\u63d0\u4ea4\u7684\u6587\u672c\u6846\uff1f")==QMessageBox.Yes:
            canvas=self.active()
            canvas.text_selection.clear()
            canvas.render()
            canvas.finish_reading_edit()
    def rollback(self,n):
        a=self.active()
        if a and (not a.modified() or QMessageBox.question(self,"\u5386\u53f2\u8bb0\u5f55","\u653e\u5f03\u672a\u63d0\u4ea4\u7684\u6587\u672c\u6846\u5e76\u6062\u590d\uff1f")==QMessageBox.Yes):a.restore(n)
    def undo(self,step):
        if isinstance(self.tabs.currentWidget(),Panel):return self.call("undo",step)
        a=self.active()
        if not a:return
        for box in a.chosen()+a.boxes():
            d=box.document()
            if (d.isUndoAvailable() if step<0 else d.isRedoAvailable()):
                c=box.textCursor()
                (d.undo if step<0 else d.redo)(c)
                box.setTextCursor(c);a.props();return
        self.rollback(a.current+step)
    def close_tab(self,i):
        if i==0:return False
        a=self.tabs.widget(i)
        keep=False
        if a.dirty():
            prompt=QMessageBox(QMessageBox.Question,"关闭","是否将修改保留在工作台？  "+(a.path.name if a.path else a.title),QMessageBox.Save|QMessageBox.Discard|QMessageBox.Cancel,self)
            prompt.button(QMessageBox.Save).setText("暂存并关闭")
            prompt.button(QMessageBox.Discard).setText("放弃本次修改")
            prompt.button(QMessageBox.Cancel).setText("取消")
            prompt.setDefaultButton(QMessageBox.Cancel)
            answer=prompt.exec()
            if answer==QMessageBox.Cancel:return False
            if answer==QMessageBox.Save:
                try:
                    if not a.save():return False
                except Exception as exc:
                    if not isinstance(a,Canvas):raise
                    a.draft()
                    prompt=QMessageBox(self)
                    prompt.setWindowTitle("未能写入 PDF")
                    prompt.setText(str(exc)[:400]+"\\n已保留本地草稿。下次启动可恢复。")
                    leave=prompt.addButton("保留草稿并关闭",QMessageBox.AcceptRole)
                    stay=prompt.addButton("继续编辑",QMessageBox.RejectRole)
                    prompt.setDefaultButton(stay);prompt.exec()
                    if prompt.clickedButton()!=leave:return False
                    a.draft();keep=True
        self.tabs.removeTab(i)
        if keep:a.shutdown(keep=True)
        else:a.shutdown()
        a.deleteLater();return True
    def closeEvent(self,e):
        e.ignore()
        if self.jobs.proc:
            QMessageBox.information(self,"\u4efb\u52a1\u8fd0\u884c\u4e2d","\u8bf7\u7b49\u5f85\u6216\u53d6\u6d88\u5f53\u524d\u4efb\u52a1\u518d\u9000\u51fa");return
        while self.tabs.count()>1:
            if not self.close_tab(self.tabs.count()-1):return
        settings.sync();e.accept()
    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls():e.acceptProposedAction()
    def dropEvent(self,e):
        for u in e.mimeData().urls():
            path=Path(u.toLocalFile())
            if path.is_file():self.route(path)
    def diagnose(self):
        info=[f"PyMuPDF {pdf.VersionBind}",f"\u5b57\u4f53 {len(catalog())}",f"\u53ef\u7528\u78c1\u76d8 {shutil.disk_usage(HOME).free//2**30} GB"]
        for name in ["u2netp.onnx","eng.traineddata","chi_sim.traineddata","jpn.traineddata","enzh/model.bin","zhen/model.bin","enja/model.bin","jaen/model.bin"]:
            info.append(name+("  OK" if (ROOT/"models"/name).exists() else "  \u7f3a\u5931"))
        info.append(str(HOME/"errors.log"))
        QMessageBox.information(self,"\u8fd0\u884c\u8bca\u65ad","\n".join(info))

if __name__=="__main__":
    if "--version" in sys.argv:
        print(APP_VERSION)
        sys.exit(0)
    app=QApplication(sys.argv)
    win=Window()
    if "--smoke" not in sys.argv:win.showMaximized()
    if "--smoke" in sys.argv:QTimer.singleShot(1000,app.quit)
    else:
        win.recover()
        for name in sys.argv[1:]:
            if Path(name).is_file():win.route(name)
    sys.exit(app.exec())
