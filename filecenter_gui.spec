# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

_conda_bin = 'C:\\ProgramData\\anaconda3\\Library\\bin'
_djvu_dir = 'C:\\Program Files (x86)\\DjVuLibre'

a = Analysis(
    ['filecenter_gui.pyw'],
    pathex=[],
    binaries=[
        # conda 版 lxml 依赖的外部 DLL，不打包会导入失败（PPT 转换报 MissingDependency）
        (f'{_conda_bin}\\libxml2.dll', '.'),
        (f'{_conda_bin}\\libxslt.dll', '.'),
        (f'{_conda_bin}\\libexslt.dll', '.'),
        (f'{_conda_bin}\\liblzma.dll', '.'),
        # DjVu 相关转换用的 DjVuLibre 命令行工具及其依赖（GPL-2.0-or-later，随包分发）
        (f'{_djvu_dir}\\ddjvu.exe', '.'),
        (f'{_djvu_dir}\\djvutxt.exe', '.'),
        (f'{_djvu_dir}\\libdjvulibre.dll', '.'),
        (f'{_djvu_dir}\\libtiff.dll', '.'),
        (f'{_djvu_dir}\\libjpeg.dll', '.'),
        (f'{_djvu_dir}\\libz.dll', '.'),
    ],
    datas=collect_data_files('magika') + [
        # PDF -> DjVu 用的 pdf2djvu 及其 poppler 数据文件（GPL-2.0-or-later，随包分发）
        ('vendor\\pdf2djvu', 'pdf2djvu'),
        ('filecenter.ico', '.'),
        ('filecenter.png', '.'),
    ],
    hiddenimports=collect_submodules('fontTools.ttLib.tables') + [
        'pdftools',
        'markdown',
        'markdown.extensions.tables',
        'markdown.extensions.fenced_code',
        'markdown.extensions.toc',
        'markdown.extensions.sane_lists',
        'markdown.extensions.nl2br',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Qt 绑定与绘图（工具不需要）
        'PyQt5', 'PySide6', 'PySide2', 'PyQt6', 'qtpy', 'matplotlib',
        # 科学计算/数据分析的 pandas 可选依赖（转换 Excel 用不到）
        'scipy', 'dask', 'distributed', 'cloudpickle', 'pyarrow', 'h5py',
        'tables', 'numba', 'llvmlite', 'bokeh', 'statsmodels', 'xarray',
        'sqlalchemy', 'botocore', 'fsspec', 'xyzservices', 'narwhals',
        'patsy', 's3fs', 'gcsfs',
        # 交互式/开发工具
        'IPython', 'notebook', 'nbformat', 'jupyter_client', 'jupyter_core',
        'zmq', 'tornado', 'prompt_toolkit', 'jedi', 'parso', 'black',
        'pytest', 'sphinx', 'docutils', 'win32com', 'pythoncom', 'pywintypes',
        # 打包时裁掉的标准库测试与文档工具
        'pydoc', 'doctest', 'unittest', 'tkinter.test', 'lib2to3',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='filecenter_gui',
    icon='filecenter.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
