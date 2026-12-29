#!/usr/bin/env bash
# Linux 打包脚本：在目标 Linux 机器上运行
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m pip install -r requirements.txt

python3 -m PyInstaller --noconfirm --onefile --windowed \
  --collect-data magika --name doc2md_gui doc2md_gui.pyw

python3 -m PyInstaller --noconfirm --onefile --console \
  --collect-data magika --name doc2md doc2md.py

echo "完成：dist/doc2md_gui（Linux 版）"
echo "如需桌面入口，把 packaging/doc2md.desktop 中的 @BIN@ 换成 dist/doc2md_gui 的实际路径，"
echo "再复制到 ~/.local/share/applications/"
