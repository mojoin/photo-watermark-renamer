"""百度 OCR 模块

封装百度智能云通用文字识别 API：
- 配置管理（API Key / Secret Key）
- access_token 缓存（30 天有效，本地持久化）
- 整图识别（不预处理，返回所有文字行 + 坐标）
- 水印行评分筛选（多特征综合打分，覆盖"街路号"和"大厦201"等格式）
- 文件名清理（sanitize_filename）
"""

import os
import sys
import re
import json
import time
import base64
from pathlib import Path
from io import BytesIO

try:
    import requests
except ImportError:
    requests = None

from PIL import Image


# ──────────────────────────────────────────────
# 路径常量
# ──────────────────────────────────────────────
if getattr(sys, 'frozen', False):
    # PyInstaller 打包后，配置放在 exe 同级目录
    _BASE_DIR = Path(os.path.dirname(sys.executable))
else:
    _BASE_DIR = Path(__file__).parent

CONFIG_FILE = _BASE_DIR / 'baidu_ocr_config.json'
TOKEN_CACHE_FILE = _BASE_DIR / 'baidu_token_cache.json'


# ──────────────────────────────────────────────
# 百度 API 端点
# ──────────────────────────────────────────────
TOKEN_URL = 'https://aip.baidubce.com/oauth/2.0/token'
OCR_URL = 'https://aip.baidubce.com/rest/2.0/ocr/v1/general'


# ──────────────────────────────────────────────
# 配置管理
# ──────────────────────────────────────────────
class BaiduOCRConfig:
    """百度 OCR 配置管理（读写 baidu_ocr_config.json）"""

    @staticmethod
    def load():
        """加载配置，返回 dict 或 None"""
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
                if cfg.get('API_KEY') and cfg.get('SECRET_KEY'):
                    return cfg
            except Exception:
                pass
        return None

    @staticmethod
    def save(api_key, secret_key, app_id=''):
        """保存配置"""
        cfg = {
            'APP_ID': app_id,
            'API_KEY': api_key,
            'SECRET_KEY': secret_key,
        }
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)

    @staticmethod
    def is_configured():
        """是否已配置"""
        return BaiduOCRConfig.load() is not None

    @staticmethod
    def masked_key():
        """返回脱敏的 API Key（用于 UI 显示）"""
        cfg = BaiduOCRConfig.load()
        if not cfg:
            return ''
        k = cfg.get('API_KEY', '')
        if len(k) <= 8:
            return k
        return f'{k[:4]}***{k[-4:]}'


# ──────────────────────────────────────────────
# 百度 OCR 客户端
# ──────────────────────────────────────────────
class BaiduOCRClient:
    """百度 OCR 客户端（带 token 缓存）"""

    def __init__(self):
        self._access_token = None
        self._token_expire = 0

    def _get_access_token(self):
        """获取 access_token（内存缓存 → 文件缓存 → 重新请求）"""
        # 1. 内存缓存
        if self._access_token and time.time() < self._token_expire - 3600:
            return self._access_token

        # 2. 文件缓存
        if TOKEN_CACHE_FILE.exists():
            try:
                with open(TOKEN_CACHE_FILE, 'r', encoding='utf-8') as f:
                    cache = json.load(f)
                token = cache.get('access_token')
                expire = cache.get('expire', 0)
                if token and time.time() < expire - 3600:
                    self._access_token = token
                    self._token_expire = expire
                    return token
            except Exception:
                pass

        # 3. 重新请求
        cfg = BaiduOCRConfig.load()
        if not cfg:
            raise RuntimeError('百度 OCR 未配置，请先在设置里填写 API Key 和 Secret Key')

        if requests is None:
            raise RuntimeError('缺少 requests 库，请运行: pip install requests')

        params = {
            'grant_type': 'client_credentials',
            'client_id': cfg['API_KEY'],
            'client_secret': cfg['SECRET_KEY'],
        }
        resp = requests.post(TOKEN_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        if 'access_token' not in data:
            err = data.get('error_description') or data.get('error', '未知错误')
            raise RuntimeError(f'获取 access_token 失败: {err}')

        self._access_token = data['access_token']
        self._token_expire = time.time() + data.get('expires_in', 2592000)

        # 写入文件缓存
        try:
            with open(TOKEN_CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump({
                    'access_token': self._access_token,
                    'expire': self._token_expire,
                }, f)
        except Exception:
            pass

        return self._access_token

    def recognize(self, image_path_or_pil, max_side=2000, quality=88):
        """
        识别整张图片，返回所有文字行

        Args:
            image_path_or_pil: 图片路径(str) 或 PIL.Image 对象
            max_side: 最长边限制（超过则缩放，避免超过百度 4MB 限制）
            quality: JPEG 压缩质量

        Returns:
            [{'text': str, 'location': {'top','left','width','height'}}]

        Raises:
            RuntimeError: 配置缺失、网络错误、API 错误等
        """
        token = self._get_access_token()

        # 编码图片为 base64
        if isinstance(image_path_or_pil, str):
            img = Image.open(image_path_or_pil)
        else:
            img = image_path_or_pil

        if img.mode != 'RGB':
            img = img.convert('RGB')

        w, h = img.size
        if max(w, h) > max_side:
            scale = max_side / max(w, h)
            img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

        buf = BytesIO()
        img.save(buf, format='JPEG', quality=quality)
        img_b64 = base64.b64encode(buf.getvalue()).decode('utf-8')

        params = {
            'access_token': token,
            'image': img_b64,
            'language_type': 'CHN_ENG',      # 中英混合
            'detect_direction': 'true',       # 自动检测方向
            'detect_language': 'false',
            'probability': 'false',
        }
        headers = {'Content-Type': 'application/x-www-form-urlencoded'}
        resp = requests.post(OCR_URL, data=params, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        if 'error_code' in data:
            code = data.get('error_code')
            msg = data.get('error_msg', '')
            # token 失效（110、111），清缓存重试一次
            if code in (110, 111):
                self._access_token = None
                if TOKEN_CACHE_FILE.exists():
                    try:
                        TOKEN_CACHE_FILE.unlink()
                    except Exception:
                        pass
            raise RuntimeError(f'百度 OCR 错误 [{code}]: {msg}')

        words = data.get('words_result', [])
        return [
            {
                'text': w.get('words', ''),
                'location': w.get('location', {}),
            }
            for w in words
        ]


# 全局单例
_client = None

def get_client():
    """获取全局 BaiduOCRClient 单例"""
    global _client
    if _client is None:
        _client = BaiduOCRClient()
    return _client


# ──────────────────────────────────────────────
# 水印行评分筛选
# ──────────────────────────────────────────────
# 地址词（街/路/巷等）
_ADDRESS_WORDS = ['街', '路', '巷', '弄', '道', '里', '村', '镇', '乡', '县', '市', '大道', '步行街']
# 建筑名（大厦/小区/花园等，无"号"也能命中）
_BUILDING_WORDS = [
    '大厦', '小区', '花园', '公寓', '苑', '楼', '栋', '座', '院', '广场',
    '商场', '中心', '华庭', '新城', '名邸', '公馆', '雅苑', '家园', '景园',
    '豪庭', '国际', '商务楼', '写字楼', '商住楼', '安置房', '社区',
]


def score_watermark_line(text):
    """
    评估一行文字作为水印地址的得分（越高越像水印）

    规则覆盖：
    - 经典地址："劳动街20号1-1-201"
    - 无号建筑："宝源大厦201"、"幸福小区3栋2单元101"
    - 排除噪声：单字、纯英文、宣传长文、含"号"但非门牌（如"红中号xxx"）
    """
    if not text:
        return -100

    s = text.strip()
    if not s:
        return -100

    # 必须有中文
    if not re.search(r'[\u4e00-\u9fff]', s):
        return -100

    # 长度过短直接淘汰（单字"的"、"过"、"区"等）
    if len(s) < 4:
        return -50

    score = 0

    # 1. 地址词 +30
    for w in _ADDRESS_WORDS:
        if w in s:
            score += 30
            break

    # 2. 建筑名 +30（覆盖"宝源大厦201"这种无"号"格式）
    for w in _BUILDING_WORDS:
        if w in s:
            score += 30
            break

    # 3. "数字+号"是门牌号 +25；单独的"号"只 +5（如"红中号"非门牌）
    if re.search(r'\d+号', s):
        score += 25
    elif '号' in s:
        score += 5

    # 4. 楼栋格式 数字-数字-数字 +40（强特征）
    if re.search(r'\d+-\d+-?\d*', s):
        score += 40

    # 5. 数字+楼/栋/单元/室/层 +30
    if re.search(r'\d+[楼栋单元室层]', s):
        score += 30

    # 6. 结尾是数字（房间号）+15
    if re.search(r'\d+$', s):
        score += 15

    # 7. 长度评分
    n = len(s)
    if 6 <= n <= 25:
        score += 20
    elif n > 25:
        score -= 20  # 宣传长文扣分

    # 8. 数字数量加分（地址通常含门牌/房间号数字）
    digit_count = sum(c.isdigit() for c in s)
    score += min(digit_count, 10) * 2

    # 9. 地址必须有数字（门牌号/房间号），无数字的文本不可能是地址
    if digit_count == 0:
        score -= 25

    # 10. 连续 7 位以上数字（像电话号/身份证）扣分
    if re.search(r'\d{7,}', s):
        score -= 30

    # 11. 英文占比过高扣分（噪声如"Lovero"）
    letter_count = sum(c.isascii() and c.isalpha() for c in s)
    if letter_count > len(s) * 0.5:
        score -= 50

    return score


def select_watermark_line(lines):
    """
    从多行识别结果中选出最佳水印行

    Args:
        lines: [{'text': str, 'location': {}}] 或 [str]

    Returns:
        (best_text, scored_list)
        - best_text: 最佳文本（无合适则返回 ''）
        - scored_list: [(score, text)] 按分数降序
    """
    if not lines:
        return '', []

    scored = []
    for line in lines:
        text = line['text'] if isinstance(line, dict) else line
        s = score_watermark_line(text)
        scored.append((s, text))

    scored.sort(key=lambda x: (-x[0], -len(x[1])))

    # 阈值 50：实测最弱有效水印"宝源大厦201"=71，最强噪声"红中号xxx"=28
    if scored[0][0] >= 50:
        return scored[0][1], scored
    return '', scored


# ──────────────────────────────────────────────
# 文件名清理
# ──────────────────────────────────────────────
def sanitize_filename(text,
                      keep_only_chinese_digit_dash=True,
                      remove_isolated_english=True,
                      remove_garbled_prefix=True,
                      remove_garbled_suffix=True,
                      normalize_dash=True,
                      collapse_whitespace=True):
    """
    清理文件名中的非法字符和 OCR 噪声

    Args:
        text: 原始文本
        keep_only_chinese_digit_dash: 只保留中文、数字、'-'、'_'
        remove_isolated_english: 移除孤立的英文字母
        remove_garbled_prefix: 移除开头乱码符号
        remove_garbled_suffix: 移除末尾乱码符号
        normalize_dash: 统一各种破折号为半角 '-'
        collapse_whitespace: 合并连续空白

    Returns:
        清理后的文本
    """
    if not text:
        return ''

    # 移除 Windows 非法字符
    text = re.sub(r'[\\/:*?"<>|]', '', text)

    # 统一各种破折号为半角 -
    if normalize_dash:
        text = text.replace('－', '-').replace('—', '-').replace('–', '-').replace('ー', '-')

    # 移除开头的乱码符号
    if remove_garbled_prefix:
        text = re.sub(r'^[^\u4e00-\u9fff0-9_-]+', '', text)

    # 移除末尾的乱码符号
    if remove_garbled_suffix:
        text = re.sub(r'[^\u4e00-\u9fff0-9_-]+$', '', text)

    # 移除孤立的英文字母
    if remove_isolated_english:
        text = re.sub(r'(?<=[一-鿿0-9])[a-zA-Z]{1,3}(?=[一-鿿0-9])', '', text)
        text = re.sub(r'(?<=[一-鿿0-9])[a-zA-Z](?=\s|$|[一-鿿0-9])', '', text)

    # 合并连续空白
    if collapse_whitespace:
        text = re.sub(r'\s+', ' ', text).strip()

    # 只保留中文、数字、'-'、'_'
    if keep_only_chinese_digit_dash:
        text = re.sub(r'[^\u4e00-\u9fff0-9_\-]', '', text)
        text = re.sub(r'-+', '-', text)
        text = text.strip('-_ ')

    # 限制长度
    if len(text) > 80:
        text = text[:80]

    return text


# ──────────────────────────────────────────────
# 测试
# ──────────────────────────────────────────────
if __name__ == '__main__':
    # 水印评分测试
    test_cases = [
        ('劳动街20号1-1-201', True),
        ('劳动街20号2-1-402', True),
        ('劳动街21号2-1-402', True),
        ('劳动街96号1-2-101', True),
        ('宝源大厦201', True),       # 无"号"的建筑名
        ('幸福小区3栋2单元101', True),
        ('人民路88号', True),
        ('的', False),
        ('过', False),
        ('红中号594585027', False),  # 含"号"但非门牌
        ('Lovero', False),
        ('消防安全宣传明自纸', False),
        ('燃气安全不容忽视', False),
        ('88', False),
        ('XX', False),
    ]

    print('水印评分测试:')
    print('-' * 50)
    for text, expected in test_cases:
        score = score_watermark_line(text)
        ok = '✓' if (score > 0) == expected else '✗'
        print(f'{ok} [{score:4d}] {"应入选" if expected else "应淘汰"} | {text}')
