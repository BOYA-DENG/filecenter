#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
filecenter_gui.pyw —— 文件处理中心图形界面（书斋温润典籍版 v2.0）。

特性：
  - 配色呼应三本精装书本图标（象牙纸底 + 宝蓝 / 翡翠青 / 赤陶橙 / 鎏金书签）
  - 三标签页布局：「格式转换」/「PDF 工具箱」/「转换矩阵与环境」
  - Windows 原生窗口文件/文件夹拖放（ctypes WM_DROPFILES，零第三方依赖）
  - PDF 导入后台自动体检（页数、文字层/扫描件判定、路线建议）
  - 完整动态参数栏（通用页码、图片 DPI/格式、DjVu 档位、图片压缩参数、跳过已存在）
  - 6 大离线 PDF 实用工具（合并、拆分提取、压缩瘦身、多图合 PDF、旋转删页、加密解密与抽图）
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
import queue
import re
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from filecenter import (
    APP_NAME,
    OUTPUT_LABELS,
    SUPPORTED_EXTENSIONS,
    TYPE_LABELS,
    _expected_output,
    check_environment,
    common_outputs,
    config_path,
    default_rules,
    find_rule,
    load_rules,
    outputs_for,
    program_dir,
    run_conversion,
    save_rules,
    type_of,
    convert_batch_mineru,
)
from pdf_editor import PdfEditor
import pdftools


# ============================================================
# 视觉主题：浅蓝书斋（内部柔和浅蓝 + 呼应三本堆叠精装书图标）
# ============================================================

PALETTE = {
    "paper": "#E4EFFB",        # 清爽浅蓝画布底
    "card": "#F7FAFF",         # 柔白浅蓝卡片底
    "subtle": "#EBF3FC",       # 浅蓝表头/输入框/列表底
    "border": "#C8DBEF",       # 柔和浅蓝边框
    "tab_idle": "#D8E8F8",     # 未选中标签浅蓝
    "tab_hover": "#CBE0F5",
    "primary": "#234B7A",      # 底书宝蓝（主操作/高亮）
    "primary_hover": "#1A395E",
    "primary_soft": "#DCEAF9",
    "teal": "#1B8A7A",         # 中书翡翠青（成功/工具箱）
    "teal_hover": "#146C5F",
    "teal_soft": "#E2F3F0",
    "coral": "#D9623B",        # 顶书赤陶橙（提醒/OCR/停止）
    "coral_hover": "#B84D2B",
    "coral_soft": "#FCEEE9",
    "gold": "#E5A033",         # 鎏金书签（点缀）
    "gold_soft": "#FEF6E6",
    "ink": "#1B2A3D",          # 深蓝墨色正文
    "muted": "#4F657D",        # 柔蓝灰次级说明
    "light_muted": "#7A90A8",  # 浅蓝灰提示
    "danger": "#C53030",
    "warn": "#B76E14",
}

FONT_FAMILY = "Microsoft YaHei UI"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


def _enable_hidpi() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _asset_path(name: str) -> Path | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / name)
    candidates.append(program_dir() / name)
    candidates.append(Path(__file__).resolve().parent / name)
    for p in candidates:
        if p.is_file():
            return p
    return None


# ============================================================
# Windows 原生拖放挂钩（零第三方依赖）
# ============================================================


class _Win32DropHook:
    """为 Tkinter 顶层窗口启用 WM_DROPFILES，支持直接把文件/文件夹拖入窗口。"""

    WM_DROPFILES = 0x0233
    GWLP_WNDPROC = -4

    def __init__(self, root: tk.Tk, callback) -> None:
        self.root = root
        self.callback = callback
        self._hwnd: int | None = None
        self._orig_proc: int | None = None
        self._wndproc_ref = None
        self._active = False
        if sys.platform == "win32":
            self._install()

    def _install(self) -> None:
        try:
            self.root.update_idletasks()
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32

            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            LONG_PTR = ctypes.c_longlong if is_64 else ctypes.c_long
            WNDPROC = ctypes.WINFUNCTYPE(
                LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, LONG_PTR
            )

            set_wnd_long = (
                user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
            )
            set_wnd_long.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
            set_wnd_long.restype = LONG_PTR

            call_wnd_proc = user32.CallWindowProcW
            call_wnd_proc.argtypes = [
                LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, LONG_PTR
            ]
            call_wnd_proc.restype = LONG_PTR

            shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
            shell32.DragQueryFileW.argtypes = [
                wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT
            ]
            shell32.DragQueryFileW.restype = wintypes.UINT
            shell32.DragFinish.argtypes = [wintypes.HANDLE]

            child_hwnd = self.root.winfo_id()
            top_hwnd = user32.GetParent(child_hwnd) or child_hwnd
            self._hwnd = top_hwnd

            shell32.DragAcceptFiles(top_hwnd, True)

            def _proc(hwnd, msg, wparam, lparam):
                if msg == self.WM_DROPFILES:
                    try:
                        hdrop = wintypes.HANDLE(wparam)
                        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                        dropped: list[str] = []
                        for i in range(count):
                            length = shell32.DragQueryFileW(hdrop, i, None, 0)
                            buf = ctypes.create_unicode_buffer(length + 2)
                            shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                            if buf.value:
                                dropped.append(buf.value)
                        shell32.DragFinish(hdrop)
                        if dropped:
                            self.root.after(0, lambda ps=dropped: self.callback(ps))
                    except Exception:
                        pass
                    return 0
                return call_wnd_proc(self._orig_proc, hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROC(_proc)
            proc_ptr = ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value
            self._orig_proc = set_wnd_long(top_hwnd, self.GWLP_WNDPROC, proc_ptr)
            self._active = True
        except Exception:
            self._active = False

    def uninstall(self) -> None:
        if not self._active or self._hwnd is None or self._orig_proc is None:
            return
        try:
            user32 = ctypes.windll.user32
            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            set_wnd_long = user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
            set_wnd_long(self._hwnd, self.GWLP_WNDPROC, self._orig_proc)
            self._active = False
        except Exception:
            pass


# ============================================================
# 主应用
# ============================================================


class FileCenterApp:
    def __init__(self, root: tk.Tk, initial_files: list[str] | None = None) -> None:
        self.root = root
        self.root.title(f"{APP_NAME} · 本地文档与 PDF 工作台")
        self.root.geometry("1040x790")
        self.root.minsize(920, 700)
        self.root.configure(bg=PALETTE["paper"])

        self._set_window_icon()
        self._init_styles()

        self.queue: queue.Queue[tuple] = queue.Queue()
        self.rules, self.config_warning = load_rules()
        self.initial_files = list(initial_files or [])
        self._converting = False
        self._pdf_busy = False
        self._last_out_dir: Path | None = None
        self._pdf_last_output: Path | None = None
        self.cancel_event = threading.Event()
        self.settings = self._load_settings()

        # 行状态追踪：避免 warn 覆写输出路径（修复旧版双击打不开结果的 Bug）
        self._row_paths: dict[str, Path] = {}
        self._row_outputs: dict[str, Path] = {}
        self._pdf_inspections: dict[str, pdftools.PdfInspection] = {}
        self._banner_photo: ImageTk.PhotoImage | None = None

        self._build_ui()
        self._apply_settings()
        self._refresh_matrix_tab()
        self._refresh_env_tab()

        self._drop_hook = _Win32DropHook(self.root, self._on_files_dropped)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll_queue)

        if self.initial_files:
            self._add_files(self.initial_files)
        self._refresh_bar()

        if self.config_warning:
            self.status.configure(text=f"配置提示：{self.config_warning}")

    # ---------- 图标与样式 ----------

    def _set_window_icon(self) -> None:
        ico = _asset_path("filecenter.ico")
        if ico:
            try:
                self.root.iconbitmap(default=str(ico))
            except tk.TclError:
                pass

    def _init_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        p = PALETTE
        base_font = (FONT_FAMILY, 9)
        bold_font = (FONT_FAMILY, 9, "bold")

        style.configure(".", background=p["paper"], foreground=p["ink"], font=base_font)
        style.configure("Paper.TFrame", background=p["paper"])
        style.configure("Card.TFrame", background=p["card"])
        style.configure("Subtle.TFrame", background=p["subtle"])

        style.configure("Card.TLabel", background=p["card"], foreground=p["ink"], font=base_font)
        style.configure("CardMuted.TLabel", background=p["card"], foreground=p["muted"], font=(FONT_FAMILY, 8))
        style.configure("CardTitle.TLabel", background=p["card"], foreground=p["primary"], font=(FONT_FAMILY, 10, "bold"))
        style.configure("PaperMuted.TLabel", background=p["paper"], foreground=p["muted"], font=(FONT_FAMILY, 9))

        # 按钮体系：宝蓝主按钮 / 翡翠青次级主按钮 / 暖纸描边普通按钮 / 赤陶警戒按钮
        style.configure(
            "Primary.TButton",
            background=p["primary"],
            foreground="#FFFFFF",
            borderwidth=0,
            focusthickness=0,
            padding=(14, 7),
            font=bold_font,
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", "#A3B4C7"), ("active", p["primary_hover"])],
            foreground=[("disabled", "#F2F4F7")],
        )

        style.configure(
            "Teal.TButton",
            background=p["teal"],
            foreground="#FFFFFF",
            borderwidth=0,
            focusthickness=0,
            padding=(14, 7),
            font=bold_font,
        )
        style.map(
            "Teal.TButton",
            background=[("disabled", "#9BC9C2"), ("active", p["teal_hover"])],
            foreground=[("disabled", "#F2F4F7")],
        )

        style.configure(
            "Coral.TButton",
            background=p["coral_soft"],
            foreground=p["coral"],
            borderwidth=1,
            bordercolor="#EFC5B7",
            focusthickness=0,
            padding=(11, 6),
            font=bold_font,
        )
        style.map(
            "Coral.TButton",
            background=[("disabled", "#F4EFEA"), ("active", p["coral"])],
            foreground=[("disabled", "#B5ACA3"), ("active", "#FFFFFF")],
        )

        style.configure(
            "Soft.TButton",
            background=p["subtle"],
            foreground=p["ink"],
            borderwidth=1,
            bordercolor=p["border"],
            focusthickness=0,
            padding=(10, 6),
            font=base_font,
        )
        style.map(
            "Soft.TButton",
            background=[("disabled", "#F3EFE9"), ("active", p["primary_soft"])],
            bordercolor=[("active", p["primary"])],
            foreground=[("disabled", p["light_muted"]), ("active", p["primary"])],
        )

        # Notebook 标签页（清晰书签感）
        style.configure(
            "Book.TNotebook",
            background=p["paper"],
            borderwidth=0,
            tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "Book.TNotebook.Tab",
            background=p["tab_idle"],
            foreground=p["muted"],
            padding=(18, 9),
            font=(FONT_FAMILY, 10),
            borderwidth=0,
        )
        style.map(
            "Book.TNotebook.Tab",
            background=[("selected", p["card"]), ("active", p["tab_hover"])],
            foreground=[("selected", p["primary"]), ("active", p["ink"])],
            font=[("selected", (FONT_FAMILY, 10, "bold"))],
        )

        # Treeview（浅蓝表头 + 柔和选中）
        style.configure(
            "Book.Treeview",
            background="#FFFFFF",
            fieldbackground="#FFFFFF",
            foreground=p["ink"],
            rowheight=27,
            borderwidth=0,
            font=base_font,
        )
        style.configure(
            "Book.Treeview.Heading",
            background=p["subtle"],
            foreground=p["primary"],
            relief="flat",
            padding=(8, 6),
            font=bold_font,
        )
        style.map(
            "Book.Treeview",
            background=[("selected", p["primary_soft"])],
            foreground=[("selected", p["primary"])],
        )

        # Combobox / Entry / Checkbutton / Radiobutton / Progressbar
        style.configure("TCheckbutton", background=p["card"], foreground=p["ink"])
        style.configure("TRadiobutton", background=p["card"], foreground=p["ink"])
        style.configure("Paper.TCheckbutton", background=p["paper"], foreground=p["ink"])
        style.configure(
            "Book.Horizontal.TProgressbar",
            troughcolor="#D4E4F5",
            background=p["primary"],
            bordercolor=p["border"],
            lightcolor=p["primary"],
            darkcolor=p["primary"],
            thickness=10,
        )
        style.configure(
            "Teal.Horizontal.TProgressbar",
            troughcolor="#D4E4F5",
            background=p["teal"],
            bordercolor=p["border"],
            lightcolor=p["teal"],
            darkcolor=p["teal"],
            thickness=10,
        )
        style.configure("TCombobox", fieldbackground="#FFFFFF", background=p["subtle"], bordercolor=p["border"], arrowcolor=p["primary"])
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#FFFFFF"), ("disabled", p["subtle"])],
            selectbackground=[("readonly", p["primary_soft"])],
            selectforeground=[("readonly", p["primary"])],
        )
        style.configure("TEntry", fieldbackground="#FFFFFF", bordercolor=p["border"])

    def _make_card(self, parent: tk.Widget, padx: int = 12, pady: int = 10) -> tk.Frame:
        outer = tk.Frame(parent, bg=PALETTE["card"], highlightbackground=PALETTE["border"], highlightthickness=1)
        inner = tk.Frame(outer, bg=PALETTE["card"], padx=padx, pady=pady)
        inner.pack(fill=tk.BOTH, expand=True)
        outer._inner = inner  # type: ignore[attr-defined]
        return outer

    # ---------- 整体骨架 ----------

    def _build_ui(self) -> None:
        # 顶部三色书脊装饰条（呼应三本堆叠精装书）
        spine = tk.Frame(self.root, height=4, bg=PALETTE["primary"])
        spine.pack(fill=tk.X)
        spine.pack_propagate(False)
        tk.Frame(spine, bg=PALETTE["coral"]).place(relx=0.0, rely=0.0, relwidth=0.334, relheight=1.0)
        tk.Frame(spine, bg=PALETTE["teal"]).place(relx=0.334, rely=0.0, relwidth=0.333, relheight=1.0)
        tk.Frame(spine, bg=PALETTE["primary"]).place(relx=0.667, rely=0.0, relwidth=0.333, relheight=1.0)

        # 顶部品牌 Banner
        banner = tk.Frame(
            self.root,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        banner.pack(fill=tk.X)
        b_inner = tk.Frame(banner, bg=PALETTE["card"], padx=18, pady=12)
        b_inner.pack(fill=tk.X)

        left_brand = tk.Frame(b_inner, bg=PALETTE["card"])
        left_brand.pack(side=tk.LEFT)

        png_path = _asset_path("filecenter.png")
        if png_path:
            try:
                im = Image.open(png_path).convert("RGBA").resize((46, 46), Image.Resampling.LANCZOS)
                self._banner_photo = ImageTk.PhotoImage(im)
                tk.Label(left_brand, image=self._banner_photo, bg=PALETTE["card"]).pack(side=tk.LEFT, padx=(0, 12))
            except Exception:
                pass

        title_box = tk.Frame(left_brand, bg=PALETTE["card"])
        title_box.pack(side=tk.LEFT)
        tk.Label(
            title_box,
            text=APP_NAME,
            bg=PALETTE["card"],
            fg=PALETTE["primary"],
            font=(FONT_FAMILY, 15, "bold"),
        ).pack(anchor=tk.W)
        tk.Label(
            title_box,
            text="本地离线文档工作台 · 多格式批量转换 · PDF 实用工具箱 · 智能路由体检",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=(FONT_FAMILY, 8),
        ).pack(anchor=tk.W, pady=(2, 0))

        # 右侧胶囊徽章
        right_pills = tk.Frame(b_inner, bg=PALETTE["card"])
        right_pills.pack(side=tk.RIGHT)

        tk.Label(
            right_pills,
            text=f"支持 {len(SUPPORTED_EXTENSIONS)} 种格式",
            bg=PALETTE["primary_soft"],
            fg=PALETTE["primary"],
            font=(FONT_FAMILY, 8, "bold"),
            padx=10,
            pady=4,
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.env_pill = tk.Label(
            right_pills,
            text="环境检测中…",
            bg=PALETTE["teal_soft"],
            fg=PALETTE["teal"],
            font=(FONT_FAMILY, 8, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.env_pill.pack(side=tk.LEFT)
        self.env_pill.bind("<Button-1>", lambda _e: self.notebook.select(2))

        # 主体三标签页
        body = tk.Frame(self.root, bg=PALETTE["paper"], padx=14, pady=12)
        body.pack(fill=tk.BOTH, expand=True)

        self.notebook = ttk.Notebook(body, style="Book.TNotebook")
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.tab_convert = tk.Frame(self.notebook, bg=PALETTE["paper"], padx=2, pady=10)
        self.tab_pdf = tk.Frame(self.notebook, bg=PALETTE["paper"], padx=2, pady=10)
        self.tab_env = tk.Frame(self.notebook, bg=PALETTE["paper"], padx=2, pady=10)

        self.notebook.add(self.tab_convert, text="  格式转换  ")
        self.notebook.add(self.tab_pdf, text="  PDF 工具箱  ")
        self.notebook.add(self.tab_env, text="  转换矩阵与环境  ")

        self.editor = PdfEditor(self.notebook)
        self._build_convert_tab()
        self._build_pdf_tab()
        self._build_env_tab()

    # ============================================================
    # Tab 1：格式转换
    # ============================================================

    def _build_convert_tab(self) -> None:
        parent = self.tab_convert

        # 工具条卡片
        top_card = self._make_card(parent, padx=12, pady=8)
        top_card.pack(fill=tk.X)
        bar_top = top_card._inner  # type: ignore[attr-defined]

        ttk.Button(bar_top, text="＋ 添加文件", style="Primary.TButton", command=self._pick_files).pack(side=tk.LEFT)
        ttk.Button(bar_top, text="添加文件夹", style="Soft.TButton", command=self._pick_folder).pack(side=tk.LEFT, padx=(8, 0))
        self.var_recursive = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar_top, text="含子目录", variable=self.var_recursive).pack(side=tk.LEFT, padx=(6, 10))

        ttk.Button(bar_top, text="移除选中", style="Soft.TButton", command=self._remove_selected).pack(side=tk.LEFT)
        ttk.Button(bar_top, text="清空列表", style="Soft.TButton", command=self._clear_files).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar_top, text="PDF 体检详情", style="Soft.TButton", command=self._show_selected_inspection).pack(side=tk.LEFT, padx=(6, 0))

        tk.Label(
            bar_top,
            text="提示：支持直接把文件或文件夹拖入窗口",
            bg=PALETTE["gold_soft"],
            fg=PALETTE["warn"],
            font=(FONT_FAMILY, 8),
            padx=8,
            pady=4,
        ).pack(side=tk.RIGHT)

        # 转换设置卡片（动态按输出类型展示对应参数）
        cfg_card = self._make_card(parent, padx=14, pady=10)
        cfg_card.pack(fill=tk.X, pady=(10, 0))
        cfg = cfg_card._inner  # type: ignore[attr-defined]

        row0 = tk.Frame(cfg, bg=PALETTE["card"])
        row0.pack(fill=tk.X)

        tk.Label(row0, text="当前文件类型：", bg=PALETTE["card"], fg=PALETTE["muted"], font=(FONT_FAMILY, 9)).pack(side=tk.LEFT)
        self.var_current = tk.StringVar(value="（还没有文件）")
        tk.Label(
            row0,
            textvariable=self.var_current,
            bg=PALETTE["subtle"],
            fg=PALETTE["ink"],
            font=(FONT_FAMILY, 9, "bold"),
            padx=8,
            pady=3,
        ).pack(side=tk.LEFT, padx=(0, 14))

        tk.Label(row0, text="目标输出：", bg=PALETTE["card"], fg=PALETTE["primary"], font=(FONT_FAMILY, 9, "bold")).pack(side=tk.LEFT)
        self.var_output = tk.StringVar()
        self.combo_output = ttk.Combobox(row0, textvariable=self.var_output, state="readonly", width=20)
        self.combo_output.pack(side=tk.LEFT, padx=(4, 16))
        self.combo_output.bind("<<ComboboxSelected>>", lambda _e: self._on_output_change())

        self.var_skip_existing = tk.BooleanVar(value=False)
        ttk.Checkbutton(row0, text="跳过已存在的输出文件", variable=self.var_skip_existing).pack(side=tk.LEFT)

        # 动态参数容器
        self.dyn_area = tk.Frame(cfg, bg=PALETTE["card"])
        self.dyn_area.pack(fill=tk.X, pady=(8, 0))

        # 1) Markdown 附图模式
        self.images_row = tk.Frame(self.dyn_area, bg=PALETTE["card"])
        tk.Label(self.images_row, text="Markdown 图片处理：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_images = tk.StringVar(value="assets")
        ttk.Radiobutton(self.images_row, text="存到 assets 文件夹（推荐）", variable=self.var_images, value="assets").pack(side=tk.LEFT, padx=(4, 10))
        ttk.Radiobutton(self.images_row, text="不提取图片", variable=self.var_images, value="off").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Radiobutton(self.images_row, text="内嵌 base64", variable=self.var_images, value="base64").pack(side=tk.LEFT)

        # 2) 通用页码范围（适用于 pdf_text / md_ocr / pdf2images）
        self.pages_row = tk.Frame(self.dyn_area, bg=PALETTE["card"])
        tk.Label(self.pages_row, text="PDF 页码范围：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_pages = tk.StringVar(value="1-10")
        self.pages_entry = ttk.Entry(self.pages_row, textvariable=self.var_pages, width=16)
        self.pages_entry.pack(side=tk.LEFT, padx=(4, 8))
        self.var_all_pages = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.pages_row, text="全部页面", variable=self.var_all_pages, command=self._toggle_pages).pack(side=tk.LEFT)
        self.ocr_tier_box = tk.Frame(self.pages_row, bg=PALETTE["card"])
        tk.Label(self.ocr_tier_box, text="  OCR 档位：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_ocr_tier = tk.StringVar(value="basic")
        ttk.Combobox(
            self.ocr_tier_box, textvariable=self.var_ocr_tier, state="readonly", width=10,
            values=["basic", "flash", "standard"],
        ).pack(side=tk.LEFT)
        self.pages_tip = tk.Label(
            self.pages_row, text="如 1-10、3,5,8", bg=PALETTE["card"], fg=PALETTE["light_muted"], font=(FONT_FAMILY, 8)
        )
        self.pages_tip.pack(side=tk.LEFT, padx=(10, 0))

        # 3) 导出页面图片参数（DPI + 格式）
        self.render_row = tk.Frame(self.dyn_area, bg=PALETTE["card"])
        tk.Label(self.render_row, text="渲染清晰度（DPI）：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_dpi = tk.StringVar(value="150")
        ttk.Combobox(
            self.render_row, textvariable=self.var_dpi, state="readonly", width=8,
            values=["100", "150", "200", "300"],
        ).pack(side=tk.LEFT, padx=(4, 14))
        tk.Label(self.render_row, text="输出格式：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_render_fmt = tk.StringVar(value="png")
        ttk.Radiobutton(self.render_row, text="PNG（无损）", variable=self.var_render_fmt, value="png").pack(side=tk.LEFT, padx=(4, 8))
        ttk.Radiobutton(self.render_row, text="JPG（体积小）", variable=self.var_render_fmt, value="jpg").pack(side=tk.LEFT)

        # 4) DjVu 预设
        self.djvu_row = tk.Frame(self.dyn_area, bg=PALETTE["card"])
        tk.Label(self.djvu_row, text="DjVu 质量预设：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_djvu_preset = tk.StringVar(value="standard")
        ttk.Radiobutton(self.djvu_row, text="标准（300 dpi 彩色）", variable=self.var_djvu_preset, value="standard").pack(side=tk.LEFT, padx=(4, 10))
        ttk.Radiobutton(self.djvu_row, text="轻量（150 dpi）", variable=self.var_djvu_preset, value="light").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Radiobutton(self.djvu_row, text="黑白扫描（300 dpi）", variable=self.var_djvu_preset, value="mono").pack(side=tk.LEFT)

        # 5) 图片转换/压缩参数
        self.imgconv_row = tk.Frame(self.dyn_area, bg=PALETTE["card"])
        tk.Label(self.imgconv_row, text="目标格式：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_img_fmt = tk.StringVar(value="jpg")
        ttk.Combobox(
            self.imgconv_row, textvariable=self.var_img_fmt, state="readonly", width=8,
            values=["jpg", "png", "webp", "bmp", "tiff"],
        ).pack(side=tk.LEFT, padx=(4, 12))
        tk.Label(self.imgconv_row, text="画质(10-100)：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_img_quality = tk.StringVar(value="85")
        ttk.Combobox(
            self.imgconv_row, textvariable=self.var_img_quality, state="readonly", width=6,
            values=["95", "90", "85", "75", "60"],
        ).pack(side=tk.LEFT, padx=(4, 12))
        tk.Label(self.imgconv_row, text="最长边缩放：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_img_maxedge = tk.StringVar(value="不限制")
        ttk.Combobox(
            self.imgconv_row, textvariable=self.var_img_maxedge, state="readonly", width=10,
            values=["不限制", "2560", "1920", "1280", "800"],
        ).pack(side=tk.LEFT, padx=(4, 0))

        # 6) 图片转 PDF 页面适配
        self.img2pdf_row = tk.Frame(self.dyn_area, bg=PALETTE["card"])
        tk.Label(self.img2pdf_row, text="页面尺寸：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_img2pdf_mode = tk.StringVar(value="fit")
        ttk.Radiobutton(self.img2pdf_row, text="按原图尺寸", variable=self.var_img2pdf_mode, value="fit").pack(side=tk.LEFT, padx=(4, 12))
        ttk.Radiobutton(self.img2pdf_row, text="统一 A4 自动适配", variable=self.var_img2pdf_mode, value="a4").pack(side=tk.LEFT)

        self.hint = tk.Label(cfg, text="", bg=PALETTE["card"], fg=PALETTE["muted"], font=(FONT_FAMILY, 8), anchor=tk.W)
        self.hint.pack(fill=tk.X, pady=(6, 0))

        # 先固定底部输出与执行卡片（保证窗口任意高度下「开始转换」永远可见）
        foot_card = self._make_card(parent, padx=14, pady=10)
        foot_card.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        fc_in = foot_card._inner  # type: ignore[attr-defined]

        out_row = tk.Frame(fc_in, bg=PALETTE["card"])
        out_row.pack(fill=tk.X)
        self.var_same_dir = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            out_row, text="输出到原文件所在目录", variable=self.var_same_dir, command=self._toggle_out_dir
        ).pack(side=tk.LEFT)
        self.out_entry = ttk.Entry(out_row, width=48)
        self.out_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 6))
        self.out_entry.configure(state="disabled")
        self.btn_out_dir = ttk.Button(out_row, text="选择目录", style="Soft.TButton", command=self._pick_out_dir, state="disabled")
        self.btn_out_dir.pack(side=tk.LEFT)

        act_row = tk.Frame(fc_in, bg=PALETTE["card"])
        act_row.pack(fill=tk.X, pady=(10, 0))
        self.btn_start = ttk.Button(act_row, text="▶ 开始转换", style="Primary.TButton", command=self._start_convert)
        self.btn_start.pack(side=tk.LEFT)
        self.btn_cancel = ttk.Button(act_row, text="取消", style="Coral.TButton", command=self._cancel_convert, state="disabled")
        self.btn_cancel.pack(side=tk.LEFT, padx=(8, 0))
        self.progress = ttk.Progressbar(act_row, mode="determinate", style="Book.Horizontal.TProgressbar")
        self.progress.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=12)
        self.btn_open = ttk.Button(act_row, text="打开输出目录", style="Soft.TButton", command=self._open_output)
        self.btn_open.pack(side=tk.RIGHT)

        self.status = tk.Label(
            fc_in,
            text="就绪：把文件或文件夹直接拖进窗口，或点「＋ 添加文件」开始。",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=(FONT_FAMILY, 8),
            anchor=tk.W,
        )
        self.status.pack(fill=tk.X, pady=(6, 0))

        # 文件队列卡片（自适应填充中间剩余高度，带滚动条 + 状态色标 + 右键菜单）
        list_card = self._make_card(parent, padx=8, pady=8)
        list_card.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        lc = list_card._inner  # type: ignore[attr-defined]

        tree_wrap = tk.Frame(lc, bg=PALETTE["card"])
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        columns = ("name", "info", "size", "status")
        self.tree = ttk.Treeview(tree_wrap, columns=columns, show="headings", style="Book.Treeview", height=7)
        self.tree.heading("name", text="文件名")
        self.tree.heading("info", text="类型 / PDF 智能体检")
        self.tree.heading("size", text="大小")
        self.tree.heading("status", text="状态（双击打开结果，右键更多操作）")
        self.tree.column("name", width=310, anchor=tk.W)
        self.tree.column("info", width=185, anchor=tk.W)
        self.tree.column("size", width=85, anchor=tk.E)
        self.tree.column("status", width=340, anchor=tk.W)

        self.tree.tag_configure("waiting", foreground=PALETTE["ink"])
        self.tree.tag_configure("running", foreground=PALETTE["primary"])
        self.tree.tag_configure("ok", foreground=PALETTE["teal"])
        self.tree.tag_configure("warn", foreground=PALETTE["warn"])
        self.tree.tag_configure("error", foreground=PALETTE["danger"])

        ysb = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        xsb = ttk.Scrollbar(tree_wrap, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", lambda _e: self._open_selected())
        self.tree.bind("<Delete>", lambda _e: self._remove_selected())
        self.tree.bind("<Button-3>", self._show_tree_menu)

        self.tree_menu = tk.Menu(self.root, tearoff=0)
        self.tree_menu.add_command(label="打开生成结果", command=self._open_selected)
        self.tree_menu.add_command(label="打开源文件", command=self._open_selected_source)
        self.tree_menu.add_command(label="打开所在文件夹", command=self._open_selected_folder)
        self.tree_menu.add_separator()
        self.tree_menu.add_command(label="查看 PDF 智能体检", command=self._show_selected_inspection)
        self.tree_menu.add_command(label="移除选中行", command=self._remove_selected)

    # ============================================================
    # Tab 2：PDF 工具箱（6 大离线工具）
    # ============================================================

    def _build_pdf_tab(self) -> None:
        parent = self.tab_pdf
        split = tk.Frame(parent, bg=PALETTE["paper"])
        split.pack(fill=tk.BOTH, expand=True)

        # 左侧工具导航栏
        nav_card = self._make_card(split, padx=8, pady=10)
        nav_card.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        nav = nav_card._inner  # type: ignore[attr-defined]
        nav.configure(width=185)
        nav.pack_propagate(False)

        tk.Label(
            nav,
            text="PDF 实用工具",
            bg=PALETTE["card"],
            fg=PALETTE["primary"],
            font=(FONT_FAMILY, 10, "bold"),
        ).pack(anchor=tk.W, padx=6, pady=(0, 8))

        self._pdf_tool_defs = [
            ("merge", "PDF 合并", "多份 PDF 排序拼接"),
            ("split", "拆分与提取页", "按页码或每 N 页拆"),
            ("compress", "PDF 压缩瘦身", "结构清理 + 大图压缩"),
            ("img2pdf", "多图合成 PDF", "多张图片排序成册"),
            ("pagedit", "旋转与删页", "批量旋转或剔除页"),
            ("security", "加密解密与抽图", "AES-256 密码 / 抽图"),
        ]
        self._pdf_nav_btns: dict[str, tk.Button] = {}
        for key, title, desc in self._pdf_tool_defs:
            btn = tk.Button(
                nav,
                text=f"{title}\n{desc}",
                anchor=tk.W,
                justify=tk.LEFT,
                relief=tk.FLAT,
                bd=0,
                padx=10,
                pady=8,
                cursor="hand2",
                font=(FONT_FAMILY, 9),
                command=lambda k=key: self._select_pdf_tool(k),
            )
            btn.pack(fill=tk.X, pady=3)
            self._pdf_nav_btns[key] = btn

        # 右侧工作区 + 底部状态条
        right_col = tk.Frame(split, bg=PALETTE["paper"])
        right_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        work_card = self._make_card(right_col, padx=16, pady=14)
        work_card.pack(fill=tk.BOTH, expand=True)
        self.pdf_work_host = work_card._inner  # type: ignore[attr-defined]

        self._pdf_panels: dict[str, tk.Frame] = {}
        self._build_pdf_merge_panel()
        self._build_pdf_split_panel()
        self._build_pdf_compress_panel()
        self._build_pdf_img2pdf_panel()
        self._build_pdf_pagedit_panel()
        self._build_pdf_security_panel()

        # 底部公共进度与打开结果
        pdf_foot = self._make_card(right_col, padx=14, pady=8)
        pdf_foot.pack(fill=tk.X, pady=(10, 0))
        pf = pdf_foot._inner  # type: ignore[attr-defined]

        row_p = tk.Frame(pf, bg=PALETTE["card"])
        row_p.pack(fill=tk.X)
        self.pdf_progress = ttk.Progressbar(row_p, mode="indeterminate", style="Teal.Horizontal.TProgressbar", length=180)
        self.pdf_progress.pack(side=tk.LEFT)
        self.pdf_status = tk.Label(
            row_p,
            text="就绪：选择左侧工具开始处理（支持直接把 PDF / 图片拖入窗口）。",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=(FONT_FAMILY, 8),
            anchor=tk.W,
        )
        self.pdf_status.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)
        self.btn_pdf_open = ttk.Button(row_p, text="打开结果", style="Soft.TButton", command=self._open_pdf_result, state="disabled")
        self.btn_pdf_open.pack(side=tk.RIGHT)

        self._active_pdf_tool = "merge"
        self._select_pdf_tool("merge")

    def _select_pdf_tool(self, key: str) -> None:
        self._active_pdf_tool = key
        for k, panel in self._pdf_panels.items():
            if k == key:
                panel.pack(fill=tk.BOTH, expand=True)
            else:
                panel.pack_forget()
        for k, btn in self._pdf_nav_btns.items():
            if k == key:
                btn.configure(bg=PALETTE["primary_soft"], fg=PALETTE["primary"], font=(FONT_FAMILY, 9, "bold"))
            else:
                btn.configure(bg=PALETTE["card"], fg=PALETTE["ink"], font=(FONT_FAMILY, 9))

    def _panel_header(self, panel: tk.Frame, title: str, subtitle: str) -> None:
        tk.Label(panel, text=title, bg=PALETTE["card"], fg=PALETTE["primary"], font=(FONT_FAMILY, 12, "bold")).pack(anchor=tk.W)
        tk.Label(panel, text=subtitle, bg=PALETTE["card"], fg=PALETTE["muted"], font=(FONT_FAMILY, 8)).pack(anchor=tk.W, pady=(2, 10))
        tk.Frame(panel, height=1, bg=PALETTE["border"]).pack(fill=tk.X, pady=(0, 10))

    def _make_single_pdf_picker(self, parent: tk.Frame, var: tk.StringVar, info_var: tk.StringVar) -> None:
        row = tk.Frame(parent, bg=PALETTE["card"])
        row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(row, text="源文件：", bg=PALETTE["card"], fg=PALETTE["ink"]).pack(side=tk.LEFT)
        ttk.Entry(row, textvariable=var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))

        def pick() -> None:
            p = filedialog.askopenfilename(title="选择 PDF 文件", filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")])
            if p:
                self._set_single_pdf_var(var, info_var, p)

        ttk.Button(row, text="选择 PDF", style="Soft.TButton", command=pick).pack(side=tk.LEFT)
        tk.Label(parent, textvariable=info_var, bg=PALETTE["subtle"], fg=PALETTE["primary"], font=(FONT_FAMILY, 8), anchor=tk.W, padx=8, pady=5).pack(fill=tk.X, pady=(0, 10))

    def _set_single_pdf_var(self, var: tk.StringVar, info_var: tk.StringVar, path_str: str) -> None:
        var.set(path_str)
        try:
            info = pdftools.inspect_pdf(path_str)
            info_var.set(
                f"体检：{info.page_count} 页 · {pdftools.format_bytes(info.size_bytes)} · "
                f"类型：{info.kind} · 书签：{info.bookmark_count} 条 — {info.recommendation}"
            )
        except Exception as exc:
            info_var.set(f"无法读取 PDF 信息：{exc}")

    def _move_listbox(self, lb: tk.Listbox, delta: int) -> None:
        sel = lb.curselection()
        if not sel:
            return
        idx = sel[0]
        nxt = idx + delta
        if nxt < 0 or nxt >= lb.size():
            return
        val = lb.get(idx)
        lb.delete(idx)
        lb.insert(nxt, val)
        lb.selection_set(nxt)
        lb.see(nxt)

    def _build_pdf_merge_panel(self) -> None:
        p = tk.Frame(self.pdf_work_host, bg=PALETTE["card"])
        self._pdf_panels["merge"] = p
        self._panel_header(p, "PDF 合并", "按列表顺序把多份 PDF 拼接为一份完整文件，自动保留书签并按文件名生成顶层章节目录。")

        bar = tk.Frame(p, bg=PALETTE["card"])
        bar.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(bar, text="＋ 添加 PDF", style="Primary.TButton", command=self._merge_add_files).pack(side=tk.LEFT)
        ttk.Button(bar, text="上移", style="Soft.TButton", command=lambda: self._move_listbox(self.lb_merge, -1)).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text="下移", style="Soft.TButton", command=lambda: self._move_listbox(self.lb_merge, 1)).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Button(bar, text="移除", style="Soft.TButton", command=self._merge_remove).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text="清空", style="Soft.TButton", command=lambda: self.lb_merge.delete(0, tk.END)).pack(side=tk.LEFT, padx=(4, 0))

        box = tk.Frame(p, bg=PALETTE["card"])
        box.pack(fill=tk.BOTH, expand=True)
        self.lb_merge = tk.Listbox(
            box, bg=PALETTE["subtle"], fg=PALETTE["ink"], selectbackground=PALETTE["primary_soft"],
            selectforeground=PALETTE["primary"], relief=tk.FLAT, highlightthickness=1, highlightbackground=PALETTE["border"],
            font=(FONT_FAMILY, 9),
        )
        sb = ttk.Scrollbar(box, orient=tk.VERTICAL, command=self.lb_merge.yview)
        self.lb_merge.configure(yscrollcommand=sb.set)
        self.lb_merge.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        opt = tk.Frame(p, bg=PALETTE["card"])
        opt.pack(fill=tk.X, pady=(10, 0))
        self.var_merge_toc = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="按文件名自动添加顶层书签并保留原书签", variable=self.var_merge_toc).pack(side=tk.LEFT)
        ttk.Button(opt, text="合并并保存为 PDF", style="Teal.TButton", command=self._run_merge).pack(side=tk.RIGHT)

    def _build_pdf_split_panel(self) -> None:
        p = tk.Frame(self.pdf_work_host, bg=PALETTE["card"])
        self._pdf_panels["split"] = p
        self._panel_header(p, "PDF 拆分与按页码提取", "支持抽取指定页码保存为新 PDF，或按固定页数把整本书拆分成多份。")

        self.var_split_src = tk.StringVar()
        self.var_split_info = tk.StringVar(value="请选择一个 PDF 文件（或直接拖入窗口）。")
        self._make_single_pdf_picker(p, self.var_split_src, self.var_split_info)

        self.var_split_mode = tk.StringVar(value="extract")
        r1 = tk.Frame(p, bg=PALETTE["card"])
        r1.pack(fill=tk.X, pady=4)
        ttk.Radiobutton(r1, text="按页码提取为单个新 PDF，页码：", variable=self.var_split_mode, value="extract").pack(side=tk.LEFT)
        self.var_split_pages = tk.StringVar(value="1-10")
        ttk.Entry(r1, textvariable=self.var_split_pages, width=22).pack(side=tk.LEFT, padx=(6, 8))
        tk.Label(r1, text="示例：1-10,15,20-25", bg=PALETTE["card"], fg=PALETTE["light_muted"], font=(FONT_FAMILY, 8)).pack(side=tk.LEFT)

        r2 = tk.Frame(p, bg=PALETTE["card"])
        r2.pack(fill=tk.X, pady=4)
        ttk.Radiobutton(r2, text="按固定页数拆分为多个 PDF，每份：", variable=self.var_split_mode, value="chunks").pack(side=tk.LEFT)
        self.var_split_chunk = tk.StringVar(value="20")
        ttk.Entry(r2, textvariable=self.var_split_chunk, width=8).pack(side=tk.LEFT, padx=(6, 4))
        tk.Label(r2, text="页", bg=PALETTE["card"], fg=PALETTE["ink"]).pack(side=tk.LEFT)

        act = tk.Frame(p, bg=PALETTE["card"])
        act.pack(fill=tk.X, pady=(16, 0))
        ttk.Button(act, text="开始拆分 / 提取", style="Teal.TButton", command=self._run_split).pack(side=tk.LEFT)

    def _build_pdf_compress_panel(self) -> None:
        p = tk.Frame(self.pdf_work_host, bg=PALETTE["card"])
        self._pdf_panels["compress"] = p
        self._panel_header(p, "PDF 压缩瘦身", "清理冗余对象流并对嵌入大图智能重采样（自动跳过透明印章防黑底），输出前后体积对比。")

        self.var_comp_src = tk.StringVar()
        self.var_comp_info = tk.StringVar(value="请选择要压缩的 PDF 文件（或直接拖入窗口）。")
        self._make_single_pdf_picker(p, self.var_comp_src, self.var_comp_info)

        self.var_comp_level = tk.StringVar(value="standard")
        for val, lbl in [
            ("light", "轻度（无损结构清理 + 流压缩，画质零损失）"),
            ("standard", "标准（推荐：冗余清理 + 嵌入大图按 1600px / 78 质量重压缩）"),
            ("strong", "极限（强瘦身：大图按 1100px / 60 质量压缩，适合邮件/上传限额）"),
        ]:
            ttk.Radiobutton(p, text=lbl, variable=self.var_comp_level, value=val).pack(anchor=tk.W, pady=4)

        act = tk.Frame(p, bg=PALETTE["card"])
        act.pack(fill=tk.X, pady=(14, 0))
        ttk.Button(act, text="压缩并另存为 PDF", style="Teal.TButton", command=self._run_compress).pack(side=tk.LEFT)

    def _build_pdf_img2pdf_panel(self) -> None:
        p = tk.Frame(self.pdf_work_host, bg=PALETTE["card"])
        self._pdf_panels["img2pdf"] = p
        self._panel_header(p, "多图合成 PDF", "把多张照片、扫描图或讲义截图按顺序合成为一本整齐的 PDF，自动校正手机拍照旋转方向。")

        bar = tk.Frame(p, bg=PALETTE["card"])
        bar.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(bar, text="＋ 添加图片", style="Primary.TButton", command=self._img2pdf_add_files).pack(side=tk.LEFT)
        ttk.Button(bar, text="上移", style="Soft.TButton", command=lambda: self._move_listbox(self.lb_imgs, -1)).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text="下移", style="Soft.TButton", command=lambda: self._move_listbox(self.lb_imgs, 1)).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Button(bar, text="移除", style="Soft.TButton", command=self._img2pdf_remove).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text="清空", style="Soft.TButton", command=lambda: self.lb_imgs.delete(0, tk.END)).pack(side=tk.LEFT, padx=(4, 0))

        box = tk.Frame(p, bg=PALETTE["card"])
        box.pack(fill=tk.BOTH, expand=True)
        self.lb_imgs = tk.Listbox(
            box, bg=PALETTE["subtle"], fg=PALETTE["ink"], selectbackground=PALETTE["primary_soft"],
            selectforeground=PALETTE["primary"], relief=tk.FLAT, highlightthickness=1, highlightbackground=PALETTE["border"],
            font=(FONT_FAMILY, 9),
        )
        sb = ttk.Scrollbar(box, orient=tk.VERTICAL, command=self.lb_imgs.yview)
        self.lb_imgs.configure(yscrollcommand=sb.set)
        self.lb_imgs.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        opt = tk.Frame(p, bg=PALETTE["card"])
        opt.pack(fill=tk.X, pady=(10, 0))
        self.var_multi_img_mode = tk.StringVar(value="a4")
        ttk.Radiobutton(opt, text="统一 A4 自动居中适配", variable=self.var_multi_img_mode, value="a4").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(opt, text="按原图尺寸排版", variable=self.var_multi_img_mode, value="fit").pack(side=tk.LEFT)
        ttk.Button(opt, text="合成为 PDF", style="Teal.TButton", command=self._run_multi_img2pdf).pack(side=tk.RIGHT)

    def _build_pdf_pagedit_panel(self) -> None:
        p = tk.Frame(self.pdf_work_host, bg=PALETTE["card"])
        self._pdf_panels["pagedit"] = p
        self._panel_header(p, "PDF 页面旋转与删页", "批量修正歪斜扫描页的方向，或剔除空白页、广告页并另存新文件（绝不覆盖原文件）。")

        self.var_edit_src = tk.StringVar()
        self.var_edit_info = tk.StringVar(value="请选择要处理的 PDF 文件（或直接拖入窗口）。")
        self._make_single_pdf_picker(p, self.var_edit_src, self.var_edit_info)

        self.var_edit_mode = tk.StringVar(value="rotate")
        r1 = tk.Frame(p, bg=PALETTE["card"])
        r1.pack(fill=tk.X, pady=4)
        ttk.Radiobutton(r1, text="旋转页面，角度：", variable=self.var_edit_mode, value="rotate").pack(side=tk.LEFT)
        self.var_rot_angle = tk.StringVar(value="顺时针 90°")
        ttk.Combobox(
            r1, textvariable=self.var_rot_angle, state="readonly", width=14,
            values=["顺时针 90°", "旋转 180°", "逆时针 90°"],
        ).pack(side=tk.LEFT, padx=(6, 12))
        tk.Label(r1, text="作用页码：", bg=PALETTE["card"], fg=PALETTE["muted"]).pack(side=tk.LEFT)
        self.var_rot_pages = tk.StringVar(value="all")
        ttk.Entry(r1, textvariable=self.var_rot_pages, width=16).pack(side=tk.LEFT, padx=(4, 0))

        r2 = tk.Frame(p, bg=PALETTE["card"])
        r2.pack(fill=tk.X, pady=6)
        ttk.Radiobutton(r2, text="删除指定页码（如 1,3-5）：", variable=self.var_edit_mode, value="delete").pack(side=tk.LEFT)
        self.var_del_pages = tk.StringVar(value="")
        ttk.Entry(r2, textvariable=self.var_del_pages, width=20).pack(side=tk.LEFT, padx=(6, 0))

        act = tk.Frame(p, bg=PALETTE["card"])
        act.pack(fill=tk.X, pady=(16, 0))
        ttk.Button(act, text="执行并另存为 PDF", style="Teal.TButton", command=self._run_pagedit).pack(side=tk.LEFT)

    def _build_pdf_security_panel(self) -> None:
        p = tk.Frame(self.pdf_work_host, bg=PALETTE["card"])
        self._pdf_panels["security"] = p
        self._panel_header(p, "PDF 加密、解密与内嵌图片提取", "支持 AES-256 添加密码、凭密码解除限制，以及一键把 PDF 里的全部原始内嵌图片导出到文件夹。")

        self.var_sec_src = tk.StringVar()
        self.var_sec_info = tk.StringVar(value="请选择 PDF 文件（或直接拖入窗口）。")
        self._make_single_pdf_picker(p, self.var_sec_src, self.var_sec_info)

        pw_row = tk.Frame(p, bg=PALETTE["card"])
        pw_row.pack(fill=tk.X, pady=6)
        tk.Label(pw_row, text="密码（加密/解密用）：", bg=PALETTE["card"], fg=PALETTE["ink"]).pack(side=tk.LEFT)
        self.var_sec_pw = tk.StringVar()
        ttk.Entry(pw_row, textvariable=self.var_sec_pw, show="●", width=26).pack(side=tk.LEFT, padx=(6, 0))

        act = tk.Frame(p, bg=PALETTE["card"])
        act.pack(fill=tk.X, pady=(14, 0))
        ttk.Button(act, text="AES-256 加密另存", style="Primary.TButton", command=lambda: self._run_security("encrypt")).pack(side=tk.LEFT)
        ttk.Button(act, text="输入密码解密另存", style="Teal.TButton", command=lambda: self._run_security("decrypt")).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(act, text="提取全部内嵌图片", style="Soft.TButton", command=lambda: self._run_security("extract_imgs")).pack(side=tk.LEFT, padx=(10, 0))

    # ============================================================
    # Tab 3：转换矩阵与环境
    # ============================================================

    def _build_env_tab(self) -> None:
        parent = self.tab_env

        # 转换矩阵卡片
        m_card = self._make_card(parent, padx=12, pady=10)
        m_card.pack(fill=tk.BOTH, expand=True)
        mc = m_card._inner  # type: ignore[attr-defined]

        m_head = tk.Frame(mc, bg=PALETTE["card"])
        m_head.pack(fill=tk.X, pady=(0, 8))
        tk.Label(m_head, text="当前转换矩阵（conversions.json）", bg=PALETTE["card"], fg=PALETTE["primary"], font=(FONT_FAMILY, 10, "bold")).pack(side=tk.LEFT)
        ttk.Button(m_head, text="恢复默认矩阵", style="Coral.TButton", command=self._reset_config).pack(side=tk.RIGHT)
        ttk.Button(m_head, text="重新加载", style="Soft.TButton", command=self._reload_config).pack(side=tk.RIGHT, padx=(0, 6))
        ttk.Button(m_head, text="编辑配置文件", style="Soft.TButton", command=self._open_config).pack(side=tk.RIGHT, padx=(0, 6))

        mt_wrap = tk.Frame(mc, bg=PALETTE["card"])
        mt_wrap.pack(fill=tk.BOTH, expand=True)
        self.matrix_tree = ttk.Treeview(
            mt_wrap, columns=("from", "to", "engine", "opts"), show="headings", style="Book.Treeview", height=6
        )
        self.matrix_tree.heading("from", text="输入类型")
        self.matrix_tree.heading("to", text="输出类型")
        self.matrix_tree.heading("engine", text="内置引擎")
        self.matrix_tree.heading("opts", text="默认参数")
        self.matrix_tree.column("from", width=150)
        self.matrix_tree.column("to", width=170)
        self.matrix_tree.column("engine", width=140)
        self.matrix_tree.column("opts", width=400)
        msb = ttk.Scrollbar(mt_wrap, orient=tk.VERTICAL, command=self.matrix_tree.yview)
        self.matrix_tree.configure(yscrollcommand=msb.set)
        self.matrix_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        msb.pack(side=tk.RIGHT, fill=tk.Y)

        # 环境体检卡片
        e_card = self._make_card(parent, padx=12, pady=10)
        e_card.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        ec = e_card._inner  # type: ignore[attr-defined]

        e_head = tk.Frame(ec, bg=PALETTE["card"])
        e_head.pack(fill=tk.X, pady=(0, 8))
        tk.Label(e_head, text="本机引擎与环境体检", bg=PALETTE["card"], fg=PALETTE["teal"], font=(FONT_FAMILY, 10, "bold")).pack(side=tk.LEFT)
        ttk.Button(e_head, text="重新检测", style="Soft.TButton", command=self._refresh_env_tab).pack(side=tk.RIGHT)

        et_wrap = tk.Frame(ec, bg=PALETTE["card"])
        et_wrap.pack(fill=tk.BOTH, expand=True)
        self.env_tree = ttk.Treeview(
            et_wrap, columns=("comp", "state", "detail"), show="headings", style="Book.Treeview", height=6
        )
        self.env_tree.heading("comp", text="引擎 / 组件")
        self.env_tree.heading("state", text="状态")
        self.env_tree.heading("detail", text="路径与说明")
        self.env_tree.column("comp", width=180)
        self.env_tree.column("state", width=90, anchor=tk.CENTER)
        self.env_tree.column("detail", width=590)
        self.env_tree.tag_configure("ok", foreground=PALETTE["teal"])
        self.env_tree.tag_configure("miss", foreground=PALETTE["coral"])
        esb = ttk.Scrollbar(et_wrap, orient=tk.VERTICAL, command=self.env_tree.yview)
        self.env_tree.configure(yscrollcommand=esb.set)
        self.env_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        esb.pack(side=tk.RIGHT, fill=tk.Y)

    # ---------- 拖放分发 ----------

    def _on_files_dropped(self, dropped: list[str]) -> None:
        tab_idx = self.notebook.index(self.notebook.select())
        expanded: list[str] = []
        recursive = bool(self.var_recursive.get())
        for raw in dropped:
            p = Path(raw)
            if p.is_dir():
                it = p.rglob("*") if recursive else p.iterdir()
                for child in it:
                    if child.is_file():
                        expanded.append(str(child))
            elif p.is_file():
                expanded.append(str(p))

        if not expanded:
            return

        if tab_idx == self.notebook.index(self.editor):
            self.editor.load(expanded[0])
            return
        if tab_idx == 1:
            self._handle_pdf_tab_drop(expanded)
        else:
            if tab_idx != 0:
                self.notebook.select(0)
            self._add_files(expanded)

    def _handle_pdf_tab_drop(self, paths: list[str]) -> None:
        tool = self._active_pdf_tool
        pdfs = [p for p in paths if Path(p).suffix.lower() == ".pdf"]
        imgs = [p for p in paths if Path(p).suffix.lower() in IMAGE_EXTS]

        if tool == "merge":
            existing = set(self.lb_merge.get(0, tk.END))
            added = 0
            for p in pdfs:
                if p not in existing:
                    self.lb_merge.insert(tk.END, p)
                    existing.add(p)
                    added += 1
            if added:
                self.pdf_status.configure(text=f"已拖入 {added} 份 PDF 到合并列表。")
        elif tool == "img2pdf":
            existing = set(self.lb_imgs.get(0, tk.END))
            added = 0
            for p in imgs:
                if p not in existing:
                    self.lb_imgs.insert(tk.END, p)
                    existing.add(p)
                    added += 1
            if added:
                self.pdf_status.configure(text=f"已拖入 {added} 张图片到合成列表。")
        elif pdfs:
            first = pdfs[0]
            mapping = {
                "split": (self.var_split_src, self.var_split_info),
                "compress": (self.var_comp_src, self.var_comp_info),
                "pagedit": (self.var_edit_src, self.var_edit_info),
                "security": (self.var_sec_src, self.var_sec_info),
            }
            if tool in mapping:
                var, info_var = mapping[tool]
                self._set_single_pdf_var(var, info_var, first)
                self.pdf_status.configure(text=f"已载入：{Path(first).name}")

    # ---------- Tab 1：处理栏与动态参数 ----------

    def _list_types(self) -> list[str]:
        types: list[str] = []
        for iid in self.tree.get_children():
            p = self._row_paths.get(iid)
            key = type_of(p) if p else None
            if key and key not in types:
                types.append(key)
        return types

    def _refresh_bar(self) -> None:
        types = self._list_types()
        if not types:
            self.var_current.set("（还没有文件）")
            options = list(OUTPUT_LABELS)
            hint = "提示：支持直接拖入文件/文件夹，添加后自动显示该类型支持的输出格式。"
        elif len(types) == 1:
            self.var_current.set(TYPE_LABELS[types[0]])
            options = outputs_for(types[0], self.rules)
            hint = ""
        else:
            self.var_current.set("多种类型（" + "、".join(TYPE_LABELS[t] for t in types) + "）")
            options = common_outputs(types, self.rules)
            hint = "列表中包含多种格式，这里只列出它们共同支持的输出方向。"

        labels = [OUTPUT_LABELS[k] for k in options]
        self.combo_output.configure(values=labels)
        if labels:
            self.combo_output.configure(state="readonly")
            if self.var_output.get() not in labels:
                self.var_output.set(labels[0])
        else:
            self.var_output.set("")
            self.combo_output.configure(state="disabled")
            hint = "当前混合文件没有共同的输出格式，可移除不同类型后分批转换。"

        self.hint.configure(
            text=hint,
            fg=(PALETTE["coral"] if not labels else PALETTE["muted"]),
        )
        self._on_output_change()

    def _current_target(self) -> str | None:
        label = self.var_output.get()
        for key, text in OUTPUT_LABELS.items():
            if text == label:
                return key
        return None

    def _on_output_change(self) -> None:
        for row in (self.images_row, self.pages_row, self.render_row, self.djvu_row, self.imgconv_row, self.img2pdf_row):
            row.pack_forget()
        self.ocr_tier_box.pack_forget()

        target = self._current_target()
        types = self._list_types()
        has_pdf = ("pdf" in types) or (not types)

        if target == "md":
            self.images_row.pack(fill=tk.X, pady=(0, 4))
            if has_pdf:
                self.pages_row.pack(fill=tk.X)
                self.pages_tip.configure(text="如 1-10、3,5,8；文字层秒级导出")
        elif target == "md_ocr":
            self.pages_row.pack(fill=tk.X)
            self.ocr_tier_box.pack(side=tk.LEFT)
            self.pages_tip.configure(text="CPU 约 1-2 分钟/页，建议先抽几页试跑")
            if self.var_all_pages.get() and self.var_pages.get().strip() == "":
                self.var_pages.set("1-10")
        elif target == "images":
            self.render_row.pack(fill=tk.X, pady=(0, 4))
            if has_pdf:
                self.pages_row.pack(fill=tk.X)
                self.pages_tip.configure(text="可只导出指定页，留空/勾选全部则导整本")
        elif target == "djvu":
            self.djvu_row.pack(fill=tk.X)
        elif target == "img_convert":
            self.imgconv_row.pack(fill=tk.X)
        elif target == "pdf" and types == ["image"]:
            self.img2pdf_row.pack(fill=tk.X)

        self._toggle_pages()

    def _toggle_pages(self) -> None:
        self.pages_entry.configure(state="disabled" if self.var_all_pages.get() else "normal")

    def _pages_value(self) -> str | None:
        if self.var_all_pages.get():
            return "all"
        text = self.var_pages.get().strip().replace("，", ",").replace(" ", "")
        if not re.fullmatch(r"[0-9,-]+", text or ""):
            messagebox.showwarning("页码范围", "页码范围只能写数字、逗号和连字符，例如 1-10 或 3,5,8。")
            return None
        return text

    # ---------- Tab 1：文件列表与 PDF 自动体检 ----------

    def _pick_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS))
        paths = filedialog.askopenfilenames(
            title="选择要处理的文件",
            filetypes=[("支持的文件", exts), ("所有文件", "*.*")],
        )
        if paths:
            self._add_files(paths)

    def _pick_folder(self) -> None:
        folder = filedialog.askdirectory(title="选择文件夹")
        if not folder:
            return
        base = Path(folder)
        it = base.rglob("*") if self.var_recursive.get() else base.iterdir()
        found = [str(p) for p in it if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
        if not found:
            messagebox.showinfo("提示", "该文件夹里没有找到支持格式的文件。")
            return
        self._add_files(found)

    def _add_files(self, paths: list[str] | tuple[str, ...]) -> None:
        existing = {str(p) for p in self._row_paths.values()}
        added_pdfs: list[tuple[str, Path]] = []
        skipped = 0
        for raw in paths:
            path = Path(raw)
            if not path.is_file():
                continue
            type_key = type_of(path)
            if type_key is None:
                skipped += 1
                continue
            resolved = path.resolve()
            if str(resolved) in existing:
                continue
            existing.add(str(resolved))
            sz_txt = pdftools.format_bytes(resolved.stat().st_size)
            info_txt = "PDF · 体检中…" if type_key == "pdf" else TYPE_LABELS[type_key]
            iid = self.tree.insert("", tk.END, values=(resolved.name, info_txt, sz_txt, "等待中"), tags=("waiting",))
            self._row_paths[iid] = resolved
            if type_key == "pdf":
                added_pdfs.append((iid, resolved))

        self._refresh_bar()
        self._update_count(skipped=skipped)
        if added_pdfs:
            threading.Thread(target=self._inspect_pdfs_async, args=(added_pdfs,), daemon=True).start()

    def _inspect_pdfs_async(self, pairs: list[tuple[str, Path]]) -> None:
        for iid, path in pairs:
            try:
                info = pdftools.inspect_pdf(path)
                self.queue.put(("inspect", iid, info))
            except Exception:
                self.queue.put(("inspect_err", iid, "PDF"))

    def _remove_selected(self) -> None:
        for iid in self.tree.selection():
            self._row_paths.pop(iid, None)
            self._row_outputs.pop(iid, None)
            self._pdf_inspections.pop(iid, None)
            self.tree.delete(iid)
        self._refresh_bar()
        self._update_count()

    def _clear_files(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._row_paths.clear()
        self._row_outputs.clear()
        self._pdf_inspections.clear()
        self._refresh_bar()
        self._update_count()

    def _update_count(self, skipped: int = 0) -> None:
        count = len(self.tree.get_children())
        msg = f"共 {count} 个文件待处理。" if count else "就绪：拖入文件或点击「＋ 添加文件」。"
        if skipped:
            msg += f"（已忽略 {skipped} 个不支持的格式）"
        self.status.configure(text=msg)

    def _show_tree_menu(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            self.tree_menu.tk_popup(event.x_root, event.y_root)

    def _open_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        target = self._row_outputs.get(iid) or self._row_paths.get(iid)
        if target and not target.exists():
            target = target.parent
        if target and target.exists():
            try:
                os.startfile(str(target))  # type: ignore[attr-defined]
            except OSError as exc:
                messagebox.showerror("错误", f"无法打开：{exc}")

    def _open_selected_source(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        src = self._row_paths.get(sel[0])
        if src and src.exists():
            os.startfile(str(src))  # type: ignore[attr-defined]

    def _open_selected_folder(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        target = self._row_outputs.get(iid) or self._row_paths.get(iid)
        if target:
            folder = target if target.is_dir() else target.parent
            if folder.exists():
                os.startfile(str(folder))  # type: ignore[attr-defined]

    def _show_selected_inspection(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("PDF 智能体检", "请先在列表中选中一个 PDF 文件。")
            return
        iid = sel[0]
        src = self._row_paths.get(iid)
        if not src or type_of(src) != "pdf":
            messagebox.showinfo("PDF 智能体检", "选中的文件不是 PDF。")
            return
        info = self._pdf_inspections.get(iid)
        if info is None:
            try:
                info = pdftools.inspect_pdf(src)
                self._pdf_inspections[iid] = info
            except Exception as exc:
                messagebox.showerror("体检失败", str(exc))
                return
        detail = (
            f"文件：{info.path.name}\n"
            f"大小：{pdftools.format_bytes(info.size_bytes)}\n"
            f"页数：{info.page_count} 页（书签：{info.bookmark_count} 条）\n"
            f"抽样均值：{info.avg_chars:.0f} 字/页 · 含图页占比：{info.image_pages_ratio * 100:.0f}%\n"
            f"判定类型：{info.kind}\n\n"
            f"路线建议：{info.recommendation}"
        )
        messagebox.showinfo("PDF 智能体检报告", detail)

    # ---------- Tab 1：输出目录与转换执行 ----------

    def _toggle_out_dir(self) -> None:
        if self.var_same_dir.get():
            self.out_entry.configure(state="disabled")
            self.btn_out_dir.configure(state="disabled")
        else:
            self.out_entry.configure(state="normal")
            self.btn_out_dir.configure(state="normal")
            if not self.out_entry.get():
                self._pick_out_dir()

    def _pick_out_dir(self) -> None:
        folder = filedialog.askdirectory(title="选择输出目录")
        if folder:
            self.out_entry.delete(0, tk.END)
            self.out_entry.insert(0, folder)

    def _get_out_dir(self) -> Path | None:
        if self.var_same_dir.get():
            return None
        text = self.out_entry.get().strip()
        if not text:
            messagebox.showwarning("提示", "请先选择输出目录。")
            return None
        return Path(text)

    def _cancel_convert(self) -> None:
        if not self._converting:
            return
        self.cancel_event.set()
        self.btn_cancel.configure(state="disabled")
        self.status.configure(text="正在取消…（当前文件完成后立即停止）")

    def _build_runtime_options(self, rule: dict, pages: str | None) -> dict:
        opts = dict(rule.get("options") or {})
        eng = rule.get("engine")
        if eng in ("pdf_text", "mineru", "pdf2images") and pages is not None:
            opts["pages"] = pages
        if eng == "mineru":
            opts["tier"] = self.var_ocr_tier.get() or "basic"
            opts["_cancel_event"] = self.cancel_event
        elif eng in ("pdf2images", "ppt2images"):
            opts["dpi"] = int(self.var_dpi.get() or 150)
            opts["format"] = self.var_render_fmt.get() or "png"
        elif eng == "pdf2djvu":
            preset = self.var_djvu_preset.get()
            if preset == "light":
                opts.update({"dpi": 150, "monochrome": False})
            elif preset == "mono":
                opts.update({"dpi": 300, "monochrome": True})
            else:
                opts.update({"dpi": 300, "monochrome": False})
        elif eng == "image_convert":
            opts["format"] = self.var_img_fmt.get() or "jpg"
            opts["quality"] = int(self.var_img_quality.get() or 85)
            me = self.var_img_maxedge.get()
            opts["max_edge"] = int(me) if me.isdigit() else 0
        elif eng == "image2pdf":
            opts["page_mode"] = self.var_img2pdf_mode.get() or "fit"
        return opts

    def _start_convert(self) -> None:
        if self._converting:
            return
        iids = list(self.tree.get_children())
        if not iids:
            messagebox.showinfo("提示", "请先添加要处理的文件。")
            return
        target = self._current_target()
        if target is None:
            messagebox.showinfo("提示", "请先选择输出类型。")
            return
        out_dir = self._get_out_dir()
        if out_dir is None and not self.var_same_dir.get():
            return

        images_mode = self.var_images.get()
        skip_existing = bool(self.var_skip_existing.get())
        pages: str | None = None
        types = self._list_types()
        if target in ("md", "md_ocr", "images") and "pdf" in types:
            pages = self._pages_value()
            if pages is None:
                return
            if target == "md_ocr" and pages == "all" and not messagebox.askyesno(
                "整本书 OCR",
                "整本书会逐页离线 OCR，CPU 上每页约 1-2 分钟，几百页需要数小时。\n确定要对整本执行 OCR 吗？",
            ):
                return

        rows_data = [(iid, self._row_paths[iid]) for iid in iids if iid in self._row_paths]
        if not skip_existing:
            existing = []
            for _iid, src in rows_data:
                rule = find_rule(self.rules, type_of(src), target)
                if not rule:
                    continue
                r_copy = dict(rule)
                r_copy["options"] = self._build_runtime_options(rule, pages)
                exp = _expected_output(r_copy, src, out_dir)
                if exp is not None and exp.exists():
                    existing.append(exp)
            if existing:
                sample = "\n".join(p.name for p in existing[:6])
                if not messagebox.askyesno(
                    "输出已存在",
                    f"有 {len(existing)} 个结果将被覆盖：\n{sample}\n\n（勾选「跳过已存在」可自动跳过）确定继续？",
                ):
                    return

        self._save_settings()
        self.cancel_event.clear()
        self._converting = True
        self.btn_start.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.progress.configure(maximum=len(rows_data), value=0)
        self.status.configure(text=f"正在处理 0 / {len(rows_data)}…")

        def worker() -> None:
            ok = fail = skipped = done_cnt = 0
            total = len(rows_data)

            def process_one(iid: str, src: Path) -> None:
                nonlocal ok, fail, skipped, done_cnt
                self.queue.put(("running", iid, f"处理中 ({done_cnt + 1}/{total})…"))
                try:
                    rule = find_rule(self.rules, type_of(src), target)
                    if rule is None:
                        raise RuntimeError(f"{TYPE_LABELS.get(type_of(src) or '', '')} 不支持输出 {OUTPUT_LABELS.get(target, target)}")
                    r_copy = dict(rule)
                    r_copy["options"] = self._build_runtime_options(rule, pages)
                    exp = _expected_output(r_copy, src, out_dir)
                    if skip_existing and exp is not None and exp.exists():
                        self.queue.put(("skipped", iid, str(exp)))
                        skipped += 1
                        return
                    out, warn = run_conversion(r_copy, src, out_dir, images_mode)
                    self.queue.put(("done", iid, str(out), warn))
                    ok += 1
                except Exception as exc:
                    if "已取消" in str(exc):
                        return
                    self.queue.put(("error", iid, str(exc)))
                    fail += 1
                finally:
                    done_cnt += 1
                    self.queue.put(("progress", done_cnt, total))

            if target == "md_ocr" and len(rows_data) > 1 and not skip_existing:
                try:
                    rule = find_rule(self.rules, "pdf", "md_ocr") or {"engine": "mineru"}
                    opts = self._build_runtime_options(rule, pages)
                    path_to_iid = {str(src): iid for iid, src in rows_data}
                    for iid, _ in rows_data:
                        self.queue.put(("running", iid, "批量 OCR 识别中…"))
                    results = convert_batch_mineru(
                        [str(src) for _, src in rows_data], out_dir, opts, images_mode, self.cancel_event
                    )
                    for src_str, out_str, warn, err in results:
                        iid = path_to_iid.get(str(Path(src_str).resolve()), "")
                        if out_str:
                            self.queue.put(("done", iid, out_str, warn))
                            ok += 1
                        else:
                            self.queue.put(("error", iid, err or "失败"))
                            fail += 1
                        done_cnt += 1
                        self.queue.put(("progress", done_cnt, total))
                except Exception as exc:
                    if "已取消" not in str(exc):
                        for iid, src in rows_data:
                            if self.cancel_event.is_set():
                                break
                            process_one(iid, src)
            else:
                for iid, src in rows_data:
                    if self.cancel_event.is_set():
                        break
                    process_one(iid, src)

            summary = f"完成 {ok} 个"
            if skipped:
                summary += f"，跳过 {skipped} 个"
            if fail:
                summary += f"，失败 {fail} 个"
            if self.cancel_event.is_set():
                self.queue.put(("cancelled", f"已取消（{summary}）。"))
            else:
                self.queue.put(("finished", f"处理完成：{summary}。"))

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Tab 2：PDF 工具箱执行 ----------

    def _run_pdf_job(self, label: str, fn) -> None:
        if self._pdf_busy:
            messagebox.showinfo("提示", "当前有 PDF 任务正在执行，请稍候。")
            return
        self._pdf_busy = True
        self.pdf_progress.start(12)
        self.pdf_status.configure(text=f"正在执行：{label}…")
        self.btn_pdf_open.configure(state="disabled")

        def worker() -> None:
            try:
                out_path, note = fn()
                self.queue.put(("pdf_done", label, str(out_path), note))
            except Exception as exc:
                self.queue.put(("pdf_err", label, str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _merge_add_files(self) -> None:
        paths = filedialog.askopenfilenames(title="选择要合并的 PDF", filetypes=[("PDF 文件", "*.pdf")])
        existing = set(self.lb_merge.get(0, tk.END))
        for p in paths:
            if p not in existing:
                self.lb_merge.insert(tk.END, p)
                existing.add(p)

    def _merge_remove(self) -> None:
        for idx in reversed(self.lb_merge.curselection()):
            self.lb_merge.delete(idx)

    def _run_merge(self) -> None:
        files = list(self.lb_merge.get(0, tk.END))
        if len(files) < 2:
            messagebox.showwarning("PDF 合并", "请至少添加 2 份 PDF 文件。")
            return
        first = Path(files[0])
        out = filedialog.asksaveasfilename(
            title="保存合并后的 PDF",
            initialdir=str(first.parent),
            initialfile=f"{first.stem}_合并.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF 文件", "*.pdf")],
        )
        if not out:
            return
        add_toc = bool(self.var_merge_toc.get())
        self._run_pdf_job("PDF 合并", lambda: pdftools.merge_pdfs(files, out, add_bookmarks=add_toc))

    def _run_split(self) -> None:
        src = self.var_split_src.get().strip()
        if not src or not Path(src).is_file():
            messagebox.showwarning("PDF 拆分", "请先选择一个有效的 PDF 文件。")
            return
        src_p = Path(src)
        if self.var_split_mode.get() == "extract":
            pages = self.var_split_pages.get().strip()
            out = filedialog.asksaveasfilename(
                title="保存提取的 PDF",
                initialdir=str(src_p.parent),
                initialfile=f"{src_p.stem}_提取.pdf",
                defaultextension=".pdf",
                filetypes=[("PDF 文件", "*.pdf")],
            )
            if not out:
                return
            self._run_pdf_job("按页码提取 PDF", lambda: pdftools.split_pdf_extract(src_p, pages, out))
        else:
            try:
                chunk = int(self.var_split_chunk.get().strip())
                if chunk < 1:
                    raise ValueError
            except ValueError:
                messagebox.showwarning("PDF 拆分", "每份页数必须是大于 0 的整数。")
                return
            out_dir = filedialog.askdirectory(title="选择拆分结果存放文件夹", initialdir=str(src_p.parent))
            if not out_dir:
                return
            target_dir = Path(out_dir) / f"{src_p.stem}_拆分"
            self._run_pdf_job("按固定页数拆分 PDF", lambda: pdftools.split_pdf_chunks(src_p, chunk, target_dir))

    def _run_compress(self) -> None:
        src = self.var_comp_src.get().strip()
        if not src or not Path(src).is_file():
            messagebox.showwarning("PDF 压缩", "请先选择一个有效的 PDF 文件。")
            return
        src_p = Path(src)
        out = filedialog.asksaveasfilename(
            title="保存压缩后的 PDF",
            initialdir=str(src_p.parent),
            initialfile=f"{src_p.stem}_压缩.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF 文件", "*.pdf")],
        )
        if not out:
            return
        level = self.var_comp_level.get()
        self._run_pdf_job("PDF 压缩瘦身", lambda: pdftools.compress_pdf(src_p, out, level=level))

    def _img2pdf_add_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(IMAGE_EXTS))
        paths = filedialog.askopenfilenames(title="选择要合成 PDF 的图片", filetypes=[("图片文件", exts), ("所有文件", "*.*")])
        existing = set(self.lb_imgs.get(0, tk.END))
        for p in paths:
            if p not in existing:
                self.lb_imgs.insert(tk.END, p)
                existing.add(p)

    def _img2pdf_remove(self) -> None:
        for idx in reversed(self.lb_imgs.curselection()):
            self.lb_imgs.delete(idx)

    def _run_multi_img2pdf(self) -> None:
        imgs = list(self.lb_imgs.get(0, tk.END))
        if not imgs:
            messagebox.showwarning("多图合成 PDF", "请先添加至少 1 张图片。")
            return
        first = Path(imgs[0])
        out = filedialog.asksaveasfilename(
            title="保存合成的 PDF",
            initialdir=str(first.parent),
            initialfile=f"{first.stem}_合集.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF 文件", "*.pdf")],
        )
        if not out:
            return
        mode = self.var_multi_img_mode.get()
        self._run_pdf_job("多图合成 PDF", lambda: pdftools.images_to_pdf(imgs, out, page_mode=mode))

    def _run_pagedit(self) -> None:
        src = self.var_edit_src.get().strip()
        if not src or not Path(src).is_file():
            messagebox.showwarning("旋转与删页", "请先选择一个有效的 PDF 文件。")
            return
        src_p = Path(src)
        if self.var_edit_mode.get() == "rotate":
            angle_map = {"顺时针 90°": 90, "旋转 180°": 180, "逆时针 90°": 270}
            angle = angle_map.get(self.var_rot_angle.get(), 90)
            pages = self.var_rot_pages.get().strip() or "all"
            out = filedialog.asksaveasfilename(
                title="保存旋转后的 PDF",
                initialdir=str(src_p.parent),
                initialfile=f"{src_p.stem}_旋转.pdf",
                defaultextension=".pdf",
                filetypes=[("PDF 文件", "*.pdf")],
            )
            if not out:
                return
            self._run_pdf_job("旋转 PDF 页面", lambda: pdftools.rotate_pdf(src_p, angle, pages, out))
        else:
            pages = self.var_del_pages.get().strip()
            if not pages:
                messagebox.showwarning("删除页面", "请输入要删除的页码范围（例如 1,3-5）。")
                return
            out = filedialog.asksaveasfilename(
                title="保存删页后的 PDF",
                initialdir=str(src_p.parent),
                initialfile=f"{src_p.stem}_删页.pdf",
                defaultextension=".pdf",
                filetypes=[("PDF 文件", "*.pdf")],
            )
            if not out:
                return
            self._run_pdf_job("删除 PDF 页面", lambda: pdftools.delete_pdf_pages(src_p, pages, out))

    def _run_security(self, action: str) -> None:
        src = self.var_sec_src.get().strip()
        if not src or not Path(src).is_file():
            messagebox.showwarning("加密解密与抽图", "请先选择一个有效的 PDF 文件。")
            return
        src_p = Path(src)
        pw = self.var_sec_pw.get()
        if action == "encrypt":
            if not pw:
                messagebox.showwarning("PDF 加密", "请先在密码框中输入要设置的密码。")
                return
            out = filedialog.asksaveasfilename(
                title="保存加密后的 PDF",
                initialdir=str(src_p.parent),
                initialfile=f"{src_p.stem}_已加密.pdf",
                defaultextension=".pdf",
                filetypes=[("PDF 文件", "*.pdf")],
            )
            if not out:
                return
            self._run_pdf_job("AES-256 加密 PDF", lambda: pdftools.encrypt_pdf(src_p, pw, out))
        elif action == "decrypt":
            out = filedialog.asksaveasfilename(
                title="保存解密后的 PDF",
                initialdir=str(src_p.parent),
                initialfile=f"{src_p.stem}_已解密.pdf",
                defaultextension=".pdf",
                filetypes=[("PDF 文件", "*.pdf")],
            )
            if not out:
                return
            self._run_pdf_job("解密 PDF", lambda: pdftools.decrypt_pdf(src_p, pw, out))
        else:
            out_dir = filedialog.askdirectory(title="选择图片导出目录", initialdir=str(src_p.parent))
            if not out_dir:
                return
            target = Path(out_dir) / f"{src_p.stem}_内嵌图片"
            self._run_pdf_job("提取 PDF 内嵌图片", lambda: pdftools.extract_pdf_embedded_images(src_p, target))

    def _open_pdf_result(self) -> None:
        p = self._pdf_last_output
        if p and p.exists():
            os.startfile(str(p))  # type: ignore[attr-defined]

    # ---------- Tab 3：配置与环境 ----------

    def _refresh_matrix_tab(self) -> None:
        for iid in self.matrix_tree.get_children():
            self.matrix_tree.delete(iid)
        for r in self.rules:
            src_lbl = TYPE_LABELS.get(r["from"], r["from"])
            out_lbl = r.get("label") or OUTPUT_LABELS.get(r["to"], r["to"])
            opts = json.dumps(r.get("options") or {}, ensure_ascii=False) if r.get("options") else "—"
            self.matrix_tree.insert("", tk.END, values=(src_lbl, out_lbl, r["engine"], opts))

    def _refresh_env_tab(self) -> None:
        for iid in self.env_tree.get_children():
            self.env_tree.delete(iid)
        rows = check_environment()
        ok_cnt = sum(1 for _, ok, _ in rows if ok)
        for name, ok, detail in rows:
            self.env_tree.insert(
                "", tk.END,
                values=(name, "✓ 就绪" if ok else "✗ 缺失", detail),
                tags=("ok" if ok else "miss",),
            )
        if ok_cnt == len(rows):
            self.env_pill.configure(text=f"引擎全就绪 {ok_cnt}/{len(rows)}", bg=PALETTE["teal_soft"], fg=PALETTE["teal"])
        else:
            self.env_pill.configure(text=f"引擎就绪 {ok_cnt}/{len(rows)}", bg=PALETTE["gold_soft"], fg=PALETTE["warn"])

    def _open_config(self) -> None:
        path = config_path()
        if not path.is_file():
            try:
                save_rules(self.rules or default_rules(), path)
            except OSError as exc:
                messagebox.showerror("错误", f"无法写入配置文件：{exc}")
                return
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("错误", f"无法打开配置文件：{exc}")

    def _reload_config(self) -> None:
        self.rules, warn = load_rules()
        self._refresh_matrix_tab()
        self._refresh_bar()
        self.status.configure(text=f"配置已重新加载。{warn}" if warn else "配置已重新加载。")

    def _reset_config(self) -> None:
        if not messagebox.askyesno("恢复默认矩阵", "确定将 conversions.json 恢复为最新默认转换矩阵吗？"):
            return
        self.rules = default_rules()
        save_rules(self.rules)
        self._refresh_matrix_tab()
        self._refresh_bar()
        messagebox.showinfo("完成", "已恢复默认转换矩阵。")

    # ---------- 队列轮询与设置持久化 ----------

    def _poll_queue(self) -> None:
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "inspect":
                    _, iid, info = item
                    if self.tree.exists(iid):
                        self._pdf_inspections[iid] = info
                        vals = list(self.tree.item(iid, "values"))
                        vals[1] = f"PDF · {info.short_tag}"
                        self.tree.item(iid, values=vals)
                elif kind == "inspect_err":
                    _, iid, fallback = item
                    if self.tree.exists(iid):
                        vals = list(self.tree.item(iid, "values"))
                        vals[1] = fallback
                        self.tree.item(iid, values=vals)
                elif kind == "running":
                    _, iid, msg = item
                    if self.tree.exists(iid):
                        vals = list(self.tree.item(iid, "values"))
                        vals[3] = msg
                        self.tree.item(iid, values=vals, tags=("running",))
                elif kind == "done":
                    _, iid, out_str, warn = item
                    out_p = Path(out_str)
                    self._last_out_dir = out_p if out_p.is_dir() else out_p.parent
                    if self.tree.exists(iid):
                        self._row_outputs[iid] = out_p
                        vals = list(self.tree.item(iid, "values"))
                        vals[3] = f"✓ {out_p.name}（{warn}）" if warn else f"✓ {out_p.name}"
                        self.tree.item(iid, values=vals, tags=("warn" if warn else "ok",))
                elif kind == "skipped":
                    _, iid, out_str = item
                    out_p = Path(out_str)
                    if self.tree.exists(iid):
                        self._row_outputs[iid] = out_p
                        vals = list(self.tree.item(iid, "values"))
                        vals[3] = f"已跳过（已存在 {out_p.name}）"
                        self.tree.item(iid, values=vals, tags=("warn",))
                elif kind == "error":
                    _, iid, err = item
                    if self.tree.exists(iid):
                        vals = list(self.tree.item(iid, "values"))
                        vals[3] = f"✗ 失败：{err}"
                        self.tree.item(iid, values=vals, tags=("error",))
                elif kind == "progress":
                    _, done_cnt, total = item
                    self.progress.configure(value=done_cnt)
                    self.status.configure(text=f"正在处理 {done_cnt} / {total}…")
                elif kind == "cancelled":
                    _, msg = item
                    self._converting = False
                    self.btn_start.configure(state="normal")
                    self.btn_cancel.configure(state="disabled")
                    self.status.configure(text=msg)
                elif kind == "finished":
                    _, msg = item
                    self._converting = False
                    self.btn_start.configure(state="normal")
                    self.btn_cancel.configure(state="disabled")
                    self.status.configure(text=msg)
                    messagebox.showinfo("处理完成", msg)
                elif kind == "pdf_done":
                    _, label, out_str, note = item
                    self._pdf_busy = False
                    self.pdf_progress.stop()
                    self._pdf_last_output = Path(out_str)
                    self.btn_pdf_open.configure(state="normal")
                    self.pdf_status.configure(text=f"✓ {label}完成：{note}")
                    messagebox.showinfo(f"{label}完成", f"{note}\n\n输出位置：\n{out_str}")
                elif kind == "pdf_err":
                    _, label, err = item
                    self._pdf_busy = False
                    self.pdf_progress.stop()
                    self.pdf_status.configure(text=f"✗ {label}失败：{err}")
                    messagebox.showerror(f"{label}失败", err)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _open_output(self) -> None:
        folder = self._last_out_dir
        if folder is None or not folder.exists():
            messagebox.showinfo("提示", "还没有可打开的处理结果。")
            return
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("错误", f"无法打开目录：{exc}")

    def _settings_file(self) -> Path:
        return config_path().with_name("gui_settings.json")

    def _load_settings(self) -> dict:
        try:
            data = json.loads(self._settings_file().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _apply_settings(self) -> None:
        s = self.settings
        if s.get("images") in ("off", "assets", "base64"):
            self.var_images.set(s["images"])
        if isinstance(s.get("pages"), str) and s["pages"]:
            self.var_pages.set(s["pages"])
        if isinstance(s.get("all_pages"), bool):
            self.var_all_pages.set(s["all_pages"])
        if isinstance(s.get("skip_existing"), bool):
            self.var_skip_existing.set(s["skip_existing"])
        if isinstance(s.get("recursive"), bool):
            self.var_recursive.set(s["recursive"])
        if str(s.get("dpi", "")) in ("100", "150", "200", "300"):
            self.var_dpi.set(str(s["dpi"]))
        if s.get("render_fmt") in ("png", "jpg"):
            self.var_render_fmt.set(s["render_fmt"])
        self._toggle_pages()
        same = s.get("same_dir")
        if isinstance(same, bool):
            self.var_same_dir.set(same)
            if same:
                self.out_entry.configure(state="disabled")
                self.btn_out_dir.configure(state="disabled")
            else:
                self.out_entry.configure(state="normal")
                self.btn_out_dir.configure(state="normal")
                if s.get("out_dir"):
                    self.out_entry.delete(0, tk.END)
                    self.out_entry.insert(0, s["out_dir"])

    def _save_settings(self) -> None:
        data = {
            "images": self.var_images.get(),
            "pages": self.var_pages.get(),
            "all_pages": self.var_all_pages.get(),
            "skip_existing": self.var_skip_existing.get(),
            "recursive": self.var_recursive.get(),
            "dpi": self.var_dpi.get(),
            "render_fmt": self.var_render_fmt.get(),
            "same_dir": self.var_same_dir.get(),
            "out_dir": "" if self.var_same_dir.get() else self.out_entry.get().strip(),
        }
        try:
            self._settings_file().write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def _on_close(self) -> None:
        if not self.editor.can_leave():
            return
        self._save_settings()
        if hasattr(self, "_drop_hook"):
            self._drop_hook.uninstall()
        self.root.destroy()


def main() -> None:
    _enable_hidpi()
    initial = sys.argv[1:]
    smoke = "--smoke" in initial
    initial = [a for a in initial if a != "--smoke"]
    root = tk.Tk()
    FileCenterApp(root, initial)
    if smoke:
        root.update()
        root.after(800, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
