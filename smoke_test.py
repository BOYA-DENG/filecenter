
# -*- coding: utf-8 -*-
"""冒烟测试：每个转换方向用最小样本跑一遍，改完代码后先跑它。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import pymupdf  # noqa: E402
from PIL import Image  # noqa: E402
from pptx import Presentation  # noqa: E402
import filecenter as fc  # noqa: E402
import pdftools  # noqa: E402


def make_pdf(path: Path, pages: int = 3) -> None:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"Smoke test section {i + 1}", fontsize=16)
        page.insert_text((72, 100), "A short paragraph with ordinary words and numbers 123.", fontsize=11)
    doc.set_toc([[1, "Smoke test section 1", 1]])
    doc.save(str(path))


def make_txt(path: Path) -> None:
    path.write_text("# Title\n\nHello smoke test.\n", encoding="utf-8")


results: list[tuple[str, str]] = []


def make_pptx(path: Path) -> None:
    prs = Presentation()
    for i in range(4):
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = f"Section {i + 1}"
        header = slide.shapes.add_textbox(0, 0, 300, 30)
        header.text_frame.text = "Repeated chapter header"
        body = slide.shapes.add_textbox(0, 80, 400, 200)
        body.text_frame.text = f"Unique body line {i + 1}."
    prs.save(str(path))


def check(name, fn) -> None:
    try:
        fn()
        results.append((name, "ok"))
        print(f"[ok]   {name}")
    except Exception as exc:  # noqa: BLE001
        results.append((name, "FAIL"))
        print(f"[FAIL] {name}: {exc}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="filecenter_smoke_") as tmp:
        tmpdir = Path(tmp)
        pdf = tmpdir / "sample.pdf"
        txt = tmpdir / "note.txt"
        make_pdf(pdf)
        make_txt(txt)

        def t_rules():
            rules, _warn = fc.load_rules(write_default=False)
            rule = fc.find_rule(rules, "pdf", "md")
            assert rule and rule["engine"] == "pdf_text", rule

        def t_pdf_text():
            out, _w = fc.engine_pdf_text(pdf, tmpdir / "text", {"pages": "all"}, "off")
            body = out.read_text(encoding="utf-8")
            assert body.startswith("---"), "no front matter"
            assert "# Smoke test section 1" in body, "no heading"

        def t_pdf_text_no_layer():
            try:
                fc.engine_pdf_text(tmpdir / "missing.pdf", tmpdir, {}, "off")
            except Exception as exc:
                assert "不存在" in str(exc) or "no such" in str(exc).lower()
                return
            raise AssertionError("should fail for missing file")

        def t_images():
            folder, _w = fc.engine_pdf2images(pdf, tmpdir / "img", {"pages": "2", "dpi": 50}, "off")
            names = sorted(p.name for p in Path(folder).glob("*.png"))
            assert names == ["page_0002.png"], names

        def t_markitdown():
            out, _w = fc.engine_markitdown(txt, tmpdir / "md", {}, "off")
            assert "Hello smoke test" in out.read_text(encoding="utf-8")

        pptx = tmpdir / "deck.pptx"
        make_pptx(pptx)

        def t_pptx_md():
            out, _w = fc.engine_markitdown(pptx, tmpdir / "pptx", {}, "off")
            body = out.read_text(encoding="utf-8")
            assert body.startswith("---"), "no front matter"
            assert "Repeated chapter header" not in body, "repeated header kept"
            assert "<!-- Slide number: 1 -->" in body

        def t_pptx_images():
            try:
                folder, _w = fc.engine_ppt2images(pptx, tmpdir / "pimg", {"dpi": 60}, "off")
            except RuntimeError as exc:
                if "PowerPoint" in str(exc) or "WPS" in str(exc):
                    print("[skip] no PowerPoint/WPS available")
                    return
                raise
            assert len(list(Path(folder).glob("*.png"))) == 4

        check("config: pdf -> pdf_text", t_rules)
        check("engine: pdf_text", t_pdf_text)
        check("engine: pdf_text missing file", t_pdf_text_no_layer)
        check("engine: pdf2images page range", t_images)
        check("engine: markitdown text", t_markitdown)
        check("engine: pptx markdown cleanup", t_pptx_md)
        check("engine: pptx page images", t_pptx_images)

        # ---- v6 新引擎与 pdftools 工具箱测试 ----
        img1 = tmpdir / "pic1.png"
        img2 = tmpdir / "pic2.png"
        Image.new("RGBA", (600, 400), (35, 75, 122, 255)).save(img1)
        Image.new("RGB", (400, 600), (217, 98, 59)).save(img2)

        def t_md2html():
            md_src = tmpdir / "doc.md"
            md_src.write_text("---\nsource: demo\n---\n# 标题\n\n正文与 `code`\n", encoding="utf-8")
            out, _w = fc.engine_md2html(md_src, tmpdir / "html_out", {})
            html_text = out.read_text(encoding="utf-8")
            assert "<h1" in html_text and "标题" in html_text and "#F6F1E9" in html_text

        def t_image_convert():
            out, _w = fc.engine_image_convert(img1, tmpdir / "img_out", {"format": "webp", "quality": 80, "max_edge": 300})
            assert out.suffix == ".webp" and out.is_file()
            with Image.open(out) as im:
                assert max(im.size) == 300

        def t_image2pdf_and_multi():
            out1, _w = fc.engine_image2pdf(img1, tmpdir / "i2p", {"page_mode": "fit"})
            assert out1.is_file()
            out2, _w = pdftools.images_to_pdf([img1, img2], tmpdir / "multi.pdf", page_mode="a4")
            info = pdftools.inspect_pdf(out2)
            assert info.page_count == 2 and info.kind == "纯扫描件", info

        def t_pdf_inspect_merge_split():
            info = pdftools.inspect_pdf(pdf)
            assert info.page_count == 3 and info.bookmark_count == 1, info
            pdf_b = tmpdir / "sample_b.pdf"
            make_pdf(pdf_b, 2)
            merged, _ = pdftools.merge_pdfs([pdf, pdf_b], tmpdir / "merged.pdf", add_bookmarks=True)
            assert pdftools.inspect_pdf(merged).page_count == 5
            ext_p, _ = pdftools.split_pdf_extract(merged, "1,3-4", tmpdir / "extract.pdf")
            assert pdftools.inspect_pdf(ext_p).page_count == 3
            chunk_dir, _ = pdftools.split_pdf_chunks(merged, 2, tmpdir / "chunks")
            assert len(list(chunk_dir.glob("*.pdf"))) == 3

        def t_pdf_compress_rotate_delete():
            # 构建含大图 PDF 测试压缩与抽图
            img_pdf, _ = pdftools.images_to_pdf([img1, img2], tmpdir / "img_src.pdf", page_mode="fit")
            comp, _ = pdftools.compress_pdf(img_pdf, tmpdir / "comp.pdf", level="standard")
            assert comp.is_file() and pdftools.inspect_pdf(comp).page_count == 2
            ext_dir, _ = pdftools.extract_pdf_embedded_images(img_pdf, tmpdir / "extracted_imgs")
            assert len(list(ext_dir.iterdir())) == 2
            rot, _ = pdftools.rotate_pdf(pdf, 90, "1-2", tmpdir / "rot.pdf")
            doc = pymupdf.open(str(rot))
            try:
                assert doc[0].rotation == 90 and doc[1].rotation == 90 and doc[2].rotation == 0
            finally:
                doc.close()
            delp, _ = pdftools.delete_pdf_pages(pdf, "2", tmpdir / "del.pdf")
            assert pdftools.inspect_pdf(delp).page_count == 2

        def t_pdf_encrypt_decrypt():
            enc, _ = pdftools.encrypt_pdf(pdf, "secret123", tmpdir / "enc.pdf")
            assert pdftools.inspect_pdf(enc).kind == "已加密"
            dec, _ = pdftools.decrypt_pdf(enc, "secret123", tmpdir / "dec.pdf")
            assert pdftools.inspect_pdf(dec).page_count == 3

        def t_check_env():
            rows = fc.check_environment()
            assert len(rows) >= 8 and any(name == "PyMuPDF" and ok for name, ok, _ in rows)

        check("engine: md2html", t_md2html)
        check("engine: image_convert webp+resize", t_image_convert)
        check("engine+tool: image2pdf & multi-image A4", t_image2pdf_and_multi)
        check("pdftools: inspect / merge / split", t_pdf_inspect_merge_split)
        check("pdftools: compress / extract_imgs / rotate / delete", t_pdf_compress_rotate_delete)
        check("pdftools: encrypt & decrypt AES-256", t_pdf_encrypt_decrypt)
        check("env: check_environment", t_check_env)

        if fc.mineru_exe({}) is None:
            print("[skip] mineru not installed")
        else:
            def t_mineru():
                out, _w = fc.engine_mineru(pdf, tmpdir / "ocr", {"tier": "flash", "pages": "1"}, "off")
                assert out.is_file() and out.stat().st_size > 100

            def t_batch():
                second = tmpdir / "sample2.pdf"
                make_pdf(second, 1)
                res = fc.convert_batch_mineru(
                    [str(pdf), str(second)], tmpdir / "batch",
                    {"tier": "flash", "pages": "1"}, "off",
                )
                assert all(r[1] for r in res), res

            check("engine: mineru", t_mineru)
            check("engine: mineru batch", t_batch)

    failed = [name for name, state in results if state != "ok"]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
