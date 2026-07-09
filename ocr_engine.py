"""OCR 引擎模块 - RapidOCR-ONNXRuntime 本地方案

封装 RapidOCR（基于 PaddleOCR 模型转 ONNX）：
- 纯本地推理，无需联网、无需 API Key、无限额、永久免费
- 模型打包在 wheel 内，安装即用，无需联网下载
- 整图识别，返回所有文字行 + 坐标（接口与旧百度方案兼容）
- 水印行评分筛选（多特征综合打分，覆盖"街路号""大厦201"等格式）
- 文件名清理（sanitize_filename）
"""

import re
import threading

from PIL import Image

try:
    import numpy as np
except ImportError:
    np = None

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:
    RapidOCR = None


# ──────────────────────────────────────────────
# 坐标转换
# ──────────────────────────────────────────────
def _box_to_location(box):
    """把 RapidOCR 的四点框 [[x1,y1],...] 转成 {left,top,width,height}"""
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    left = min(xs)
    top = min(ys)
    return {
        'left': int(left),
        'top': int(top),
        'width': int(max(xs) - left),
        'height': int(max(ys) - top),
    }


# ──────────────────────────────────────────────
# RapidOCR 客户端
# ──────────────────────────────────────────────
class RapidOCRClient:
    """RapidOCR 客户端（懒加载引擎，线程安全）"""

    def __init__(self):
        self._engine = None
        self._lock = threading.Lock()
        self._load_error = None

    def _ensure_engine(self):
        """懒加载创建引擎（线程安全）"""
        if self._engine is not None:
            return self._engine
        with self._lock:
            if self._engine is not None:
                return self._engine
            if RapidOCR is None:
                raise RuntimeError(
                    '未安装 rapidocr-onnxruntime，请在 venv 中运行: '
                    'pip install rapidocr-onnxruntime')
            if np is None:
                raise RuntimeError('未安装 numpy，请重新安装 rapidocr-onnxruntime')
            try:
                # 默认 CPU 推理，中英文模型已内置
                self._engine = RapidOCR()
                return self._engine
            except Exception as e:
                self._load_error = str(e)
                raise RuntimeError(f'RapidOCR 引擎初始化失败: {e}')

    def is_ready(self):
        """引擎是否可用（尝试初始化）"""
        try:
            self._ensure_engine()
            return True
        except Exception:
            return False

    def recognize(self, image_path_or_pil):
        """
        识别整张图片，返回所有文字行

        Args:
            image_path_or_pil: 图片路径(str) 或 PIL.Image 对象

        Returns:
            [{'text': str, 'location': {'left','top','width','height'}}]

        Raises:
            RuntimeError: 引擎未安装或初始化失败
        """
        engine = self._ensure_engine()

        # 准备输入：RapidOCR 接受路径或 numpy 数组
        if isinstance(image_path_or_pil, str):
            img_input = image_path_or_pil
        else:
            img = image_path_or_pil
            if img.mode != 'RGB':
                img = img.convert('RGB')
            img_input = np.array(img)

        result, elapse = engine(img_input)

        if not result:
            return []

        lines = []
        for item in result:
            # item: [box, text, score]
            box = item[0]
            text = item[1]
            lines.append({
                'text': text,
                'location': _box_to_location(box),
            })
        return lines


# 全局单例
_client = None
_client_lock = threading.Lock()


def get_client():
    """获取全局 RapidOCRClient 单例"""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = RapidOCRClient()
    return _client


def get_engine_status():
    """
    返回引擎状态信息，供 UI 显示

    Returns:
        dict: {'available': bool, 'message': str}
    """
    if RapidOCR is None:
        return {
            'available': False,
            'message': 'RapidOCR 未安装，请在 venv 中运行: pip install rapidocr-onnxruntime',
        }
    client = get_client()
    if client._engine is not None:
        return {'available': True, 'message': 'RapidOCR 本地引擎已就绪（离线·免Key·无限额）'}
    # 尝试初始化
    try:
        client._ensure_engine()
        return {'available': True, 'message': 'RapidOCR 本地引擎已就绪（离线·免Key·无限额）'}
    except Exception as e:
        return {'available': False, 'message': f'RapidOCR 引擎未就绪: {e}'}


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

    print()
    status = get_engine_status()
    print(f'引擎状态: {status["message"]}')
