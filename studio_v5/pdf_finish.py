from pathlib import Path
import csv
import re
import tempfile

import pymupdf as pdf
from PySide6.QtCore import Qt, QSignalBlocker, QStandardPaths
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QDoubleSpinBox,
    QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from pdf_editor import choose_font
from pdftools import parse_page_spec
from pdf_marks import detach_forms, marked_forms, place_overlay

FURNITURE = "FileCenterPageFurniture"
MM = 72 / 25.4
PAGE_SIZES = {"A4": (210, 297), "A5": (148, 210), "Letter": (215.9, 279.4)}
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
NOTE_TYPES = {
    "Highlight": "\u9ad8\u4eae", "Underline": "\u4e0b\u5212\u7ebf", "StrikeOut": "\u5220\u9664\u7ebf",
    "Text": "\u4fbf\u7b7e", "Square": "\u77e9\u5f62", "FreeText": "\u6587\u672c\u6279\u6ce8",
    "Ink": "\u624b\u7ed8", "Circle": "\u692d\u5706", "Stamp": "\u56fe\u7ae0", "Watermark": "\u6c34\u5370",
    "Line": "\u76f4\u7ebf", "Squiggly": "\u6ce2\u6d6a\u7ebf", "FileAttachment": "\u9644\u4ef6",
}


def button(label, callback):
    widget = QPushButton(label)
    widget.clicked.connect(lambda checked=False: callback())
    return widget


def controls(dialog, form, label="\u5e94\u7528"):
    row = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    row.button(QDialogButtonBox.Ok).setText(label)
    row.button(QDialogButtonBox.Cancel).setText("\u53d6\u6d88")
    row.accepted.connect(dialog.accept)
    row.rejected.connect(dialog.reject)
    form.addRow(row)


def field_range(default="\u5168\u90e8"):
    edit = QLineEdit(default)
    edit.setPlaceholderText("1-3,5")
    return edit


def selected_pages(edit, canvas):
    return [page - 1 for page in parse_page_spec(edit.text(), len(canvas.doc))]


def stamp_pages(doc, pages, header, footer, start, size, alignment, margin):
    for offset, index in enumerate(pages):
        page = doc[index]
        current = marked_forms(page, FURNITURE)
        if current:
            detach_forms(page, current)
            page = doc.reload_page(page)
        if not (header or footer):
            continue
        with pdf.open() as overlay:
            source = overlay.new_page(width=page.rect.width, height=page.rect.height)
            for template, bottom in ((header, False), (footer, True)):
                if not template:
                    continue
                value = template.replace("{n}", str(start + offset)).replace("{total}", str(len(pages)))
                font = choose_font(page, None, "", value)
                width = font.text_length(value, fontsize=size)
                if width > source.rect.width - 2 * margin or source.rect.height < 2 * (margin + size):
                    raise ValueError("\u9875\u7709\u6216\u9875\u811a\u8d85\u51fa\u9875\u9762\uff0c\u8bf7\u7f29\u77ed\u6587\u5b57\u6216\u51cf\u5c0f\u5b57\u53f7\u3002")
                x = (margin, (source.rect.width - width) / 2, source.rect.width - width - margin)[alignment]
                y = source.rect.height - margin if bottom else margin + size
                writer = pdf.TextWriter(source.rect, color=(.15, .20, .26))
                writer.append((x, y), value, font=font, fontsize=size)
                writer.write_text(source)
            place_overlay(page, overlay, FURNITURE)


def page_furniture(canvas):
    dialog = QDialog(canvas)
    dialog.setWindowTitle("\u9875\u7801\u3001\u9875\u7709\u548c\u9875\u811a")
    form = QFormLayout(dialog)
    header = QLineEdit()
    footer = QLineEdit("\u7b2c {n} \u9875")
    header.setMaxLength(150)
    footer.setMaxLength(150)
    pages = field_range()
    start = QSpinBox()
    start.setRange(1, 999999)
    size = QSpinBox()
    size.setRange(7, 36)
    size.setValue(11)
    margin = QSpinBox()
    margin.setRange(4, 40)
    margin.setValue(12)
    margin.setSuffix(" mm")
    align = QComboBox()
    align.addItems(["\u5c45\u5de6", "\u5c45\u4e2d", "\u5c45\u53f3"])
    align.setCurrentIndex(1)
    for label, widget in (
        ("\u9875\u7709", header), ("\u9875\u811a", footer), ("\u9875\u7801\u8303\u56f4", pages),
        ("\u8d77\u59cb\u7f16\u53f7", start), ("\u5b57\u53f7", size), ("\u5bf9\u9f50", align), ("\u9875\u8fb9\u8ddd", margin)
    ):
        form.addRow(label, widget)
    hint = QLabel("{n} \u662f\u5f53\u524d\u7f16\u53f7\uff0c{total} \u662f\u9009\u4e2d\u603b\u9875\u6570\u3002\u9875\u7709\u548c\u9875\u811a\u5747\u7559\u7a7a\u53ef\u6e05\u9664\u672c\u5de5\u4f5c\u53f0\u52a0\u5165\u7684\u5185\u5bb9\u3002")
    hint.setWordWrap(True)
    form.addRow(hint)
    controls(dialog, form)
    if dialog.exec() != QDialog.Accepted:
        return
    selection = selected_pages(pages, canvas)
    top, bottom = header.text().strip(), footer.text().strip()
    if not (top or bottom) and not any(marked_forms(canvas.doc[index], FURNITURE) for index in selection):
        return
    canvas.commit()
    canvas.transition("\u8bbe\u7f6e\u9875\u7801\u548c\u9875\u7709\u9875\u811a", lambda: stamp_pages(
        canvas.doc, selection, top, bottom, start.value(), size.value(), align.currentIndex(), margin.value()*MM
    ), full=True)


def bookmarks(canvas):
    dialog = QDialog(canvas)
    dialog.setWindowTitle("PDF \u4e66\u7b7e")
    dialog.resize(650, 520)
    box = QVBoxLayout(dialog)
    tree = QTreeWidget()
    tree.setHeaderLabels(["\u4e66\u7b7e", "\u7269\u7406\u9875"])
    tree.header().setStretchLastSection(False)
    tree.setColumnWidth(0, 460)
    box.addWidget(tree)
    initial = canvas.doc.get_toc(simple=False)
    parents = [tree.invisibleRootItem()]
    for level, title, page, destination in initial:
        parents = parents[:level]
        item = QTreeWidgetItem(parents[-1], [title, str(page) if page > 0 else "\u2014"])
        item.setData(0, Qt.UserRole, (page, destination))
        parents.append(item)
    tree.expandAll()
    changed = False
    advanced = not canvas.locked

    def add(child):
        nonlocal changed
        picked = tree.currentItem()
        parent = picked if child and picked is not None else tree.invisibleRootItem()
        title, ok = QInputDialog.getText(dialog, "\u6dfb\u52a0\u4e66\u7b7e", "\u4e66\u7b7e\u540d\u79f0")
        if not ok or not title.strip():
            return
        number, ok = QInputDialog.getInt(dialog, "\u4e66\u7b7e\u9875\u7801", "\u8df3\u8f6c\u5230\u7b2c\u51e0\u9875\uff1f", canvas.index+1, 1, len(canvas.doc))
        if not ok:
            return
        item = QTreeWidgetItem(parent, [title.strip(), str(number)])
        item.setData(0, Qt.UserRole, (number, None))
        parent.setExpanded(True)
        tree.setCurrentItem(item)
        changed = True

    def edit_title():
        nonlocal changed
        item = tree.currentItem()
        if item is None:
            return
        name, ok = QInputDialog.getText(dialog,"\u91cd\u547d\u540d\u4e66\u7b7e","\u540d\u79f0",text=item.text(0))
        if ok and name.strip() and name.strip() != item.text(0):
            item.setText(0, name.strip())
            changed = True

    def edit_page():
        nonlocal changed
        item = tree.currentItem()
        if item is None:
            return
        previous, _ = item.data(0, Qt.UserRole)
        page, ok = QInputDialog.getInt(dialog,"\u4fee\u6539\u4e66\u7b7e\u9875\u7801","\u8df3\u8f6c\u5230\u7b2c\u51e0\u9875\uff1f",
                                       previous if previous > 0 else canvas.index+1,1,len(canvas.doc))
        if ok and page != previous:
            item.setText(1,str(page))
            item.setData(0,Qt.UserRole,(page,None))
            changed = True

    def remove():
        nonlocal changed
        item = tree.currentItem()
        if item is None:
            return
        if item.childCount() and QMessageBox.question(
            dialog,"\u5220\u9664\u4e66\u7b7e","\u540c\u65f6\u5220\u9664\u8fd9\u4e2a\u4e66\u7b7e\u7684\u5b50\u9879\uff1f",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel
        ) != QMessageBox.Yes:
            return
        parent = item.parent() or tree.invisibleRootItem()
        parent.removeChild(item)
        changed = True

    def jump(item=None):
        item = item or tree.currentItem()
        if item is not None and item.data(0, Qt.UserRole)[0] > 0:
            canvas.go(item.data(0, Qt.UserRole)[0] - 1)
            if not changed:
                dialog.reject()

    def rows(parent, level):
        for i in range(parent.childCount()):
            item = parent.child(i)
            number, destination = item.data(0, Qt.UserRole)
            entry = [level, item.text(0), number]
            if destination is not None:
                entry.append(dict(destination))
            yield entry
            yield from rows(item, level+1)

    bar = QHBoxLayout()
    if advanced:
        for label, callback in (("\u6dfb\u52a0\u4e66\u7b7e",lambda:add(False)),
                                ("\u6dfb\u52a0\u5b50\u4e66\u7b7e",lambda:add(True)),
                                ("\u91cd\u547d\u540d",edit_title),("\u6539\u9875\u7801",edit_page),("\u5220\u9664",remove)):
            bar.addWidget(button(label, callback))
    bar.addStretch()
    bar.addWidget(button("\u8df3\u9875",jump))
    if advanced:
        bar.addWidget(button("\u5e94\u7528\u4e66\u7b7e",dialog.accept))
    bar.addWidget(button("\u5173\u95ed",dialog.reject))
    box.addLayout(bar)
    tree.itemDoubleClicked.connect(lambda item, column: jump(item))
    if dialog.exec() != QDialog.Accepted:
        return
    if changed:
        outline = list(rows(tree.invisibleRootItem(),1))
        canvas.commit()
        canvas.transition("\u66f4\u65b0\u4e66\u7b7e",lambda:canvas.doc.set_toc(outline),full=True)


def crop_rectangle(page, margins):
    box = page.rect
    top, right, bottom, left = margins
    clip = pdf.Rect(box.x0+left, box.y0+top, box.x1-right, box.y1-bottom)
    if clip.width < 24 or clip.height < 24:
        raise ValueError(f"\u7b2c {page.number+1} \u9875\u7684\u88c1\u8fb9\u5bbd\u5ea6\u8fc7\u5927\u3002")
    return clip


def raw_cropbox(page):
    doc = page.parent
    node = page.xref
    while True:
        kind, value = doc.xref_get_key(node, "CropBox")
        if kind == "xref":
            value = doc.xref_object(int(value.split()[0]))
            kind = "array"
        if kind == "array":
            return pdf.Rect(*(float(n) for n in re.findall(NUMBER,value))).normalize() & page.mediabox
        kind, parent = doc.xref_get_key(node, "Parent")
        if kind != "xref":
            return page.mediabox
        node = int(parent.split()[0])


def pdf_number(number):
    result = f"{number:.8f}".rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


def values_pdf(numbers):
    return "[" + " ".join(map(pdf_number,numbers)) + "]"


def transform_raw_points(raw, matrix):
    values = [float(num) for num in re.findall(NUMBER,raw)]
    points = [pdf.Point(x,y)*matrix for x,y in zip(values[::2],values[1::2])]
    return [coord for point in points for coord in point]


def private_content(doc, page, prefix):
    before = doc.get_new_xref()
    after = doc.get_new_xref()
    for xref, stream in ((before,prefix),(after,b"\nQ\n")):
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref,stream)
    refs = [before,*page.get_contents(),after]
    doc.xref_set_key(page.xref,"Contents","[" + " ".join(f"{xref} 0 R" for xref in refs) + "]")


def adjust_layout(doc, indices, margins, paper, orientation, angle):
    plans = [(i, crop_rectangle(doc[i],margins)) for i in indices]
    if paper is None and not angle:
        for index, clip in plans:
            page = doc[index]
            offset = page.cropbox_position
            unrotated = clip*page.derotation_matrix
            page.set_cropbox(unrotated + (offset.x,offset.y,offset.x,offset.y))
        return

    matrices = {}
    links = []
    for page in doc:
        for link in page.get_links():
            if link["kind"] == pdf.LINK_GOTO and link.get("xref",0)>0:
                links.append((link["xref"],link["page"]))
    links.extend((dest["xref"],dest["page"]) for _,_,_,dest in doc.get_toc(simple=False)
                 if dest["kind"]==pdf.LINK_GOTO and dest.get("xref",0)>0)
    turn = pdf.Matrix(angle)
    for index, clip in plans:
        page = doc[index]
        raw = raw_cropbox(page)
        old_to_view = pdf.Matrix(1,0,0,-1,-raw.x0,raw.y1)*page.rotation_matrix
        width,height = paper if paper else (clip.width,clip.height)
        if paper and (orientation == 2 or (orientation == 0 and clip.width > clip.height)):
            width,height = height,width
        rotated = clip*turn
        scale = min(width/rotated.width,height/rotated.height)
        center = (rotated.tl+rotated.br)/2
        transform = turn*pdf.Matrix(scale,scale)*pdf.Matrix(1,0,0,1,width/2-center.x*scale,height/2-center.y*scale)
        flip = pdf.Matrix(1,0,0,-1,0,height)
        matrix = old_to_view*transform*flip
        matrices[index] = matrix
        polygon = [point*transform*flip for point in (clip.tl,clip.tr,clip.br,clip.bl)]
        outline = " ".join(f"{pdf_number(p.x)} {pdf_number(p.y)} {op}" for p,op in zip(polygon,("m","l","l","l")))
        command = " ".join(map(pdf_number,matrix))
        private_content(doc,page,f"q {outline} h W n {command} cm\n".encode("ascii"))
        for xref, _, _ in page.annot_xrefs():
            kind,value = doc.xref_get_key(xref,"Rect")
            if kind == "array":
                rect = pdf.Rect(*(float(num) for num in re.findall(NUMBER,value)))*matrix
                doc.xref_set_key(xref,"Rect",values_pdf(rect))
            for key in ("QuadPoints","Vertices","L","CL"):
                kind,value = doc.xref_get_key(xref,key)
                if kind == "array":
                    doc.xref_set_key(xref,key,values_pdf(transform_raw_points(value,matrix)))
            kind,ink = doc.xref_get_key(xref,"InkList")
            if kind == "array":
                doc.xref_set_key(xref,"InkList",re.sub(r"\[[^\[\]]+\]",
                    lambda stroke:values_pdf(transform_raw_points(stroke[0],matrix)),ink))
        page.set_rotation(0)
        page.set_mediabox(pdf.Rect(0,0,width,height))
    for xref, target in links:
        if target not in matrices:
            continue
        for key in ("A/D","Dest"):
            kind, value = doc.xref_get_key(xref,key)
            match = re.fullmatch(rf"\[\s*(\d+\s+\d+\s+R)\s*/XYZ\s*({NUMBER})\s*({NUMBER})\s*({NUMBER}|null)\s*\]",value)
            if kind=="array" and match:
                point=pdf.Point(float(match[2]),float(match[3]))*matrices[target]
                doc.xref_set_key(xref,key,f"[{match[1]} /XYZ {pdf_number(point.x)} {pdf_number(point.y)} {match[4]}]")


def layout_dialog(canvas):
    dialog = QDialog(canvas)
    dialog.setWindowTitle("\u88c1\u8fb9\u3001\u7ea0\u504f\u548c\u7edf\u4e00\u5c3a\u5bf8")
    form = QFormLayout(dialog)
    pages = field_range(str(canvas.index+1))
    form.addRow("\u9875\u7801\u8303\u56f4\uff08\u6216\u5168\u90e8\uff09",pages)
    margins = []
    for label in ("\u4e0a\u88c1\u8fb9", "\u53f3\u88c1\u8fb9", "\u4e0b\u88c1\u8fb9", "\u5de6\u88c1\u8fb9"):
        spin = QDoubleSpinBox()
        spin.setRange(0, 200)
        spin.setSuffix(" mm")
        form.addRow(label,spin)
        margins.append(spin)
    paper = QComboBox()
    paper.addItem("\u4fdd\u7559\u539f\u9875\u5927\u5c0f",None)
    for label, size in PAGE_SIZES.items():
        paper.addItem(label,tuple(mm*MM for mm in size))
    form.addRow("\u9875\u9762\u89c4\u683c",paper)
    orientation = QComboBox()
    orientation.addItems(["\u968f\u539f\u9875","\u7eb5\u5411","\u6a2a\u5411"])
    orientation.setEnabled(False)
    paper.currentIndexChanged.connect(lambda i:orientation.setEnabled(i!=0))
    form.addRow("\u65b9\u5411",orientation)
    angle = QDoubleSpinBox()
    angle.setRange(-15,15)
    angle.setSingleStep(.2)
    angle.setSuffix("\u00b0")
    form.addRow("\u7ea0\u504f\u89d2\u5ea6\uff08\u6b63\u6570\u987a\u65f6\u9488\uff09",angle)
    hint = QLabel("\u88c1\u8fb9\u540e\uff0c\u7edf\u4e00\u5c3a\u5bf8\u4f1a\u7b49\u6bd4\u7f29\u653e\u9875\u9762\u5185\u5bb9\u3002\u7ea0\u504f\u4f7f\u7528\u4f60\u586b\u5199\u7684\u89d2\u5ea6\uff0c\u53ef\u5148\u5728\u5355\u9875\u8bd5\u7528\u3002")
    hint.setWordWrap(True)
    form.addRow(hint)
    controls(dialog,form)
    if dialog.exec()!=QDialog.Accepted:
        return
    selection = selected_pages(pages,canvas)
    values = tuple(margin.value()*MM for margin in margins)
    target = paper.currentData()
    rotation = angle.value()
    if not (any(values) or target or rotation):
        return
    canvas.commit()
    canvas.transition("\u8c03\u6574\u9875\u9762\u7248\u5f0f",lambda:adjust_layout(
        canvas.doc,selection,values,target,orientation.currentIndex(),rotation
    ),full=True)


class AnnotationPanel(QDockWidget):
    def __init__(self, app):
        super().__init__("\u6279\u6ce8\u7ba1\u7406",app)
        self.app = app
        self.setObjectName("annotationPanel")
        body = QWidget()
        layout = QVBoxLayout(body)
        self.filter = QComboBox()
        self.scope = QCheckBox("\u53ea\u770b\u5f53\u524d\u9875")
        layout.addWidget(self.filter)
        layout.addWidget(self.scope)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["\u9875", "\u7c7b\u578b", "\u5185\u5bb9"])
        self.tree.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.tree.setColumnWidth(0,42)
        self.tree.setColumnWidth(1,75)
        layout.addWidget(self.tree)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.go = button("\u8df3\u9875",self.jump)
        self.remove = button("\u5220\u9664\u9009\u4e2d",self.delete)
        self.export = button("\u5bfc\u51fa CSV",self.export_visible)
        for item in (self.go,self.remove,self.export):
            row.addWidget(item)
        self.setWidget(body)
        self.filter.currentIndexChanged.connect(self.show_rows)
        self.scope.toggled.connect(self.show_rows)
        self.tree.itemDoubleClicked.connect(lambda item,column:self.jump())
        self.tree.itemSelectionChanged.connect(self.enable)
        self.entries = []
        self.canvas = None
        self.revision = None
        self.enable()

    def refresh(self, force=False):
        self.canvas = self.app.active()
        revision = (self.canvas, self.canvas.doc, self.canvas.current) if self.canvas is not None else None
        if not force and revision == self.revision:
            if self.scope.isChecked():
                self.show_rows()
            return
        self.revision = revision
        self.entries = []
        if self.canvas is not None:
            for page in self.canvas.doc:
                for annot in page.annots():
                    title = annot.type[1]
                    info = annot.info
                    contents = info.get("content","").strip()
                    snippet = page.get_textbox(annot.rect).strip() if title in ("Highlight","Underline","StrikeOut","Squiggly") else ""
                    self.entries.append((page.number, annot.xref, title, contents or snippet or info.get("subject",""), info.get("title","")))
        current = self.filter.currentData()
        with QSignalBlocker(self.filter):
            self.filter.clear()
            self.filter.addItem("\u5168\u90e8\u7c7b\u578b",None)
            for name in sorted({entry[2] for entry in self.entries}):
                self.filter.addItem(NOTE_TYPES.get(name,name),name)
            self.filter.setCurrentIndex(max(0,self.filter.findData(current)))
        self.show_rows()

    def show_rows(self):
        name = self.filter.currentData()
        old = {(item.data(0,Qt.UserRole)[0],item.data(0,Qt.UserRole)[1]) for item in self.tree.selectedItems()}
        self.tree.clear()
        for entry in self.entries:
            page, xref, kind, content, author = entry
            if name and name!=kind:
                continue
            if self.canvas is not None and self.scope.isChecked() and page!=self.canvas.index:
                continue
            item = QTreeWidgetItem(self.tree,[str(page+1), NOTE_TYPES.get(kind,kind), " ".join(content.split())])
            item.setData(0,Qt.UserRole,entry)
            item.setToolTip(2,content)
            if (page,xref) in old:
                item.setSelected(True)
        self.enable()

    def enable(self):
        has_selection = bool(self.tree.selectedItems())
        self.go.setEnabled(has_selection)
        self.remove.setEnabled(has_selection and self.canvas is not None and not self.canvas.locked)
        self.export.setEnabled(self.tree.topLevelItemCount()>0)

    def jump(self):
        current = self.tree.currentItem()
        if current is not None and self.canvas is not None:
            self.canvas.go(current.data(0,Qt.UserRole)[0])

    def delete(self):
        canvas = self.canvas
        entries = [item.data(0,Qt.UserRole) for item in self.tree.selectedItems()]
        if canvas is None or not entries:
            return
        if QMessageBox.question(self,"\u5220\u9664\u6279\u6ce8",f"\u5220\u9664\u9009\u4e2d\u7684 {len(entries)} \u6761\u6279\u6ce8\uff1f",
                                QMessageBox.Yes | QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
            return
        original = canvas.doc
        canvas.commit()
        if canvas.doc is not original:
            self.refresh(force=True)
            QMessageBox.information(self,"\u6279\u6ce8\u5217\u8868\u5df2\u66f4\u65b0","\u6587\u5b57\u4fee\u6539\u5df2\u5e94\u7528\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u8981\u5220\u9664\u7684\u6279\u6ce8\u3002")
            return
        def change():
            for index, xref, *_ in entries:
                page = canvas.doc[index]
                annotation = page.load_annot(xref)
                if annotation is None:
                    raise ValueError("\u6279\u6ce8\u5217\u8868\u5df2\u53d8\u5316\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u3002")
                page.delete_annot(annotation)
        canvas.transition("\u5220\u9664\u9009\u4e2d\u6279\u6ce8",change,full=True)

    def export_visible(self):
        rows = [self.tree.topLevelItem(i).data(0,Qt.UserRole) for i in range(self.tree.topLevelItemCount())]
        if not rows:
            return
        default = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))/(self.canvas.path.stem+"_\u6279\u6ce8.csv")
        name, _ = QFileDialog.getSaveFileName(self,"\u5bfc\u51fa\u5f53\u524d\u5217\u8868\u7684\u6279\u6ce8",str(default),"CSV (*.csv)",
                                              options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return
        dest = Path(name)
        if not dest.suffix:
            dest = dest.with_suffix(".csv")
        if dest.suffix.lower()!=".csv" or dest.exists():
            raise ValueError("\u8bf7\u9009\u62e9\u4e00\u4e2a\u65b0\u7684 CSV \u6587\u4ef6\u540d\u3002")
        def safe(cell):
            return "'"+cell if cell.lstrip().startswith(("=","+","-","@")) else cell
        with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".annotation-export-") as folder:
            temp = Path(folder)/"annotations.csv"
            with temp.open("w",encoding="utf-8-sig",newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["\u9875\u7801","\u7c7b\u578b","\u5185\u5bb9","\u4f5c\u8005"])
                for page, _, kind, content, author in rows:
                    writer.writerow([page+1,NOTE_TYPES.get(kind,kind),safe(content),safe(author)])
            temp.rename(dest)
        self.app.statusBar().showMessage("\u5df2\u5bfc\u51fa\u6279\u6ce8  "+str(dest))
