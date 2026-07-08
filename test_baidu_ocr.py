"""百度 OCR API 测试脚本
用法:
    1) 第一次运行会自动生成 baidu_ocr_config.json 模板，填入你的 Key 后再跑
    2) 已填好 Key 后，本脚本会扫描 text/ 下所有图片，逐张调用百度通用文字识别
    3) 打印每张图的原始识别结果(含坐标)，方便评估效果
"""

import os
import sys
import json
import base64
import time
from pathlib import Path

try:
    import requests
except ImportError:
    print("缺少 requests 库，请先运行: pip install requests")
    sys.exit(1)

try:
    from PIL import Image
except ImportError:
    print("缺少 Pillow 库，请先运行: pip install pillow")
    sys.exit(1)


# ──────────────────────────────────────────────
# 配置
# ──────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent
CONFIG_FILE = SCRIPT_DIR / 'baidu_ocr_config.json'
TEST_DIR = SCRIPT_DIR / 'text'

# 百度 OCR API
TOKEN_URL = 'https://aip.baidubce.com/oauth/2.0/token'
OCR_URL = 'https://aip.baidubce.com/rest/2.0/ocr/v1/general'


def load_or_create_config():
    """加载配置，不存在则生成模板"""
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        if cfg.get('API_KEY') and cfg.get('SECRET_KEY'):
            return cfg
        print(f'配置文件 {CONFIG_FILE.name} 缺少 API_KEY 或 SECRET_KEY')
    else:
        cfg = {}

    # 写入模板
    template = {
        'APP_ID': '你的AppID',
        'API_KEY': '你的API Key',
        'SECRET_KEY': '你的Secret Key',
    }
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(template, f, indent=2, ensure_ascii=False)
    print(f'已生成配置模板: {CONFIG_FILE}')
    print('请填入你的百度智能云 Key 后重新运行本脚本')
    sys.exit(0)


def get_access_token(api_key, secret_key):
    """用 API Key + Secret Key 换 access_token"""
    params = {
        'grant_type': 'client_credentials',
        'client_id': api_key,
        'client_secret': secret_key,
    }
    resp = requests.post(TOKEN_URL, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    if 'access_token' not in data:
        raise RuntimeError(f'获取 access_token 失败: {data}')
    return data['access_token']


def encode_image_to_base64(image_path, max_side=2000, quality=85):
    """把图片转 base64。太大就缩放，避免超过 4MB 限制"""
    img = Image.open(image_path)
    if img.mode != 'RGB':
        img = img.convert('RGB')
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    from io import BytesIO
    buf = BytesIO()
    img.save(buf, format='JPEG', quality=quality)
    return base64.b64encode(buf.getvalue()).decode('utf-8')


def recognize_one(image_path, access_token):
    """调用百度通用文字识别，返回原始 JSON"""
    img_b64 = encode_image_to_base64(image_path)
    params = {
        'access_token': access_token,
        'image': img_b64,
        'language_type': 'CHN_ENG',  # 中英混合
        'detect_direction': 'true',  # 自动检测方向
        'detect_language': 'false',
        'probability': 'false',
    }
    headers = {'Content-Type': 'application/x-www-form-urlencoded'}
    resp = requests.post(OCR_URL, data=params, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.json()


def main():
    cfg = load_or_create_config()
    api_key = cfg['API_KEY']
    secret_key = cfg['SECRET_KEY']
    app_id = cfg.get('APP_ID', '')

    print(f'AppID: {app_id}')
    print(f'API Key: {api_key[:8]}***{api_key[-4:] if len(api_key) > 12 else ""}')
    print()

    # 1. 拿 access_token
    print('→ 获取 access_token ...')
    access_token = get_access_token(api_key, secret_key)
    print(f'  ✓ 成功 (长度 {len(access_token)})')
    print()

    # 2. 扫描测试目录
    if not TEST_DIR.exists():
        print(f'测试目录不存在: {TEST_DIR}')
        return

    image_paths = sorted([
        p for p in TEST_DIR.iterdir()
        if p.suffix.lower() in {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}
    ])

    if not image_paths:
        print(f'{TEST_DIR} 下没有找到图片')
        return

    print(f'→ 找到 {len(image_paths)} 张测试图片')
    print('=' * 70)

    # 3. 逐张识别
    all_results = []
    for idx, img_path in enumerate(image_paths, 1):
        print(f'\n[{idx}/{len(image_paths)}] {img_path.name}')
        print(f'    路径: {img_path}')
        try:
            t0 = time.time()
            result = recognize_one(img_path, access_token)
            elapsed = time.time() - t0

            # 检查错误
            if 'error_code' in result:
                print(f'    ✗ 错误: [{result["error_code"]}] {result.get("error_msg", "")}')
                all_results.append({'file': img_path.name, 'error': result})
                continue

            words = result.get('words_result', [])
            print(f'    ✓ 耗时 {elapsed:.2f}s, 识别到 {len(words)} 行')

            # 打印每行内容+位置
            for i, w in enumerate(words, 1):
                text = w.get('words', '')
                loc = w.get('location', {})
                left = loc.get('left', 0)
                top = loc.get('top', 0)
                w_ = loc.get('width', 0)
                h_ = loc.get('height', 0)
                print(f'      {i:2d}. [{left:4d},{top:4d} {w_:3d}x{h_:3d}] {text}')

            all_results.append({
                'file': img_path.name,
                'elapsed': round(elapsed, 2),
                'lines': len(words),
                'words': [w.get('words', '') for w in words],
                'raw': result,
            })

        except Exception as e:
            print(f'    ✗ 异常: {e}')
            all_results.append({'file': img_path.name, 'exception': str(e)})

    # 4. 汇总
    print('\n' + '=' * 70)
    print('汇总')
    print('=' * 70)
    for r in all_results:
        if 'error' in r or 'exception' in r:
            print(f'✗ {r["file"]}: 失败')
        else:
            print(f'✓ {r["file"]}: {r["lines"]} 行, {r["elapsed"]}s')

    # 保存完整结果
    out_file = SCRIPT_DIR / 'baidu_ocr_test_result.json'
    with open(out_file, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2)
    print(f'\n完整结果已保存到: {out_file}')


if __name__ == '__main__':
    main()
