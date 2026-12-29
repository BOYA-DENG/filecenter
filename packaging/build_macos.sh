#!/usr/bin/env bash
# macOS 打包脚本：在 macOS 上运行，产出 .app 与命令行版
# 前置：Python 3.11+ 与网络
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m pip install -r requirements.txt

# 窗口版（.app）
python3 -m PyInstaller --noconfirm --onefile --windowed \
  --collect-data magika --name doc2md_gui doc2md_gui.pyw

# 拖拽版（命令行程序，支持把文件拖到图标上）
python3 -m PyInstaller --noconfirm --onefile --console \
  --collect-data magika --name doc2md doc2md.py

echo "完成：dist/doc2md_gui.app 与 dist/doc2md"
open dist
