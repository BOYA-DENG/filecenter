import csv,os,json,sys,shutil,uuid,time,tempfile,statistics,re,io,zipfile,subprocess
from pathlib import Path
from copy import copy
from PySide6.QtWidgets import *
from PySide6.QtGui import *
from PySide6.QtCore import *
from PySide6.QtPrintSupport import QPrinter,QPrintDialog
from docx import Document
from docx.shared import Pt
from docx.oxml.ns import qn
from openpyxl import Workbook,load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import PatternFill
from PIL import Image,ImageOps,ImageEnhance,ImageQt
import pymupdf as pdf
import filecenter as fc
BASE=Path(__file__).resolve().parent.parent
MATRIX=BASE/"dist/conversions.json"
if not MATRIX.is_file():
    MATRIX=BASE/"conversions.json"
def button(t,f):
    w=QPushButton(t);w.clicked.connect(lambda _=False:f());return w
def row(layout,*items):
    r=QHBoxLayout();layout.addLayout(r)
    for item in items:
        if isinstance(item,str):item=QLabel(item)
        if isinstance(item,tuple):item=button(*item)
        r.addWidget(item)
    return r
def atomic(path,writer,check=None):
    path.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(suffix=path.suffix,dir=path.parent,delete=False) as f:tmp=Path(f.name)
    try:
        writer(tmp)
        if check:check(tmp)
        if path.exists():
            with tempfile.NamedTemporaryFile(prefix=path.stem+".backup-",suffix=path.suffix,dir=path.parent,delete=False) as backup:
                with path.open("rb") as src:shutil.copyfileobj(src,backup)
        tmp.replace(path)
    finally:tmp.unlink(missing_ok=True)
def matrix():
    data=json.loads(MATRIX.read_text(encoding="utf-8-sig"))["conversions"]
    return data

class Panel(QWidget):
    path=None
    def __init__(self,app,title):
        super().__init__()
        self.app=app;self.title=title;self.layoutbox=QVBoxLayout(self);self.changed=False
    def dirty(self):return self.changed
    def flag(self,*args):
        self.changed=True
        i=self.app.tabs.indexOf(self)
        if i>=0:self.app.tabs.setTabText(i,"* "+self.title)
    def shutdown(self):pass
    def save(self,copy=False):
        if not copy:return self.app.stage(self)
        ext=self.ext
        dest=self.path
        if dest and dest.parent.parent==self.app.shelf:
            dest=Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))/dest.name
        if not dest or copy:
            name=QFileDialog.getSaveFileName(self,"\u4fdd\u5b58\u526f\u672c",str(dest.with_name(dest.stem+"_copy"+ext)) if dest else "","*"+ext)[0]
            if not name:return False
            dest=Path(name)
            if not dest.suffix:dest=dest.with_suffix(ext)
            if dest.suffix.lower()!=ext:raise ValueError("\u6269\u5c55\u540d\u5fc5\u987b\u4e3a "+ext)
        if dest.exists() and QMessageBox.question(self,"\u5907\u4efd\u540e\u4fdd\u5b58","\u8986\u76d6 "+str(dest)+" \uff1f")!=QMessageBox.Yes:return False
        if self.app.shelf in dest.resolve().parents:raise ValueError("请在暂存区外另存文件")
        atomic(dest,self.write,getattr(self,"verify",None))
        self.path=dest;self.changed=False;self.title=dest.name
        self.app.tabs.setTabText(self.app.tabs.indexOf(self),self.title)
        self.app.statusBar().showMessage("\u5df2\u4fdd\u5b58  "+str(dest))
        return True

class Matrix(Panel):
    def __init__(self,app):
        super().__init__(app,"\u8f6c\u6362\u77e9\u9635")
        v=self.layoutbox
        self.filter=QComboBox();self.filter.addItems(["\u5168\u90e8","pdf"])
        self.count=QLabel()
        row(v,"\u8f93\u5165\u7c7b\u578b",self.filter,self.count,("\u5237\u65b0\u914d\u7f6e",self.reload),("\u68c0\u67e5\u8fd0\u884c\u73af\u5883",self.env),("\u7ecf\u5178\u5de5\u5177",app.legacy))
        self.table=QTableWidget(0,4);self.table.setHorizontalHeaderLabels(["\u8f93\u5165","\u8f93\u51fa","\u5f15\u64ce","\u539f\u59cb\u53c2\u6570"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows);self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        v.addWidget(self.table,3)
        self.options=QLineEdit();self.pages=QLineEdit();self.pages.setPlaceholderText("\u4f8b\u5982 1-3,5 \u6216 all")
        self.images=QComboBox();self.images.addItems(["assets","base64","off"])
        row(v,"\u672c\u6b21\u53c2\u6570 JSON",self.options,"\u9875\u7801",self.pages,"Markdown \u56fe\u7247",self.images)
        self.compat=QCheckBox("兼容旧版 MarkItDown（整份 PDF 转 Markdown）")
        self.compat.toggled.connect(self.pages.setDisabled)
        v.addWidget(self.compat)
        self.files=QListWidget();v.addWidget(self.files,1)
        row(v,("\u9009\u62e9\u6587\u4ef6",self.pick),("\u52a0\u5165\u5df2\u6253\u5f00\u7684\u6587\u4ef6",self.opened),("\u6e05\u7a7a",self.files.clear),("\u52a0\u5165\u8f6c\u6362\u961f\u5217",self.submit))
        self.tip=QLabel("\u8f93\u51fa\u4f4d\u7f6e\u6cbf\u7528\u6279\u5904\u7406\u9875\u3002\u4ec5\u672c\u6b21\u4efb\u52a1\u4f7f\u7528\u4e0a\u65b9\u53c2\u6570\uff0c\u539f\u77e9\u9635\u6587\u4ef6\u4fdd\u6301\u4e0d\u53d8\u3002")
        v.addWidget(self.tip)
        self.filter.currentTextChanged.connect(self.fill)
        self.table.currentCellChanged.connect(self.select)
        self.reload()
    def reload(self):
        self.rules=matrix()
        text=self.filter.currentText()
        with QSignalBlocker(self.filter):
            self.filter.clear();self.filter.addItems(["\u5168\u90e8",*dict.fromkeys(r["from"] for r in self.rules)])
            self.filter.setCurrentText(text)
        self.fill()
    def fill(self,*args):
        f=self.filter.currentText()
        self.rows=[r for r in self.rules if f=="\u5168\u90e8" or r["from"]==f]
        self.count.setText(f"\u663e\u793a {len(self.rows)} / {len(self.rules)} \u6761")
        self.table.setRowCount(0)
        for i,r in enumerate(self.rows):
            self.table.insertRow(i)
            for j,val in enumerate([r["from"],r["to"],r["engine"],json.dumps(r.get("options",{}),ensure_ascii=False)]):
                self.table.setItem(i,j,QTableWidgetItem(val))
        if self.rows:self.table.setCurrentCell(0,0);self.select(0)
    def select(self,i,*args):
        if i>=0:
            self.compat.setChecked(False)
            self.compat.setVisible(self.rows[i]["from"]=="pdf" and self.rows[i]["to"]=="md")
            self.options.setText(json.dumps(self.rows[i].get("options",{}),ensure_ascii=False))
            self.pages.clear()
    def pick(self):
        paths=QFileDialog.getOpenFileNames(self,"\u9009\u62e9\u6e90\u6587\u4ef6")[0]
        if paths:
            self.files.addItems(paths);self.filter.setCurrentText(fc.type_of(paths[0]) or "\u5168\u90e8")
    def opened(self):
        for i in range(1,self.app.tabs.count()):
            p=self.app.tabs.widget(i).path
            if p and p.is_file():self.files.addItem(str(p))
    def submit(self):
        i=self.table.currentRow()
        if i<0:return
        paths=[self.files.item(j).text() for j in range(self.files.count())]
        rule=dict(self.rows[i]);opts=json.loads(self.options.text() or "{}")
        if not isinstance(opts,dict):raise ValueError("\u53c2\u6570\u987b\u4e3a JSON \u5bf9\u8c61")
        if not paths or any(fc.type_of(p)!=rule["from"] for p in paths):raise ValueError("\u8bf7\u9009\u62e9\u4e0e\u5f53\u524d\u89c4\u5219\u8f93\u5165\u7c7b\u578b\u4e00\u81f4\u7684\u6587\u4ef6")
        if set(opts)-set(rule.get("options",{}))-{"pages","dpi","tier","quality","max_edge","format","page_mode"}:
            raise ValueError("\u4ec5\u652f\u6301\u4fee\u6539\u5df2\u6709\u53c2\u6570\u6216\u5e38\u7528\u683c\u5f0f\u53c2\u6570")
        rule["options"]={**rule.get("options",{}),**opts}
        if self.compat.isChecked() and rule["from"]=="pdf" and rule["to"]=="md":
            rule["engine"]="markitdown"
        jobs=self.app.jobs
        jobs.pending.append(dict(paths=paths,steps=[dict(op="matrix",rule=rule,pages=self.pages.text(),images=self.images.currentText())],out=str(Path(jobs.output.text())/("Matrix-"+uuid.uuid4().hex[:10]))))
        self.app.tabs.setCurrentIndex(0);jobs.events.appendPlainText("\u5df2\u52a0\u5165\u8f6c\u6362\u961f\u5217  "+rule["engine"]);jobs.start()
    def env(self):
        self.tip.setText("\u6b63\u5728\u68c0\u67e5\u8f6c\u6362\u7ec4\u4ef6\u2026");QApplication.processEvents()
        info="\n".join(("\u2713 " if ok else "\u00d7 ")+name+"  "+str(detail) for name,ok,detail in fc.check_environment())
        self.tip.setText(str(MATRIX));QMessageBox.information(self,"\u8f6c\u6362\u73af\u5883",info)

class Text(Panel):
    def __init__(self,app,path=None,ext=".docx"):
        super().__init__(app,path.name if path else "\u65b0\u6587\u6863"+ext)
        self.path=path;self.ext=path.suffix.lower() if path else ext
        self.editor=QTextEdit();e=self.editor;v=self.layoutbox
        e.setAcceptRichText(False)
        self.document=None;self.paras=[]
        if self.ext==".docx":
            self.document=Document(path) if path else Document()
            if path:
                self.paras=list(self.document.paragraphs)
                for table in self.document.tables:
                    seen=set()
                    for tr in table.rows:
                        for cell in tr.cells:
                            if cell._tc in seen:continue
                            seen.add(cell._tc);self.paras.extend(cell.paragraphs)
                self.list=QListWidget()
                for i,p in enumerate(self.paras):
                    self.list.addItem(f"{i+1}  "+(p.text[:30] or "\u3014\u7a7a\u6bb5\u6216\u5bf9\u8c61\u3015"))
                self.index=-1;self.list.currentRowChanged.connect(self.select)
                v.addWidget(QLabel("\u6309\u6bb5\u7f16\u8f91\u6b63\u6587\u548c\u8868\u683c\u6587\u5b57\u3002\u56fe\u7247\u3001\u9875\u7709\u7b49\u5bf9\u8c61\u4fdd\u7559\u5728\u539f\u6587\u6863\u4e2d\u3002\u9009\u4e2d\u5de6\u4fa7\u6bb5\u843d\u540e\u7f16\u8f91\uff0c\u5207\u6362\u65f6\u81ea\u52a8\u6682\u5b58\u3002"))
            self.font=QFontComboBox();self.size=QSpinBox();self.size.setRange(5,150);self.size.setValue(12)
            self.font.activated.connect(lambda _:e.setCurrentFont(self.font.currentFont()))
            self.size.valueChanged.connect(e.setFontPointSize)
            row(v,self.font,self.size,("\u7c97\u4f53",lambda:e.setFontWeight(400 if e.fontWeight()>=700 else 700)),("\u659c\u4f53",lambda:e.setFontItalic(not e.fontItalic())),("\u4e0b\u5212\u7ebf",lambda:e.setFontUnderline(not e.fontUnderline())),("\u989c\u8272",self.color),("\u5de6\u5bf9\u9f50",lambda:e.setAlignment(Qt.AlignLeft)),("\u5c45\u4e2d",lambda:e.setAlignment(Qt.AlignCenter)),("\u53f3\u5bf9\u9f50",lambda:e.setAlignment(Qt.AlignRight)))
            if path:
                split=QSplitter();split.addWidget(self.list);split.addWidget(e);split.setSizes([220,800]);v.addWidget(split)
                row(v,("\u8ffd\u52a0\u6bb5\u843d",self.append))
                if self.paras:self.list.setCurrentRow(0)
                else:self.append()
            else:v.addWidget(e)
        else:
            e.setAcceptRichText(False)
            if path:e.setPlainText(path.read_text(encoding="utf-8-sig"))
            split=QSplitter();split.addWidget(e);v.addWidget(split)
            if self.ext==".md":
                preview=QTextBrowser();split.addWidget(preview)
                def update():preview.setMarkdown(e.toPlainText())
                e.textChanged.connect(update);update()
        row(v,("\u67e5\u627e",self.locate),("\u66ff\u6362",lambda:self.locate(True)),("\u6253\u5370\u7f16\u8f91\u533a",self.print_page),("\u5bfc\u51fa\u7f16\u8f91\u533a PDF",self.export))
        e.textChanged.connect(self.flag)
    def color(self):
        c=QColorDialog.getColor(parent=self)
        if c.isValid():self.editor.setTextColor(c)
    def append(self):
        self.paras.append(self.document.add_paragraph());self.list.addItem("\u65b0\u589e\u6bb5\u843d");self.list.setCurrentRow(len(self.paras)-1);self.flag()
    def select(self,i):
        if i<0:return
        if self.index>=0:self.flush()
        self.index=i;p=self.paras[i];e=self.editor
        with QSignalBlocker(e):
            e.clear()
            protected=bool(p._p.xpath(".//w:drawing|.//w:pict|.//w:fldChar|.//w:hyperlink|.//w:object|.//w:sectPr|.//w:instrText|.//w:bookmarkStart|.//w:ins|.//w:del|.//m:oMath"))
            e.setReadOnly(protected)
            for r in p.runs:
                fmt=QTextCharFormat()
                if r.font.name:fmt.setFontFamilies([r.font.name])
                if r.font.size:fmt.setFontPointSize(r.font.size.pt)
                if r.bold:fmt.setFontWeight(700)
                if r.italic:fmt.setFontItalic(True)
                if r.underline:fmt.setFontUnderline(True)
                if r.font.color.rgb:fmt.setForeground(QColor("#"+str(r.font.color.rgb)))
                e.textCursor().insertText(r.text,fmt)
            if protected:e.setPlaceholderText("\u6b64\u6bb5\u542b\u590d\u6742\u5bf9\u8c61\uff0c\u4fdd\u7559\u4e3a\u53ea\u8bfb")
            else:e.setPlaceholderText("\u8f93\u5165\u6bb5\u843d\u5185\u5bb9")
            e.setAlignment({1:Qt.AlignCenter,2:Qt.AlignRight}.get(p.alignment,Qt.AlignLeft))
            e.document().setModified(False)
            e.document().clearUndoRedoStacks()
    def transfer(self,block,p):
        alignment=block.blockFormat().alignment()
        p.alignment=1 if alignment&Qt.AlignHCenter else 2 if alignment&Qt.AlignRight else 0
        it=block.begin()
        while not it.atEnd():
            frag=it.fragment();it+=1
            if not frag.isValid():continue
            f=frag.charFormat();r=p.add_run(frag.text())
            r.bold=f.fontWeight()>=700;r.italic=f.fontItalic();r.underline=f.fontUnderline()
            if f.fontPointSize():r.font.size=Pt(f.fontPointSize())
            if f.fontFamilies():
                r.font.name=f.fontFamilies()[0];r._element.rPr.rFonts.set(qn("w:eastAsia"),r.font.name)
            if f.foreground().style()!=Qt.NoBrush:
                from docx.shared import RGBColor
                r.font.color.rgb=RGBColor.from_string(f.foreground().color().name()[1:])
    def flush(self):
        if self.editor.isReadOnly() or not self.editor.document().isModified():return
        p=self.paras[self.index];p.clear()
        b=self.editor.document().begin()
        while b.isValid():
            self.transfer(b,p);b=b.next()
            if b.isValid():p.add_run().add_break()
        self.list.item(self.index).setText(f"{self.index+1}  "+p.text[:30])
        self.editor.document().setModified(False)
    def write(self,path):
        if self.ext!=".docx":path.write_text(self.editor.toPlainText(),encoding="utf8");return
        if hasattr(self,"list"):self.flush();doc=self.document
        else:
            doc=Document();b=self.editor.document().begin()
            while b.isValid():self.transfer(b,doc.add_paragraph());b=b.next()
        doc.save(path)
    def verify(self,p):
        if self.ext==".docx":Document(p)
    def undo(self,n):
        if n<0:self.editor.undo()
        else:self.editor.redo()
    def locate(self,replace=False):
        word,ok=QInputDialog.getText(self,"\u67e5\u627e","\u6587\u5b57")
        if not ok or not word:return
        e=self.editor;e.moveCursor(QTextCursor.Start)
        if replace:
            if e.isReadOnly():return
            new,ok=QInputDialog.getText(self,"\u66ff\u6362","\u5f53\u524d\u7f16\u8f91\u533a\u5168\u90e8\u66ff\u6362\u4e3a")
            if ok:
                while e.find(word):e.insertPlainText(new)
        elif not e.find(word) and hasattr(self,"list"):
            for i,p in enumerate(self.paras):
                if word in p.text:self.list.setCurrentRow(i);e.moveCursor(QTextCursor.Start);e.find(word);break
    def print_page(self):
        printer=QPrinter()
        if QPrintDialog(printer,self).exec():self.editor.print_(printer)
    def export(self):
        name=QFileDialog.getSaveFileName(self,"\u5bfc\u51fa PDF","","PDF (*.pdf)")[0]
        if name:
            printer=QPrinter();printer.setOutputFormat(QPrinter.PdfFormat);printer.setOutputFileName(name);self.editor.print_(printer)



def preview_formula(ws,c,trail=()):
    import ast,operator,math
    if c.coordinate in trail or len(trail)>20:raise ValueError("\u5faa\u73af\u5f15\u7528\u6216\u5f15\u7528\u8fc7\u6df1")
    if c.data_type!="f":
        if c.value is None:return 0
        if isinstance(c.value,(float,int)):return c.value
        raise ValueError("\u975e\u6570\u503c")
    expr=c.value[1:].upper().replace("$","").strip()
    if len(expr)>512:raise ValueError("\u590d\u6742\u516c\u5f0f")
    def aggregate(m):
        from openpyxl.utils.cell import range_boundaries
        x,y,u,v=range_boundaries(m[2])
        if not 0<(u-x+1)*(v-y+1)<=50000:raise ValueError("\u533a\u57df\u8fc7\u5927")
        values=[preview_formula(ws,t,trail+(c.coordinate,)) for row in ws[m[2]] for t in row if isinstance(t.value,(int,float)) or t.data_type=="f"]
        result={"SUM":sum,"AVERAGE":statistics.mean,"MAX":max,"MIN":min,"COUNT":len}[m[1]](values)
        return f"({result})"
    expr=re.sub(r"\b(SUM|AVERAGE|MAX|MIN|COUNT)\(\s*([A-Z]{1,3}\d+:[A-Z]{1,3}\d+)\s*\)",aggregate,expr)
    def calc(n):
        if isinstance(n,ast.Constant) and type(n.value) in (int,float):return n.value
        if isinstance(n,ast.Name) and re.fullmatch("[A-Z]{1,3}[1-9][0-9]*",n.id):
            return preview_formula(ws,ws[n.id],trail+(c.coordinate,))
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.USub,ast.UAdd)):return (-1 if isinstance(n.op,ast.USub) else 1)*calc(n.operand)
        ops={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv}
        if isinstance(n,ast.BinOp) and type(n.op) in ops:return ops[type(n.op)](calc(n.left),calc(n.right))
        raise ValueError("\u672a\u652f\u6301\u7684\u516c\u5f0f")
    result=calc(ast.parse(expr,mode="eval").body)
    if not math.isfinite(result):raise ValueError("\u65e0\u6548\u7ed3\u679c")
    return result



class Grid(QAbstractTableModel):
    def __init__(self,panel):
        super().__init__(panel);self.panel=panel
    def rowCount(self,parent=QModelIndex()):return self.panel.rows
    def columnCount(self,parent=QModelIndex()):return self.panel.cols
    def headerData(self,i,orientation,role):
        if role==Qt.DisplayRole:return str(i+1) if orientation==Qt.Vertical else get_column_letter(i+1)
    def data(self,index,role):
        if not index.isValid():return
        c=self.panel.ws.cell(index.row()+1,index.column()+1)
        if role==Qt.DisplayRole and c.data_type=="f" and not self.panel.csv:
            try:return str(preview_formula(self.panel.ws,c))
            except Exception:pass
        if role in (Qt.DisplayRole,Qt.EditRole):return str(c.value) if c.value is not None else ""
        if role==Qt.BackgroundRole and c.fill.patternType=="solid" and c.fill.fgColor.type=="rgb":return QColor("#"+c.fill.fgColor.rgb[-6:])
        if role==Qt.FontRole and c.font.bold:
            f=QFont();f.setBold(True);return f
        if role==Qt.ForegroundRole and c.data_type=="f":return QColor("#138aa3")
    def flags(self,index):
        flags=super().flags(index)
        if index.isValid() and not isinstance(self.panel.ws.cell(index.row()+1,index.column()+1),MergedCell):flags|=Qt.ItemIsEditable
        return flags
    def setData(self,i,value,role=Qt.EditRole):
        if not i.isValid():return False
        self.panel.update_cells([(i.row()+1,i.column()+1,value)])
        return True

class Sheet(Panel):
    def __init__(self,app,path=None,ext=".xlsx"):
        super().__init__(app,path.name if path else "\u65b0\u5de5\u4f5c\u7c3f")
        self.path=path;self.ext=path.suffix.lower() if path else ext
        self.csv=self.ext==".csv"
        self.book=load_workbook(path) if path and not self.csv else Workbook()
        if path and self.csv:
            with path.open(encoding="utf-8-sig",newline="") as src:
                for r in csv.reader(src):self.book.active.append(r)
        self.log=[];self.future=[];self.ws=self.book.active
        self.rows=self.cols=0
        self.grid=QTableView();self.model=Grid(self);self.grid.setModel(self.model)
        self.grid.setAlternatingRowColors(True)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.grid.selectionModel().selectionChanged.connect(self.summary)
        self.grid.selectionModel().currentChanged.connect(self.current)
        self.sheets=QComboBox();self.sheets.addItems(self.book.sheetnames);self.sheets.setCurrentText(self.ws.title)
        self.sheets.currentTextChanged.connect(self.switch)
        self.formula=QLineEdit();self.formula.returnPressed.connect(self.enter)
        self.address=QLabel("A1");self.stats=QLabel()
        row(self.layoutbox,self.sheets,("\u65b0\u5de5\u4f5c\u8868",self.add),("\u52a0\u884c",lambda:self.expand(50,0)),("\u52a0\u5217",lambda:self.expand(0,5)),("\u52a0\u7c97",lambda:self.format("bold")),("\u586b\u5145\u8272",lambda:self.format("fill")),("\u6c42\u548c",self.total),("\u9009\u533a\u56fe\u8868",self.chart),("\u7b5b\u9009",self.filter),("\u53d6\u6d88\u7b5b\u9009",self.unfilter))
        row(self.layoutbox,self.address,"fx",self.formula)
        self.layoutbox.addWidget(self.grid);self.layoutbox.addWidget(self.stats)
        self.switch(self.ws.title)
        for k,f in [("Ctrl+C",self.copy),("Ctrl+V",self.paste),("Delete",self.clear)]:
            a=QShortcut(QKeySequence(k),self.grid);a.setContext(Qt.WidgetShortcut);a.activated.connect(f)
    def switch(self,name):
        self.model.beginResetModel();self.ws=self.book[name]
        self.rows=max(100,self.ws.max_row);self.cols=max(26,self.ws.max_column);self.model.endResetModel()
        self.grid.clearSpans()
        for area in self.ws.merged_cells.ranges:
            self.grid.setSpan(area.min_row-1,area.min_col-1,area.size["rows"],area.size["columns"])
        self.grid.setCurrentIndex(self.model.index(0,0))
        self.unfilter()
    def expand(self,rows,cols):
        self.model.beginResetModel();self.rows+=rows;self.cols+=cols;self.model.endResetModel()
    def current(self,i,*args):
        if i.isValid():
            c=self.ws.cell(i.row()+1,i.column()+1)
            self.address.setText(c.coordinate);self.formula.setText(str(c.value) if c.value is not None else "")
    def enter(self):
        self.model.setData(self.grid.currentIndex(),self.formula.text())
    def value(self,v):
        if v=="":return None
        if not self.csv and isinstance(v,str):
            if re.fullmatch(r"-?(0|[1-9]\d{0,14})",v):return int(v)
            if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+",v):return float(v)
        return v
    def update_cells(self,changes,kind="value"):
        delta=[]
        for r,c,v in changes:
            cell=self.ws.cell(r,c)
            if isinstance(cell,MergedCell):continue
            old=copy(getattr(cell,kind))
            val=self.value(v) if kind=="value" else v
            if old!=val:delta.append((r,c,kind,old,val))
        if delta:
            self.apply_delta(self.ws.title,delta,True);self.log.append((self.ws.title,delta));self.future.clear()
    def apply_delta(self,name,delta,forward):
        if name!=self.ws.title:self.sheets.setCurrentText(name)
        for r,c,k,old,v in delta:setattr(self.ws.cell(r,c),k,v if forward else old)
        self.model.dataChanged.emit(self.model.index(0,0),self.model.index(self.rows-1,self.cols-1))
        self.flag();self.current(self.grid.currentIndex());self.summary()
    def undo(self,n):
        a,b=(self.log,self.future) if n<0 else (self.future,self.log)
        if a:
            name,delta=a.pop();self.apply_delta(name,delta,n>0);b.append((name,delta))
    def selected(self):
        return [self.ws.cell(i.row()+1,i.column()+1) for i in self.grid.selectedIndexes()]
    def add(self):
        if self.csv:raise ValueError("CSV \u53ea\u652f\u6301\u4e00\u5f20\u8868")
        name,ok=QInputDialog.getText(self,"\u65b0\u5de5\u4f5c\u8868","\u540d\u79f0")
        if ok and name:
            ws=self.book.create_sheet(name);self.sheets.addItem(ws.title);self.sheets.setCurrentText(ws.title);self.flag()
    def format(self,mode):
        if self.csv:raise ValueError("CSV \u4e0d\u4fdd\u5b58\u683c\u5f0f")
        if mode=="fill":
            color=QColorDialog.getColor(parent=self)
            if not color.isValid():return
        changes=[]
        for c in self.selected():
            if mode=="bold":v=copy(c.font);v.bold=not v.bold
            else:v=PatternFill("solid",fgColor=color.name()[1:])
            changes.append((c.row,c.column,v))
        self.update_cells(changes,"font" if mode=="bold" else "fill")
    def clear(self):self.update_cells([(c.row,c.column,None) for c in self.selected()])
    def copy(self):
        selection=self.grid.selectionModel().selection()
        if not selection:return
        box=selection[0]
        buf=io.StringIO();writer=csv.writer(buf,delimiter="\t",lineterminator="\n")
        for r in range(box.top(),box.bottom()+1):writer.writerow([self.ws.cell(r+1,c+1).value for c in range(box.left(),box.right()+1)])
        QApplication.clipboard().setText(buf.getvalue())
    def paste(self):
        index=self.grid.currentIndex()
        if not index.isValid():return
        rows=list(csv.reader(io.StringIO(QApplication.clipboard().text()),delimiter="\t"))
        if not rows:return
        self.expand(max(0,index.row()+len(rows)-self.rows),max(0,index.column()+max(map(len,rows))-self.cols))
        self.update_cells([(index.row()+i+1,index.column()+j+1,v) for i,row in enumerate(rows) for j,v in enumerate(row)])
    def numbers(self):
        vals=[]
        for c in self.selected():
            try:vals.append(float(preview_formula(self.ws,c) if c.data_type=="f" and not self.csv else c.value))
            except (ValueError,TypeError,SyntaxError,ArithmeticError,KeyError):pass
        return vals
    def summary(self,*args):
        a=self.numbers()
        self.stats.setText((f"\u6570\u503c {len(a)}    \u603b\u548c {sum(a):g}    \u5e73\u5747 {statistics.mean(a):g}    \u4e2d\u4f4d\u6570 {statistics.median(a):g}    \u6700\u5c0f {min(a):g}    \u6700\u5927 {max(a):g}" if a else "\u6846\u9009\u6570\u503c\u67e5\u770b\u7edf\u8ba1")+"    \u00b7    \u516c\u5f0f\u6309\u539f\u6587\u4fdd\u5b58\uff0c\u91cd\u7b97\u9700\u517c\u5bb9\u7535\u5b50\u8868\u683c\u8f6f\u4ef6")
    def total(self):
        cells=self.selected()
        if not cells:return
        if len({c.column for c in cells})!=1:raise ValueError("\u8bf7\u9009\u62e9\u4e00\u5217\u8fde\u7eed\u6570\u503c")
        cells.sort(key=lambda c:c.row)
        if len(cells)!=cells[-1].row-cells[0].row+1:raise ValueError("\u8bf7\u9009\u62e9\u8fde\u7eed\u533a\u57df")
        r=cells[-1].row+1;col=cells[0].column
        if self.ws.cell(r,col).value is not None:raise ValueError("\u4e0b\u65b9\u5355\u5143\u683c\u5df2\u5360\u7528")
        if r>self.rows:self.expand(1,0)
        self.update_cells([(r,col,sum(self.numbers()) if self.csv else f"=SUM({cells[0].coordinate}:{cells[-1].coordinate})")])
    def chart(self):
        from PySide6.QtSvgWidgets import QSvgWidget
        data=chart_svg(self.numbers())
        d=QDialog(self);d.setWindowTitle("选区趋势");d.resize(860,500);lay=QVBoxLayout(d)
        view=QSvgWidget();view.load(QByteArray(data));lay.addWidget(view)
        def export():
            path=QFileDialog.getSaveFileName(d,"导出矢量图","","SVG (*.svg)")[0]
            if path:Path(path).write_bytes(data)
        lay.addWidget(button("导出 SVG",export));d.exec()
    def filter(self):
        val,ok=QInputDialog.getText(self,"\u5f53\u524d\u5217\u7b5b\u9009","\u5305\u542b")
        if ok:
            col=self.grid.currentIndex().column()+1
            for r in range(1,self.rows):self.grid.setRowHidden(r,val.casefold() not in str(self.ws.cell(r+1,col).value or "").casefold())
    def unfilter(self):
        for i in range(self.rows):
            if self.grid.isRowHidden(i):self.grid.showRow(i)
    def locate(self,replace=False):
        word,ok=QInputDialog.getText(self,"\u67e5\u627e\u5f53\u524d\u5de5\u4f5c\u8868","\u67e5\u627e\u5185\u5bb9")
        if not ok or not word:return
        hits=[c for c in self.ws._cells.values() if c.value is not None and word in str(c.value)]
        if not hits:return
        if replace:
            text,ok=QInputDialog.getText(self,"\u66ff\u6362","\u66ff\u6362\u4e3a")
            if ok:self.update_cells([(c.row,c.column,str(c.value).replace(word,text)) for c in hits])
        else:self.grid.setCurrentIndex(self.model.index(hits[0].row-1,hits[0].column-1))
    def write(self,p):
        if self.csv:
            with p.open("w",encoding="utf-8-sig",newline="") as f:
                w=csv.writer(f);cells=[c for c in self.ws._cells.values() if c.value is not None]
                if cells:
                    for r in self.ws.iter_rows(max_row=max(c.row for c in cells),max_col=max(c.column for c in cells),values_only=True):w.writerow(r)
        else:self.book.save(p)
    def verify(self,p):
        if not self.csv:load_workbook(p,read_only=True).close()
    def shutdown(self):self.book.close()



def chart_svg(values):
    import math
    if not values or not all(math.isfinite(v) for v in values):raise ValueError("\u8bf7\u9009\u62e9\u6709\u9650\u6570\u503c")
    lo=min(values);hi=max(values)
    if hi==lo:hi+=1;lo-=1
    items=['<svg xmlns="http://www.w3.org/2000/svg" width="840" height="440" viewBox="0 0 840 440"><rect width="840" height="440" fill="white"/>']
    for i in range(6):
        y=40+i*68
        items.append(f'<path stroke="#cad7e0" d="M100 {y}H805"/><text x="90" y="{y+5}" fill="#28455a" text-anchor="end">{hi-i*(hi-lo)/5:.5g}</text>')
    pts=[]
    for i,n in enumerate(values):
        x=100+705*i/max(1,len(values)-1);y=40+(hi-n)*340/(hi-lo);pts.append(f"{x},{y}")
        if i%max(1,len(values)//10)==0:items.append(f'<text x="{x}" y="410" text-anchor="middle" fill="#28455a">{i+1}</text>')
        if len(values)<100:items.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#0c968b"/>')
    return ("".join(items)+'<polyline fill="none" stroke="#156bad" stroke-width="2" points="'+" ".join(pts)+'"/></svg>').encode()

class Picture(Panel):
    def __init__(self,app,path):
        super().__init__(app,path.name);self.path=path;self.ext=path.suffix.lower()
        self.im=ImageOps.exif_transpose(Image.open(path)).convert("RGBA")
        self.back=[];self.forward=[]
        self.view=QGraphicsView();self.scene=QGraphicsScene(self);self.view.setScene(self.scene)
        self.view.setRenderHint(QPainter.SmoothPixmapTransform)
        self.view.setDragMode(QGraphicsView.RubberBandDrag)
        self.area=None
        self.view.rubberBandChanged.connect(self.select)
        row(self.layoutbox,("\u5411\u5de6\u65cb\u8f6c",lambda:self.apply(self.im.transpose(Image.Transpose.ROTATE_90))),("\u955c\u50cf",lambda:self.apply(ImageOps.mirror(self.im))),("\u6846\u9009\u88c1\u526a",self.crop),("\u4eae\u5ea6",lambda:self.enhance(ImageEnhance.Brightness)),("\u5bf9\u6bd4\u5ea6",lambda:self.enhance(ImageEnhance.Contrast)),("\u9971\u548c\u5ea6",lambda:self.enhance(ImageEnhance.Color)),("\u667a\u80fd\u62a0\u56fe",self.mask),("\u9002\u5e94",self.fit))
        self.layoutbox.addWidget(self.view)
        self.tip=QLabel();self.layoutbox.addWidget(self.tip);self.render()
    def select(self,rect,a,b):
        if not rect.isEmpty():self.area=QRectF(a,b).normalized().intersected(self.scene.sceneRect())
    def fit(self):self.view.fitInView(self.scene.sceneRect(),Qt.KeepAspectRatio)
    def render(self):
        self.scene.clear();self.area=None
        self.scene.setSceneRect(0,0,*self.im.size)
        self.scene.addPixmap(QPixmap.fromImage(ImageQt.ImageQt(self.im)))
        self.tip.setText(f"{self.im.width} \u00d7 {self.im.height}   \u62d6\u51fa\u9009\u6846\u540e\u70b9\u51fb\u88c1\u526a\u3002\u900f\u660e\u80cc\u666f\u8bf7\u5bfc\u51fa PNG\u3002")
        QTimer.singleShot(0,self.fit)
    def apply(self,im):
        self.back=(self.back+[self.im])[-8:];self.im=im;self.forward.clear();self.flag();self.render()
    def undo(self,n):
        a,b=(self.back,self.forward) if n<0 else (self.forward,self.back)
        if a:b.append(self.im);self.im=a.pop();self.flag();self.render()
    def crop(self):
        if self.area and self.area.width()>1 and self.area.height()>1:
            r=self.area;self.apply(self.im.crop((r.left(),r.top(),r.right(),r.bottom())))
    def enhance(self,method):
        k,ok=QInputDialog.getDouble(self,"\u8c03\u6574","\u5f3a\u5ea6\uff0c1 \u4e3a\u539f\u503c",1.15,0,5,2)
        if ok:self.apply(method(self.im).enhance(k))
    def mask(self):
        from batch import cutout
        self.apply(cutout(self.im.copy()))
        if self.ext!=".png":self.ext=".png";self.path=None
    def write(self,p):
        (self.im.convert("RGB") if self.ext in (".jpg",".jpeg") else self.im).save(p)

class Media(Panel):
    def __init__(self,app,path):
        import imageio_ffmpeg
        super().__init__(app,path.name);self.path=path;self.ff=imageio_ffmpeg.get_ffmpeg_exe()
        self.player=QProcess(self);self.player.setProcessChannelMode(QProcess.MergedChannels)
        self.player.finished.connect(self.finished)
        self.start=QDoubleSpinBox();self.duration=QDoubleSpinBox()
        for b in (self.start,self.duration):b.setRange(0,864000)
        self.fmt=QComboBox();self.fmt.addItems(["mp4","mp3","wav","flac","png"])
        row(self.layoutbox,"\u8d77\u70b9\uff08\u79d2\uff09",self.start,"\u65f6\u957f\uff080 \u81f3\u672b\u5c3e\uff09",self.duration,"\u683c\u5f0f",self.fmt,("\u9884\u89c8\u5e27",self.preview),("\u5bfc\u51fa",self.export),("\u505c\u6b62",self.player.kill))
        self.frame=QLabel("\u9009\u62e9\u65f6\u95f4\u70b9\u540e\u9884\u89c8\u89c6\u9891\u753b\u9762");self.frame.setAlignment(Qt.AlignCenter);self.layoutbox.addWidget(self.frame,1)
        self.info=QLabel();self.info.setWordWrap(True);self.layoutbox.addWidget(self.info)
    def args(self):return ["-nostdin","-v","error","-ss",str(self.start.value()),"-i",str(self.path)]
    def preview(self):
        r=subprocess.run([self.ff,*self.args(),"-frames:v","1","-vf","scale=800:-2","-f","image2pipe","-vcodec","png","-"],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=25)
        pix=QPixmap()
        if pix.loadFromData(r.stdout):self.frame.setPixmap(pix)
        else:self.frame.setText("\u8be5\u4f4d\u7f6e\u6ca1\u6709\u53ef\u9884\u89c8\u7684\u89c6\u9891\u5e27")
    def export(self):
        if self.player.state()!=QProcess.NotRunning:return
        fmt=self.fmt.currentText()
        path=QFileDialog.getSaveFileName(self,"\u5bfc\u51fa\u65b0\u6587\u4ef6",str(self.path.with_name(self.path.stem+"_clip."+fmt)),"*."+fmt)[0]
        if not path:return
        if Path(path).exists() or not path.lower().endswith("."+fmt):raise ValueError("\u8bf7\u4f7f\u7528\u5339\u914d\u7684\u672a\u5360\u7528\u6587\u4ef6\u540d")
        args=self.args()
        if self.duration.value():args+=["-t",str(self.duration.value())]
        if fmt=="png":args+=["-frames:v","1"]
        if fmt=="mp4":args+=["-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac"]
        if fmt in ("mp3","wav","flac"):args+=["-vn"]
        self.info.setText("\u6b63\u5728\u5bfc\u51fa  "+path);self.player.start(self.ff,args+["-n",path])
    def finished(self,code,status):
        self.info.setText("\u5bfc\u51fa\u5b8c\u6210" if code==0 else "\u5df2\u4e2d\u6b62\u6216\u5931\u8d25  "+bytes(self.player.readAll()).decode("utf8","replace")[-320:])
    def shutdown(self):
        if self.player.state()!=QProcess.NotRunning:self.player.kill();self.player.waitForFinished(3000)

def extract(path):
    suffix=path.suffix.lower()
    if suffix==".pdf":
        with pdf.open(path) as d:
            for i,p in enumerate(d):yield str(i+1),p.get_text()
    elif suffix==".docx":
        from batch import paragraphs
        for i,p in enumerate(paragraphs(Document(path))):yield str(i+1),p.text
    elif suffix==".xlsx":
        book=load_workbook(path,read_only=True)
        try:
            for ws in book:
                for i,rowdata in enumerate(ws.values):yield ws.title+" "+str(i+1)," ".join(str(v) for v in rowdata if v is not None)
        finally:book.close()
    elif suffix in (".txt",".md",".csv",".bib",".tex"):
        for i,s in enumerate(path.read_text(encoding="utf-8-sig").splitlines()):yield str(i+1),s

class Scanner(QThread):
    found=Signal(str,str,str)
    def __init__(self,parent,root,query,inside):
        super().__init__(parent);self.root=root;self.query=query.casefold();self.inside=inside;self.errors=0
    def run(self):
        count=0
        for folder,dirs,files in os.walk(self.root):
            dirs[:]=[d for d in dirs if d not in (".git","__pycache__","node_modules") and not (Path(folder)/d).is_junction()]
            for f in files:
                if self.isInterruptionRequested() or count>=3000:return
                p=Path(folder)/f
                if not self.inside:
                    if self.query in f.casefold():self.found.emit(str(p),"","");count+=1
                    continue
                try:
                    if p.suffix.lower()==".pdf":
                        with p.open("rb") as stream:
                            from pypdfium2 import PdfDocument
                            with PdfDocument(stream) as doc:
                                for i,page in enumerate(doc):
                                    if self.isInterruptionRequested():return
                                    txt=page.get_textpage().get_text_bounded()
                                    pos=txt.casefold().find(self.query)
                                    if pos>=0:
                                        self.found.emit(str(p),str(i+1),txt[max(0,pos-32):pos+88]);count+=1;break
                    else:
                        for loc,txt in extract(p):
                            if self.isInterruptionRequested():return
                            pos=txt.casefold().find(self.query)
                            if pos>=0:self.found.emit(str(p),loc,txt[max(0,pos-32):pos+88]);count+=1;break
                except Exception:self.errors+=1

class Library(Panel):
    def __init__(self,app):
        super().__init__(app,"\u6587\u4ef6\u4e0e\u8d44\u6599\u5e93")
        self.folder=QLineEdit(str(Path.home()/"Documents"));self.query=QLineEdit()
        self.query.setPlaceholderText("\u6587\u4ef6\u540d\u6216\u6b63\u6587\u5173\u952e\u5b57")
        self.mode=QCheckBox("\u67e5\u6b63\u6587");self.task=None
        row(self.layoutbox,self.folder,("\u76ee\u5f55",self.pick),self.query,self.mode,("\u641c\u7d22",self.run),("\u505c\u6b62",self.stop))
        self.query.returnPressed.connect(self.run)
        self.list=QTreeWidget();self.list.setHeaderLabels(["\u6587\u4ef6\u540d","\u4f4d\u7f6e","\u6b63\u6587\u7247\u6bb5","\u8def\u5f84"]);self.list.setColumnWidth(0,260);self.list.setColumnWidth(2,370)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda item,col:self.open(item))
        self.layoutbox.addWidget(self.list)
        row(self.layoutbox,("\u52a0\u5165\u6279\u5904\u7406",self.queue),("\u52a0\u5165\u6587\u732e\u5e93",self.cite),("\u67e5\u770b\u6536\u85cf",self.show_refs),("\u5bfc\u51fa BibTeX",self.export),("\u63d0\u53d6\u6458\u8981",self.summary),("\u8de8\u6587\u6863\u95ee\u7b54",self.ask))
        self.result=QPlainTextEdit();self.result.setReadOnly(True);self.result.setMaximumHeight(190)
        self.layoutbox.addWidget(self.result)
        self.info=QLabel("\u53cc\u51fb\u6253\u5f00\u3002\u652f\u6301 PDF\u3001DOCX\u3001XLSX\u3001TXT\u3001Markdown\u3001CSV \u548c TeX \u6b63\u6587\u641c\u7d22\u3002")
        self.layoutbox.addWidget(self.info)
        self.refs=Path(os.environ["LOCALAPPDATA"])/"FileCenterStudio"/"library.json"
    def pick(self):
        folder=QFileDialog.getExistingDirectory(self,"\u9009\u62e9\u76ee\u5f55")
        if folder:self.folder.setText(folder)
    def run(self):
        if self.task and self.task.isRunning():return
        if not Path(self.folder.text()).is_dir() or (self.mode.isChecked() and not self.query.text()):raise ValueError("\u8bf7\u9009\u62e9\u76ee\u5f55\u5e76\u586b\u5199\u6b63\u6587\u5173\u952e\u5b57")
        self.list.clear();self.info.setText("\u641c\u7d22\u4e2d\u2026")
        self.task=Scanner(self,self.folder.text(),self.query.text(),self.mode.isChecked())
        self.task.found.connect(self.add)
        self.task.finished.connect(self.done);self.task.start()
    def done(self):
        self.info.setText(f"\u627e\u5230 {self.list.topLevelItemCount()} \u4efd\uff0c\u6700\u591a\u663e\u793a 3000 \u4efd\u3002\u8df3\u8fc7\u65e0\u6cd5\u8bfb\u53d6\u7684\u6587\u4ef6 {self.task.errors} \u4efd\u3002")
    def stop(self):
        if self.task:self.task.requestInterruption()
    def shutdown(self):
        self.stop()
        if self.task:self.task.wait()
    def add(self,path,loc,excerpt):
        QTreeWidgetItem(self.list,[Path(path).name,loc,excerpt,path])
    def paths(self):return [Path(t.text(3)) for t in self.list.selectedItems()]
    def open(self,item):
        p=Path(item.text(3));self.app.route(p)
        if p.suffix.lower()==".pdf" and item.text(1).isdigit() and self.app.active():self.app.active().go(int(item.text(1))-1)
    def queue(self):
        self.app.jobs.inputs.addItems(list(map(str,self.paths())));self.app.tabs.setCurrentIndex(0)
    def records(self):return json.loads(self.refs.read_text(encoding="utf8")) if self.refs.exists() else {}
    def cite(self):
        records=self.records()
        for p in self.paths():
            meta={}
            if p.suffix.lower()==".pdf":
                with pdf.open(p) as doc:meta=doc.metadata
            records[str(p)]=[meta.get("title") or p.stem,meta.get("author") or ""]
        tmp=self.refs.with_suffix(".tmp");tmp.write_text(json.dumps(records,ensure_ascii=False),encoding="utf8");tmp.replace(self.refs)
        self.info.setText(f"\u6587\u732e\u5e93\u5171 {len(records)} \u4efd")
    def show_refs(self):
        self.stop();self.list.clear()
        for p,(title,author) in self.records().items():self.add(p,author,title)
    def export(self):
        name=QFileDialog.getSaveFileName(self,"\u5bfc\u51fa\u6587\u732e","","BibTeX (*.bib)")[0]
        if name:
            clean=lambda t:t.replace("{","").replace("}","").replace("\\","/")
            text="\n".join("@misc{ref%d, title={%s}, author={%s}, file={%s}}"%(i,clean(t),clean(a),clean(p)) for i,(p,(t,a)) in enumerate(self.records().items(),1))
            Path(name).write_text(text,encoding="utf8")
    def summary(self,question=""):
        from sklearn.feature_extraction.text import TfidfVectorizer
        import numpy as np
        sentences=[]
        for path in self.paths():
            for loc,body in extract(path):
                for sentence in re.split(r"(?<=[\u3002\uff01\uff1f.!?])\s*|\n",body):
                    if len(sentence.strip())>6:sentences.append((path.name,loc,sentence.strip()[:450]))
                if len(sentences)>6000:break
        if not sentences:raise ValueError("\u8bf7\u5148\u9009\u4e2d\u6709\u53ef\u63d0\u53d6\u6b63\u6587\u7684\u8d44\u6599")
        vector=TfidfVectorizer(analyzer="char",ngram_range=(2,3),max_features=30000)
        features=vector.fit_transform(s[2] for s in sentences)
        score=(features@vector.transform([question]).T).toarray().ravel() if question else np.asarray(features@features.mean(axis=0).T).ravel()
        ids=[i for i in score.argsort()[::-1][:8] if score[i]>0]
        self.result.setPlainText("\n\n".join(f"\u3010{sentences[i][0]} \u00b7 {sentences[i][1]}\u3011{sentences[i][2]}" for i in ids) or "\u6ca1\u6709\u627e\u5230\u76f8\u5173\u539f\u6587")
    def ask(self):
        text,ok=QInputDialog.getText(self,"\u672c\u5730\u68c0\u7d22\u95ee\u7b54","\u8f93\u5165\u95ee\u9898\uff0c\u4ece\u9009\u4e2d\u6587\u6863\u8fd4\u56de\u76f8\u5173\u539f\u53e5\u4e0e\u4f4d\u7f6e")
        if ok and text:self.summary(text)
