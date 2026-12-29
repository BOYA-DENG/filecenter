#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pdftools.py —— 文件处理中心 PDF 实用工具箱与智能体检模块。

完全基于本机已安装的 PyMuPDF (pymupdf) 与 Pillow (PIL)，零额外第三方依赖，全程离线运行：
  - inspect_pdf          PDF 智能体检（页数、加密、书签、文字层密度、扫描件判定与推荐引擎）
  - merge_pdfs           合并多份 PDF（支持保留原有书签或按文件名自动建顶层书签）
  - split_pdf_extract    按页码范围提取为单个新 PDF（如 1-10,15）
  - split_pdf_chunks     按固定每 N 页拆分为多份 PDF
  - compress_pdf         PDF 压缩瘦身（轻度无损去重 / 标准 150dpi / 极限 100dpi）
  - images_to_pdf        多张图片合成为单个 PDF（原图适配 / A4 竖排居中）
  - rotate_pdf           旋转指定页或全部页面（90 / 180 / 270 度）
  - delete_pdf_pages     删除指定页码并另存
  - encrypt_pdf          为 PDF 设置 AES-256 打开密码
  - decrypt_pdf          输入密码解除 PDF 加密限制
  - extract_pdf_images   提取 PDF 内嵌图片到指定文件夹
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps


def format_bytes(size: int | float) -> str:
    val = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024 or unit == "GB":
            return f"{val:.2f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.2f} GB"


def parse_page_spec(spec: str, total: int) -> list[int]:
    """解析页码写法（如 1-10,15 或 all），返回去重保序的 1-based 页码列表。"""
    text = str(spec or "").strip().lower().replace("，", ",").replace(" ", "")
    if text in ("", "all", "全部", "全书"):
        return list(range(1, total + 1))

    pages: list[int] = []
    seen: set[int] = set()
    for part in text.split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            step = 1 if a <= b else -1
            for p in range(a, b + step, step):
                if 1 <= p <= total and p not in seen:
                    seen.add(p)
                    pages.append(p)
            continue
        if part.isdigit():
            p = int(part)
            if 1 <= p <= total and p not in seen:
                seen.add(p)
                pages.append(p)
            continue
        raise ValueError(f"页码范围格式有误：{part}（示例：1-10,15,20-25）")

    if not pages:
        raise ValueError(f"页码范围超出文档总页数（共 {total} 页）：{spec}")
    return pages


@dataclass
class PdfInspection:
    path: Path
    size_bytes: int
    page_count: int
    is_encrypted: bool
    bookmark_count: int
    sampled_pages: int
    avg_chars: float
    image_pages_ratio: float
    kind: str  # "文字型" | "图文混合" | "纯扫描件" | "已加密"
    recommendation: str
    short_tag: str


def inspect_pdf(src: str | Path, sample_count: int = 5) -> PdfInspection:
    """抽样检测 PDF 的页数、加密状态、书签与文字层密度，给出转换路线推荐。"""
    path = Path(src).resolve()
    size_bytes = path.stat().st_size if path.is_file() else 0
    doc = pymupdf.open(str(path))
    try:
        if doc.needs_pass:
            return PdfInspection(
                path=path,
                size_bytes=size_bytes,
                page_count=0,
                is_encrypted=True,
                bookmark_count=0,
                sampled_pages=0,
                avg_chars=0.0,
                image_pages_ratio=0.0,
                kind="已加密",
                recommendation="文档已加密，请先在「PDF 工具箱 → 加密与解密」中解密。",
                short_tag="已加密",
            )
        total = doc.page_count
        is_enc = bool(doc.is_encrypted)
        try:
            bookmarks = len(doc.get_toc(simple=True))
        except Exception:
            bookmarks = 0

        if total == 0:
            return PdfInspection(
                path=path,
                size_bytes=size_bytes,
                page_count=0,
                is_encrypted=is_enc,
                bookmark_count=bookmarks,
                sampled_pages=0,
                avg_chars=0.0,
                image_pages_ratio=0.0,
                kind="空文档",
                recommendation="文档没有页面。",
                short_tag="0页",
            )

        # 均匀抽样（避开纯封面，优先覆盖前/中/后）
        if total <= sample_count:
            indices = list(range(total))
        else:
            step = (total - 1) / float(sample_count - 1)
            indices = sorted({int(round(i * step)) for i in range(sample_count)})

        total_chars = 0
        img_heavy_pages = 0
        for idx in indices:
            page = doc[idx]
            txt = page.get_text("text").strip()
            total_chars += len(txt)
            if page.get_images(full=False):
                img_heavy_pages += 1

        n = max(1, len(indices))
        avg_chars = total_chars / n
        img_ratio = img_heavy_pages / n

        if avg_chars < 25:
            kind = "纯扫描件"
            rec = "几乎无文字层，推荐走「Markdown（OCR）」方向（建议先用页码范围试跑几页）。"
        elif avg_chars >= 120 and img_ratio < 0.7:
            kind = "文字型"
            rec = "文字层完整，推荐直接走「Markdown」快速提取；若含密集数学公式可按页走 OCR。"
        else:
            kind = "图文混合"
            rec = "包含较多图片或稀疏文字，正文可先试「Markdown」，公式/图表密集页改走「Markdown（OCR）」。"

        short_tag = f"{total}页·{kind}"
        return PdfInspection(
            path=path,
            size_bytes=size_bytes,
            page_count=total,
            is_encrypted=is_enc,
            bookmark_count=bookmarks,
            sampled_pages=n,
            avg_chars=avg_chars,
            image_pages_ratio=img_ratio,
            kind=kind,
            recommendation=rec,
            short_tag=short_tag,
        )
    finally:
        doc.close()


def merge_pdfs(
    inputs: list[str | Path],
    out_pdf: str | Path,
    add_bookmarks: bool = True,
) -> tuple[Path, str]:
    """合并多份 PDF，按输入顺序拼接，可选按源文件名自动生成书签目录。"""
    if len(inputs) < 2:
        raise ValueError("合并 PDF 至少需要 2 个 PDF 文件。")
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    merged = pymupdf.open()
    toc: list[list] = []
    total_pages = 0
    try:
        for raw in inputs:
            p = Path(raw).resolve()
            if not p.is_file():
                raise FileNotFoundError(f"文件不存在：{p}")
            src = pymupdf.open(str(p))
            try:
                if src.needs_pass:
                    raise RuntimeError(f"文件已加密，请先解密再合并：{p.name}")
                start_page = total_pages + 1
                merged.insert_pdf(src)
                if add_bookmarks:
                    toc.append([1, p.stem, start_page])
                    try:
                        for lvl, title, pg in src.get_toc(simple=True):
                            toc.append([min(lvl + 1, 6), title, start_page + max(0, int(pg) - 1)])
                    except Exception:
                        pass
                total_pages += src.page_count
            finally:
                src.close()

        if add_bookmarks and toc:
            try:
                merged.set_toc(toc)
            except Exception:
                pass
        merged.save(str(out_path), garbage=3, deflate=True)
    finally:
        merged.close()

    return out_path, f"已合并 {len(inputs)} 份文件，共 {total_pages} 页（{format_bytes(out_path.stat().st_size)}）"


def split_pdf_extract(
    src: str | Path,
    pages_spec: str,
    out_pdf: str | Path,
) -> tuple[Path, str]:
    """按页码范围提取页面为一份新 PDF。"""
    src_path = Path(src).resolve()
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    try:
        if doc.needs_pass:
            raise RuntimeError("文档已加密，请先解密后再提取页面。")
        wanted = parse_page_spec(pages_spec, doc.page_count)
        out = pymupdf.open()
        try:
            for pno in wanted:
                out.insert_pdf(doc, from_page=pno - 1, to_page=pno - 1)
            out.save(str(out_path), garbage=3, deflate=True)
        finally:
            out.close()
    finally:
        doc.close()

    return out_path, f"已提取 {len(wanted)} 页（{format_bytes(out_path.stat().st_size)}）"


def split_pdf_chunks(
    src: str | Path,
    chunk_size: int,
    out_dir: str | Path,
) -> tuple[Path, str]:
    """按每 chunk_size 页拆分为多个 PDF 文件，存放到 out_dir。"""
    if chunk_size < 1:
        raise ValueError("每份页数必须大于等于 1。")
    src_path = Path(src).resolve()
    folder = Path(out_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    created = 0
    try:
        if doc.needs_pass:
            raise RuntimeError("文档已加密，请先解密后再拆分。")
        total = doc.page_count
        for start in range(0, total, chunk_size):
            end = min(total - 1, start + chunk_size - 1)
            part = pymupdf.open()
            try:
                part.insert_pdf(doc, from_page=start, to_page=end)
                part_path = folder / f"{src_path.stem}_p{start + 1:04d}-{end + 1:04d}.pdf"
                part.save(str(part_path), garbage=3, deflate=True)
                created += 1
            finally:
                part.close()
    finally:
        doc.close()

    return folder, f"共拆分为 {created} 份 PDF（每份最多 {chunk_size} 页）"


def compress_pdf(
    src: str | Path,
    out_pdf: str | Path,
    level: str = "standard",
) -> tuple[Path, str]:
    """压缩 PDF 体积。

    level:
      - light    : 无损结构清理与流压缩（garbage=4, deflate=True）
      - standard : 清理 + 嵌入大图按 <=1600px 边界 / JPEG q=78 重压缩
      - strong   : 清理 + 嵌入大图按 <=1100px 边界 / JPEG q=60 强压缩
    """
    src_path = Path(src).resolve()
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    before = src_path.stat().st_size

    presets = {
        "light": (0, 0),
        "standard": (1600, 78),
        "strong": (1100, 60),
    }
    max_edge, quality = presets.get(level, presets["standard"])

    doc = pymupdf.open(str(src_path))
    recompressed = 0
    try:
        if doc.needs_pass:
            raise RuntimeError("文档已加密，请先解密后再压缩。")
        if max_edge > 0:
            seen_xrefs: set[int] = set()
            for page in doc:
                for img_info in page.get_images(full=True):
                    xref = img_info[0]
                    if xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)
                    try:
                        base = doc.extract_image(xref)
                        raw_bytes = base.get("image")
                        if not raw_bytes or len(raw_bytes) < 24 * 1024:
                            continue
                        pil = Image.open(io.BytesIO(raw_bytes))
                        # 跳过带透明通道的图标/印章，避免黑底
                        if pil.mode in ("RGBA", "LA") or ("transparency" in pil.info):
                            continue
                        if pil.mode != "RGB":
                            pil = pil.convert("RGB")
                        w, h = pil.size
                        longest = max(w, h)
                        if longest > max_edge:
                            scale = max_edge / float(longest)
                            pil = pil.resize(
                                (max(1, int(w * scale)), max(1, int(h * scale))),
                                Image.Resampling.LANCZOS,
                            )
                        buf = io.BytesIO()
                        pil.save(buf, format="JPEG", quality=quality, optimize=True)
                        new_bytes = buf.getvalue()
                        if len(new_bytes) < len(raw_bytes) * 0.92:
                            page.replace_image(xref, stream=new_bytes)
                            recompressed += 1
                    except Exception:
                        continue

        doc.save(
            str(out_path),
            garbage=4,
            deflate=True,
            clean=True,
        )
    finally:
        doc.close()

    after = out_path.stat().st_size
    saved_pct = ((before - after) / before * 100.0) if before > 0 else 0.0
    if after >= before:
        note = f"{format_bytes(before)} → {format_bytes(after)}（原文件已接近最优，重压缩大图 {recompressed} 张）"
    else:
        note = f"{format_bytes(before)} → {format_bytes(after)}（瘦身 {saved_pct:.1f}%，优化大图 {recompressed} 张）"
    return out_path, note


def images_to_pdf(
    inputs: list[str | Path],
    out_pdf: str | Path,
    page_mode: str = "fit",
) -> tuple[Path, str]:
    """将一张或多张图片合成为单个 PDF。

    page_mode:
      - fit : 每页按图片自身尺寸与比例生成
      - a4  : 统一 A4 页面（自动按图片横竖方向选择 A4 竖/横），留白 18pt 居中贴合
    """
    if not inputs:
        raise ValueError("请至少选择 1 张图片。")
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open()
    count = 0
    try:
        for raw in inputs:
            p = Path(raw).resolve()
            if not p.is_file():
                raise FileNotFoundError(f"图片不存在：{p}")
            with Image.open(p) as im:
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    rgba = im.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                elif im.mode != "RGB":
                    im = im.convert("RGB")
                w_px, h_px = im.size
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=92, optimize=True)
                img_bytes = buf.getvalue()

            if page_mode == "a4":
                # A4: 595 x 842 pt
                pw, ph = (842.0, 595.0) if w_px > h_px else (595.0, 842.0)
                margin = 18.0
                avail_w, avail_h = pw - 2 * margin, ph - 2 * margin
                scale = min(avail_w / w_px, avail_h / h_px)
                rw, rh = w_px * scale, h_px * scale
                x0 = (pw - rw) / 2.0
                y0 = (ph - rh) / 2.0
                page = doc.new_page(width=pw, height=ph)
                page.insert_image(pymupdf.Rect(x0, y0, x0 + rw, y0 + rh), stream=img_bytes)
            else:
                # 72 dpi point sizing capped cleanly for normal viewing (assume 150 dpi if huge)
                dpi = 150.0 if max(w_px, h_px) > 1200 else 96.0
                pw, ph = w_px * 72.0 / dpi, h_px * 72.0 / dpi
                page = doc.new_page(width=pw, height=ph)
                page.insert_image(pymupdf.Rect(0, 0, pw, ph), stream=img_bytes)
            count += 1

        doc.save(str(out_path), deflate=True)
    finally:
        doc.close()

    return out_path, f"已合成 {count} 张图片（{format_bytes(out_path.stat().st_size)}）"


def rotate_pdf(
    src: str | Path,
    angle: int,
    pages_spec: str,
    out_pdf: str | Path,
) -> tuple[Path, str]:
    """旋转指定页或全部页面（angle 需为 90 的倍数）。"""
    if angle % 90 != 0:
        raise ValueError("旋转角度必须是 90 的倍数（90 / 180 / 270）。")
    src_path = Path(src).resolve()
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    try:
        if doc.needs_pass:
            raise RuntimeError("文档已加密，请先解密后再旋转页面。")
        wanted = parse_page_spec(pages_spec, doc.page_count)
        for pno in wanted:
            page = doc[pno - 1]
            page.set_rotation((page.rotation + angle) % 360)
        doc.save(str(out_path), garbage=3, deflate=True)
    finally:
        doc.close()

    return out_path, f"已旋转 {len(wanted)} 页（顺时针 {angle % 360}°）"


def delete_pdf_pages(
    src: str | Path,
    pages_spec: str,
    out_pdf: str | Path,
) -> tuple[Path, str]:
    """删除指定页码并另存为新 PDF。"""
    src_path = Path(src).resolve()
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    try:
        if doc.needs_pass:
            raise RuntimeError("文档已加密，请先解密后再删页。")
        total = doc.page_count
        to_delete = set(parse_page_spec(pages_spec, total))
        if len(to_delete) >= total:
            raise ValueError("不能删除全部页面，至少需要保留 1 页。")
        keep_zero_based = [i for i in range(total) if (i + 1) not in to_delete]
        doc.select(keep_zero_based)
        doc.save(str(out_path), garbage=3, deflate=True)
    finally:
        doc.close()

    return out_path, f"已删除 {len(to_delete)} 页，保留 {len(keep_zero_based)} 页"


def encrypt_pdf(
    src: str | Path,
    password: str,
    out_pdf: str | Path,
    owner_password: str | None = None,
) -> tuple[Path, str]:
    """使用 AES-256 为 PDF 添加打开密码。"""
    if not password:
        raise ValueError("请先输入要设置的密码。")
    src_path = Path(src).resolve()
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    try:
        if doc.needs_pass:
            raise RuntimeError("原文档已加密，请先解密再重新设密码。")
        perm = int(
            pymupdf.PDF_PERM_ACCESSIBILITY
            | pymupdf.PDF_PERM_PRINT
            | pymupdf.PDF_PERM_COPY
        )
        doc.save(
            str(out_path),
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=password,
            owner_pw=owner_password or password,
            permissions=perm,
            garbage=3,
            deflate=True,
        )
    finally:
        doc.close()

    return out_path, "已使用 AES-256 加密保存"


def decrypt_pdf(
    src: str | Path,
    password: str,
    out_pdf: str | Path,
) -> tuple[Path, str]:
    """输入打开密码（或移除权限限制），另存为无加密 PDF。"""
    src_path = Path(src).resolve()
    out_path = Path(out_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    try:
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                raise RuntimeError("密码不正确，无法解密该 PDF。")
        doc.save(str(out_path), encryption=pymupdf.PDF_ENCRYPT_NONE, garbage=3, deflate=True)
    finally:
        doc.close()

    return out_path, "已解除加密并另存为开放 PDF"


def extract_pdf_embedded_images(
    src: str | Path,
    out_dir: str | Path,
) -> tuple[Path, str]:
    """提取 PDF 中全部内嵌图片（去重 xref），保存到 out_dir。"""
    src_path = Path(src).resolve()
    folder = Path(out_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(src_path))
    saved = 0
    try:
        if doc.needs_pass:
            raise RuntimeError("文档已加密，请先解密后再提取图片。")
        seen: set[int] = set()
        for page_idx in range(doc.page_count):
            for info in doc[page_idx].get_images(full=True):
                xref = info[0]
                if xref in seen:
                    continue
                seen.add(xref)
                try:
                    base = doc.extract_image(xref)
                    data = base.get("image")
                    ext = str(base.get("ext") or "png").lower()
                    if not data:
                        continue
                    saved += 1
                    out_file = folder / f"{src_path.stem}_p{page_idx + 1:03d}_img{saved:03d}.{ext}"
                    out_file.write_bytes(data)
                except Exception:
                    continue
    finally:
        doc.close()

    if saved == 0:
        raise RuntimeError("该 PDF 中未检测到可提取的内嵌图片（若是矢量图可改用「PDF → 页面图片」）。")
    return folder, f"共提取 {saved} 张内嵌图片"
