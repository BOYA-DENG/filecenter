#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件处理中心 —— 本地文档转换工具（命令行入口）。

按"输入类型 -> 输出类型"的转换矩阵工作。矩阵放在程序旁边的 conversions.json，
首次运行自动生成一份默认配置，之后改配置就能增删转换方向。

默认矩阵：
    PDF        -> Markdown（MarkItDown）      PDF  -> DjVu（pdf2djvu）
    PDF        -> 页面图片（pypdfium2，每页一张 PNG/JPG）
    DjVu       -> PDF（DjVuLibre ddjvu）       DjVu -> Markdown（读文件自带文字层）
    Word       -> PDF（调用本机装的 Word / WPS）
    Word / PPT / Excel / CSV / 网页 / EPUB / 图片 / 文本 / 邮件 / ipynb / zip -> Markdown

图片处理（--images，仅输出 Markdown 时有效）：
    off     不提取图片，只保留文字
    assets  提取图片保存到 .md 旁边的 assets/ 文件夹，用相对链接引用（推荐，省 token）
    base64  把图片以 base64 内嵌进 .md（单个文件，但体积大）

用法：
    python filecenter.py 报告.pdf                 # 不指定输出时用该类型的第一个转换方向
    python filecenter.py 报告.pdf --to djvu
    python filecenter.py 扫描书.djvu --to pdf
    python filecenter.py 报告.pdf -o 输出目录
    python filecenter.py 报告.pptx --images base64
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from markitdown import MarkItDown


APP_VERSION = "Filecenter v0.1"
APP_NAME = "文件处理中心"
CONFIG_NAME = "conversions.json"
# 配置结构版本：升级程序时，旧配置会自动补上新增的转换方向
CONFIG_VERSION = 6

# 输入类型：界面和处理逻辑都用这个键，扩展名只负责映射到键
TYPE_LABELS = {
    "pdf": "PDF",
    "djvu": "DjVu",
    "word": "Word",
    "ppt": "PowerPoint",
    "excel": "Excel",
    "csv": "CSV",
    "markdown": "Markdown",
    "html": "网页",
    "epub": "EPUB 电子书",
    "image": "图片",
    "text": "文本 / JSON",
    "msg": "Outlook 邮件",
    "ipynb": "Jupyter Notebook",
    "zip": "压缩包",
}

EXT_TO_TYPE = {
    ".pdf": "pdf",
    ".djvu": "djvu",
    ".djv": "djvu",
    ".docx": "word",
    ".doc": "word",
    ".pptx": "ppt",
    ".ppt": "ppt",
    ".xlsx": "excel",
    ".xls": "excel",
    ".csv": "csv",
    ".md": "markdown",
    ".markdown": "markdown",
    ".html": "html",
    ".htm": "html",
    ".epub": "epub",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".webp": "image",
    ".bmp": "image",
    ".tif": "image",
    ".tiff": "image",
    ".gif": "image",
    ".txt": "text",
    ".text": "text",
    ".json": "text",
    ".jsonl": "text",
    ".msg": "msg",
    ".ipynb": "ipynb",
    ".zip": "zip",
}

SUPPORTED_EXTENSIONS = set(EXT_TO_TYPE)

# 输出类型
OUTPUT_LABELS = {
    "md": "Markdown",
    "md_ocr": "Markdown（OCR）",
    "pdf": "PDF",
    "djvu": "DjVu",
    "images": "页面图片",
    "html": "网页 HTML",
    "img_convert": "图片转换 / 压缩",
}

# MarkItDown 能读的输入类型
MARKITDOWN_TYPES = (
    "word",
    "ppt",
    "excel",
    "csv",
    "html",
    "epub",
    "image",
    "text",
    "msg",
    "ipynb",
    "zip",
)

# DjVuLibre 命令行工具的查找顺序：打包进 exe 的副本 -> exe 同目录 -> PATH -> 默认安装目录
DJVU_TOOL_NAMES = ("ddjvu", "djvutxt")
DJVU_FALLBACK_DIRS = (
    Path(r"C:\Program Files (x86)\DjVuLibre"),
    Path(r"C:\Program Files\DjVuLibre"),
)

# pdf2djvu 打包在子目录里（保留 share/poppler 等数据文件）
PDF2DJVU_SUBDIR = "pdf2djvu"

DATA_URI_RE = re.compile(
    r"!\[([^\]]*)\]\(data:image/([a-zA-Z0-9.+-]+);base64,([^)]+)\)"
)
MIME_EXT = {
    "png": ".png",
    "jpeg": ".jpg",
    "jpg": ".jpg",
    "gif": ".gif",
    "webp": ".webp",
    "svg+xml": ".svg",
    "tiff": ".tiff",
    "bmp": ".bmp",
}


def default_rules() -> list[dict]:
    """默认转换矩阵。"""
    rules: list[dict] = [
        {"from": "pdf", "to": "md", "engine": "pdf_text"},
        {"from": "pdf", "to": "md_ocr", "engine": "mineru", "options": {"tier": "basic", "pages": "1-10"}},
        {"from": "pdf", "to": "djvu", "engine": "pdf2djvu", "options": {"dpi": 300}},
        {"from": "pdf", "to": "images", "engine": "pdf2images", "options": {"dpi": 150, "format": "png"}},
        {"from": "djvu", "to": "pdf", "engine": "ddjvu"},
        {"from": "djvu", "to": "md", "engine": "djvutxt"},
    ]
    for type_key in MARKITDOWN_TYPES:
        rules.append({"from": type_key, "to": "md", "engine": "markitdown"})
    # Word 额外支持转 PDF（调用本机 Office / WPS），默认方向仍是 Markdown
    rules.append({"from": "word", "to": "pdf", "engine": "word2pdf"})
    # PPT 额外支持导出 PDF 与页面图片（PowerPoint / WPS COM）
    rules.append({"from": "ppt", "to": "pdf", "engine": "ppt2pdf"})
    rules.append({"from": "ppt", "to": "images", "engine": "ppt2images", "options": {"dpi": 150, "format": "png"}})
    # 图片支持直接转 PDF 与格式互转/压缩
    rules.append({"from": "image", "to": "pdf", "engine": "image2pdf", "options": {"page_mode": "fit"}})
    rules.append({"from": "image", "to": "img_convert", "engine": "image_convert", "options": {"format": "jpg", "quality": 85, "max_edge": 0}})
    # Markdown 支持导出带书斋排版的独立网页 HTML
    rules.append({"from": "markdown", "to": "html", "engine": "md2html"})
    return rules


# ---------------------------------------------------------------- 配置


def program_dir() -> Path:
    """配置文件和外部工具所在目录：打包运行时是 exe 所在目录，源码运行时是脚本目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).parent


def bundle_dir() -> Path | None:
    """PyInstaller 解包目录（onefile 运行时才有）。"""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else None


def config_path() -> Path:
    if os.environ.get("FILECENTER_CLASSIC")=="1":
        return Path(__file__).resolve().parent / "dist" / CONFIG_NAME
    return program_dir() / CONFIG_NAME


def _validate_rules(raw: object) -> tuple[list[dict], list[str]]:
    """过滤掉配置里不认识或写错的规则，返回 (规则, 问题说明)。"""
    rules: list[dict] = []
    problems: list[str] = []
    if not isinstance(raw, list):
        return [], ["配置里的 conversions 不是列表，已改用默认配置"]

    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            problems.append(f"第 {index} 条不是对象，已跳过")
            continue
        src_type = item.get("from")
        target = item.get("to")
        engine = item.get("engine")
        if src_type not in TYPE_LABELS:
            problems.append(f"第 {index} 条的 from=\"{src_type}\" 不是已知输入类型，已跳过")
            continue
        if target not in OUTPUT_LABELS:
            problems.append(f"第 {index} 条的 to=\"{target}\" 不是已知输出类型，已跳过")
            continue
        if engine not in ENGINES:
            problems.append(f"第 {index} 条的 engine=\"{engine}\" 没有对应实现，已跳过")
            continue
        rule = {
            "from": src_type,
            "to": target,
            "engine": engine,
            "options": item.get("options") if isinstance(item.get("options"), dict) else {},
        }
        if isinstance(item.get("label"), str) and item["label"]:
            rule["label"] = item["label"]
        rules.append(rule)
    return rules, problems


def _migrate_rules(rules: list[dict], version: int | None) -> list[dict]:
    """旧配置升级：v4 起 PDF -> Markdown 默认改用文字层引擎。"""
    if version is None or version < 4:
        for rule in rules:
            if (
                rule.get("from") == "pdf"
                and rule.get("to") == "md"
                and rule.get("engine") == "markitdown"
            ):
                rule["engine"] = "pdf_text"
    return rules


def load_rules(write_default: bool = True) -> tuple[list[dict], str]:
    """读取转换矩阵，返回 (规则, 警告信息)。文件不存在时写一份默认配置。"""
    path = config_path()
    if not path.is_file():
        if write_default:
            try:
                save_rules(default_rules(), path)
            except OSError as exc:  # noqa: BLE001 —— 写不了配置不影响使用
                return default_rules(), f"无法写入 {CONFIG_NAME}：{exc}"
        return default_rules(), ""

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return default_rules(), f"{CONFIG_NAME} 读取失败（{exc}），本次使用默认配置"

    version = data.get("_版本") if isinstance(data, dict) else None
    rules, problems = _validate_rules(data.get("conversions") if isinstance(data, dict) else data)
    if not rules:
        problems.append("配置里没有可用的转换规则，已改用默认配置")
        return default_rules(), "；".join(problems)

    rules = _migrate_rules(rules, version)
    if version != CONFIG_VERSION:
        rules, added = _merge_new_defaults(rules)
        try:
            save_rules(rules, path)
            problems.append(f"配置已升级到版本 {CONFIG_VERSION}，补进 {added} 条新增方向")
        except OSError as exc:  # noqa: BLE001
            problems.append(f"配置升级失败（{exc}），新增方向本次仍可用")
    return rules, "；".join(p for p in problems if p)


def _merge_new_defaults(rules: list[dict]) -> tuple[list[dict], int]:
    """把默认矩阵里用户配置还没有的方向补进去（同 from+to 视为同一条）。"""
    known = {(rule["from"], rule["to"]) for rule in rules}
    added = [
        rule for rule in default_rules() if (rule["from"], rule["to"]) not in known
    ]
    return rules + added, len(added)


def save_rules(rules: list[dict], path: Path | None = None) -> Path:
    """把转换矩阵写到配置文件（带注释说明，方便手动编辑）。"""
    target = path or config_path()
    payload = {
        "_版本": CONFIG_VERSION,
        "_说明": [
            "转换矩阵：from=输入类型，to=输出类型，engine=内置转换实现，options=该实现的参数。",
            f"可用输入类型：{', '.join(TYPE_LABELS)}",
            f"可用输出类型：{', '.join(OUTPUT_LABELS)}",
            f"可用 engine：{', '.join(ENGINES)}",
            "改完保存即可生效，重新打开程序时读取。",
        ],
        "conversions": rules,
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return target


# ---------------------------------------------------------------- 类型与矩阵查询


def type_of(path: str | Path) -> str | None:
    return EXT_TO_TYPE.get(Path(path).suffix.lower())


def outputs_for(type_key: str | None, rules: list[dict]) -> list[str]:
    """某个输入类型可选的输出类型（按配置顺序）。"""
    if type_key is None:
        return list(OUTPUT_LABELS)
    seen: list[str] = []
    for rule in rules:
        if rule["from"] == type_key and rule["to"] not in seen:
            seen.append(rule["to"])
    return seen


def common_outputs(type_keys: list[str], rules: list[dict]) -> list[str]:
    """多个类型都能用的输出类型（交集）。"""
    if not type_keys:
        return list(OUTPUT_LABELS)
    options: list[str] | None = None
    for type_key in type_keys:
        current = set(outputs_for(type_key, rules))
        options = current if options is None else (options & current)
    return [key for key in OUTPUT_LABELS if options and key in options]


def find_rule(rules: list[dict], type_key: str | None, target: str) -> dict | None:
    for rule in rules:
        if rule["from"] == type_key and rule["to"] == target:
            return rule
    return None


def default_output(type_key: str | None, rules: list[dict]) -> str | None:
    options = outputs_for(type_key, rules)
    return options[0] if options else None


# ---------------------------------------------------------------- 外部工具定位


def _find_in_dirs(name: str, dirs: list[Path]) -> Path | None:
    for directory in dirs:
        candidate = directory / f"{name}.exe"
        if candidate.is_file():
            return candidate
    return None


_DJVU_TOOLS: dict[str, Path | None] | None = None


def djvu_tool(name: str) -> Path | None:
    """定位 DjVuLibre 的命令行工具，找不到返回 None。"""
    global _DJVU_TOOLS
    if _DJVU_TOOLS is None:
        dirs: list[Path] = []
        bundle = bundle_dir()
        if bundle:
            dirs.append(bundle)
        dirs.append(program_dir())
        found: dict[str, Path | None] = {}
        for tool in DJVU_TOOL_NAMES:
            path = _find_in_dirs(tool, dirs)
            if path is None:
                which = shutil.which(tool) or shutil.which(f"{tool}.exe")
                path = Path(which) if which else _find_in_dirs(tool, list(DJVU_FALLBACK_DIRS))
            found[tool] = path
        _DJVU_TOOLS = found
    return _DJVU_TOOLS.get(name)


def pdf2djvu_exe() -> Path | None:
    """定位 pdf2djvu，优先用随程序打包的副本。"""
    dirs: list[Path] = []
    bundle = bundle_dir()
    if bundle:
        dirs.append(bundle / PDF2DJVU_SUBDIR)
    dirs.append(program_dir() / "vendor" / PDF2DJVU_SUBDIR)
    dirs.append(program_dir())
    path = _find_in_dirs("pdf2djvu", dirs)
    if path is not None:
        return path
    which = shutil.which("pdf2djvu") or shutil.which("pdf2djvu.exe")
    return Path(which) if which else None


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


# ---------------------------------------------------------------- 通用工具：页码、文字层、front-matter


def _parse_page_spec(spec: str, total: int | None = None) -> list[int] | None:
    """把 1-10,15 或 all 解析成页码列表；写法不对返回 None。"""
    text = str(spec or "").strip().lower().replace("，", ",")
    if text in ("", "all", "全书"):
        if total:
            return list(range(1, total + 1))
        return None
    pages: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            pages.extend(range(a, b + 1))
            continue
        if part.isdigit():
            pages.append(int(part))
            continue
        return None
    return sorted(set(pages))


def _pdf_page_count(src_path: Path) -> int | None:
    try:
        import pypdfium2 as pdfium
    except Exception:  # noqa: BLE001
        return None
    try:
        pdf = pdfium.PdfDocument(str(src_path))
        try:
            return len(pdf)
        finally:
            pdf.close()
    except Exception:  # noqa: BLE001
        return None


def _pdf_text_chars(src_path: Path, sample: int = 3) -> int:
    """抽样几页看文字层有多少字符；-1 表示无法判断。"""
    try:
        import pymupdf
    except Exception:  # noqa: BLE001
        return -1
    try:
        doc = pymupdf.open(str(src_path))
        try:
            total = 0
            for index in range(min(sample, doc.page_count)):
                total += len(doc[index].get_text().strip())
            return total
        finally:
            doc.close()
    except Exception:  # noqa: BLE001
        return -1


def _front_matter(src_path: Path, pages: str, engine_name: str, formulas: str) -> str:
    from datetime import date

    return "\n".join(
        [
            "---",
            f"source: {json.dumps(src_path.name, ensure_ascii=False)}",
            f"pages: {pages}",
            f"engine: {engine_name}",
            f"formulas: {formulas}",
            f"converted: {date.today().isoformat()}",
            "---",
            "",
        ]
    )


def _norm_heading(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.lower())


def _pdf_bookmarks(doc) -> dict[int, list[tuple[int, str]]]:
    starts: dict[int, list[tuple[int, str]]] = {}
    try:
        toc = doc.get_toc(simple=True)
    except Exception:  # noqa: BLE001
        return starts
    for level, title, page in toc:
        starts.setdefault(int(page), []).append((int(level), str(title).strip()))
    return starts


# ---------------------------------------------------------------- PDF -> Markdown（文字层）


def engine_pdf_text(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """PDF -> Markdown：读文字层，用 PDF 书签建标题，修连字符、去页码。"""
    try:
        import pymupdf
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"缺少 PyMuPDF，无法按文字层解析：{exc}") from exc

    if not src_path.is_file():
        raise FileNotFoundError(f"文件不存在: {src_path}")
    chars = _pdf_text_chars(src_path)
    if 0 <= chars < 40:
        raise RuntimeError("这个 PDF 没有文字层（扫描件），请改用「Markdown（OCR）」方向")

    doc = pymupdf.open(str(src_path))
    try:
        total = doc.page_count
        pages_opt = str(options.get("pages") or "all").strip()
        wanted = _parse_page_spec(pages_opt, total)
        if wanted is None:
            raise RuntimeError(f"页码范围写法不对：{pages_opt}")
        wanted = [p for p in wanted if 1 <= p <= total]
        if not wanted:
            raise RuntimeError(f"页码范围超出文档（共 {total} 页）：{pages_opt}")
        starts = _pdf_bookmarks(doc)
        title_keys = [
            _norm_heading(title)
            for titles in starts.values()
            for _level, title in titles
            if _norm_heading(title)
        ]
        chunks: list[str] = []
        for pno in wanted:
            page = doc[pno - 1]
            texts: list[tuple[float, str]] = []
            for block in page.get_text("blocks"):
                if block[6] != 0:
                    continue
                raw = block[4].strip()
                if not raw or re.fullmatch(r"[0-9ivxlcdm]{1,6}", raw):
                    continue
                if len(raw) < 110 and any(ch.isdigit() for ch in raw):
                    key = _norm_heading(raw)
                    if any(tk in key for tk in title_keys):
                        continue  # 页眉：页码 + 章节名
                texts.append((block[1], raw))
            if (
                texts
                and len(texts[0][1]) < 110
                and re.match(r"^\d{1,3}\s+\d{1,2}\s+[A-Z]", texts[0][1])
            ):
                texts = texts[1:]
            used: set[int] = set()
            for level, title in starts.get(pno, []):
                key = _norm_heading(title)
                for idx, (_y, raw) in enumerate(texts):
                    first = raw.splitlines()[0].strip()
                    if key and _norm_heading(first) == key:
                        used.add(idx)
                        break
                prefix = "#" if level <= 1 else "##"
                chunks.append(f"\n{prefix} {title}\n")
            for idx, (_y, raw) in enumerate(texts):
                if idx in used:
                    continue
                raw = re.sub(r"-\n(?=[a-z])", "", raw)
                raw = re.sub(r"\s*\n\s*", " ", raw)
                raw = re.sub(r"[ \t]{2,}", " ", raw).strip()
                if raw:
                    chunks.append(raw + "\n")
    finally:
        doc.close()

    body = "\n".join(chunks).strip()
    out_md = _out_path(src_path, out_dir, ".md")
    counter = _ImageCounter(src_path.stem, out_md.parent / "assets")
    warnings: list[str] = []
    if images != "off":
        section, warn = _extract_pdf_images(src_path, out_md, images, counter)
        if section:
            body = body.rstrip() + "\n" + section
        if warn:
            warnings.append(warn)

    label = "全部" if pages_opt.lower() in ("", "all") else pages_opt
    header = _front_matter(src_path, label, "pdf_text (PyMuPDF)", "文字层，公式为 Unicode")
    out_md.write_text(header + body + "\n", encoding="utf-8")
    return out_md, "；".join(warnings)


# ---------------------------------------------------------------- Markdown 转换（MarkItDown）


_MARKITDOWN: MarkItDown | None = None


def markitdown_instance() -> MarkItDown:
    global _MARKITDOWN
    if _MARKITDOWN is None:
        _MARKITDOWN = MarkItDown()
    return _MARKITDOWN

class _ImageCounter:
    """给同一份文档里的图片统一编号，并避开 assets 里已有的文件。"""

    def __init__(self, prefix: str, assets_dir: Path | None = None) -> None:
        self.prefix = prefix
        self.assets_dir = assets_dir
        self.n = 1

    def next_name(self, ext: str) -> str:
        while True:
            name = f"{self.prefix}_img_{self.n:03d}{ext}"
            self.n += 1
            if self.assets_dir is None or not (self.assets_dir / name).exists():
                return name



def _replace_data_uris_with_files(md_text: str, out_path: Path, counter: _ImageCounter) -> str:
    """把 Markdown 里的 base64 图片数据落盘到 assets/，并换成相对链接。"""
    assets_dir = out_path.parent / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    def repl(match: re.Match[str]) -> str:
        alt, mime, b64 = match.group(1), match.group(2).lower(), match.group(3)
        try:
            data = base64.b64decode(b64)
        except Exception:  # noqa: BLE001 —— 解码失败就保留原样
            return match.group(0)
        ext = MIME_EXT.get(mime, ".png")
        name = counter.next_name(ext)
        (assets_dir / name).write_bytes(data)
        return f"![{alt}](assets/{name})"

    return DATA_URI_RE.sub(repl, md_text)


def _extract_pdf_images(
    src_path: Path,
    out_path: Path,
    mode: str,
    counter: _ImageCounter,
) -> tuple[str, str]:
    """从 PDF 提取内嵌图片，mode=assets 存文件，mode=base64 内嵌。

    返回 (markdown 片段, 警告信息)。markitdown 自带的 PDF 转换器只出文字，
    图片要额外用 pypdfium2 提取。
    """
    try:
        import pypdfium2 as pdfium
    except Exception as exc:  # noqa: BLE001
        return "", f"PDF 图片提取不可用：{exc}"

    assets_dir = out_path.parent / "assets"
    chunks: list[str] = []
    warnings: list[str] = []

    try:
        pdf = pdfium.PdfDocument(str(src_path))
        try:
            for page_idx in range(len(pdf)):
                page = pdf[page_idx]
                for obj in page.get_objects():
                    if not isinstance(obj, pdfium.PdfImage):
                        continue
                    try:
                        pil = obj.get_bitmap().to_pil()
                    except Exception:  # noqa: BLE001
                        continue
                    if mode == "base64":
                        import io

                        buf = io.BytesIO()
                        pil.save(buf, format="PNG")
                        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
                        chunks.append(
                            f"![PDF 第 {page_idx + 1} 页图片](data:image/png;base64,{b64})"
                        )
                    else:  # assets
                        assets_dir.mkdir(parents=True, exist_ok=True)
                        name = counter.next_name(".png")
                        pil.save(assets_dir / name)
                        chunks.append(f"![PDF 第 {page_idx + 1} 页图片](assets/{name})")
        finally:
            pdf.close()
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"PDF 图片提取失败：{exc}")

    if not chunks:
        return "", "\n".join(warnings)
    section = "\n\n## 提取的图片\n\n" + "\n\n".join(chunks)
    return section, "\n".join(warnings)


def _out_path(src_path: Path, out_dir: str | Path | None, extension: str) -> Path:
    if out_dir:
        base_dir = Path(out_dir).resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        return base_dir / f"{src_path.stem}{extension}"
    return src_path.with_suffix(extension)


SLIDE_MARK_RE = re.compile(r"<!-- Slide number: (\d+) -->")


def _clean_pptx_markdown(text: str) -> str:
    """去掉每页重复的页眉、章节名、页脚，保留标题、正文、表格、图片和备注。"""
    parts = SLIDE_MARK_RE.split(text)
    if len(parts) < 3:
        return text
    slides: list[list[str]] = []
    for index in range(1, len(parts), 2):
        slides.append([parts[index], parts[index + 1]])
    total = len(slides)
    if total < 3:
        return text

    counts: dict[str, int] = {}
    for _num, body in slides:
        in_notes = False
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("### Notes"):
                in_notes = True
                continue
            if in_notes or not stripped:
                continue
            if stripped.startswith(("#", "|", "![", "<!--")):
                continue
            if len(stripped) > 80:
                continue
            counts[stripped] = counts.get(stripped, 0) + 1

    threshold = max(3, int(total * 0.6))
    repeated = {line for line, count in counts.items() if count >= threshold}
    if not repeated:
        return text

    output = [parts[0]]
    for num, body in slides:
        kept = []
        in_notes = False
        for line in body.splitlines():
            if line.strip().startswith("### Notes"):
                in_notes = True
            if not in_notes and line.strip() in repeated:
                continue
            kept.append(line)
        output.append(f"<!-- Slide number: {num} -->\n")
        output.append("\n".join(kept).strip("\n") + "\n")
    return "".join(output)


def engine_markitdown(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """MarkItDown 转 Markdown。"""
    out_path = _out_path(src_path, out_dir, ".md")
    keep_data_uris = images != "off"
    result = markitdown_instance().convert(str(src_path), keep_data_uris=keep_data_uris)
    md_text = result.markdown
    counter = _ImageCounter(src_path.stem, out_path.parent / "assets")

    if images == "assets":
        md_text = _replace_data_uris_with_files(md_text, out_path, counter)

    warnings: list[str] = []
    if src_path.suffix.lower() == ".pdf" and images != "off":
        pdf_section, warn = _extract_pdf_images(src_path, out_path, images, counter)
        if pdf_section:
            md_text = md_text.rstrip() + "\n" + pdf_section
        if warn:
            warnings.append(warn)

    if src_path.suffix.lower() == ".pptx":
        md_text = _clean_pptx_markdown(md_text)
        slides = len(SLIDE_MARK_RE.findall(md_text))
        md_text = _front_matter(
            src_path, f"{slides} 页", "markitdown (pptx)", "无（文本框公式会丢）"
        ) + md_text
    elif src_path.suffix.lower() == ".pdf":
        md_text = _front_matter(src_path, "全部", "markitdown", "无（纯文本）") + md_text
    out_path.write_text(md_text, encoding="utf-8")
    return out_path, "\n".join(warnings)


# ---------------------------------------------------------------- DjVu 相关转换


def engine_ddjvu(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """DjVu -> PDF（图像版，保留原始分辨率）。"""
    ddjvu = djvu_tool("ddjvu")
    if ddjvu is None:
        raise RuntimeError(
            "没有找到 ddjvu.exe（DjVuLibre）。装一个：winget install DjVuLibre.DjView，"
            f"或把 ddjvu.exe 和依赖 DLL 放到 {program_dir()}"
        )
    out_pdf = _out_path(src_path, out_dir, ".pdf")
    proc = _run([str(ddjvu), "-format=pdf", "-skip", str(src_path), str(out_pdf)])
    if proc.returncode != 0 or not out_pdf.is_file():
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"ddjvu 转换失败（退出码 {proc.returncode}）：{detail or '没有生成 PDF'}"
        )
    return out_pdf, ""


def _djvu_text(src_path: Path) -> str:
    """读取 DjVu 自带的文字层，没有则返回空串。"""
    djvutxt = djvu_tool("djvutxt")
    if djvutxt is None:
        raise RuntimeError(
            "没有找到 djvutxt.exe（DjVuLibre）。装一个：winget install DjVuLibre.DjView"
        )
    proc = _run([str(djvutxt), str(src_path)])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"读取文字层失败：{detail or proc.returncode}")
    return proc.stdout or ""


def engine_djvutxt(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """DjVu -> Markdown（只读文件自带的文字层，不重新 OCR）。"""
    text = _djvu_text(src_path)
    pages = [chunk.strip() for chunk in text.split("\f")]
    if not any(pages):
        raise RuntimeError("这个 DjVu 没有文字层（纯扫描图），转不出 Markdown")

    lines = [
        f"# {src_path.stem}",
        "",
        "> 正文提取自 DjVu 文件自带的文字层（OCR 结果），公式、上下标和符号可能失真，"
        "仅供检索和定位；需要准确内容请对照 PDF。",
        "",
    ]
    for index, page in enumerate(pages, start=1):
        if not page:
            continue
        lines.extend([f"## 第 {index} 页", "", page, ""])

    out_md = _out_path(src_path, out_dir, ".md")
    out_md.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return out_md, ""


# ---------------------------------------------------------------- PDF -> DjVu


PDF2DJVU_FLAG_OPTIONS = {
    "monochrome": "--monochrome",
    "lossy": "--lossy",
    "anti_alias": "--anti-alias",
    "guess_dpi": "--guess-dpi",
    "no_text": "--no-text",
    "no_outline": "--no-outline",
}
PDF2DJVU_VALUE_OPTIONS = {
    "dpi": "-d",
    "loss_level": "--loss-level",
    "bg_slices": "--bg-slices",
    "fg_colors": "--fg-colors",
}


def _pdf2djvu_args(options: dict) -> list[str]:
    args: list[str] = []
    for key, flag in PDF2DJVU_FLAG_OPTIONS.items():
        if options.get(key):
            args.append(flag)
    for key, flag in PDF2DJVU_VALUE_OPTIONS.items():
        value = options.get(key)
        if value is not None and value != "":
            args.extend([flag, str(value)])
    return args


def engine_pdf2djvu(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """PDF -> DjVu（pdf2djvu，保留文字层和书签）。"""
    exe = pdf2djvu_exe()
    if exe is None:
        raise RuntimeError("没有找到 pdf2djvu.exe，请检查 vendor\\pdf2djvu 目录是否完整")
    out_djvu = _out_path(src_path, out_dir, ".djvu")
    cmd = [str(exe), *_pdf2djvu_args(options), str(src_path), "-o", str(out_djvu)]
    proc = _run(cmd)
    if proc.returncode != 0 or not out_djvu.is_file():
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(
            f"pdf2djvu 转换失败（退出码 {proc.returncode}）："
            f"{detail[-1] if detail else '没有生成 DjVu'}"
        )
    return out_djvu, ""


# ---------------------------------------------------------------- PDF -> 页面图片

def engine_pdf2images(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """PDF -> 每页一张图片，输出到 <文件名>_images 文件夹。"""
    try:
        import pypdfium2 as pdfium
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"缺少 pypdfium2，无法导出图片：{exc}") from exc

    try:
        dpi = int(options.get("dpi") or 150)
    except (TypeError, ValueError):
        dpi = 150
    fmt = str(options.get("format") or "png").lower().lstrip(".")
    if fmt in ("jpg", "jpeg"):
        fmt, extension = "jpeg", "jpg"
    elif fmt == "png":
        extension = "png"
    else:
        fmt, extension = "png", "png"

    base_dir = Path(out_dir).resolve() if out_dir else src_path.parent
    folder = base_dir / f"{src_path.stem}_images"
    folder.mkdir(parents=True, exist_ok=True)

    pdf = pdfium.PdfDocument(str(src_path))
    try:
        total = len(pdf)
        pages_opt = str(options.get("pages") or "all").strip()
        wanted = _parse_page_spec(pages_opt, total)
        if wanted is None:
            raise RuntimeError(f"页码范围写法不对：{pages_opt}")
        wanted = [p for p in wanted if 1 <= p <= total]
        if not wanted:
            raise RuntimeError(f"页码范围超出文档（共 {total} 页）：{pages_opt}")
        for index in wanted:
            bitmap = pdf[index - 1].render(scale=max(1, dpi) / 72.0)
            pil = bitmap.to_pil()
            if fmt == "jpeg":
                pil = pil.convert("RGB")
            pil.save(folder / f"page_{index:04d}.{extension}")
    finally:
        pdf.close()

    return folder, f"共 {len(wanted)} 页（{dpi} dpi）"




# ---------------------------------------------------------------- Word -> PDF


# 优先用 Microsoft Word，装的是 WPS 时退回 WPS 文字
WORD_PROG_IDS = ("Word.Application", "KWPS.Application")

# 用系统自带的 PowerShell 驱动 COM，就不必把 pywin32 打进 exe
WORD2PDF_PS = r"""
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$src = $env:FC_SRC
$out = $env:FC_OUT
$problems = @()
foreach ($progId in ($env:FC_APPS -split ',')) {
    if (-not $progId) { continue }
    $app = $null
    try {
        $app = New-Object -ComObject $progId
    } catch {
        $problems += "$progId 启动失败：$($_.Exception.Message)"
        continue
    }
    try {
        try { $app.Visible = $false } catch {}
        try { $app.DisplayAlerts = 0 } catch {}
        $doc = $app.Documents.Open($src, $false, $true)
        try { $doc.SaveAs($out, 17) } finally { $doc.Close(0) }
        if (Test-Path -LiteralPath $out) { Write-Output "OK:$progId"; exit 0 }
        $problems += "$progId 没有生成 PDF"
    } catch {
        $problems += "$progId：$($_.Exception.Message)"
    } finally {
        try { $app.Quit() } catch {}
    }
}
[Console]::Error.WriteLine(($problems -join '；'))
exit 1
"""


def engine_word2pdf(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """Word 文档 -> PDF：由系统 PowerShell 驱动本机装的 Word 或 WPS。"""
    if src_path.suffix.lower() not in (".docx", ".doc"):
        raise RuntimeError("Word 转 PDF 目前只支持 .docx / .doc")
    out_pdf = _out_path(src_path, out_dir, ".pdf")
    chosen = str(options.get("app") or "auto").strip()
    apps = ",".join(WORD_PROG_IDS if chosen in ("", "auto") else (chosen,))

    script = Path(tempfile.gettempdir()) / f"filecenter_word2pdf_{os.getpid()}.ps1"
    script.write_text(WORD2PDF_PS, encoding="utf-8-sig")
    env = os.environ.copy()
    env.update({"FC_SRC": str(src_path), "FC_OUT": str(out_pdf), "FC_APPS": apps})
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # 不弹黑窗口
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=900,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("调用 Word 转 PDF 超时（可能弹出了对话框）") from exc
    except OSError as exc:
        raise RuntimeError(f"无法启动 PowerShell：{exc}") from exc
    finally:
        script.unlink(missing_ok=True)

    if proc.returncode == 0 and out_pdf.is_file():
        return out_pdf, "由 Word / WPS 转换"
    detail = [line for line in (proc.stderr or proc.stdout or "").splitlines() if line.strip()]
    raise RuntimeError(
        "转 PDF 失败（需要本机装 Microsoft Word 或 WPS）："
        + (detail[-1] if detail else f"退出码 {proc.returncode}")
    )


# ---------------------------------------------------------------- PDF -> Markdown（OCR）

# MinerU 的安装位置：配置项 exe > 环境变量 FILECENTER_MINERU > 程序目录 > 常见位置 > PATH
MINERU_SUBDIR = "mineru"
OCR_IMAGE_RE = re.compile(
    r"!\[([^\]]*)\]\((?![a-z]+:)([^)]+\.(?:png|jpe?g|webp|gif|bmp))\)", re.IGNORECASE
)


def mineru_exe(options: dict) -> Path | None:
    """定位 OCR 引擎 mineru-kit.exe，找不到返回 None。"""
    configured = str(options.get("exe") or os.environ.get("FILECENTER_MINERU") or "").strip()
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.append(program_dir() / "vendor" / MINERU_SUBDIR / "mineru-kit.exe")
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(
            Path(local_appdata) / "filecenter" / MINERU_SUBDIR / "Scripts" / "mineru-kit.exe"
        )
    candidates.append(Path.home() / "Apps" / "mineru-ocr" / "Scripts" / "mineru-kit.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    which = shutil.which("mineru-kit") or shutil.which("mineru-kit.exe")
    return Path(which) if which else None


def _absorb_ocr_images(md_text: str, base_dir: Path, out_md: Path, mode: str) -> str:
    """把 OCR 输出里引用的图片收进 assets/，并把链接改成相对路径。"""
    if mode == "off":
        return OCR_IMAGE_RE.sub("", md_text)

    counter = _ImageCounter(out_md.stem)
    assets_dir = out_md.parent / "assets"
    root = base_dir.resolve()

    def repl(match: re.Match[str]) -> str:
        alt, ref = match.group(1), match.group(2)
        source = (root / ref).resolve()
        if root not in source.parents or not source.is_file():
            return match.group(0)
        assets_dir.mkdir(parents=True, exist_ok=True)
        name = counter.next_name(source.suffix.lower() or ".png")
        shutil.copyfile(source, assets_dir / name)
        return f"![{alt}](assets/{name})"

    return OCR_IMAGE_RE.sub(repl, md_text)

def engine_mineru(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """PDF -> Markdown（MinerU OCR，用于没有文字层的扫描版 PDF）。"""
    exe = mineru_exe(options)
    if exe is None:
        raise RuntimeError(
            "没有找到 OCR 引擎 mineru-kit.exe。先按 README 的“扫描版 PDF 的 OCR”一节安装，"
            "或在 conversions.json 给这条规则加 \"exe\": \"...\\\\mineru-kit.exe\""
        )

    tier = str(options.get("tier") or "basic").strip().lower()
    if tier not in ("flash", "basic", "standard", "advanced"):
        tier = "basic"
    pages = str(options.get("pages") or "1-10").strip()
    try:
        timeout = int(options.get("timeout") or 3600)
    except (TypeError, ValueError):
        timeout = 3600

    total = _pdf_page_count(src_path)
    out_md = _out_path(src_path, out_dir, ".md")
    env = os.environ.copy()
    env.setdefault("MINERU_MODEL_SOURCE", "modelscope")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    warnings: list[str] = []

    all_pages = pages.strip().lower() in ("all", "全书")
    wanted = _parse_page_spec(pages, total) if total else None
    if not all_pages and total and wanted and max(wanted) < total:
        warnings.append(f"全书共 {total} 页，本次只转了 {pages} 页")

    with tempfile.TemporaryDirectory(prefix="filecenter_ocr_") as tmp:
        target = Path(tmp) / "ocr.md"
        cmd = [
            str(exe), "parse", str(src_path), "-o", str(target),
            "--tier", tier, "--pages", pages,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=tmp,
            creationflags=creation_flags,
        )
        cancel = options.get("_cancel_event")
        deadline = time.time() + timeout
        while True:
            try:
                out_text, err_text = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.communicate()
                    raise RuntimeError("已取消")
                if time.time() > deadline:
                    proc.kill()
                    proc.communicate()
                    raise RuntimeError(
                        f"OCR 超时（{timeout} 秒），可以减少页数（pages）或改用 basic 档"
                    )

        if proc.returncode != 0 or not target.is_file():
            detail = [
                line for line in (err_text or out_text or "").splitlines() if line.strip()
            ]
            raise RuntimeError(
                "OCR 失败：" + (detail[-1] if detail else f"退出码 {proc.returncode}")
            )

        md_text = target.read_text(encoding="utf-8")
        md_text = _absorb_ocr_images(md_text, target.parent, out_md, images)

    label = "全部" if all_pages else pages
    header = _front_matter(src_path, label, f"mineru {tier}", "LaTeX（$...$）")
    note = "> 符号可能与原书有出入，关键公式请对照原页。\n\n"
    out_md.write_text(header + note + md_text.strip() + "\n", encoding="utf-8")
    warn = "；".join(warnings) if warnings else f"MinerU {tier} 档 OCR"
    return out_md, warn


def convert_batch_mineru(
    files: list[str],
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
    cancel_event=None,
) -> list[tuple[str, str | None, str, str]]:
    """一次调用 MinerU 处理多个 PDF（共用一次模型加载）。

    返回 [(源文件, 输出路径或 None, 警告, 错误)]。
    """
    exe = mineru_exe(options)
    if exe is None:
        raise RuntimeError("没有找到 OCR 引擎 mineru-kit.exe")

    paths = [Path(f).resolve() for f in files]
    stems = [p.stem for p in paths]
    if len(set(stems)) != len(stems):
        raise RuntimeError("文件名重复，无法批量处理")

    tier = str(options.get("tier") or "basic").strip().lower()
    if tier not in ("flash", "basic", "standard", "advanced"):
        tier = "basic"
    pages = str(options.get("pages") or "1-10").strip()
    try:
        timeout = int(options.get("timeout") or 3600)
    except (TypeError, ValueError):
        timeout = 3600

    env = os.environ.copy()
    env.setdefault("MINERU_MODEL_SOURCE", "modelscope")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    results: list[tuple[str, str | None, str, str]] = []

    with tempfile.TemporaryDirectory(prefix="filecenter_ocr_batch_") as tmp:
        target_dir = Path(tmp) / "out"
        cmd = [
            str(exe), "parse", *[str(p) for p in paths],
            "-o", str(target_dir), "--tier", tier, "--pages", pages,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=tmp,
            creationflags=creation_flags,
        )
        deadline = time.time() + timeout
        while True:
            try:
                out_text, err_text = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cancel_event is not None and cancel_event.is_set():
                    proc.kill()
                    proc.communicate()
                    raise RuntimeError("已取消")
                if time.time() > deadline:
                    proc.kill()
                    proc.communicate()
                    raise RuntimeError(f"OCR 超时（{timeout} 秒）")

        if proc.returncode != 0:
            detail = [line for line in (err_text or out_text or "").splitlines() if line.strip()]
            raise RuntimeError("OCR 失败：" + (detail[-1] if detail else f"退出码 {proc.returncode}"))

        for path in paths:
            source = target_dir / f"{path.stem}.md"
            if not source.is_file():
                results.append((str(path), None, "", "没有生成 Markdown"))
                continue
            out_md = _out_path(path, out_dir, ".md")
            text = _absorb_ocr_images(source.read_text(encoding="utf-8"), source.parent, out_md, images)
            header = _front_matter(path, pages, f"mineru {tier}", "LaTeX（$...$）")
            out_md.write_text(
                header + "> 符号可能与原书有出入，关键公式请对照原页。\n\n" + text.strip() + "\n",
                encoding="utf-8",
            )
            results.append((str(path), str(out_md), f"MinerU {tier} 档 OCR（批量）", ""))
    return results




# ---------------------------------------------------------------- PPT -> 页面图片


# 优先 PowerPoint，装的是 WPS 时退回 WPS 演示
PPT_PROG_IDS = ("PowerPoint.Application", "KWPP.Application")

PPT2PDF_PS = r"""
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$src = $env:FC_SRC
$out = $env:FC_OUT
$problems = @()
foreach ($progId in ($env:FC_APPS -split ',')) {
    if (-not $progId) { continue }
    $app = $null
    try {
        $app = New-Object -ComObject $progId
    } catch {
        $problems += "$progId 启动失败：$($_.Exception.Message)"
        continue
    }
    try {
        $pres = $app.Presentations.Open($src, $true, $false, $false)
        try { $pres.SaveAs($out, 32) } finally { $pres.Close() }
        if (Test-Path -LiteralPath $out) { Write-Output "OK:$progId"; exit 0 }
        $problems += "$progId 没有生成 PDF"
    } catch {
        $problems += "$progId：$($_.Exception.Message)"
    } finally {
        try { $app.Quit() } catch {}
    }
}
[Console]::Error.WriteLine(($problems -join '；'))
exit 1
"""


def _ppt_to_pdf_com(src_path: Path, out_pdf: Path, chosen_app: str = "auto") -> None:
    """通过 PowerShell 驱动本机 PowerPoint 或 WPS 演示把 PPT/PPTX 导出为 PDF。"""
    if src_path.suffix.lower() not in (".pptx", ".ppt"):
        raise RuntimeError("PPT 导出目前只支持 .pptx / .ppt")
    apps = ",".join(PPT_PROG_IDS if chosen_app in ("", "auto") else (chosen_app,))
    script = Path(tempfile.gettempdir()) / f"filecenter_ppt2pdf_{os.getpid()}.ps1"
    script.write_text(PPT2PDF_PS, encoding="utf-8-sig")
    env = os.environ.copy()
    env.update({"FC_SRC": str(src_path), "FC_OUT": str(out_pdf), "FC_APPS": apps})
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=600,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("调用 PowerPoint / WPS 演示超时（可能弹出了对话框）") from exc
    finally:
        script.unlink(missing_ok=True)

    if proc.returncode != 0 or not out_pdf.is_file():
        detail = [
            line for line in (proc.stderr or proc.stdout or "").splitlines() if line.strip()
        ]
        raise RuntimeError(
            "PPT 转 PDF 失败（需要本机装 Microsoft PowerPoint 或 WPS 演示）："
            + (detail[-1] if detail else f"退出码 {proc.returncode}")
        )


def engine_ppt2pdf(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """PPT / PPTX -> PDF（调用本机 PowerPoint 或 WPS 演示）。"""
    out_pdf = _out_path(src_path, out_dir, ".pdf")
    chosen = str(options.get("app") or "auto").strip()
    _ppt_to_pdf_com(src_path, out_pdf, chosen)
    return out_pdf, "由 PowerPoint / WPS 演示转换"


def engine_ppt2images(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """PPT / PPTX -> 每页一张图片：PowerPoint / WPS 导出 PDF，再逐页渲染。"""
    try:
        import pypdfium2 as pdfium
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"缺少 pypdfium2，无法导出图片：{exc}") from exc

    try:
        dpi = int(options.get("dpi") or 150)
    except (TypeError, ValueError):
        dpi = 150
    fmt = str(options.get("format") or "png").lower().lstrip(".")
    if fmt in ("jpg", "jpeg"):
        fmt, extension = "jpeg", "jpg"
    else:
        fmt, extension = "png", "png"

    temp_pdf = Path(tempfile.gettempdir()) / f"filecenter_ppt_{os.getpid()}.pdf"
    chosen = str(options.get("app") or "auto").strip()
    _ppt_to_pdf_com(src_path, temp_pdf, chosen)

    base_dir = Path(out_dir).resolve() if out_dir else src_path.parent
    folder = base_dir / f"{src_path.stem}_images"
    folder.mkdir(parents=True, exist_ok=True)

    pdf = pdfium.PdfDocument(str(temp_pdf))
    try:
        total = len(pdf)
        for index in range(total):
            bitmap = pdf[index].render(scale=max(1, dpi) / 72.0)
            pil = bitmap.to_pil()
            if fmt == "jpeg":
                pil = pil.convert("RGB")
            pil.save(folder / f"page_{index + 1:04d}.{extension}")
    finally:
        pdf.close()
        temp_pdf.unlink(missing_ok=True)

    if total == 0:
        raise RuntimeError("这个 PPT 没有可导出的页面")
    return folder, f"共 {total} 页（{dpi} dpi）"


# ---------------------------------------------------------------- 图片 -> PDF / 图片格式互转压缩


def engine_image2pdf(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """单张图片 -> PDF（多张图片合并请用窗口「PDF 工具箱」）。"""
    import pdftools

    out_pdf = _out_path(src_path, out_dir, ".pdf")
    page_mode = str(options.get("page_mode") or "fit").strip().lower()
    return pdftools.images_to_pdf([src_path], out_pdf, page_mode=page_mode)


def _image_convert_out_path(src_path: Path, out_dir: str | Path | None, ext: str) -> Path:
    candidate = _out_path(src_path, out_dir, ext)
    if candidate.resolve() == src_path.resolve():
        return candidate.with_name(f"{src_path.stem}_converted{ext}")
    return candidate


def engine_image_convert(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """图片格式互转与压缩（支持 JPG / PNG / WebP / BMP / TIFF + 质量与最大边缩放）。"""
    from PIL import Image, ImageOps
    import pdftools

    fmt_raw = str(options.get("format") or "jpg").strip().lower().lstrip(".")
    fmt_map = {
        "jpg": ("JPEG", ".jpg"),
        "jpeg": ("JPEG", ".jpg"),
        "png": ("PNG", ".png"),
        "webp": ("WEBP", ".webp"),
        "bmp": ("BMP", ".bmp"),
        "tif": ("TIFF", ".tiff"),
        "tiff": ("TIFF", ".tiff"),
    }
    pil_fmt, ext = fmt_map.get(fmt_raw, ("JPEG", ".jpg"))
    try:
        quality = max(10, min(100, int(options.get("quality") or 85)))
    except (TypeError, ValueError):
        quality = 85
    try:
        max_edge = max(0, int(options.get("max_edge") or 0))
    except (TypeError, ValueError):
        max_edge = 0

    before = src_path.stat().st_size
    out_img = _image_convert_out_path(src_path, out_dir, ext)
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im)
        if max_edge > 0 and max(im.size) > max_edge:
            scale = max_edge / float(max(im.size))
            im = im.resize(
                (max(1, int(im.size[0] * scale)), max(1, int(im.size[1] * scale))),
                Image.Resampling.LANCZOS,
            )
        save_kwargs: dict = {}
        if pil_fmt == "JPEG":
            if im.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[3])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            save_kwargs = {"quality": quality, "optimize": True}
        elif pil_fmt == "WEBP":
            save_kwargs = {"quality": quality, "method": 4}
        elif pil_fmt == "PNG":
            save_kwargs = {"optimize": True}
        im.save(out_img, format=pil_fmt, **save_kwargs)

    after = out_img.stat().st_size
    return out_img, f"{pil_fmt} · {pdftools.format_bytes(before)} → {pdftools.format_bytes(after)}"


# ---------------------------------------------------------------- Markdown -> 独立网页 HTML


_MD_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{
    margin: 0; padding: 36px 20px; background: #F6F1E9; color: #1F2933;
    font-family: "Microsoft YaHei UI", "PingFang SC", -apple-system, sans-serif;
    line-height: 1.75;
  }}
  article {{
    max-width: 860px; margin: 0 auto; background: #FFFFFF;
    padding: 40px 48px; border-radius: 12px; border: 1px solid #E4DACB;
    box-shadow: 0 4px 18px rgba(35, 75, 122, 0.06);
  }}
  h1, h2, h3 {{ color: #234B7A; line-height: 1.35; }}
  h1 {{ border-bottom: 2px solid #E4DACB; padding-bottom: 10px; }}
  h2 {{ border-left: 4px solid #1B8A7A; padding-left: 10px; margin-top: 28px; }}
  a {{ color: #1B8A7A; }}
  code {{
    background: #F6F1E9; color: #B94F2D; padding: 2px 6px;
    border-radius: 4px; font-family: Consolas, monospace; font-size: 0.92em;
  }}
  pre {{
    background: #1F2933; color: #F6F1E9; padding: 14px 16px;
    border-radius: 8px; overflow-x: auto;
  }}
  pre code {{ background: none; color: inherit; padding: 0; }}
  blockquote {{
    margin: 16px 0; padding: 10px 16px; border-left: 4px solid #E5A033;
    background: #FDF8EE; color: #4A5568;
  }}
  table {{ border-collapse: collapse; width: 100%; margin: 16px 0; }}
  th, td {{ border: 1px solid #E4DACB; padding: 8px 12px; text-align: left; }}
  th {{ background: #EAF0F7; color: #234B7A; }}
  img {{ max-width: 100%; height: auto; border-radius: 6px; }}
  @media print {{ body {{ background: #fff; padding: 0; }} article {{ border: none; box-shadow: none; padding: 0; }} }}
</style>
</head>
<body><article>{body}</article></body>
</html>
"""


def engine_md2html(
    src_path: Path,
    out_dir: str | Path | None,
    options: dict,
    images: str = "assets",
) -> tuple[Path, str]:
    """Markdown -> 带温润书斋排版的独立 HTML（可在浏览器直接打印为 PDF）。"""
    import html as _html
    import markdown as _md

    raw = src_path.read_text(encoding="utf-8", errors="replace")
    # 跳过开头 YAML front-matter
    body_md = re.sub(r"\A---\s*\r?\n.*?\r?\n---\s*\r?\n", "", raw, count=1, flags=re.DOTALL)
    rendered = _md.markdown(
        body_md,
        extensions=["tables", "fenced_code", "toc", "sane_lists", "nl2br"],
    )
    out_html = _out_path(src_path, out_dir, ".html")
    out_html.write_text(
        _MD_HTML_TEMPLATE.format(title=_html.escape(src_path.stem), body=rendered),
        encoding="utf-8",
    )
    return out_html, "已导出书斋排版 HTML（支持浏览器 Ctrl+P 打印为 PDF）"


# ---------------------------------------------------------------- 环境完整体检


def _com_progid_exists(prog_ids: tuple[str, ...]) -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        for pid in prog_ids:
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, pid):
                    return pid
            except OSError:
                continue
    except Exception:
        return None
    return None


def check_environment() -> list[tuple[str, bool, str]]:
    """返回完整环境状态列表：[(组件名, 是否就绪, 详情)]。"""
    rows: list[tuple[str, bool, str]] = []

    def check_mod(label: str, mod: str, desc: str) -> None:
        try:
            __import__(mod)
            rows.append((label, True, desc))
        except Exception:
            rows.append((label, False, f"缺失（影响：{desc}）"))

    check_mod("PyMuPDF", "pymupdf", "PDF 文字层解析 / 体检 / 合并拆分压缩加密")
    check_mod("pypdfium2", "pypdfium2", "PDF / PPT 高清页面图片渲染")
    check_mod("Pillow", "PIL", "图片格式互转 / 压缩 / 多图合成 PDF")
    check_mod("MarkItDown", "markitdown", "Word / PPT / Excel / EPUB / 网页等转 Markdown")
    check_mod("Markdown", "markdown", "Markdown 导出精美 HTML")

    exe = mineru_exe({})
    models = Path.home() / ".mineru" / "models" / "MinerU-4_models_onnx"
    if exe and models.is_dir():
        rows.append(("MinerU OCR", True, f"引擎与本地模型就绪（{exe.name}）"))
    elif exe:
        rows.append(("MinerU OCR", True, f"引擎就绪，首次运行自动下载模型（{exe.name}）"))
    else:
        rows.append(("MinerU OCR", False, "未找到 mineru-kit.exe（仅影响扫描件离线 OCR）"))

    ddjvu = djvu_tool("ddjvu")
    rows.append(("DjVuLibre (ddjvu)", ddjvu is not None, str(ddjvu) if ddjvu else "未安装（影响 DjVu → PDF/MD）"))
    p2d = pdf2djvu_exe()
    rows.append(("pdf2djvu", p2d is not None, str(p2d) if p2d else "缺失（影响 PDF → DjVu）"))

    word_com = _com_progid_exists(WORD_PROG_IDS)
    rows.append(("Word / WPS 文字", word_com is not None, f"检测到 {word_com}" if word_com else "未检测到（影响 Word → PDF）"))
    ppt_com = _com_progid_exists(PPT_PROG_IDS)
    rows.append(("PowerPoint / WPS 演示", ppt_com is not None, f"检测到 {ppt_com}" if ppt_com else "未检测到（影响 PPT → PDF/图片）"))

    return rows


ENGINES = {
    "markitdown": engine_markitdown,
    "mineru": engine_mineru,
    "pdf_text": engine_pdf_text,
    "ddjvu": engine_ddjvu,
    "djvutxt": engine_djvutxt,
    "pdf2djvu": engine_pdf2djvu,
    "pdf2images": engine_pdf2images,
    "word2pdf": engine_word2pdf,
    "ppt2pdf": engine_ppt2pdf,
    "ppt2images": engine_ppt2images,
    "image2pdf": engine_image2pdf,
    "image_convert": engine_image_convert,
    "md2html": engine_md2html,
}


# ---------------------------------------------------------------- 统一入口


def run_conversion(
    rule: dict,
    src: str | Path,
    out_dir: str | Path | None = None,
    images: str = "assets",
) -> tuple[Path, str]:
    """按一条转换规则处理单个文件，返回 (输出文件路径, 警告信息)。"""
    src_path = Path(src).resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"文件不存在: {src_path}")
    try:
        engine = ENGINES[rule["engine"]]
    except KeyError as exc:  # noqa: BLE001 —— 配置写错时给出明确提示
        raise RuntimeError(f"配置里的 engine=\"{rule.get('engine')}\" 没有实现") from exc
    return engine(src_path, out_dir, dict(rule.get("options") or {}), images)


def convert(
    src: str | Path,
    target: str | None = None,
    out_dir: str | Path | None = None,
    images: str = "assets",
    rules: list[dict] | None = None,
    pages: str | None = None,
) -> tuple[Path, str]:
    """转换单个文件：target 为空时用该类型的第一个转换方向。"""
    active_rules = rules if rules is not None else load_rules()[0]
    src_path = Path(src)
    type_key = type_of(src_path)
    if type_key is None:
        raise RuntimeError(f"不支持的格式：{src_path.suffix or src_path.name}")
    chosen = target or default_output(type_key, active_rules)
    if chosen is None:
        raise RuntimeError(f"{TYPE_LABELS.get(type_key, type_key)} 暂时没有可用的输出类型")
    rule = find_rule(active_rules, type_key, chosen)
    if rule is None:
        raise RuntimeError(
            f"{TYPE_LABELS.get(type_key, type_key)} 不支持输出 "
            f"{OUTPUT_LABELS.get(chosen, chosen)}"
        )
    if pages and rule.get("engine") in ("mineru", "pdf2images", "pdf_text"):
        rule = dict(rule)
        rule["options"] = {**(rule.get("options") or {}), "pages": pages}
    return run_conversion(rule, src_path, out_dir, images)


def _expected_output(rule: dict, src_path: Path, out_dir: str | Path | None) -> Path | None:
    """推算这次转换会写到哪个路径，用于覆盖提示。"""
    target = rule.get("to")
    if target == "images":
        base = Path(out_dir).resolve() if out_dir else src_path.parent
        return base / f"{src_path.stem}_images"
    if target == "img_convert":
        fmt = str((rule.get("options") or {}).get("format") or "jpg").strip().lower().lstrip(".")
        ext_map = {"jpg": ".jpg", "jpeg": ".jpg", "png": ".png", "webp": ".webp", "bmp": ".bmp", "tif": ".tiff", "tiff": ".tiff"}
        return _image_convert_out_path(src_path, out_dir, ext_map.get(fmt, ".jpg"))
    ext = {"md": ".md", "md_ocr": ".md", "pdf": ".pdf", "djvu": ".djvu", "html": ".html"}.get(target)
    if not ext:
        return None
    return _out_path(src_path, out_dir, ext)


# ---------------------------------------------------------------- 命令行


def _describe_rules(rules: list[dict]) -> str:
    rows = []
    for rule in rules:
        src_label = TYPE_LABELS.get(rule["from"], rule["from"])
        out_label = rule.get("label") or OUTPUT_LABELS.get(rule["to"], rule["to"])
        options = rule.get("options") or {}
        suffix = f"  {options}" if options else ""
        rows.append(f"  {src_label} -> {out_label}  [{rule['engine']}]{suffix}")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args_list = list(sys.argv[1:]) if argv is None else list(argv)
    rules, config_warning = load_rules()

    if not args_list:
        print(
            f"{APP_NAME}\n"
            "把文件拖到这个程序上即可按转换矩阵处理，输出与原文件同名、放在同一目录。\n"
            f"转换矩阵来自 {config_path()}，可以手动编辑增删方向。\n"
            f"当前可用方向：\n{_describe_rules(rules)}\n"
        )
        input("按回车键关闭…")
        return 0

    parser = argparse.ArgumentParser(
        prog="filecenter",
        description=f"{APP_NAME}：按转换矩阵把文件转成 Markdown / PDF / DjVu"
        "（本地离线，不消耗 API token）。",
    )
    parser.add_argument("--version", action="version", version=APP_VERSION)
    parser.add_argument("files", nargs="*", help="要处理的文件路径，可多个")
    parser.add_argument(
        "--to",
        choices=sorted(OUTPUT_LABELS),
        help="输出类型；不指定时用该文件类型的第一个转换方向",
    )
    parser.add_argument("-o", "--output-dir", help="输出目录；不指定则与源文件同目录")
    parser.add_argument(
        "--images",
        choices=("off", "assets", "base64"),
        default="assets",
        help="图片处理方式（仅输出 Markdown 时有效）：off=不提取，assets=存到 assets/ 文件夹（默认），base64=内嵌",
    )
    parser.add_argument(
        "--keep-images",
        action="store_const",
        const="base64",
        dest="images",
        help="（旧参数）等价于 --images base64",
    )
    parser.add_argument(
        "--pages",
        help="OCR 页码范围：1-10、3,5,8 或 all（默认用配置里的 pages）",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="输出文件已存在时跳过，不覆盖",
    )
    parser.add_argument("--list-formats", action="store_true", help="列出支持的输入格式后退出")
    parser.add_argument("--list-conversions", action="store_true", help="列出转换矩阵后退出")
    args = parser.parse_args(args_list)

    if args.list_formats:
        print("支持的格式：" + ", ".join(sorted(SUPPORTED_EXTENSIONS)))
        return 0
    if args.list_conversions:
        print(f"转换矩阵（{config_path()}）：")
        print(_describe_rules(rules))
        return 0
    if not args.files:
        parser.print_help()
        return 0

    if config_warning:
        print(f"[配置] {config_warning}", file=sys.stderr)

    ok_count = 0
    fail_count = 0
    for raw in args.files:
        try:
            src_path = Path(raw).resolve()
            type_key = type_of(src_path)
            chosen = args.to or default_output(type_key, rules)
            rule = find_rule(rules, type_key, chosen) if chosen else None
            expected = _expected_output(rule, src_path, args.output_dir) if rule else None
            if expected is not None and expected.exists():
                if args.skip_existing:
                    print(f"[SKIP] {raw}  ->  {expected} 已存在")
                    continue
                print(f"[覆盖] {raw}  ->  {expected} 已存在，将覆盖", file=sys.stderr)
            out, warn = convert(raw, args.to, args.output_dir, args.images, rules, args.pages)
            status = f"[OK]   {raw}  ->  {out}"
            if warn:
                status += f"  （{warn}）"
            print(status)
            ok_count += 1
        except Exception as exc:  # noqa: BLE001 —— 单个文件失败不中断批量任务
            print(f"[FAIL] {raw}  ->  {exc}", file=sys.stderr)
            fail_count += 1

    print(f"\n完成 {ok_count} 个，失败 {fail_count} 个。")
    return 1 if fail_count else 0


if __name__ == "__main__":
    sys.exit(main())
