from dataclasses import dataclass
from pathlib import Path
from io import BytesIO
import os
import tempfile

import numpy as np
import pymupdf as pdf
from PIL import Image, ImageFont, ImageQt
from PySide6.QtCore import QPointF, QRectF, Qt, QSignalBlocker, QStandardPaths
from PySide6.QtGui import QColor, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QFileDialog, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
)

import image_effects as fx


@dataclass
class ImageState:
    image: Image.Image
    masks: tuple=()
    whole: bool=False
    warped: bool=False


def button(label,fn):
    widget=QPushButton(label)
    widget.clicked.connect(lambda _=False:fn())
    return widget


def render_page(page):
    zoom=min(2.5,2600/max(page.rect.width,page.rect.height))
    pix=page.get_pixmap(matrix=pdf.Matrix(zoom,zoom),alpha=False)
    return Image.frombytes("RGB",(pix.width,pix.height),pix.samples)


def encode(image):
    stream=BytesIO()
    image.save(stream,format="PNG")
    return stream.getvalue()


def add_local_edits(doc,index,original,changed):
    page=doc[index]
    before=np.asarray(fx.opaque(original))
    after=np.asarray(fx.opaque(changed))
    if before.shape!=after.shape:
        raise ValueError("\u9875\u9762\u5c3a\u5bf8\u5df2\u6539\u53d8\uff0c\u8bf7\u53e6\u5b58\u5904\u7406\u9875\u3002")
    diff=np.any(before!=after,axis=2)
    if not np.any(diff):
        return False
    xx=np.flatnonzero(diff.any(axis=0))
    yy=np.flatnonzero(diff.any(axis=1))
    x0,x1=int(xx[0]),int(xx[-1])+1
    y0,y1=int(yy[0]),int(yy[-1])+1
    patch=Image.fromarray(after[y0:y1,x0:x1]).convert("RGBA")
    patch.putalpha(Image.fromarray((diff[y0:y1,x0:x1]*255).astype(np.uint8)))
    sx,sy=page.rect.width/original.width,page.rect.height/original.height
    visual=pdf.Rect(x0*sx,y0*sy,x1*sx,y1*sy)
    page.insert_image(visual*page.derotation_matrix,stream=encode(patch),
                      rotate=page.rotation,keep_proportion=False)
    return True


def secure_result(document, states):
    result=pdf.open()
    try:
        for page in document:
            state=states.get(page.number)
            pixels=fx.opaque(state.image) if state else render_page(page)
            if state:
                for area in state.masks:
                    pixels=fx.mask_area(pixels,area)
            out=result.new_page(width=page.rect.width,height=page.rect.height)
            out.insert_image(out.rect,stream=encode(pixels),keep_proportion=False)
        return result
    except Exception:
        result.close()
        raise


class ImageView(QGraphicsView):
    def __init__(self,owner):
        super().__init__()
        self.owner=owner
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#455669"))
        self.setMinimumSize(480,400)
        self.stroke=[]
        self.guide=None
        self.zoom=1

    def show_image(self,image):
        self.scene().clear()
        self.stroke=[]
        self.guide=None
        displayed=image.copy()
        displayed.thumbnail((2300,2300),Image.Resampling.LANCZOS)
        frame=self.scene().addPixmap(QPixmap.fromImage(ImageQt.ImageQt(displayed.convert("RGBA"))))
        frame.setScale(image.width/displayed.width)
        self.scene().setSceneRect(0,0,*image.size)
        self.fit()

    def fit(self):
        if not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(),Qt.KeepAspectRatio)
            self.scale(self.zoom,self.zoom)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit()

    def wheelEvent(self,event):
        if event.modifiers() & Qt.ControlModifier:
            self.zoom=max(1,min(5,self.zoom*(1.2 if event.angleDelta().y()>0 else 1/1.2)))
            self.fit()
        else:
            super().wheelEvent(event)

    def locate(self,event):
        return self.mapToScene(event.position().toPoint())

    def mousePressEvent(self,event):
        if event.button()!=Qt.LeftButton or self.owner.compare.isChecked() or self.owner.tool=="inactive":
            return super().mousePressEvent(event)
        point=self.locate(event)
        if not self.sceneRect().contains(point):
            return
        if self.owner.tool=="corner":
            self.owner.add_corner(point)
            return
        if self.owner.tool=="mark":
            self.owner.place_watermark(point)
            return
        self.stroke=[point]
        self.guide=self.scene().addPath(QPainterPath(),QPen(QColor("#24a2e0"),1))

    def mouseMoveEvent(self,event):
        if not self.stroke:
            return super().mouseMoveEvent(event)
        point=self.locate(event)
        mode=self.owner.tool
        start=self.stroke[0]
        path=QPainterPath(start)
        if mode in ("mosaic","solid"):
            path.addRect(QRectF(start,point).normalized())
        elif mode=="pen":
            self.stroke.append(point)
            for position in self.stroke[1:]:
                path.lineTo(position)
        else:
            path.lineTo(point)
        self.guide.setPath(path)

    def mouseReleaseEvent(self,event):
        if not self.stroke or event.button()!=Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        self.scene().removeItem(self.guide)
        self.guide=None
        positions=self.stroke+[self.locate(event)]
        self.stroke=[]
        self.owner.finish_gesture(positions)


class ImageTools(QDialog):
    def __init__(self,app,source,is_pdf,start):
        super().__init__(app)
        self.app=app
        self.source=source
        self.is_pdf=is_pdf
        self.edits={}
        self.history={}
        self.index=source.index if is_pdf else 0
        self.corners=[]
        self.tool="mosaic"
        self.color=QColor("#182c48")
        self.setWindowTitle("\u56fe\u7247\u548c\u626b\u63cf\u5de5\u5177")
        self.resize(1150,870)
        main=QVBoxLayout(self)
        head=QHBoxLayout()
        main.addLayout(head)
        if is_pdf:
            self.page=QSpinBox()
            self.page.setRange(1,len(source.doc))
            self.page.setValue(self.index+1)
            head.addWidget(QLabel("PDF \u9875"))
            head.addWidget(self.page)
            self.page.valueChanged.connect(lambda number:self.load(number-1))
        self.group=QComboBox()
        self.group.addItems(["\u6807\u6ce8\u4e0e\u6253\u7801","\u626b\u63cf\u589e\u5f3a","\u627e\u8fb9\u4e0e\u62c9\u6b63","\u53bb\u5c4f\u7eb9"])
        head.addWidget(self.group)
        head.addStretch()
        self.compare=QPushButton("\u5bf9\u7167\u539f\u56fe")
        self.compare.setCheckable(True)
        self.compare.toggled.connect(lambda _:self.redraw())
        head.addWidget(self.compare)
        self.undo=button("\u64a4\u9500\u672c\u9875\u4e00\u6b65",self.undo_page)
        head.addWidget(self.undo)
        self.actions=QHBoxLayout()
        main.addLayout(self.actions)
        self.status=QLabel()
        self.status.setWordWrap(True)
        main.addWidget(self.status)
        self.view=ImageView(self)
        main.addWidget(self.view,1)
        footer=QHBoxLayout()
        main.addLayout(footer)
        self.apply_button=button("\u5e94\u7528\u5230\u5de5\u4f5c\u526f\u672c",self.apply_working)
        footer.addWidget(self.apply_button)
        footer.addWidget(button("\u53e6\u5b58\u5f53\u524d\u9875 PNG",lambda:self.save("png")))
        if is_pdf:
            footer.addWidget(button("\u53e6\u5b58\u5904\u7406\u9875 PDF",lambda:self.save("pdf")))
        self.safe=button("\u5b89\u5168\u906e\u6321\u53e6\u5b58",self.safe_save)
        footer.addWidget(self.safe)
        footer.addStretch()
        footer.addWidget(button("\u8fd4\u56de",self.reject))
        self.group.currentIndexChanged.connect(self.build_group)
        self.load(self.index)
        if start:
            self.group.setCurrentIndex(start)
        else:
            self.build_group(0)

    def load(self,index):
        self.index=index
        self.base=render_page(self.source.doc[index]) if self.is_pdf else self.source.im
        self.corners=[]
        self.view.zoom=1
        with QSignalBlocker(self.compare):
            self.compare.setChecked(False)
        self.redraw()

    def state(self):
        return self.edits.get(self.index,ImageState(self.base))

    def redraw(self):
        decision=self.state()
        self.view.show_image(self.base if self.compare.isChecked() else decision.image)
        if not self.compare.isChecked():
            self.draw_corners()
        self.undo.setEnabled(bool(self.history.get(self.index)))
        self.safe.setEnabled(any(state.masks for state in self.edits.values()))
        valid=bool(self.edits)
        if self.is_pdf:
            valid=valid and all(not state.warped and
                (not state.whole or not self.source.doc[index].get_text().strip())
                for index,state in self.edits.items())
            self.apply_button.setToolTip("" if valid else
                "\u62c9\u6b63\u540e\u6216\u6709\u6587\u5b57\u5c42\u7684\u9875\u6267\u884c\u6574\u9875\u589e\u5f3a\u540e\uff0c\u8bf7\u9009\u300c\u53e6\u5b58\u5904\u7406\u9875 PDF\u300d\u3002")
        self.apply_button.setEnabled(valid)

    def build_group(self,index):
        while self.actions.count():
            entry=self.actions.takeAt(0)
            if entry.widget():
                entry.widget().deleteLater()
        self.corners=[]
        self.tool="inactive"
        if index==0:
            self.mode=QComboBox()
            self.mode.addItems(["\u9a6c\u8d5b\u514b\u6846","\u7eaf\u8272\u906e\u6321","\u753b\u7b14","\u7bad\u5934","\u6587\u5b57\u6c34\u5370"])
            self.mode.currentIndexChanged.connect(self.mark_mode)
            self.actions.addWidget(self.mode)
            self.width=QSpinBox()
            self.width.setRange(2,100)
            self.width.setValue(20)
            self.width.setSuffix(" px")
            self.actions.addWidget(QLabel("\u5757\u5927\u5c0f/\u7ebf\u5bbd"))
            self.actions.addWidget(self.width)
            self.actions.addWidget(button("\u989c\u8272",self.pick_color))
            self.mark_mode(0)
        elif index==1:
            self.add_strength()
            self.actions.addWidget(button("\u53bb\u9634\u5f71",lambda:self.effect(fx.remove_shadow)))
            self.actions.addWidget(button("\u5b57\u8ff9\u589e\u5f3a",lambda:self.effect(fx.enhance_scan)))
            self.status.setText("\u5148\u8c03\u5f3a\u5ea6\uff0c\u518d\u5bf9\u7167\u539f\u56fe\u3002\u8fd9\u4e9b\u8c03\u6574\u4e0d\u4f1a\u91cd\u9020\u770b\u4e0d\u6e05\u7684\u6587\u5b57\u3002")
        elif index==2:
            self.tool="corner"
            self.actions.addWidget(button("\u81ea\u52a8\u627e\u8fb9",self.auto_corners))
            self.actions.addWidget(button("\u91cd\u9009\u56db\u89d2",self.reset_corners))
            self.actions.addWidget(button("\u5e94\u7528\u900f\u89c6\u62c9\u6b63",self.warp))
            self.status.setText("\u81ea\u52a8\u627e\u8fb9\u540e\u53ef\u6838\u5bf9\u84dd\u6846\u3002\u4e5f\u53ef\u4ee5\u624b\u52a8\u70b9\u56db\u4e2a\u7eb8\u89d2\uff0c\u70b9\u9009\u987a\u5e8f\u4e0d\u9650\u3002")
        else:
            self.add_strength()
            self.actions.addWidget(button("\u6291\u5236\u5c4f\u7eb9",self.descreen))
            self.status.setText("\u6291\u5236\u91cd\u590d\u7684\u7f51\u7eb9\u6216\u6469\u5c14\u7eb9\u3002\u53ef\u7528\u300c\u5bf9\u7167\u539f\u56fe\u300d\u68c0\u67e5\u5c0f\u5b57\u662f\u5426\u6e05\u695a\u3002")
        self.actions.addStretch()
        self.redraw()

    def add_strength(self):
        self.strength=QSpinBox()
        self.strength.setRange(15,100)
        self.strength.setValue(72)
        self.strength.setSuffix("%")
        self.actions.addWidget(QLabel("\u5f3a\u5ea6"))
        self.actions.addWidget(self.strength)

    def mark_mode(self,index):
        self.tool=("mosaic","solid","pen","arrow","mark")[index]
        if index==4:
            self.status.setText("\u70b9\u51fb\u8981\u653e\u6587\u5b57\u6c34\u5370\u7684\u4f4d\u7f6e\u3002")
        elif index<=1:
            self.status.setText("\u62d6\u6846\u9009\u4e2d\u8981\u906e\u6321\u7684\u533a\u57df\u3002\u5206\u4eab\u654f\u611f\u6750\u6599\u65f6\u7528\u300c\u5b89\u5168\u906e\u6321\u53e6\u5b58\u300d\u3002")
        else:
            self.status.setText("\u6309\u4f4f\u9f20\u6807\u5de6\u952e\u753b\u7ebf\u6216\u62d6\u51fa\u7bad\u5934\u3002")

    def pick_color(self):
        color=QColorDialog.getColor(self.color,self,"\u9009\u62e9\u989c\u8272")
        if color.isValid():
            self.color=color

    def rgb(self):
        return (self.color.red(),self.color.green(),self.color.blue())

    def record(self,image,*,mask=None,whole=False,warped=False):
        previous=self.edits.get(self.index)
        self.history[self.index]=(self.history.get(self.index,[])+[previous])[-5:]
        current=previous or ImageState(self.base)
        self.edits[self.index]=ImageState(image,current.masks+((mask,) if mask else ()),
                                         current.whole or whole,current.warped or warped)
        self.corners=[]
        with QSignalBlocker(self.compare):
            self.compare.setChecked(False)
        self.redraw()

    def undo_page(self):
        if not self.history.get(self.index):
            return
        previous=self.history[self.index].pop()
        if previous is None:
            self.edits.pop(self.index,None)
        else:
            self.edits[self.index]=previous
        self.redraw()

    def finish_gesture(self,positions):
        mode=self.tool
        image=self.state().image
        if mode in ("mosaic","solid"):
            rect=QRectF(positions[0],positions[-1]).normalized()
            rect=rect.intersected(QRectF(0,0,*image.size))
            if min(rect.width(),rect.height())<3:
                return
            box=(rect.left(),rect.top(),rect.right(),rect.bottom())
            self.record(fx.mask_area(image,box,self.width.value() if mode=="mosaic" else 0,self.rgb()),mask=box)
        elif mode in ("pen","arrow"):
            self.record(fx.draw_mark(image,[(p.x(),p.y()) for p in positions],self.rgb(),self.width.value(),arrow=mode=="arrow"))

    def place_watermark(self,point):
        dialog=QDialog(self)
        dialog.setWindowTitle("\u56fe\u7247\u6587\u5b57\u6c34\u5370")
        from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QLineEdit
        form=QFormLayout(dialog)
        text=QLineEdit()
        text.setMaxLength(100)
        opacity=QSpinBox();opacity.setRange(5,100);opacity.setValue(35);opacity.setSuffix("%")
        angle=QSpinBox();angle.setRange(-90,90);angle.setValue(30)
        size=QSpinBox();size.setRange(8,240);size.setValue(max(20,min(80,self.state().image.width//20)))
        for label,widget in (("\u6587\u5b57",text),("\u4e0d\u900f\u660e\u5ea6",opacity),("\u89d2\u5ea6",angle),("\u5b57\u53f7",size)):
            form.addRow(label,widget)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec()!=QDialog.Accepted or not text.text().strip():
            return
        font=ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts"/"msyh.ttc"),size.value())
        self.record(fx.watermark(self.state().image,text.text().strip(),font,self.rgb(),
                                 opacity.value()/100,angle.value(),(point.x(),point.y())))

    def effect(self,function):
        self.record(function(self.state().image,self.strength.value()/100),whole=True)

    def descreen(self):
        result,count=fx.descreen(self.state().image,self.strength.value()/100)
        if count:
            self.record(result,whole=True)
            self.status.setText(f"\u5df2\u6291\u5236 {count} \u7ec4\u91cd\u590d\u7eb9\u7406\uff0c\u8bf7\u5bf9\u7167\u539f\u56fe\u68c0\u67e5\u6b63\u6587\u3002")
        else:
            self.status.setText("\u6ca1\u6709\u68c0\u6d4b\u5230\u660e\u663e\u7684\u5468\u671f\u5c4f\u7eb9\uff0c\u4fdd\u7559\u5f53\u524d\u56fe\u7247\u3002")

    def auto_corners(self):
        corners=fx.detect_paper(self.state().image)
        if not corners:
            self.status.setText("\u6ca1\u6709\u53ef\u9760\u8bc6\u522b\u5230\u56db\u8fb9\u3002\u8bf7\u624b\u52a8\u70b9\u51fb\u56db\u4e2a\u7eb8\u89d2\u3002")
            return
        self.corners=corners
        self.redraw()
        self.status.setText("\u4e0b\u65b9\u84dd\u6846\u662f\u81ea\u52a8\u8bc6\u522b\u7684\u7eb8\u8fb9\uff0c\u8bf7\u5148\u6838\u5bf9\u518d\u70b9\u300c\u5e94\u7528\u900f\u89c6\u62c9\u6b63\u300d\u3002")

    def reset_corners(self):
        self.corners=[]
        self.redraw()

    def add_corner(self,point):
        if len(self.corners)==4:
            self.corners=[]
        self.corners.append((point.x(),point.y()))
        self.redraw()
        self.status.setText(f"\u5df2\u9009 {len(self.corners)} / 4 \u4e2a\u89d2\u70b9\u3002")

    def draw_corners(self):
        if not self.corners:
            return
        pen=QPen(QColor("#008cc1"),2)
        path=QPainterPath()
        points=self.corners
        if len(points)==4:
            try:
                points=fx.order_corners(points)
            except ValueError:
                pass
        for i,(x,y) in enumerate(points):
            self.view.scene().addEllipse(x-6,y-6,12,12,pen,QColor("#c7f2ff"))
            (path.moveTo if i==0 else path.lineTo)(x,y)
        if len(points)==4:
            path.closeSubpath()
        self.view.scene().addPath(path,pen)

    def warp(self):
        try:
            if self.state().masks:
                raise ValueError("\u8bf7\u5148\u62c9\u6b63\u518d\u6253\u7801\uff0c\u4ee5\u4fbf\u5b89\u5168\u5bfc\u51fa\u4fdd\u7559\u906e\u6321\u5750\u6807\u3002")
            result=fx.rectify(self.state().image,self.corners)
        except (ValueError,np.linalg.LinAlgError) as exc:
            QMessageBox.warning(self,"\u65e0\u6cd5\u62c9\u6b63",str(exc))
            return
        self.record(result,whole=True,warped=True)

    def apply_working(self):
        if self.is_pdf:
            def change():
                for index,state in sorted(self.edits.items()):
                    page=self.source.doc[index]
                    if state.whole and (state.warped or page.get_text().strip()):
                        raise ValueError("\u6b64\u9875\u8bf7\u4f7f\u7528\u300c\u53e6\u5b58\u5904\u7406\u9875 PDF\u300d\u3002")
                    original=render_page(page)
                    add_local_edits(self.source.doc,index,original,state.image)
            self.source.transition("\u56fe\u7247\u4e0e\u626b\u63cf\u5de5\u5177",change,full=True)
        else:
            self.source.apply(self.state().image)
        self.accept()

    def save(self,mode):
        try:
            self.write_copy(mode)
        except (ValueError,RuntimeError,OSError) as exc:
            QMessageBox.warning(self,"\u5bfc\u51fa\u5931\u8d25",str(exc))

    def safe_save(self):
        note="\u5b89\u5168\u906e\u6321\u526f\u672c\u4f1a\u628a\u9a6c\u8d5b\u514b\u548c\u906e\u6321\u533a\u57df\u90fd\u5199\u6210\u7eaf\u9ed1\u3002"
        if self.is_pdf:
            note+="\u6574\u4efd PDF \u4f1a\u751f\u6210\u7eaf\u56fe\u7247\u526f\u672c\uff0c\u6587\u5b57\u5c42\u3001\u6279\u6ce8\u548c\u9644\u4ef6\u4e0d\u4f1a\u5199\u5165\u3002"
        if QMessageBox.question(self,"\u5b89\u5168\u906e\u6321\u53e6\u5b58",note,
                                QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)==QMessageBox.Yes:
            self.save("safe")

    def write_copy(self,mode):
        safe=mode=="safe"
        ext=".pdf" if mode=="pdf" or (safe and self.is_pdf) else ".png"
        source=self.source.path or Path(self.source.title)
        desktop=Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
        suffix="_\u906e\u6321" if safe else "_\u56fe\u7247\u5904\u7406"
        default=desktop/(source.stem+suffix+ext)
        name,_=QFileDialog.getSaveFileName(self,"\u53e6\u5b58\u56fe\u7247\u5904\u7406\u526f\u672c",str(default),
            f"{ext[1:].upper()} (*{ext})",options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return
        path=Path(name)
        if not path.suffix:
            path=path.with_suffix(ext)
        path=path.resolve()
        if path.exists() or path.suffix.lower()!=ext or self.app.shelf.parent in path.parents:
            raise ValueError("\u8bf7\u5728\u5de5\u4f5c\u53f0\u76ee\u5f55\u5916\u9009\u62e9\u65b0\u6587\u4ef6\u540d\u3002")
        with tempfile.TemporaryDirectory(dir=path.parent,prefix=".image-result-") as folder:
            temp=Path(folder)/("result"+ext)
            state=self.state()
            if safe and self.is_pdf:
                with secure_result(self.source.doc,self.edits) as out:
                    out.save(temp,garbage=4,deflate=True)
                with pdf.open(temp) as check:
                    if (check.is_repaired or check.embfile_count() or len(check)!=len(self.source.doc)
                            or any(page.get_text().strip() or any(page.annots()) for page in check)):
                        raise ValueError("\u906e\u6321\u526f\u672c\u6821\u9a8c\u5931\u8d25\u3002")
            elif ext==".pdf":
                src=state.image
                with pdf.open() as out:
                    page=out.new_page(width=src.width*.4,height=src.height*.4)
                    page.insert_image(page.rect,stream=encode(fx.opaque(src)))
                    out.save(temp,garbage=3,deflate=True)
            else:
                src=fx.opaque(state.image) if safe else state.image
                if safe:
                    for mask in state.masks:
                        src=fx.mask_area(src,mask)
                # A fresh image does not carry original EXIF or text chunks.
                Image.frombytes(src.mode,src.size,src.tobytes()).save(temp)
            temp.rename(path)
        self.app.route(path)

    def reject(self):
        if self.edits and QMessageBox.question(self,"\u5173\u95ed\u56fe\u7247\u5de5\u5177",
            "\u5173\u95ed\u4f1a\u653e\u5f03\u672c\u4f1a\u8bdd\u7684\u4fee\u6539\uff0c\u5df2\u53e6\u5b58\u7684\u6587\u4ef6\u4f1a\u4fdd\u7559\u3002",
            QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
            return
        super().reject()
