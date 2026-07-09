# PyInstaller 打包配置
# 用法: .venv\Scripts\pyinstaller.exe build.spec

import sys
import os
from pathlib import Path

# 项目根目录
ROOT = Path(os.getcwd())

# 图标（没有就 None）
icon_path = None
icon_path_str = str(icon_path) if icon_path else 'NONE'

# 收集 RapidOCR 模型文件（.onnx 打包进 exe）
_rapidocr_datas = []
try:
    import rapidocr_onnxruntime
    _model_dir = os.path.dirname(rapidocr_onnxruntime.__file__)
    _rapidocr_datas = [(_model_dir, 'rapidocr_onnxruntime')]
except ImportError:
    pass

a = Analysis(
    [str(ROOT / '照片文字改名.py')],
    pathex=[str(ROOT)],
    binaries=[],
    datas=_rapidocr_datas,
    hiddenimports=[
        'PIL',
        'PIL.Image',
        'ocr_engine',
        'rapidocr_onnxruntime',
        'onnxruntime',
        'cv2',
        'numpy',
        'tkinter',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'paddleocr',       # 排除 paddleocr，砍掉几百 MB
        'paddle',
        'paddlepaddle',
        'tesseract',
        'numpy.random._examples',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=None,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=None)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='照片水印文字重命名工具',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,                  # 启用 UPX 压缩
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,             # 不显示黑色 cmd 窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path_str,
)
