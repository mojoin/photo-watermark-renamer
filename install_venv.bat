@echo off
title 照片文字改名 - 环境安装

echo ============================================
echo  照片文字改名工具 - 一键环境安装
echo ============================================
echo.

:: 检查 Python
where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.8~3.12
    pause
    exit /b 1
)

python --version
echo.

:: 创建 .venv（如果不存在）
if exist .venv\Scripts\python.exe (
    echo [信息] .venv 已存在，跳过创建
) else (
    echo [1/3] 创建虚拟环境 .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [错误] 创建 .venv 失败
        pause
        exit /b 1
    )
    echo [OK]
)

echo [2/3] 安装依赖到 .venv ...
.venv\Scripts\pip.exe install rapidocr-onnxruntime Pillow
if errorlevel 1 (
    echo [错误] 安装失败，请检查网络
    pause
    exit /b 1
)
echo [OK]

echo [3/3] 验证安装 ...
.venv\Scripts\python.exe -c "from rapidocr_onnxruntime import RapidOCR; print('RapidOCR 就绪')" 2>&1
if errorlevel 1 (
    echo [警告] 验证失败，请检查错误信息
) else (
    echo [OK]
)

echo.
echo 安装完成！
echo 运行: .venv\Scripts\python.exe 照片文字改名.py
pause
