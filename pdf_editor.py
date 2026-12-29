from pathlib import Path
from tempfile import NamedTemporaryFile
import shutil
import tkinter as tk
from tkinter import colorchooser, ttk, filedialog, messagebox, simpledialog

import pymupdf as pdf


def save_pdf(doc, path):
    with NamedTemporaryFile(dir=path.parent, suffix=".pdf", delete=False) as f:
        tmp = Path(f.name)
    try:
        doc.save(str(tmp), garbage=4, deflate=True)
        with pdf.open(tmp) as check:
            if len(check) != len(doc) or check.is_repaired:
                raise ValueError("\u4fdd\u5b58\u6821\u9a8c\u5931\u8d25")
            for page in check:
                page.get_displaylist()
        if path.exists():
            with NamedTemporaryFile(dir=path.parent, prefix=path.stem + ".bak-", suffix=".pdf", delete=False) as backup:
                with path.open("rb") as source:
                    shutil.copyfileobj(source, backup)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class TextDialog(simpledialog.Dialog):
    def __init__(self,parent,old):
        self.old=old
        super().__init__(parent,"\u7f16\u8f91\u6587\u5b57")

    def body(self,box):
        ttk.Label(box,text="Enter \u6362\u884c\uff0cCtrl+V \u7c98\u8d34\u3002\u5b57\u53f7\u7559\u7a7a\u6cbf\u7528\u539f\u503c\uff0c\u884c\u8ddd\u53ef\u9009\u586b\u3002").pack()
        self.field=tk.Text(box,width=54,height=6,undo=True)
        self.field.pack()
        self.field.insert("1.0",self.old)
        self.field.tag_add("sel","1.0","end-1c")
        self.field.bind("<Control-a>",self.select_all)
        self.field.bind("<Return>",self.newline)
        return self.spacing_field(box)

    def newline(self,event):
        if self.field.tag_ranges("sel"):
            self.field.delete("sel.first","sel.last")
        self.field.insert("insert","\n")
        return "break"

    def spacing_field(self,box):
        ttk.Label(box,text="\u884c\u8ddd\uff08\u57fa\u7ebf\u95f4\u8ddd\uff0c\u5355\u4f4d\u4e3a\u70b9\uff09").pack()
        self.spacing=ttk.Entry(box)
        self.spacing.pack()
        return self.field

    def select_all(self,event):
        self.field.tag_add("sel","1.0","end-1c")
        return "break"

    def apply(self):
        self.result=self.field.get("1.0","end-1c").replace("\r","").expandtabs(4),self.spacing.get().strip()


def lines(page):
    return [l for b in page.get_text("dict",flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]
            for l in b.get("lines",[]) if l["spans"]]


import io
import os
import re
import winreg
from functools import lru_cache
from fontTools.ttLib import TTFont, TTLibError


def key(name):
    name=re.sub(r"^[A-Z]{6}\+","",name)
    return name.replace(" ","").replace("-","").casefold().removesuffix("regular").removesuffix("mt").removesuffix("ps").replace("timesnewromanps","timesnewroman")


@lru_cache(maxsize=1)
def catalog():
    system=Path(os.environ["WINDIR"])/"Fonts"
    user=Path(os.environ["LOCALAPPDATA"])/"Microsoft/Windows/Fonts"
    paths=set(system.glob("*"))|set(user.glob("*"))
    for hive,base in ((winreg.HKEY_LOCAL_MACHINE,system),(winreg.HKEY_CURRENT_USER,user)):
        try:
            with winreg.OpenKey(hive,r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as reg:
                for i in range(winreg.QueryInfoKey(reg)[1]):
                    value=winreg.EnumValue(reg,i)[1]
                    if isinstance(value,str):
                        paths.add(base/os.path.expandvars(value))
        except OSError:
            continue
    faces={}
    for path in sorted(paths):
        if path.suffix.lower() not in (".ttf",".otf",".ttc",".otc") or not path.is_file():
            continue
        try:
            with path.open("rb") as source:
                header=source.read(12)
            count=int.from_bytes(header[8:12],"big") if header[:4]==b"ttcf" else 1
            for i in range(min(count,1024)):
                with TTFont(path,fontNumber=i,lazy=True) as font:
                    names=font["name"]
                    full=names.getDebugName(4) or names.getDebugName(6) or path.stem
                    aliases={full}
                    local=None
                    for item in names.names:
                        if item.nameID not in (4,6):
                            continue
                        try:
                            name=item.toUnicode()
                        except UnicodeError:
                            continue
                        aliases.add(name)
                        if item.nameID==4 and item.langID==0x804:
                            local=name
                    label=f"{local} / {full}" if local and local!=full else full
                    if label in faces:
                        label+=f" ({path.name} {i})"
                    faces[label]=(path,i,{key(a) for a in aliases})
        except Exception:
            continue
    return dict(sorted(faces.items(),key=lambda pair:pair[0].casefold()))


def load_face(label):
    path,index,_=catalog()[label]
    if path.suffix.lower() in (".ttc",".otc"):
        stream=io.BytesIO()
        with TTFont(path,fontNumber=index,lazy=True,recalcTimestamp=False) as face:
            face.save(stream,reorderTables=False)
        return pdf.Font(fontbuffer=stream.getvalue())
    return pdf.Font(fontfile=str(path))


@lru_cache(maxsize=1)
def weight_variants():
    variants={}
    for label,(path,index,_) in catalog().items():
        try:
            with TTFont(path,fontNumber=index,lazy=True) as font:
                names=font["name"]
                family=names.getDebugName(16) or names.getDebugName(1)
                metrics=font["OS/2"]
                italic=bool(font["head"].macStyle & 2 or metrics.fsSelection & 513)
                bold=bool(font["head"].macStyle & 1 or metrics.fsSelection & 32 or metrics.usWeightClass>=700)
                if family:
                    variants[label]=(key(family),italic,metrics.usWidthClass,bold,metrics.usWeightClass)
        except (OSError,KeyError,TTLibError):
            continue
    return variants


BASE_WEIGHTS=(
    ("Helvetica","Helvetica-Bold"),
    ("Helvetica-Oblique","Helvetica-BoldOblique"),
    ("Times-Roman","Times-Bold"),
    ("Times-Italic","Times-BoldItalic"),
    ("Courier","Courier-Bold"),
    ("Courier-Oblique","Courier-BoldOblique"),
)
BASE_WEIGHTS_BY_NAME={key(name):pair for pair in BASE_WEIGHTS for name in pair}


def suggest(text):
    for file in ("msyh.ttc","stsong.ttf","simsun.ttc","arial.ttf","seguisym.ttf"):
        for label,(path,index,_) in catalog().items():
            if path.name.lower()!=file or index:
                continue
            try:
                f=load_face(label)
                if all(f.has_glyph(ord(c)) for c in set(text)-{"\n"}):
                    return "\u53ef\u5728\u5b57\u4f53\u83dc\u5355\u9009\u62e9\uff1a"+label
            except Exception:
                continue
    return "\u8bf7\u5728\u5b57\u4f53\u83dc\u5355\u9009\u62e9\u5176\u4ed6\u5b57\u4f53\u3002"


class FontPicker(simpledialog.Dialog):
    def body(self,box):
        self.search=ttk.Entry(box,width=48)
        self.search.pack(fill="x")
        self.list=tk.Listbox(box,width=50,height=18,exportselection=False)
        scroll=ttk.Scrollbar(box,command=self.list.yview)
        scroll.pack(side="right",fill="y")
        self.list.config(yscrollcommand=scroll.set)
        self.list.pack()
        self.list.bind("<Double-Button-1>",self.ok)
        self.search.bind("<KeyRelease>",self.refresh)
        self.refresh()
        return self.search

    def refresh(self,event=None):
        query=key(self.search.get())
        self.list.delete(0,"end")
        for label,(_,_,names) in catalog().items():
            if query in key(label) or any(query in alias for alias in names):
                self.list.insert("end",label)
        self.list.selection_set(0)

    def apply(self):
        if self.list.curselection():
            self.result=self.list.get(self.list.curselection()[0])




def choose_font(page,span,face,text):
    def fits(f):
        return all(c=="\n" or f.has_glyph(ord(c)) for c in set(text))
    if face:
        font=load_face(face)
    elif not span:
        font=pdf.Font("china-s")
    else:
        name=key(span["font"])
        for label,(_,_,aliases) in catalog().items():
            if name in aliases:
                try:
                    full=load_face(label)
                    if fits(full):
                        return full
                except Exception:
                    continue
        for ref,_,_,base,*_ in (page.get_fonts(full=True) if page is not None else []):
            if key(base)!=name or not ref:
                continue
            try:
                data=page.parent.extract_font(ref)[3]
                alias={"Heiti":"china-s","Ming":"china-t","Gothic":"japan","Dotum":"korea"}.get(base,base.split("+")[-1])
                f=pdf.Font(fontbuffer=data) if data else pdf.Font(alias)
                if not data and fits(f):
                    return f,alias
                if fits(f):
                    return f
            except Exception:
                continue
        pair=BASE_WEIGHTS_BY_NAME.get(name)
        if pair:
            base=next(candidate for candidate in pair if key(candidate)==name)
            font=pdf.Font(base)
            if fits(font):
                return font,base
        raise ValueError("原字体无法复用或缺字。"+suggest(text))
    if not fits(font):
        raise ValueError("当前字体缺字。"+suggest(text))
    return font


def edit_line(doc,index,point,line,text,size,face,ink,spacing=None):
    candidate=pdf.open(stream=doc.tobytes(),filetype="pdf")
    page=candidate[index]
    rotation=page.rotation
    page.set_rotation(0)
    others=lines(page)
    span=None
    if line:
        if tuple(line["dir"])!=(1,0) or any(a.type[0]==pdf.PDF_ANNOT_REDACT for a in page.annots()):
            raise ValueError("\u4ec5\u652f\u6301\u6a2a\u6392\u6587\u5b57\uff0c\u4e14\u672c\u9875\u4e0d\u80fd\u6709\u672a\u5e94\u7528\u7684\u6d82\u9ed1\u6807\u8bb0")
        span=line["spans"][0]
        point=pdf.Point(span["origin"])
        if text and not face and len({(v["font"],v["size"],v["color"]) for v in line["spans"]})>1:
            raise ValueError("\u8be5\u884c\u6df7\u6709\u591a\u79cd\u6837\u5f0f\u3002\u82e5\u8981\u7edf\u4e00\u66ff\u6362\uff0c\u8bf7\u660e\u786e\u9009\u62e9\u5b57\u4f53\u3002")
        others.remove(line)
    if text:
        font=choose_font(page,span,face,text)
        alias=None
        if isinstance(font,tuple):
            font,alias=font
        rows=[]
        near=[v["spans"][0]["origin"][1]-point.y for v in others
              if abs(v["bbox"][0]-point.x)<size and size*.85<v["spans"][0]["origin"][1]-point.y<size*2]
        step=float(spacing) if spacing else min(near,default=size*1.25)
        if not size*.8<=step<=2000:
            raise ValueError("\u884c\u8ddd\u8fc7\u5c0f\u6216\u65e0\u6548\uff0c\u8bf7\u586b\u5199\u5408\u7406\u7684\u57fa\u7ebf\u95f4\u8ddd")

        y=point.y
        for part in text.split("\n"):
            while True:
                right=page.rect.x1
                for other in others:
                    box=pdf.Rect(other["bbox"])
                    os=other["spans"][0]
                    if abs(os["origin"][1]-y)<.78*max(size,os["size"]) and box.x1>point.x+0.1:
                        right=min(right,box.x0)
                if y-size*.78<0 or y+size*.18>page.rect.y1:
                    raise ValueError("\u6587\u5b57\u8d85\u51fa\u9875\u9762\uff0c\u8bf7\u8c03\u6574\u4f4d\u7f6e\u6216\u5b57\u53f7")
                width=0
                n=0
                for c in part:
                    w=font.glyph_advance(ord(c))*size
                    if point.x+width+w>right+.01:
                        break
                    width+=w
                    n+=1
                if part and not n:
                    raise ValueError("\u6587\u5b57\u5c06\u8986\u76d6\u76f8\u90bb\u5185\u5bb9\uff0c\u8bf7\u8c03\u6574\u884c\u8ddd\u3001\u5b57\u53f7\u6216\u4f4d\u7f6e")
                if n:
                    rows.append(((point.x,y),part[:n]))
                y+=step
                part=part[n:]
                if not part:
                    break
    if line:
        rect=pdf.Rect(line["bbox"])
        mid=point.y-span["size"]*.35
        page.add_redact_annot(pdf.Rect(rect.x0,mid-.1,rect.x1,mid+.1),fill=False)
        page.apply_redactions(images=0,graphics=0)
        if sorted(s["text"] for l in others for s in l["spans"])!=sorted(s["text"] for l in lines(page) for s in l["spans"]):
            raise ValueError("\u68c0\u6d4b\u5230\u76f8\u90bb\u6587\u5b57\u53ef\u80fd\u88ab\u8bef\u5220\uff0c\u5df2\u53d6\u6d88\u4fee\u6539")
    if text:
        color=ink or (pdf.sRGB_to_pdf(span["color"]) if span else (0,0,0))
        if alias:
            for pos,value in rows:
                page.insert_text(pos,value,fontname=alias,fontsize=size,color=color)
        else:
            resource="Edited"+str(candidate.xref_length())
            start=candidate.xref_length()
            ref=page.insert_font(fontname=resource,fontbuffer=font.buffer)
            # Only override ambiguous glyphs on a newly generated ToUnicode stream.
            space=font.has_glyph(32)
            if " " in text and space and space==font.has_glyph(160):
                kind,key=candidate.xref_get_key(ref,"ToUnicode")
                if kind=="xref" and int(key.split()[0])>=start:
                    cmap=int(key.split()[0])
                    stream=candidate.xref_stream(cmap)
                    entry=f"1 beginbfchar\n<{space:04x}> <0020>\nendbfchar\n".encode("ascii")
                    candidate.update_stream(cmap,stream.replace(b"endcmap",entry+b"endcmap",1))
            for pos,value in rows:
                page.insert_text(pos,value,fontname=resource,fontsize=size,color=color)
    page.set_rotation(rotation)
    return candidate


class PdfEditor(ttk.Frame):
    doc = None
    dirty = False
    zoom = 1.0

    def __init__(self, book):
        super().__init__(book)
        book.add(self, text="  PDF \u7f16\u8f91\u5668  ")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=6)
        for label, action in [
            ("\u6253\u5f00", self.load), ("\u4e0a\u4e00\u9875", lambda: self.move(-1)),
            ("\u4e0b\u4e00\u9875", lambda: self.move(1)), ("\u7f29\u5c0f", lambda: self.move(0, .8)),
            ("\u653e\u5927", lambda: self.move(0, 1.25)), ("\u4fdd\u5b58", self.save),
            ("\u53e6\u5b58\u4e3a", lambda: self.save(True))]:
            ttk.Button(bar, text=label, width=6, command=action).pack(side="left", padx=2)
        self.tools(bar, book)
        self.size = tk.StringVar(value="")
        ttk.Label(bar, text="\u5b57\u53f7").pack(side="left")
        ttk.Spinbox(bar, from_=5, to=120, width=5, textvariable=self.size).pack(side="left")
        self.status = ttk.Label(self, text="\u6253\u5f00\u6216\u62d6\u5165 PDF\uff0c\u5355\u51fb\u6587\u5b57\u884c\u8fdb\u884c\u4fee\u6539\u3002\u7559\u7a7a\u53ef\u5220\u9664\u6574\u884c\u3002")
        self.status.pack(anchor="w")
        ttk.Label(self,text="文字单击编辑，图片拖框插入、拖动移位、单击缩放或删除。批注请拖动。字号留空沿用原值。").pack(anchor="w")
        area = ttk.Frame(self)
        area.pack(fill="both", expand=True)
        self.thumbs=tk.Canvas(area,width=108,height=250,bg="#e4eaf0",highlightthickness=0)
        self.thumbs.bind("<Configure>",lambda e:self.thumb())
        self.thumbs.pack(side="left",fill="y")
        self.thumbs.bind("<MouseWheel>",lambda e:self.move(-1 if e.delta>0 else 1))
        self.canvas = c = tk.Canvas(area, bg="#475569", width=300, height=240)
        for direction, side, axis, view in [("vertical","right","y",c.yview), ("horizontal","bottom","x",c.xview)]:
            scroll = ttk.Scrollbar(area, orient=direction, command=view)
            scroll.pack(side=side, fill=axis)
            c.configure(**{axis+"scrollcommand": scroll.set})
        c.pack(fill="both", expand=True)
        c.bind("<Control-MouseWheel>",self.wheel_zoom)
        c.bind("<MouseWheel>", lambda e: c.yview_scroll(-int(e.delta/120), "units"))
        c.bind("<Button-1>", self.press)
        c.bind("<B1-Motion>", self.motion)
        c.bind("<ButtonRelease-1>", self.release)
        self.winfo_toplevel().bind("<Control-s>", lambda e: self.save() if book.select() == str(self) else None, add="+")

    def can_leave(self):
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("PDF \u7f16\u8f91\u5668", "\u662f\u5426\u4fdd\u5b58\u5f53\u524d\u4fee\u6539\uff1f")
        return answer is False or (answer is True and self.save())

    def load(self, path=None):
        path = path or filedialog.askopenfilename(filetypes=[("PDF","*.pdf")])
        if not path or not self.can_leave():
            return
        try:
            path = Path(path).resolve()
            doc = pdf.open(stream=path.read_bytes(), filetype="pdf")
            if doc.is_encrypted or not doc.is_pdf or not len(doc) or doc.get_sigflags() > 0:
                raise ValueError("\u4e0d\u652f\u6301\u52a0\u5bc6\u3001\u7b7e\u540d\u6216\u7a7a\u6587\u6863")
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.doc, self.path, self.index, self.dirty = doc, path, 0, False
            self.move(0)
        except Exception as exc:
            messagebox.showerror("\u6253\u5f00\u5931\u8d25", str(exc))

    def wheel_zoom(self,event):
        if self.doc is None or not event.delta or self.drag:
            return "break"
        c=self.canvas
        x,y=c.canvasx(event.x),c.canvasy(event.y)
        old=self.scale
        self.move(0,1.2 if event.delta>0 else 1/1.2)
        ratio=self.scale/old
        c.xview_moveto((x*ratio-event.x+c.winfo_pixels(c["highlightthickness"]))/self.image.width())
        c.yview_moveto((y*ratio-event.y+c.winfo_pixels(c["highlightthickness"]))/self.image.height())
        return "break"

    def move(self, delta, factor=1):
        if self.doc is None:
            return
        self.drag=None
        self.index = max(0, min(len(self.doc)-1, self.index + delta))
        self.zoom = max(.25, min(4, self.zoom * factor))
        page = self.doc[self.index]
        self.scale = min(self.zoom, 5000 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pdf.Matrix(self.scale, self.scale))
        self.image = tk.PhotoImage(data=pix.tobytes("ppm"), format="PPM")
        self.thumb()
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self.image, anchor="nw")
        self.canvas.configure(scrollregion=(0,0,pix.width,pix.height))
        self.canvas.yview_moveto(0)
        self.canvas.xview_moveto(0)
        self.update_label()

    def update_label(self):
        self.status.configure(text=f"{'*' if self.dirty else ''}{self.path.name}   {self.index+1}/{len(self.doc)}   {self.scale:.0%}   默认沿用原字体，Enter 换行，Ctrl+滚轮缩放，Ctrl+S 保存")

    def click(self, event):
        if self.doc is None:
            return
        page = self.doc[self.index]
        point = pdf.Point(self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)) / self.scale
        if point not in page.rect:
            return
        point = point * page.derotation_matrix
        line = None
        old = ""
        if self.mode.current()==0:
            line=min((l for l in lines(page) if point in pdf.Rect(l["bbox"])),
                     key=lambda l:abs(point.y-l["spans"][0]["origin"][1]+.35*l["spans"][0]["size"]),default=None)
            if not line:
                messagebox.showinfo("PDF", "\u6b64\u5904\u672a\u627e\u5230\u6587\u5b57\u884c\uff0c\u53ef\u52fe\u9009\u6dfb\u52a0\u6587\u5b57\u3002")
                return
            old = "".join(s["text"] for s in line["spans"])
        result=TextDialog(self,old).result
        if result is None:
            return
        text,spacing=result
        if text is None or text == old and (not text or not (self.size.get() or self.font.current() or self.color_changed)):
            return
        if not text and not messagebox.askyesno("\u5220\u9664", "\u786e\u8ba4\u5220\u9664\u6574\u884c\uff1f"):
            return
        try:
            size = float(self.size.get()) if self.size.get().strip() else (line["spans"][0]["size"] if line else 14)
            if not 0 < size <= 300:
                raise ValueError("\u5b57\u53f7\u65e0\u6548")
            face=self.font.get() if self.font.current()>0 else None
            ink = pdf.sRGB_to_pdf(int(self.color[1:],16)) if self.color_changed or not line else None
            self.commit(edit_line(self.doc, self.index, point, line, text, size, face, ink, spacing),self.index)
            self.dirty = True
            x, y = self.canvas.xview()[0], self.canvas.yview()[0]
            self.move(0)
            self.canvas.xview_moveto(x)
            self.canvas.yview_moveto(y)
        except Exception as exc:
            messagebox.showerror("\u4fee\u6539\u5931\u8d25", str(exc))

    def save(self, copy=False):
        if self.doc is None:
            return False
        path = self.path
        if copy:
            name = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF","*.pdf")])
            if not name:
                return False
            path = Path(name).resolve()
        elif not self.dirty:
            return True
        try:
            if path.suffix.lower() != ".pdf":
                raise ValueError("\u8bf7\u9009\u62e9 PDF \u6587\u4ef6\u540d")
            save_pdf(self.doc, path)
            self.path, self.dirty = path, False
            self.update_label()
            return True
        except Exception as exc:
            messagebox.showerror("\u4fdd\u5b58\u5931\u8d25", str(exc))
            return False


    def tools(self, bar, book):
        self.undo_stack, self.redo_stack = [], []
        self.drag = None
        self.color_changed=False
        self.color = "#182438"
        self.mode = ttk.Combobox(bar, state="readonly", width=11, values=[
            "\u4fee\u6539\u6587\u5b57", "\u6dfb\u52a0\u6587\u5b57", "\u63d2\u5165\u56fe\u7247", "\u79fb\u52a8\u56fe\u7247", "\u7f29\u653e\u56fe\u7247", "\u5220\u9664\u56fe\u7247",
            "\u9ad8\u4eae", "\u4e0b\u5212\u7ebf", "\u624b\u7ed8", "\u77e9\u5f62\u6846"])
        self.mode.current(0)
        self.mode.pack(side="left", padx=4)
        self.font=ttk.Combobox(bar,state="readonly",width=10,values=["沿用原字体",*catalog()])
        self.font.current(0)
        self.font.pack(side="left")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=3)
        ttk.Button(row,text='搜索字体',width=8,command=self.pick_font).pack(side='left')
        self.swatch = tk.Button(row, text="\u989c\u8272", fg="white", bg=self.color, command=self.pick)
        self.swatch.pack(side="left")
        for label, action in [("\u64a4\u9500",self.undo),("\u91cd\u505a",self.redo),("\u63d2\u7a7a\u767d\u9875",lambda:self.pages("blank")),
                              ("\u63d2\u5165PDF",lambda:self.pages("insert")),("\u65cb\u8f6c",lambda:self.pages("rotate")),
                              ("\u524d\u79fb",lambda:self.pages("up")),("\u540e\u79fb",lambda:self.pages("down")),
                              ("\u5220\u9664\u9875",lambda:self.pages("remove")),("\u8df3\u9875",self.jump)]:
            ttk.Button(row, text=label, width=6, command=action).pack(side="left",padx=1)
        for key, action in [("z",self.undo),("y",self.redo),("o",self.load),("S",lambda:self.save(True))]:
            self.winfo_toplevel().bind("<Control-"+key+">",lambda e,f=action:f() if book.select()==str(self) else None,add="+")

    def pick_font(self):
        result=FontPicker(self,"搜索字体").result
        if result:
            self.font.set(result)

    def pick(self):
        color = colorchooser.askcolor(self.color, parent=self)[1]
        if color:
            self.color_changed=True
            self.color = color
            self.swatch.configure(bg=color,fg="black" if int(color[1:3],16)>160 else "white")

    def jump(self):
        if self.doc:
            n = simpledialog.askinteger("\u8df3\u9875","\u76ee\u6807\u9875\u7801",minvalue=1,maxvalue=len(self.doc))
            if n:
                self.move(n-1-self.index)

    def snapshot(self):
        return self.doc.tobytes(), self.index

    def commit(self, doc, index):
        self.undo_stack.append(self.snapshot())
        self.undo_stack = self.undo_stack[-20:]
        while len(self.undo_stack)>1 and sum(len(item[0]) for item in self.undo_stack)>150_000_000:
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        self.doc, self.index, self.dirty = doc, index, True

    def history(self, source, dest):
        if source:
            data, index = source[-1]
            doc = pdf.open(stream=data,filetype="pdf")
            dest.append(self.snapshot())
            source.pop()
            self.doc,self.index,self.dirty = doc,index,True
            self.move(0)

    def undo(self):
        self.history(self.undo_stack,self.redo_stack)

    def redo(self):
        self.history(self.redo_stack,self.undo_stack)

    def pages(self, op):
        if not self.doc:
            return
        try:
            i = self.index
            d = pdf.open(stream=self.doc.tobytes(),filetype="pdf")
            p = d[i]
            if op=="rotate":
                p.set_rotation((p.rotation+90)%360)
            elif op=="blank":
                d.new_page(pno=i+1,width=p.rect.width,height=p.rect.height)
                i += 1
            elif op=="insert":
                path = filedialog.askopenfilename(filetypes=[("PDF","*.pdf")])
                if not path:
                    return
                with pdf.open(path) as extra:
                    d.insert_pdf(extra,start_at=i+1)
                i += 1
            elif op=="remove":
                if len(d)==1 or not messagebox.askyesno("\u5220\u9664\u9875",f"\u5220\u9664\u7b2c {i+1} \u9875\uff1f"):
                    return
                d.delete_page(i)
                i=min(i,len(d)-1)
            elif op=="up":
                if not i:
                    return
                d.move_page(i,i-1)
                i-=1
            elif op=="down":
                if i==len(d)-1:
                    return
                d.move_page(i+1,i)
                i+=1
            self.commit(d,i)
            self.move(0)
        except Exception as exc:
            messagebox.showerror("\u9875\u9762\u64cd\u4f5c\u5931\u8d25",str(exc))

    def thumb(self):
        self.thumbs.delete("all")
        self.icons=[]
        if not self.doc:
            return
        count=max(1,min(8,self.thumbs.winfo_height()//108))
        first=max(0,min(self.index-count//2,len(self.doc)-count))
        for i in range(first,min(first+count,len(self.doc))):
            p=self.doc[i]
            s=84/max(p.rect.width,p.rect.height)
            icon=tk.PhotoImage(data=p.get_pixmap(matrix=pdf.Matrix(s,s)).tobytes("ppm"),format="PPM")
            self.icons.append(icon)
            y=(i-first)*108
            tag="page"+str(i)
            self.thumbs.create_rectangle(2,y+1,105,y+106,fill="#a9d9ff" if i==self.index else "#e4eaf0",outline="",tags=tag)
            self.thumbs.create_image(54,y+44,image=icon,tags=tag)
            self.thumbs.create_text(54,y+96,text=str(i+1),tags=tag)
            self.thumbs.tag_bind(tag,"<Button-1>",lambda e,n=i:self.move(n-self.index))

    def xy(self,event):
        return self.canvas.canvasx(event.x),self.canvas.canvasy(event.y)

    def press(self,event):
        self.drag=None
        if not self.doc:
            return
        if self.mode.current()<2:
            return self.click(event)
        xy=self.xy(event)
        if pdf.Point(xy)/self.scale in self.doc[self.index].rect:
            self.drag=[xy]

    def motion(self,event):
        if not self.drag:
            return
        xy=self.xy(event)
        start=self.drag[-1]
        if self.mode.current()==8:
            self.canvas.create_line(*start,*xy,fill=self.color,width=2,tags="guide")
            self.drag.append(xy)
        else:
            self.canvas.delete("guide")
            self.canvas.create_rectangle(*start,*xy,outline="#198fff",dash=(4,2),tags="guide")

    def release(self,event):
        self.canvas.delete("guide")
        if not self.drag:
            return
        coords=self.drag+[self.xy(event)]
        self.drag=None
        try:
            old=self.doc[self.index]
            pts=[pdf.Point(x,y)/self.scale*old.derotation_matrix for x,y in coords]
            d=pdf.open(stream=self.doc.tobytes(),filetype="pdf")
            p=d[self.index]
            rotation=p.rotation
            p.set_rotation(0)
            a,b=pts[0],pts[-1]
            r=pdf.Rect(a,b).normalize() & p.rect
            mode=self.mode.current()
            color=pdf.sRGB_to_pdf(int(self.color[1:],16))
            if mode==2:
                path=filedialog.askopenfilename(filetypes=[("\u56fe\u7247","*.png *.jpg *.jpeg *.bmp")])
                if not path:
                    return
                if r.width<4 or r.height<4:
                    r=pdf.Rect(a.x,a.y,a.x+180,a.y+140)&p.rect
                p.insert_image(r,filename=path)
            elif mode in (3,4,5):
                item=next((v for v in reversed(p.get_image_info(xrefs=True)) if a in pdf.Rect(v["bbox"])),None)
                if not item:
                    raise ValueError("\u8bf7\u4ece\u56fe\u7247\u5185\u90e8\u5f00\u59cb\u64cd\u4f5c")
                ref=item["xref"]
                if not ref or sum(v["xref"]==ref for page in d for v in page.get_image_info(xrefs=True))!=1:
                    raise ValueError("\u65e0\u6cd5\u5355\u72ec\u4fee\u6539\u5171\u4eab\u6216\u5185\u8054\u56fe\u7247")
                box=pdf.Rect(item["bbox"])
                if mode==5:
                    if not messagebox.askyesno("\u56fe\u7247","\u5220\u9664\u6240\u9009\u56fe\u7247\uff1f"):
                        return
                else:
                    if mode==3:
                        delta=b-a
                        target=box+(delta.x,delta.y,delta.x,delta.y)
                    else:
                        factor=simpledialog.askfloat("\u7f29\u653e\u56fe\u7247","\u767e\u5206\u6bd4",initialvalue=100,minvalue=1,maxvalue=1000)
                        if not factor:
                            return
                        target=pdf.Rect(box.tl,box.tl+(box.br-box.tl)*(factor/100))
                    if target not in p.rect:
                        raise ValueError("\u56fe\u7247\u8d85\u51fa\u9875\u9762\u8303\u56f4")
                    transform=item["transform"]
                    if transform[0]<=0 or transform[3]<=0 or transform[1] or transform[2]:
                        raise ValueError("\u6682\u4e0d\u652f\u6301\u79fb\u52a8\u65cb\u8f6c\u6216\u7ffb\u8f6c\u8fc7\u7684\u56fe\u7247")
                    pix=pdf.Pixmap(d,ref)
                    mask=d.extract_image(ref).get("smask")
                    if mask:
                        pix=pdf.Pixmap(pix,pdf.Pixmap(d,mask))
                p.delete_image(ref)
                if mode!=5:
                    p.insert_image(target,pixmap=pix,keep_proportion=False)
            elif mode==8:
                if len(pts)<3:
                    return
                annot=p.add_ink_annot([[tuple(pt) for pt in pts]])
                annot.set_colors(stroke=color)
                annot.update()
            elif r.width>1 and r.height>1:
                annot={6:p.add_highlight_annot,7:p.add_underline_annot,9:p.add_rect_annot}[mode](r)
                if mode!=6:
                    annot.set_colors(stroke=color)
                    annot.update()
            else:
                return
            p.set_rotation(rotation)
            self.commit(d,self.index)
            x,y=self.canvas.xview()[0],self.canvas.yview()[0]
            self.move(0)
            self.canvas.xview_moveto(x)
            self.canvas.yview_moveto(y)
        except Exception as exc:
            messagebox.showerror("\u7f16\u8f91\u5931\u8d25",str(exc))
