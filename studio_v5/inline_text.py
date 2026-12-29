"""Cursor-level style and layout for editable PDF lines."""
from functools import lru_cache
from PySide6.QtCore import Qt
from PySide6.QtGui import (QTextCursor,QTextCharFormat,QTextFormat,QFont,QFontMetricsF,
                           QGuiApplication,QColor,QTextOption)
from pdf_editor import BASE_WEIGHTS_BY_NAME,catalog,choose_font,key,weight_variants
import pymupdf as pdf

FACE=QTextFormat.UserProperty+11
SOURCE=FACE+1
SIZE=FACE+2
COLOR=FACE+3
DEFAULT="\u6cbf\u7528\u539f\u5b57\u4f53"

@lru_cache(maxsize=512)
def match(name):
    if name.endswith("-0"):name=name[:-2]
    return next((label for label,(_,_,aliases) in catalog().items() if key(name) in aliases),"")

@lru_cache(maxsize=128)
def family(label,raw):
    if label:
        f=choose_font(None,None,label,"")
        return f.name.replace(" Bold","").replace(" Regular","").replace(" Italic",""),bool(f.flags["bold"]),bool(f.flags["italic"])
    name=raw.split("+")[-1].lower()
    base="Arial" if "helvetica" in name else "Times New Roman" if "times" in name else "Courier New" if "courier" in name else "Microsoft YaHei"
    return base,"bold" in name,"italic" in name or "oblique" in name

def fmt(label,raw,size,color,gap):
    name,bold,italic=family(label,raw)
    f=QFont(name)
    f.setPointSizeF(size*72/QGuiApplication.primaryScreen().logicalDotsPerInch())
    f.setBold(bold);f.setItalic(italic);f.setLetterSpacing(QFont.AbsoluteSpacing,gap)
    a=QTextCharFormat();a.setFont(f);a.setForeground(QColor(color))
    for k,v in ((FACE,label),(SOURCE,raw),(SIZE,size),(COLOR,color)):a.setProperty(k,v)
    return a

def attrs(b,form):
    s=b.style
    face=form.property(FACE)
    if face==[]:face=""
    return [s[0] if face is None else face,form.property(SOURCE) or "",form.property(SIZE) or s[1],form.property(COLOR) or s[2]]

def current(b):
    cur=b.textCursor()
    if cur.hasSelection():
        cur.setPosition(cur.selectionStart())
        cur.movePosition(QTextCursor.NextCharacter,QTextCursor.KeepAnchor)
    return attrs(b,cur.charFormat())

def runs(b):
    result=[]
    block=b.document().begin()
    while block.isValid():
        it=block.begin()
        while not it.atEnd():
            frag=it.fragment();it+=1
            if frag.isValid():
                spec=attrs(b,frag.charFormat())
                if result and result[-1][1:]==spec:result[-1][0]+=frag.text()
                else:result.append([frag.text(),*spec])
        block=block.next()
        if block.isValid():result.append(["\n",b.style[0],"",b.style[1],b.style[2]])
    return result

def init_text(b,data):
    if b.line and not b.style[0] and "runs" not in data:
        b.style[0]=match(b.line["spans"][0]["font"])
    b.manual=False
    b.initial_style=b.style.copy()
    b.initial_pos=b.pos()
    b.initial_width=b.textWidth()
    fragments=data.get("runs")
    legacy=b.line and fragments is None and data["text"]!="".join(s["text"] for s in b.line["spans"])
    if fragments is None and b.line and not legacy:
        fragments=[[s["text"],match(s["font"]),s["font"],s["size"],f'#{s["color"]:06x}'] for s in b.line["spans"]]
    c=QTextCursor(b.document())
    if fragments:
        c.select(QTextCursor.Document);c.removeSelectedText()
        for t,label,raw,size,color in fragments:
            c.insertText(t,fmt(label,raw,size,color,b.style[3]))
    else:
        c.select(QTextCursor.Document);c.mergeCharFormat(fmt(b.style[0],"",b.style[1],b.style[2],b.style[3]))
    b.document().clearUndoRedoStacks()
    b.document().setModified(False)
    b.pending="runs" in data or bool(legacy)
    b.initial_runs=runs(b)
    b.auto_limit=b.v.sceneRect().width()-b.x()
    if b.line:
        r=pdf.Rect(b.line["bbox"])
        for other in b.v.rows:
            x=pdf.Rect(other["bbox"])
            if x.x0>=r.x1 and min(x.y1,r.y1)-max(x.y0,r.y0)>.4*r.height:
                b.auto_limit=min(b.auto_limit,x.x0-b.x()-1)
        for cell in b.v.cells:
            if (r.tl+r.br)/2 in cell:b.auto_limit=min(b.auto_limit,cell.x1-b.x()-1)
    def resize():
        if b.manual or not b.scene():return
        width=0;needed=0
        for t,face,raw,size,color in runs(b):
            f=fmt(face,raw,size,color,b.style[3]).font()
            for i,s in enumerate(t.split("\n")):
                if i:width=0
                width+=QFontMetricsF(f).horizontalAdvance(s)
                needed=max(needed,width)
        target=max(b.initial_width,min(b.auto_limit,needed+max(4,needed*.055)))
        if abs(b.textWidth()-target)>.1:b.setTextWidth(target)
    b.document().contentsChanged.connect(resize)
    resize()

def original_position(b,x):
    count=0
    for span in b.line["spans"]:
        text=span["text"]
        left,_,right,_=span["bbox"]
        font=fmt(match(span["font"]),span["font"],span["size"],"#000000",0).font()
        metrics=QFontMetricsF(font)
        widths=[metrics.horizontalAdvance(ch) for ch in text]
        scale=(right-left)/max(sum(widths),.01)
        for ch,width in zip(text,widths):
            if x<left+width*scale/2:return count
            left+=width*scale
            count+=2 if ord(ch)>65535 else 1
    return count

def changed(b):
    if not b.line:return bool(b.toPlainText())
    return b.pending or b.pos()!=b.initial_pos or b.style!=b.initial_style or b.manual or runs(b)!=b.initial_runs

def weight_source(face,raw):
    base=BASE_WEIGHTS_BY_NAME.get(key(raw)) if not face else None
    if base:
        return base,key(raw)==key(base[1])
    variants=weight_variants()
    source=face or match(raw)
    if source in variants:
        group,italic,width,bold,_=variants[source]
        return (group,italic,width),bold
    name=raw.split("+")[-1].lower()
    families={"helvetica":"arial","times":"timesnewroman","courier":"couriernew"}
    group=next((family for prefix,family in families.items() if name.startswith(prefix)),None)
    if not name:
        group=key("Microsoft YaHei")
    return (group,"italic" in name or "oblique" in name,5),"bold" in name


def toggle_bold(boxes,whole=False):
    segments=[]
    for box in boxes:
        cursor=box.textCursor()
        if whole:cursor.select(QTextCursor.Document)
        first,last=cursor.selectionStart(),cursor.selectionEnd()
        if first==last:
            continue
        block=box.document().findBlock(first)
        while block.isValid() and block.position()<last:
            iterator=block.begin()
            while not iterator.atEnd():
                fragment=iterator.fragment();iterator+=1
                lo=max(first,fragment.position());hi=min(last,fragment.position()+fragment.length())
                if lo<hi:
                    face,raw,size,color=attrs(box,fragment.charFormat())
                    group,bold=weight_source(face,raw)
                    segments.append((box,lo,hi,group,bold,raw,size,color))
            block=block.next()
    if not segments:
        return False

    bold=not all(segment[4] for segment in segments)
    changes={}
    choices={}
    fonts={}
    variants=weight_variants()
    target_weight=700 if bold else 400
    for box,lo,hi,group,current_bold,raw,size,color in segments:
        if current_bold==bold:
            continue
        if len(group)==2:
            label,raw="",group[int(bold)]
        else:
            if group not in choices:
                choices[group]=min(((abs(spec[4]-target_weight),label) for label,spec in variants.items()
                                    if spec[:3]==group and spec[3]==bold),default=None)
            if choices[group] is None:
                raise ValueError("\u5f53\u524d\u5b57\u4f53\u6ca1\u6709\u53ef\u7528\u7684\u5bf9\u5e94\u5b57\u91cd\u3002\u8bf7\u5148\u9009\u62e9\u6709\u7c97\u4f53\u548c\u5e38\u89c4\u5b57\u6b3e\u7684\u5b57\u4f53\u3002")
            label=choices[group][1]
        font_key=(label,raw if not label else "")
        if font_key not in fonts:
            font=choose_font(None,{"font":raw} if raw else None,label,"")
            fonts[font_key]=font[0] if isinstance(font,tuple) else font
        cursor=QTextCursor(box.document())
        cursor.setPosition(lo);cursor.setPosition(hi,QTextCursor.KeepAnchor)
        missing=next((char for char in cursor.selectedText() if not fonts[font_key].has_glyph(ord(char))),None)
        if missing:
            raise ValueError("\u52a0\u7c97\u5b57\u4f53\u7f3a\u5c11\u5b57\u7b26\uff1a"+missing)
        changes.setdefault(box,[]).append((lo,hi,fmt(label,raw,size,color,box.style[3])))

    for box,formats in changes.items():
        selection=box.textCursor()
        cursor=QTextCursor(box.document());cursor.beginEditBlock()
        for lo,hi,form in formats:
            cursor.setPosition(lo);cursor.setPosition(hi,QTextCursor.KeepAnchor);cursor.mergeCharFormat(form)
        cursor.endEditBlock();box.setTextCursor(selection)
    return True


def apply_face(b,label,whole=False):
    c=b.textCursor()
    if whole:c.select(QTextCursor.Document)
    first,last=c.selectionStart(),c.selectionEnd()
    selected=c.selectedText().replace("\u2029","\n")
    if label and selected:choose_font(b.v.doc[b.v.index],None,label,selected)
    if first==last:
        _,raw,size,color=current(b)
        c.mergeCharFormat(fmt(label,raw,size,color,b.style[3]))
        b.setTextCursor(c)
        return
    changes=[]
    block=b.document().begin()
    while block.isValid():
        it=block.begin()
        while not it.atEnd():
            frag=it.fragment();it+=1
            if not frag.isValid():continue
            lo=max(first,frag.position());hi=min(last,frag.position()+frag.length())
            if lo>=hi:continue
            _,raw,size,color=attrs(b,frag.charFormat())
            changes.append((lo,hi,fmt(label,raw,size,color,b.style[3])))
        block=block.next()
    a=QTextCursor(b.document());a.beginEditBlock()
    for lo,hi,form in changes:
        a.setPosition(lo);a.setPosition(hi,QTextCursor.KeepAnchor);a.mergeCharFormat(form)
    a.endEditBlock();b.setTextCursor(c)

def apply_page_style(box,edits):
    previous=runs(box)
    if 1 in edits:
        box.setY(box.y()+box.style[1]-edits[1])
    for index,value in edits.items():
        box.style[index]=value
    box.v.style(box)
    if not edits.keys() & {0,1,2,3}:
        return
    cursor=QTextCursor(box.document())
    cursor.beginEditBlock()
    cursor.select(QTextCursor.Document)
    cursor.removeSelectedText()
    for text,face,raw,size,color in previous:
        cursor.insertText(text,fmt(edits.get(0,face),raw,edits.get(1,size),edits.get(2,color),box.style[3]))
    cursor.endEditBlock()


def format_all(b):
    c=b.textCursor();c.select(QTextCursor.Document)
    face,size,color,gap=b.style[:4]
    raw=b.line["spans"][0]["font"] if b.line else ""
    c.mergeCharFormat(fmt(face,raw,size,color,gap))
    b.setTextCursor(c)

def resolve_box_fonts(page,boxes):
    samples={}
    for box in boxes:
        for text,face,raw,_,_ in runs(box):
            if text.strip("\n"):
                samples.setdefault((face,raw if not face else ""),set()).update(text)
    return {key:choose_font(page,{"font":key[1]} if key[1] else None,key[0],"".join(sorted(chars)))
            for key,chars in samples.items()}


def write_boxes(page,boxes,resolved_fonts):
    doc=page.parent
    fonts={}
    occupied=[]
    from pdf_editor import lines
    for l in lines(page):
        for span in l["spans"]:
            x,y=span["origin"];sz=span["size"]
            occupied.append(pdf.Rect(x+.3,y-.7*sz,span["bbox"][2]-.3,y+.1*sz))
    for b in boxes:
        if not b.toPlainText():continue
        _,base,_,gap,spacing,align=b.style
        rows=[];row=[];width=0
        for t,face,raw,size,color in runs(b):
            if not t.strip("\n"):
                for _ in t:rows.append((row,width));row=[];width=0
                continue
            k=(face,raw if not face else "")
            if k not in fonts:
                f=resolved_fonts[k]
                if isinstance(f,tuple):f,name=f
                else:
                    start=doc.xref_length()
                    name="Studio"+str(start)
                    ref=page.insert_font(fontname=name,fontbuffer=f.buffer)
                    space=f.has_glyph(32)
                    if space and space==f.has_glyph(160):
                        kind,val=doc.xref_get_key(ref,"ToUnicode")
                        if kind=="xref" and int(val.split()[0])>=start:
                            cmap=int(val.split()[0]);stream=doc.xref_stream(cmap)
                            entry=f"1 beginbfchar\n<{space:04x}> <0020>\nendbfchar\n".encode()
                            doc.update_stream(cmap,stream.replace(b"endcmap",entry+b"endcmap",1))
                fonts[k]=(f,name)
            f,name=fonts[k]
            for char in t:
                if char=="\n":rows.append((row,width));row=[];width=0;continue
                if not f.has_glyph(ord(char)):raise ValueError("\u5f53\u524d\u5b57\u4f53\u7f3a\u5c11\u5b57\u7b26 "+char+"\uff0c\u8bf7\u9009\u4e2d\u8be5\u5b57\u5e76\u66f4\u6362\u5b57\u4f53\u3002")
                advance=f.glyph_advance(ord(char))*size
                if row and width+advance+gap>b.textWidth()+.1:
                    rows.append((row,width));row=[];width=0
                if advance>b.textWidth()+.1:raise ValueError("\u8bf7\u52a0\u5bbd\u6587\u672c\u6846")
                if row:width+=gap
                row.append((char,width,name,size,color));width+=advance
        rows.append((row,width))
        y=b.y()+base
        for row,width in rows:
            x=b.x()+(b.textWidth()-width)*align/2
            size=max((v[3] for v in row),default=base)
            if x<-.1 or x+width>page.rect.width+.1 or y-.8*size<-.1 or y+.15*size>page.rect.height+.1:raise ValueError("\u6587\u5b57\u8d85\u51fa\u9875\u9762\uff0c\u8bf7\u8c03\u6574\u5b57\u53f7\u6216\u6587\u672c\u6846\u4f4d\u7f6e\u3002")
            rect=pdf.Rect(x+.3,y-.7*size,x+width-.3,y+.1*size)
            if any(rect.intersects(r) for r in occupied):raise ValueError("\u6587\u5b57\u5c06\u8986\u76d6\u76f8\u90bb\u5185\u5bb9\u3002\u5df2\u4fdd\u7559\u7f16\u8f91\uff0c\u8bf7\u8c03\u6574\u6587\u672c\u6846\u5bbd\u5ea6\u3001\u5b57\u53f7\u6216\u4f4d\u7f6e\u3002")
            occupied.append(rect)
            i=0
            while i<len(row):
                ch,offset,name,size,color=row[i];j=i+1
                while not gap and j<len(row) and row[j][2:]==row[i][2:]:j+=1
                page.insert_text((x+offset,y),"".join(a[0] for a in row[i:j]),fontname=name,fontsize=size,color=QColor(color).getRgbF()[:3])
                i=j
            y+=spacing
