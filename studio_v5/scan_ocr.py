from dataclasses import dataclass
from pathlib import Path
import json
import math
import re

import pymupdf as pdf
import numpy as np
from PIL import Image
from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QPushButton, QVBoxLayout

from filecenter import mineru_exe
from pdf_editor import choose_font
from pdf_marks import place_overlay

OCR_LAYER = "FileCenterScanText"
EDITABLE_TYPES = {"text","paragraph_title","title","header","footer","page_number","ref_text"}


@dataclass
class Region:
    page: int
    index: int
    box: tuple
    original: str
    edited: str

    def rect(self, page):
        return pdf.Rect(self.box)*pdf.Matrix(page.rect.width,page.rect.height)


def _text(value):
    if isinstance(value,str):
        return value
    if isinstance(value,list):
        return "".join(_text(child.get("content","")) for child in value
                       if isinstance(child,dict) and child.get("type") in ("text","link"))
    return ""


def load_regions(file, indices):
    parsed = json.loads(Path(file).read_text(encoding="utf-8-sig"))
    if (parsed.get("schema"),parsed.get("schema_version")) not in {
        ("docvortex.middle","2.0"),("docvortex.middle","2.1")
    }:
        raise ValueError("\u5f53\u524d MinerU JSON \u683c\u5f0f\u672a\u901a\u8fc7\u517c\u5bb9\u68c0\u67e5\u3002")
    pages = parsed["pages"]
    if sorted(page["page_idx"] for page in pages) != sorted(indices):
        raise ValueError("\u8fd4\u56de\u9875\u7801\u4e0e\u8bf7\u6c42\u4e0d\u4e00\u81f4\uff0c\u5df2\u505c\u6b62\u5bfc\u51fa\u3002")
    transforms = parsed.get("extensions",{}).get("mineru_source_transforms",{})
    result = []
    for page in pages:
        index = page["page_idx"]
        inverse = transforms.get(str(index))
        if inverse is not None:
            inverse = np.asarray(inverse,dtype=float)
            if inverse.shape != (3,3) or not np.isfinite(inverse).all():
                raise ValueError("\u9875\u9762\u7684\u5750\u6807\u53d8\u6362\u65e0\u6548\u3002")
        for block in page["blocks"]:
            if block.get("type") not in EDITABLE_TYPES:
                continue
            value = _text(block.get("content")).strip()
            if not value:
                continue
            box = block.get("bbox")
            if not isinstance(box,list) or len(box)!=4:
                continue
            x0,y0,x1,y1=map(float,box)
            if not (0<=x0<x1<=1 and 0<=y0<y1<=1):
                raise ValueError("\u8bc6\u522b\u6846\u8d85\u51fa\u9875\u9762\uff0c\u5df2\u505c\u6b62\u5bfc\u51fa\u3002")
            if inverse is not None:
                points=np.array([(x0,y0,1),(x1,y0,1),(x1,y1,1),(x0,y1,1)])@inverse.T
                if np.any(np.abs(points[:,2])<1e-8):
                    raise ValueError("\u9875\u9762\u53d8\u6362\u4e0d\u80fd\u8fd8\u539f\u8fd9\u4e2a\u6587\u5b57\u6846\u3002")
                mapped=(points[:,:2]/points[:,2:3]).clip(0,1)
                x0,y0=mapped.min(axis=0)
                x1,y1=mapped.max(axis=0)
            if x0<x1 and y0<y1:
                result.append(Region(index,block["index"],(x0,y0,x1,y1),value,value))
    return result


def mineru_configuration(path, output, indices):
    exe=mineru_exe({})
    if not exe:
        raise RuntimeError("\u672a\u627e\u5230\u672c\u673a MinerU\u3002\u8bf7\u7528\u300c\u8f6c\u6362\u77e9\u9635\u300d\u68c0\u67e5\u5df2\u6709\u5b89\u88c5\u3002")
    args=["parse",str(path),"--output",str(output),"--format","middle_json","--tier","basic","--ocr-mode","ocr"]
    if path.suffix.lower()==".pdf":
        args.extend(["--pages",",".join(str(index+1) for index in indices)])
    env=QProcessEnvironment.systemEnvironment()
    for name in ("MINERU_REMOTE_URL","MINERU_API_KEY","MINERU_ACCESS_TOKEN"):
        env.remove(name)
    for key,value in {
        "MINERU_MODEL_SOURCE":"local", "HF_HUB_OFFLINE":"1", "TRANSFORMERS_OFFLINE":"1",
        "HF_HUB_DISABLE_TELEMETRY":"1", "PYTHONIOENCODING":"utf-8",
        "PYTHONDONTWRITEBYTECODE":"1",
    }.items():
        env.insert(key,value)
    return exe,args,env


def recognize(parent, source, indices, folder):
    output=folder/"middle.json"
    exe,args,env=mineru_configuration(source,output,indices)
    dialog=QDialog(parent)
    dialog.setWindowTitle("\u672c\u5730\u626b\u63cf\u6587\u5b57\u8bc6\u522b")
    layout=QVBoxLayout(dialog)
    label=QLabel(f"\u6b63\u5728\u7528\u672c\u673a MinerU \u8bc6\u522b {len(indices)} \u9875\uff0c\u6587\u4ef6\u4e0d\u4e0a\u4f20\u3002")
    layout.addWidget(label)
    progress=QProgressBar()
    progress.setRange(0,0)
    layout.addWidget(progress)
    cancel=QPushButton("\u53d6\u6d88\u8bc6\u522b")
    layout.addWidget(cancel)
    process=QProcess(dialog)
    process.setProcessEnvironment(env)
    process.setWorkingDirectory(str(folder))
    process.setProcessChannelMode(QProcess.MergedChannels)
    timer=QTimer(dialog)
    timer.setSingleShot(True)
    tail=b""
    reason=None

    def gather():
        nonlocal tail
        tail=(tail+bytes(process.readAllStandardOutput()))[-6000:]

    def finished(code,status):
        gather()
        if reason is None and status==QProcess.NormalExit and code==0 and output.is_file():
            dialog.accept()
        else:
            dialog.reject()

    def timed_out():
        nonlocal reason
        reason="\u672c\u5730 OCR \u8d85\u65f6\uff0c\u8bf7\u5c1d\u8bd5\u51cf\u5c11\u9009\u4e2d\u9875\u6570\u3002"
        dialog.reject()

    def cancelled():
        nonlocal reason
        reason=""
        dialog.reject()

    def failed(error):
        if error==QProcess.FailedToStart:
            dialog.reject()

    process.readyReadStandardOutput.connect(gather)
    process.finished.connect(finished)
    process.errorOccurred.connect(failed)
    cancel.clicked.connect(cancelled)
    timer.timeout.connect(timed_out)
    process.start(str(exe),args)
    timer.start(12*60*1000)
    accepted=dialog.exec()==QDialog.Accepted
    timer.stop()
    if process.state()!=QProcess.NotRunning:
        process.kill()
        process.waitForFinished(5000)
    if accepted:
        return load_regions(output,indices)
    if reason is not None:
        if reason:
            raise RuntimeError(reason)
        return None
    details=[line.strip() for line in tail.decode("utf-8","replace").splitlines() if line.strip()]
    if details or process.exitCode() or process.error()==QProcess.FailedToStart:
        message=details[-1] if details else process.errorString()
        raise RuntimeError("\u672c\u5730 MinerU \u8bc6\u522b\u5931\u8d25\uff1a"+message[:420])
    return None


def _wrap(text, font, size, width):
    rows=[]
    for paragraph in text.splitlines() or [""]:
        line=""
        words=re.findall(r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*|\s+|.",paragraph)
        for word in words:
            if not line and word.isspace():
                continue
            if font.text_length(line+word,fontsize=size)>width:
                if line.rstrip():
                    rows.append(line.rstrip())
                line=""
                if font.text_length(word,fontsize=size)>width:
                    for char in word:
                        if font.text_length(char,fontsize=size)>width:
                            return None
                        if font.text_length(line+char,fontsize=size)>width:
                            rows.append(line)
                            line=""
                        line+=char
                else:
                    line=word.lstrip()
            else:
                line+=word
        rows.append(line.rstrip())
    return rows


def fitted_lines(page, box, value, font=None):
    if not value.strip():
        return None, ()
    font = font or choose_font(page,None,"",value)
    size = min(48,box.height*.75)
    minimum = min(5.,size)
    width = box.width*.97
    while size>=minimum-.001:
        rows = _wrap(value,font,size,width)
        glyph_height = (font.ascender-font.descender)*size
        step = max(glyph_height,size*1.15)
        if rows is not None and glyph_height+step*(len(rows)-1)<=box.height:
            top=box.y0+(box.height-glyph_height-step*(len(rows)-1))/2
            return font, [(str(row),pdf.Point(box.x0+box.width*.015,top+font.ascender*size+i*step),size)
                          for i,row in enumerate(rows) if row]
        size-=.35
    raise ValueError("\u6587\u5b57\u653e\u4e0d\u8fdb\u539f\u6846\uff0c\u8bf7\u7f29\u77ed\u6587\u5b57\u6216\u5206\u5f00\u5904\u7406\u3002")


def background_color(page, box):
    clip = box & page.rect
    ref = page.get_pixmap(matrix=pdf.Matrix(2,2),clip=clip,annots=False,alpha=False)
    pixels=np.frombuffer(ref.samples,dtype=np.uint8).reshape(ref.height,ref.width,3).astype(np.int16)
    if min(ref.height,ref.width)<8:
        return None
    n=max(1,min(ref.height,ref.width)//12)
    boundary=np.concatenate((pixels[:n].reshape(-1,3),pixels[-n:].reshape(-1,3),
                             pixels[:,:n].reshape(-1,3),pixels[:,-n:].reshape(-1,3)))
    base=np.median(boundary,axis=0)
    delta=np.max(np.abs(boundary-base),axis=1)
    matching=np.max(np.abs(pixels-base),axis=2)<=20
    if np.mean(delta<=20)<.86 or np.mean(matching)<.57 or np.max(base)-np.min(base)>60:
        return None
    return tuple(float(v/255) for v in base)


def build_page_layers(doc, regions, visible):
    by_page={}
    for region in regions:
        value=region.edited
        if visible and value==region.original:
            continue
        if not visible and not value.strip():
            continue
        by_page.setdefault(region.page,[]).append(region)
    if not by_page:
        raise ValueError("\u6ca1\u6709\u53ef\u5bfc\u51fa\u7684\u6587\u5b57\u4fee\u6539\u3002")
    for index, selected in by_page.items():
        page=doc[index]
        if page.get_text().strip():
            raise ValueError(f"\u7b2c {index+1} \u9875\u5df2\u6709\u6587\u5b57\u5c42\u3002\u4e3a\u907f\u514d\u91cd\u53e0\uff0c\u8bf7\u4ec5\u9009\u6ca1\u6709\u6587\u5b57\u5c42\u7684\u626b\u63cf\u9875\u3002")
        with pdf.open() as overlay:
            layer=overlay.new_page(width=page.rect.width,height=page.rect.height)
            for region in selected:
                rect=region.rect(page)
                value=region.edited
                requested=region.original.replace("\n"," ").strip()
                if visible:
                    color=background_color(page,rect)
                    if color is None:
                        raise ValueError(f"\u7b2c {index+1} \u9875\u300c{requested[:30]}\u300d\u9644\u8fd1\u80cc\u666f\u590d\u6742\uff0c\u8bf7\u6539\u7528\u53ef\u641c\u7d22\u5bfc\u51fa\u3002")
                    layer.draw_rect(rect,color=None,fill=color,overlay=True)
                try:
                    font, lines=fitted_lines(page,rect,value)
                except ValueError as exc:
                    raise ValueError(f"\u7b2c {index+1} \u9875\u300c{requested[:30]}\u300d\uff1a{exc}") from exc
                if lines:
                    luminance=sum(color) if visible else 3
                    writer=pdf.TextWriter(layer.rect,color=(.10,.12,.15) if luminance>1.4 else (.97,.97,.97))
                    for text, baseline, size in lines:
                        writer.append(baseline,text,font=font,fontsize=size)
                    writer.write_text(layer,render_mode=0 if visible else 3)
            if layer.get_contents():
                place_overlay(page,overlay,OCR_LAYER)
    return tuple(by_page)
