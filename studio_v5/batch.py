import sys,os,json,hashlib,zipfile,shutil,re,difflib,io
from pathlib import Path
from functools import lru_cache
from html import escape
ROOT=Path(__file__).resolve().parent
MODELS=ROOT/"models"
sys.path.insert(0,str(ROOT.parent))
sys.path.insert(0,str(MODELS))
import pymupdf as pdf
from PIL import Image,ImageOps,ImageChops,ImageEnhance
from lxml import etree as ET
from docx import Document
from openpyxl import load_workbook,Workbook
from openpyxl.styles import Font,Alignment

OPS=["PDF \u8bc6\u522b\u6587\u5b57","PDF \u56fe\u6587\u5bf9\u6bd4","Word \u5bf9\u6bd4","\u7ffb\u8bd1 PDF","\u7ffb\u8bd1 Word","\u7ffb\u8bd1 TXT","\u56fe\u7247\u88c1\u526a","\u56fe\u7247\u538b\u7f29","\u56fe\u7247\u7f29\u653e","\u53bb\u7eaf\u8272\u80cc\u666f","\u62fc\u63a5\u957f\u56fe","Word \u66ff\u6362","Word \u5408\u5e76","Word \u5206\u8282\u62c6\u5206","Word \u7edf\u4e00\u5b57\u4f53","Word \u6e05\u7406\u7a7a\u6bb5","Excel \u5408\u5e76","Excel \u53bb\u91cd","Excel \u7edf\u4e00\u683c\u5f0f","PPT \u66ff\u6362\u5b57\u4f53","PPT \u63d0\u53d6\u7d20\u6750","PPT \u538b\u7f29\u56fe\u7247","\u6279\u91cf\u91cd\u547d\u540d","\u91cd\u590d\u6587\u4ef6\u68c0\u6d4b","\u6309\u7c7b\u578b\u5206\u7c7b"]
OPS.append("智能抠图")

@lru_cache(maxsize=1)
def segmenter():
    import onnxruntime as ort
    return ort.InferenceSession(str(MODELS/"u2netp.onnx"),providers=["CPUExecutionProvider"])

def cutout(im):
    import numpy as np
    session=segmenter()
    image=np.asarray(im.convert("RGB").resize((320,320),Image.Resampling.LANCZOS),dtype=np.float32)/255
    image=((image-[.485,.456,.406])/[.229,.224,.225]).transpose(2,0,1)[None].astype("float32")
    mask=session.run(None,{session.get_inputs()[0].name:image})[0][0,0]
    alpha=Image.fromarray(((mask-mask.min())*255/max(float(np.ptp(mask)),1e-6)).astype("uint8")).resize(im.size,Image.Resampling.LANCZOS)
    im.putalpha(ImageChops.multiply(im.getchannel("A"),alpha))
    return im

OPS.extend(["PDF 合并","PDF 提取页","PDF 等分拆页","PDF 压缩","PDF 抽取图片","多图合成 PDF"])

def raster(p):
    pix=p.get_pixmap(matrix=pdf.Matrix(1.3,1.3),alpha=False)
    return Image.frombytes("RGB",(pix.width,pix.height),pix.samples)

def compare(paths,out):
    if len(paths)!=2: raise ValueError("\u8bf7\u6309\u987a\u5e8f\u9009\u62e9\u4e24\u4efd\u6587\u4ef6")
    import html
    def report(a,b):
        (out/"text.html").write_text(difflib.HtmlDiff(wrapcolumn=75).make_file(a,b,"Original","Revised"),encoding="utf8")
    if paths[0].suffix.lower()==".docx":
        def parts(path):
            with zipfile.ZipFile(path) as z:
                root=ET.fromstring(z.read("word/document.xml"))
                text=["".join(p.xpath('.//*[local-name()="t"]/text()')) for p in root.xpath('//*[local-name()="p"]')]
                assets=[n+" "+hashlib.sha256(z.read(n)).hexdigest()[:16] for n in sorted(z.namelist()) if n.startswith("word/media/")]
                style=[ET.tostring(n,encoding="unicode",with_tail=False).split(" xmlns:")[0]+" "+str(dict(n.attrib)) for n in root.xpath('//*[local-name()="pgSz" or local-name()="pgMar" or local-name()="spacing" or local-name()="jc" or local-name()="sz"]')]
                return text+assets+style
        report(*map(parts,paths))
        return
    with pdf.open(paths[0]) as a,pdf.open(paths[1]) as b:
        report(*[("\n".join(p.get_text() for p in d)).splitlines() for d in (a,b)])
        result=pdf.open()
        for i in range(max(len(a),len(b))):
            ims=[raster(d[i]) if i<len(d) else Image.new("RGB",(1,1),"white") for d in (a,b)]
            w=max(m.width for m in ims); h=max(m.height for m in ims)
            left,right=[ImageOps.pad(m,(w,h),color="white",centering=(0,0)) if m.size==(1,1) else ImageOps.expand(m,(0,0,w-m.width,h-m.height),"white") for m in ims]
            mask=ImageChops.difference(left,right).convert("L").point(lambda x:150 if x>10 else 0)
            right.paste((245,45,65),(0,0,w,h),mask)
            page=result.new_page(width=w*2,height=h)
            for j,m in enumerate((left,right)):
                buf=io.BytesIO(); m.save(buf,"PNG")
                page.insert_image((j*w,0,(j+1)*w,h),stream=buf.getvalue())
        result.save(out/"changes.pdf",deflate=True)

@lru_cache(maxsize=2)
def translator(pair):
    import sentencepiece as sp,ctranslate2
    folder=MODELS/pair
    return sp.SentencePieceProcessor(model_file=str(folder/"sentencepiece.model")),ctranslate2.Translator(str(folder),intra_threads=3)
def translate(text,src,dst):
    if not text.strip() or src==dst:return text
    if "en" not in (src,dst):return translate(translate(text,src,"en"),"en",dst)
    sp,tr=translator(src+dst)
    ids=sp.encode(text,out_type=str)
    chunks=[ids[i:i+180] for i in range(0,len(ids),180)]
    return " ".join("".join(r.hypotheses[0]).replace("▁"," ").strip() for r in tr.translate_batch(chunks,beam_size=3,max_decoding_length=360))

def translation_regions(page):
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        groups = []
        for line in block["lines"]:
            if not any(span["text"].strip() for span in line["spans"]):
                continue
            # Compare in the line's coordinate system so rotated text also groups correctly.
            direction = pdf.Point(line["dir"])
            normal = pdf.Point(-direction.y, direction.x)
            bounds = pdf.Rect(line["bbox"])
            corners = (bounds.tl, bounds.tr, bounds.bl, bounds.br)
            along = [point.x * direction.x + point.y * direction.y for point in corners]
            across = [point.x * normal.x + point.y * normal.y for point in corners]
            left, right = min(along), max(along)
            top, bottom = min(across), max(across)
            height = bottom - top
            for group in reversed(groups):
                previous, prev_left, prev_right, prev_top, prev_bottom = group
                if (previous[-1]["dir"] == line["dir"] and
                        min(right, prev_right) > max(left, prev_left) and
                        top - prev_top > height * .5 and top - prev_bottom <= height):
                    previous.append(line)
                    group[1:] = [left, right, top, bottom]
                    break
            else:
                groups.append([[line], left, right, top, bottom])
        for lines, *_ in groups:
            box = pdf.Rect(lines[0]["bbox"])
            for line in lines[1:]:
                box |= pdf.Rect(line["bbox"])
            yield box, lines


def translate_pdf(source, target, translate_block, progress):
    with pdf.open(source) as original, pdf.open() as result:
        translated_page_count = 0
        for page in original:
            progress()
            result_page = result.new_page(width=page.rect.width, height=page.rect.height)
            blocks = list(translation_regions(page))
            if not blocks:
                if page.get_contents():
                    result_page.show_pdf_page(result_page.rect, original, page.number)
                    print(f"\u7b2c {page.number + 1} \u9875\u6ca1\u6709\u53ef\u7ffb\u8bd1\u7684\u6587\u5b57\u5c42\uff0c\u5df2\u4fdd\u7559\u8be5\u9875\u3002", flush=True)
                continue

            # Invisible OCR text sits over the original words baked into the image.
            ocr_boxes = [pdf.Rect(bbox) for kind, bbox in page.get_bboxlog() if kind == "ignore-text"]
            with pdf.open() as background:
                background.insert_pdf(original, from_page=page.number, to_page=page.number, annots=False)
                clean = background[0]
                for box in ocr_boxes:
                    clean.add_redact_annot(box + (-1, -1, 1, 1), fill=False, cross_out=False)
                if ocr_boxes:
                    clean.apply_redactions(images=pdf.PDF_REDACT_IMAGE_PIXELS, graphics=0, text=1)

                clean.add_redact_annot(clean.rect * clean.derotation_matrix, fill=False, cross_out=False)
                clean.apply_redactions(images=0, graphics=0, text=0)
                if clean.get_contents():
                    result_page.show_pdf_page(result_page.rect, background, 0)

            for source_box, lines in blocks:
                original_text = "\n".join("".join(span["text"] for span in line["spans"]) for line in lines)
                text = translate_block(original_text.strip()).strip()
                if not text:
                    raise ValueError(f"\u7b2c {page.number + 1} \u9875\u6709\u6587\u5b57\u5757\u672a\u80fd\u751f\u6210\u8bd1\u6587\u3002")

                span = next(span for line in lines for span in line["spans"] if span["text"].strip())
                box = (source_box * page.rotation_matrix) & result_page.rect
                direction = pdf.Point(lines[0]["dir"]) * pdf.Matrix(page.rotation)
                if abs(direction.x) >= abs(direction.y):
                    angle = 0 if direction.x > 0 else 180
                else:
                    angle = 270 if direction.y > 0 else 90
                css = (f"body {{margin:0; font-size:{span['size']}pt; line-height:1.05; "
                       f"color:#{span['color']:06x}; overflow-wrap:anywhere;}}")
                spare, _ = result_page.insert_htmlbox(
                    box, escape(text).replace("\n", "<br>"), css=css, rotate=angle
                )
                if spare < 0:
                    raise ValueError(f"\u7b2c {page.number + 1} \u9875\u6709\u6587\u5b57\u5757\u65e0\u6cd5\u5728\u539f\u4f4d\u7f6e\u6392\u7248\u3002")
            translated_page_count += 1

        if not translated_page_count:
            raise ValueError("\u6587\u6863\u6ca1\u6709\u6587\u5b57\u5c42\uff0c\u8bf7\u5148\u4f7f\u7528\u300cPDF \u8bc6\u522b\u6587\u5b57\u300d\u3002")
        result.save(target, garbage=3, deflate=True)


def translate_word_paragraph(para, translate_text):
    # Keep paragraph and table structure, and leave drawings and explicit breaks in place.
    groups = [[]]
    for node in para._p.xpath(".//w:t|.//w:br|.//w:cr|.//w:tab|.//w:drawing|.//w:pict"):
        if node.tag.endswith("}t"):
            groups[-1].append(node)
        else:
            groups.append([])
    for nodes in groups:
        original = "".join(node.text or "" for node in nodes)
        if original.strip():
            translation = translate_text(original.strip())
            if not translation.strip():
                raise ValueError("\u6709\u6bb5\u843d\u672a\u80fd\u751f\u6210\u8bd1\u6587\u3002")
            first = next(node for node in nodes if (node.text or "").strip())
            first.text = original[:len(original) - len(original.lstrip())] + translation + original[len(original.rstrip()):]
            first.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            for node in nodes:
                if node is not first:
                    node.text = ""


def paragraphs(d):
    yield from d.paragraphs
    for table in d.tables:
        for row in table.rows:
            for c in row.cells:yield from c.paragraphs

def process(paths,out,opts,notify):
    from copy import deepcopy
    from docx.oxml.ns import qn
    op=opts["op"]; a=opts.get("a",""); b=opts.get("b","")
    font=opts.get("font") or "Microsoft YaHei"
    size=float(opts.get("size") or 11)
    src,dst=opts.get("lang","en-zh").split("-")
    tr=lambda t:translate(t,src,dst)
    if not paths:raise ValueError("\u6ca1\u6709\u8f93\u5165\u6587\u4ef6")
    out.mkdir(parents=True,exist_ok=False)
    if op in OPS[-6:]:
        import pdftools as tools
        if op=="PDF 合并":tools.merge_pdfs(paths,out/"merged.pdf");return
        if op=="多图合成 PDF":tools.images_to_pdf(paths,out/"images.pdf");return
        for i,path in enumerate(paths):
            notify(i,path)
            dst=out/f"{i+1:03d}_{path.stem}.pdf"
            if op=="PDF 提取页":tools.split_pdf_extract(path,a or "1",dst)
            if op=="PDF 等分拆页":tools.split_pdf_chunks(path,int(a or 1),dst.with_suffix(""))
            if op=="PDF 压缩":tools.compress_pdf(path,dst)
            if op=="PDF 抽取图片":tools.extract_pdf_embedded_images(path,dst.with_suffix(""))
        return
    if op=="matrix":
        import filecenter as fc
        for i,path in enumerate(paths):
            notify(i,path)
            folder=out/str(i+1);folder.mkdir()
            result,warning=fc.convert(path,opts["rule"]["to"],folder,opts["images"],[opts["rule"]],opts.get("pages") or None)
            print(str(result),warning,flush=True)
        return
    if op in OPS[1:3]:
        compare(paths,out);return
    if op=="Word \u5408\u5e76":
        from docxcompose.composer import Composer
        result=Composer(Document(paths[0]))
        for i,p in enumerate(paths[1:]):
            notify(i,p); result.doc.add_page_break(); result.append(Document(p))
        result.save(str(out/"merged.docx"));return
    if op=="\u62fc\u63a5\u957f\u56fe":
        ims=[ImageOps.exif_transpose(Image.open(p)).convert("RGB") for p in paths]
        merged=Image.new("RGB",(max(im.width for im in ims),sum(im.height for im in ims)),"white")
        y=0
        for i,im in enumerate(ims):
            notify(i,paths[i]); merged.paste(im,(0,y));y+=im.height
        merged.save(out/"long.png");return
    seen={}
    if op=="Excel \u5408\u5e76":
        combined=Workbook();combined.remove(combined.active)
    for i,path in enumerate(paths):
        notify(i,path)
        stem=f"{i+1:03d}_{path.stem}"
        target=out/(stem+path.suffix)
        if op=="\u91cd\u590d\u6587\u4ef6\u68c0\u6d4b":
            with path.open("rb") as f: digest=hashlib.file_digest(f,"sha256").hexdigest()
            seen.setdefault(digest,[]).append(str(path))
        elif op=="\u6279\u91cf\u91cd\u547d\u540d":
            prefix=a or "File"
            if re.search(r'[\\/:*?"<>|]',prefix):raise ValueError("\u524d\u7f00\u542b\u65e0\u6548\u5b57\u7b26")
            shutil.copy2(path,out/f"{prefix}_{i+1:03d}{path.suffix}")
        elif op=="\u6309\u7c7b\u578b\u5206\u7c7b":
            folder=out/(path.suffix[1:].lower() or "other");folder.mkdir(exist_ok=True)
            shutil.copy2(path,folder/target.name)
        elif op=="PDF \u8bc6\u522b\u6587\u5b57":
            result=pdf.open()
            with pdf.open(path) as d:
                for page in d:
                    notify(i,path)
                    pix=page.get_pixmap(dpi=240,alpha=False)
                    raw=pix.pdfocr_tobytes(language="eng+chi_sim+jpn",tessdata=str(MODELS))
                    with pdf.open(stream=raw,filetype="pdf") as one:result.insert_pdf(one)
            result.save(target,deflate=True)
        elif op=="\u7ffb\u8bd1 TXT":
            with path.open(encoding="utf-8-sig", newline="") as source:
                lines = source.readlines()
            translated = []
            for line in lines:
                content = line.rstrip("\r\n")
                text = tr(content) if content.strip() else content
                if content.strip() and not text.strip():
                    raise ValueError("\u6709\u6587\u5b57\u884c\u672a\u80fd\u751f\u6210\u8bd1\u6587\u3002")
                translated.append(text + line[len(content):])
            target.with_name(f"{stem}_translated.txt").write_text("".join(translated), encoding="utf8", newline="")
        elif op=="\u7ffb\u8bd1 PDF":
            translate_pdf(path, target.with_name(f"{stem}_translated.pdf"), tr, lambda: notify(i,path))
        elif op.startswith("Word") or op=="\u7ffb\u8bd1 Word":
            d=Document(path)
            if op=="\u7ffb\u8bd1 Word":
                # Merged cells can be repeated by python-docx. Translate each node once.
                seen_paragraphs = set()
                for para in paragraphs(d):
                    if para._p not in seen_paragraphs:
                        seen_paragraphs.add(para._p)
                        translate_word_paragraph(para, tr)
                d.save(target.with_name(f"{stem}_translated.docx"))
                continue
            if op=="Word \u5206\u8282\u62c6\u5206":
                body=d._element.body
                nodes=list(body)[:-1]
                ends=[j+1 for j,n in enumerate(nodes) if n.xpath(".//w:sectPr|.//w:br[@w:type='page']")]+[len(nodes)]
                start=0
                for j,end in enumerate(ends):
                    if start>=end:continue
                    part=Document(path)
                    for k,n in enumerate(list(part._element.body)[:-1]):
                        if not start<=k<end:n.getparent().remove(n)
                    part.save(out/f"{stem}_{j+1}.docx");start=end
                continue
            for para in list(paragraphs(d)):
                if op=="Word \u66ff\u6362":
                    if not a: raise ValueError("\u8bf7\u8f93\u5165\u67e5\u627e\u8bcd")
                    if a in para.text:
                        if any(a in r.text for r in para.runs):
                            for run in para.runs:
                                if a in run.text:run.text=run.text.replace(a,b)
                        elif not para._p.xpath(".//w:drawing"):para.text=para.text.replace(a,b)
                elif op=="Word \u6e05\u7406\u7a7a\u6bb5":
                    if not para.text.strip() and para._p.getparent() is d._element.body and not para._p.xpath(".//w:drawing|.//w:sectPr|.//w:br|.//w:pict|.//w:fldChar"):
                        para._p.getparent().remove(para._p)
                elif op=="Word \u7edf\u4e00\u5b57\u4f53":
                    from docx.shared import Pt
                    for r in para.runs:
                        r.font.name=font;r.font.size=Pt(size)
                        r._element.rPr.rFonts.set(qn("w:eastAsia"),font)
            d.save(target)
        elif op.startswith("Excel"):
            book=load_workbook(path)
            for sheet in book:
                if op=="Excel \u5408\u5e76":
                    ws=combined.create_sheet((str(i+1)+"_"+sheet.title)[:29])
                    for row in sheet.values:ws.append(row)
                elif op=="Excel \u53bb\u91cd":
                    unique=set();remove=[]
                    for j,row in enumerate(sheet.values,1):
                        if row in unique:remove.append(j)
                        unique.add(row)
                    for j in reversed(remove):sheet.delete_rows(j)
                else:
                    for row in sheet:
                        for cell in row:
                            cell.font=Font(name=font,size=size,bold=cell.row==1)
                            cell.alignment=Alignment(vertical="center",wrap_text=True)
            if op!="Excel \u5408\u5e76":book.save(target)
        elif op.startswith("PPT"):
            with zipfile.ZipFile(path) as z:
                if op=="PPT \u63d0\u53d6\u7d20\u6750":
                    folder=out/stem;folder.mkdir()
                    for n in z.namelist():
                        if n.startswith("ppt/media/") and not n.endswith("/"):(folder/Path(n).name).write_bytes(z.read(n))
                    continue
                with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED) as dest:
                    for n in z.namelist():
                        data=z.read(n)
                        if op=="PPT \u66ff\u6362\u5b57\u4f53" and n.startswith("ppt/") and n.endswith(".xml"):
                            tree=ET.fromstring(data)
                            for el in tree.xpath('//*[@typeface]'):
                                if not a or el.get("typeface")==a:el.set("typeface",font)
                            data=ET.tostring(tree,encoding="utf-8",xml_declaration=True)
                        elif op=="PPT \u538b\u7f29\u56fe\u7247" and n.lower().startswith("ppt/media/") and n.lower().endswith((".jpg",".jpeg",".png")):
                            im=Image.open(io.BytesIO(data));fmt=im.format
                            im.thumbnail((2000,2000));buf=io.BytesIO();im.save(buf,fmt,optimize=True,quality=82)
                            if len(buf.getvalue())<len(data):data=buf.getvalue()
                        dest.writestr(n,data)
        else:
            im=ImageOps.exif_transpose(Image.open(path)).convert("RGBA")
            if op=="\u56fe\u7247\u88c1\u526a":im=im.crop(tuple(map(int,a.split(","))))
            elif op=="\u56fe\u7247\u7f29\u653e":im=ImageOps.contain(im,tuple(map(int,a.lower().split("x"))),Image.Resampling.LANCZOS)
            elif op=="\u56fe\u7247\u538b\u7f29":
                base=Image.new("RGB",im.size,"white");base.paste(im,mask=im.getchannel("A"))
                base.save(out/(stem+".jpg"),quality=int(a or 82),optimize=True);continue
            elif op=="\u53bb\u7eaf\u8272\u80cc\u666f":
                from PIL import ImageDraw
                ImageDraw.floodfill(im,(0,0),(0,0,0,0),thresh=int(a or 45))
            if op=="智能抠图":im=cutout(im)
            im.save(out/(stem+".png"))
    if op=="\u91cd\u590d\u6587\u4ef6\u68c0\u6d4b":(out/"duplicates.json").write_text(json.dumps([v for v in seen.values() if len(v)>1],ensure_ascii=False,indent=2),encoding="utf8")
    if op=="Excel \u5408\u5e76":combined.save(out/"merged.xlsx")

if __name__=="__main__":
    job=json.loads(Path(sys.argv[1]).read_text(encoding="utf8"))
    paths=list(map(Path,job["paths"]))
    for j,opts in enumerate(job["steps"]):
        out=Path(job["out"])/f"{j+1:02d}_{opts['op']}"
        def progress(i,p):
            print(int(100*(j+i/len(paths))/len(job["steps"])),p.name,flush=True)
        process(paths,out,opts,progress)
        paths=sorted(p for p in out.rglob("*") if p.is_file())
    print("100 OK",flush=True)
