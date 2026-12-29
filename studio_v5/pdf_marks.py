import pymupdf as pdf

MARK = "FileCenterWatermark"


def add_watermarks(doc, pages, text, opacity, angle, font):
    with pdf.open() as overlay:
        source = overlay.new_page(width=600, height=400)
        center = (source.rect.tl + source.rect.br) / 2
        width = font.text_length(text, fontsize=1)
        size = min(68, 460 / width)
        if size < 8:
            raise ValueError("\u6c34\u5370\u6587\u5b57\u592a\u957f\uff0c\u8bf7\u7f29\u77ed\u540e\u91cd\u8bd5\u3002")
        baseline = center + (-width * size / 2, (font.ascender + font.descender) * size / 2)
        writer = pdf.TextWriter(source.rect, color=(.2, .25, .32), opacity=opacity)
        writer.append(baseline, text, font=font, fontsize=size)
        writer.write_text(source, morph=(center, pdf.Matrix(angle)))
        for index in pages:
            place_overlay(doc[index], overlay, MARK)


def place_overlay(page, overlay, mark):
    doc = page.parent
    page.wrap_contents()
    before = {(xref, name) for xref, name, parent, _ in page.get_xobjects() if parent == 0}
    rectangle = page.rect * page.derotation_matrix
    page.show_pdf_page(rectangle, overlay, 0, rotate=page.rotation)
    forms = {(xref, name) for xref, name, parent, _ in page.get_xobjects() if parent == 0} - before
    if len(forms) != 1:
        raise ValueError("\u65e0\u6cd5\u5355\u72ec\u6807\u8bb0\u672c\u9875\u7684\u9875\u9762\u5185\u5bb9\u3002")
    xref, _ = forms.pop()
    doc.xref_set_key(xref, mark, "true")


def marked_forms(page, key):
    doc = page.parent
    return [name for xref, name, parent, _ in page.get_xobjects()
            if parent == 0 and doc.xref_get_key(xref, key) == ("bool", "true")]


def watermarks(page):
    forms = marked_forms(page, MARK)
    annotations = [annot.xref for annot in page.annots()
                   if annot.type[0] == pdf.PDF_ANNOT_WATERMARK]
    return forms, annotations


def copy_pdf_dictionary(doc, kind, value):
    source = doc.xref_object(int(value.split()[0])) if kind == "xref" else value
    clone = doc.get_new_xref()
    doc.update_object(clone, source)
    return clone


def detach_forms(page, names):
    # Make this page's resource map private before redirecting its watermark calls.
    # Other pages can share both the original dictionaries and the same forms.
    doc = page.parent
    node = page.xref
    kind, value = doc.xref_get_key(node, "Resources")
    while kind == "null":
        kind, parent = doc.xref_get_key(node, "Parent")
        if kind != "xref":
            raise ValueError("Watermark resources are missing")
        node = int(parent.split()[0])
        kind, value = doc.xref_get_key(node, "Resources")
    resources = copy_pdf_dictionary(doc, kind, value)
    objects = copy_pdf_dictionary(doc, *doc.xref_get_key(resources, "XObject"))
    empty = doc.get_new_xref()
    doc.update_object(empty, "<< /Type /XObject /Subtype /Form /BBox [0 0 1 1] /Resources <<>> >>")
    doc.update_stream(empty, b"q\nQ\n")
    for name in names:
        doc.xref_set_key(objects, name, f"{empty} 0 R")
    doc.xref_set_key(resources, "XObject", f"{objects} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")


def remove_watermarks(doc, pages):
    for index in pages:
        page = doc[index]
        forms, annotations = watermarks(page)
        for xref in annotations:
            page.delete_annot(page.load_annot(xref))
        if forms:
            detach_forms(page, forms)
            doc.reload_page(page)
