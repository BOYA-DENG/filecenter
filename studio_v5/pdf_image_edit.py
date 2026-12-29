from io import BytesIO

import pymupdf as pdf
from PIL import Image, ImageEnhance, ImageOps, ImageQt
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QPushButton, QSpinBox, QVBoxLayout,
)


def png(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def pixmap(image, limit=(400, 340)):
    preview = image.convert("RGBA")
    preview.thumbnail(limit, Image.Resampling.LANCZOS)
    return QPixmap.fromImage(ImageQt.ImageQt(preview))


def transform_patch(image, replacement, trims, brightness):
    w, h = image.size
    left, top, right, bottom = trims
    rect = (round(w*left/100), round(h*top/100), w-round(w*right/100), h-round(h*bottom/100))
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        raise ValueError("\u9009\u533a\u592a\u5c0f\uff0c\u8bf7\u51cf\u5c0f\u88c1\u5207\u91cf\u3002")
    if replacement is None:
        base = image.crop(rect)
    else:
        base = replacement.crop(tuple(round(v*limit/original) for v,limit,original in
                                      zip(rect, replacement.size*2, image.size*2)))
    if base.size != image.size:
        base = ImageOps.fit(base, image.size, Image.Resampling.LANCZOS)
    return ImageEnhance.Brightness(base).enhance(brightness/100)


def _placed_images(page):
    return [(info, pdf.Rect(info["bbox"])*page.rotation_matrix)
            for info in page.get_image_info(xrefs=True)]


def _unique_image(doc, index, xref, placements):
    # Resources on a different page may reference this XObject even if that page does not draw it.
    if sum(info["xref"]==xref for info,_ in placements)!=1:
        return False
    return not any(any(im[0]==xref for im in doc.get_page_images(i,full=True))
                   for i in range(len(doc)) if i!=index)


def image_region(doc, index, region):
    page = doc[index]
    placements = _placed_images(page)
    wrapped_sources=set()
    for form,_,_,_ in page.get_xobjects():
        if doc.xref_get_key(form,"FileCenterImagePatch")==("bool","true"):
            kind,value=doc.xref_get_key(form,"Resources/XObject/Original")
            if kind=="xref":
                wrapped_sources.add(int(value.split()[0]))
    if region.width < 2 or region.height < 2:
        point = (region.tl+region.br)/2
        candidates = [box for _,box in placements if point in box]
        if not candidates:
            raise ValueError("\u8bf7\u5355\u51fb\u56fe\u7247\uff0c\u6216\u62d6\u51fa\u8981\u7f16\u8f91\u7684\u56fe\u7247\u533a\u57df\u3002")
        region = min(candidates,key=lambda item:item.get_area())
    region &= page.rect
    if region.width<2 or region.height<2:
        raise ValueError("\u9009\u533a\u592a\u5c0f\u3002")
    for info, box in sorted(placements,key=lambda item:item[1].get_area()):
        xref = info["xref"]
        if not xref or xref in wrapped_sources or region not in (box+(-.5,-.5,.5,.5)):
            continue
        mapping = pdf.Matrix(*info["transform"])*page.rotation_matrix
        if mapping.a<=0 or mapping.d<=0 or abs(mapping.b)+abs(mapping.c)>.01:
            continue
        if not _unique_image(doc,index,xref,placements):
            continue
        record = doc.extract_image(xref)
        if record is None or record.get("smask") or record["width"]*record["height"]>36_000_000:
            continue
        with Image.open(BytesIO(record["image"])) as embedded:
            image=embedded.convert("RGB")
        unit = region*~mapping
        w,h=image.size
        patch = (max(0,int(unit.x0*w)),max(0,int(unit.y0*h)),
                 min(w,round(unit.x1*w)),min(h,round(unit.y1*h)))
        if patch[2]-patch[0]>=2 and patch[3]-patch[1]>=2:
            return region, image.crop(patch), (xref,image.size,patch)
    if any(span["type"]!=3 and (pdf.Rect(span["bbox"])*page.rotation_matrix).intersects(region)
           for span in page.get_texttrace()):
        raise ValueError("\u8fd9\u4e2a\u9009\u533a\u548c\u9875\u9762\u4e0a\u7684\u53ef\u89c1\u6587\u5b57\u53e0\u5728\u4e00\u8d77\u3002\u8bf7\u7f29\u5c0f\u9009\u533a\uff0c\u907f\u514d\u8986\u76d6\u6587\u5b57\u3002")
    if not any(box.intersects(region) for _,box in placements):
        raise ValueError("\u9009\u533a\u5185\u6ca1\u6709\u56fe\u7247\u3002")
    scale=min(2.4,2800/max(region.width,region.height))
    raster=page.get_pixmap(matrix=pdf.Matrix(scale,scale),clip=region,annots=False,alpha=False)
    return region, Image.frombytes("RGB",(raster.width,raster.height),raster.samples), None


def apply_patch(doc,index,region,patch,native):
    page=doc[index]
    if native is None:
        page.insert_image(region*page.derotation_matrix,stream=png(patch),rotate=page.rotation,keep_proportion=False)
        return
    xref,(w,h),bounds=native
    # Keep the original encoded image and ICC profile. The PDF content stream
    # keeps painting the same object in the same place, behind any later text.
    page.wrap_contents()
    streams=page.get_contents()
    patch_xref=page.insert_image(pdf.Rect(0,0,1,1),stream=png(patch))
    doc.xref_set_key(page.xref,"Contents","["+" ".join(f"{item} 0 R" for item in streams)+"]")
    source=doc.get_new_xref()
    doc.update_object(source,"<<>>")
    doc.xref_copy(xref,source)
    doc.update_object(xref,
        f"<< /Type /XObject /Subtype /Form /FileCenterImagePatch true /BBox [0 0 1 1] "
        f"/Resources << /XObject << /Original {source} 0 R /Patch {patch_xref} 0 R >> >> >>")
    x0,y0,x1,y1=bounds
    sx,sy,tx,ty=(x1-x0)/w,(y1-y0)/h,x0/w,1-y1/h
    commands=f"q /Original Do Q\nq {sx:.9f} 0 0 {sy:.9f} {tx:.9f} {ty:.9f} cm /Patch Do Q\n"
    doc.update_stream(xref,commands.encode("ascii"))


def edit_image_region(canvas,selection):
    canvas.commit()
    index=canvas.index
    region, original, native=image_region(canvas.doc,index,selection)
    dialog=QDialog(canvas)
    dialog.setWindowTitle("\u9875\u5185\u56fe\u7247\u7f16\u8f91")
    dialog.resize(860,570)
    layout=QVBoxLayout(dialog)
    compare=QHBoxLayout()
    labels=[]
    for text in ("\u539f\u9009\u533a","\u4fee\u6539\u9884\u89c8"):
        col=QVBoxLayout()
        col.addWidget(QLabel(text))
        label=QLabel(alignment=Qt.AlignCenter)
        label.setMinimumSize(240,220)
        col.addWidget(label)
        compare.addLayout(col)
        labels.append(label)
    layout.addLayout(compare)
    labels[0].setPixmap(pixmap(original))
    parameters=QFormLayout()
    layout.addLayout(parameters)
    spin=QSpinBox()
    spin.setRange(45,175)
    spin.setSuffix("%")
    spin.setValue(100)
    parameters.addRow("\u4eae\u5ea6",spin)
    controls=QHBoxLayout()
    crop=[]
    for name in ("\u5de6","\u4e0a","\u53f3","\u4e0b"):
        trim=QSpinBox()
        trim.setRange(0,45)
        trim.setSuffix("%")
        controls.addWidget(QLabel(name))
        controls.addWidget(trim)
        crop.append(trim)
    parameters.addRow("\u88c1\u6389\u7684\u6bd4\u4f8b",controls)
    replace_button=QPushButton("\u9009\u62e9\u66ff\u6362\u56fe\u7247")
    parameters.addRow(replace_button)
    hint=QLabel("\u88c1\u5207\u540e\u5185\u5bb9\u4f1a\u91cd\u65b0\u586b\u6ee1\u539f\u9009\u533a\u3002"
                + ("\u6539\u52a8\u5e94\u7528\u5230\u672c\u9875\u7684\u539f\u56fe\u7247\u50cf\u7d20\uff0c\u9875\u9762\u4e0a\u7684\u6587\u5b57\u4e0e\u6279\u6ce8\u4f1a\u4fdd\u7559\u3002" if native else
                   "\u9884\u89c8\u786e\u8ba4\u540e\u5c06\u7ed3\u679c\u8986\u76d6\u5728\u8fd9\u4e2a\u9009\u533a\u3002"))
    hint.setWordWrap(True)
    layout.addWidget(hint)
    buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("\u5e94\u7528\u5230\u5de5\u4f5c\u526f\u672c")
    buttons.button(QDialogButtonBox.Cancel).setText("\u53d6\u6d88")
    layout.addWidget(buttons)
    replacement=None
    result=original
    def refresh():
        nonlocal result
        changes=tuple(widget.value() for widget in crop)
        result=transform_patch(original,replacement,changes,spin.value())
        labels[1].setPixmap(pixmap(result))
        buttons.button(QDialogButtonBox.Ok).setEnabled(bool(replacement is not None or any(changes) or spin.value()!=100))
    def choose():
        nonlocal replacement
        name,_=QFileDialog.getOpenFileName(dialog,"\u9009\u62e9\u66ff\u6362\u56fe\u7247","",
                                           "\u56fe\u7247 (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)")
        if name:
            with Image.open(name) as image:
                replacement=ImageOps.exif_transpose(image).convert(original.mode)
            refresh()
    replace_button.clicked.connect(choose)
    for control in [spin,*crop]:
        control.valueChanged.connect(refresh)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    refresh()
    if dialog.exec()==QDialog.Accepted:
        canvas.transition("\u7f16\u8f91\u9875\u5185\u56fe\u7247",
                          lambda:apply_patch(canvas.doc,index,region,result,native),full=True)
