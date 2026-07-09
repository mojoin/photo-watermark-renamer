@echo off
title 安装 RapidOCR

echo [1/2] 安装 rapidocr-onnxruntime 到 .venv ...
.venv\Scripts\pip.exe install rapidocr-onnxruntime
if errorlevel 1 (
    echo [错误] 安装失败
    pause
    exit /b 1
)
echo [OK]

echo [2/2] 验证 ...
.venv\Scripts\python.exe -c "from rapidocr_onnxruntime import RapidOCR; print('RapidOCR 就绪')"
if errorlevel 1 (
    echo [警告] 验证失败，请检查错误信息
) else (
    echo [OK]
)

echo.
echo 全部完成！运行: .venv\Scripts\python.exe 照片文字改名.py
pause
