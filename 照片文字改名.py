"""照片文字改名工具 - 百度 OCR 版

核心改进（相比旧版）：
- 整图发百度 OCR，不预处理（HSV 颜色提取反而破坏字形信息）
- 多特征评分筛选水印行（覆盖"街路号"和"大厦201"等格式）
- UI 显示所有识别行，支持手动确认/修改
- 无需 tesseract 目录，打包后约 15MB
"""

import os
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from io import BytesIO
from PIL import Image

from baidu_ocr import (
    BaiduOCRConfig, get_client,
    select_watermark_line, sanitize_filename,
)


# ──────────────────────────────────────────────
# 支持的图片格式
# ──────────────────────────────────────────────
SUPPORTED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.bmp', '.tiff', '.tif', '.webp'}


# ──────────────────────────────────────────────
# 核心功能函数
# ──────────────────────────────────────────────
def scan_images(folder_path):
    """扫描文件夹中的图片"""
    images = []
    for f in Path(folder_path).iterdir():
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS:
            images.append(f)
    images.sort(key=lambda x: x.name)
    return images


def get_unique_filepath(target_path):
    """获取唯一的文件路径（重名时自动加序号）"""
    target = Path(target_path)
    if not target.exists():
        return str(target)
    stem = target.stem
    suffix = target.suffix
    parent = target.parent
    counter = 1
    while True:
        new_name = f'{stem}({counter}){suffix}'
        new_path = parent / new_name
        if not new_path.exists():
            return str(new_path)
        counter += 1


def rename_image_file(image_path, new_name, **sanitize_kwargs):
    """重命名图片文件"""
    try:
        old_path = Path(image_path)
        if not new_name:
            return False, str(old_path), '', '未识别到文字，跳过'
        safe_name = sanitize_filename(new_name, **sanitize_kwargs)
        if not safe_name:
            return False, str(old_path), '', '清理后文件名为空，跳过'
        new_path = old_path.with_stem(safe_name)
        new_path_str = get_unique_filepath(str(new_path))
        old_path.rename(new_path_str)
        return True, str(old_path), new_path_str, '成功'
    except Exception as e:
        return False, str(image_path), '', f'重命名失败: {str(e)}'


# ──────────────────────────────────────────────
# 百度 OCR 设置弹窗
# ──────────────────────────────────────────────
class BaiduOCRSettingsDialog:
    """百度 OCR Key 设置弹窗"""

    def __init__(self, parent):
        self.result = False
        self.dialog = tk.Toplevel(parent)
        self.dialog.title('百度 OCR 设置')
        self.dialog.geometry('480x300')
        self.dialog.resizable(False, False)
        self.dialog.transient(parent)
        self.dialog.grab_set()
        self.dialog.protocol('WM_DELETE_WINDOW', self._on_cancel)
        self._center_on(parent)
        self._build_ui()

        # 加载现有配置
        cfg = BaiduOCRConfig.load()
        if cfg:
            self.app_id_var.set(cfg.get('APP_ID', ''))
            self.api_key_var.set(cfg.get('API_KEY', ''))
            self.secret_key_var.set(cfg.get('SECRET_KEY', ''))

        self.dialog.wait_window()

    def _center_on(self, parent):
        parent.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        self.dialog.update_idletasks()
        dw, dh = self.dialog.winfo_width(), self.dialog.winfo_height()
        x = px + (pw - dw) // 2
        y = py + (ph - dh) // 2
        self.dialog.geometry(f'+{x}+{y}')

    def _build_ui(self):
        main = ttk.Frame(self.dialog, padding=15)
        main.pack(fill=tk.BOTH, expand=True)

        ttk.Label(main, text='在百度智能云控制台获取以下信息（文字识别 → 创建应用）：',
                  foreground='gray').pack(anchor=tk.W, pady=(0, 8))

        # AppID
        row1 = ttk.Frame(main)
        row1.pack(fill=tk.X, pady=3)
        ttk.Label(row1, text='AppID:', width=12).pack(side=tk.LEFT)
        self.app_id_var = tk.StringVar()
        ttk.Entry(row1, textvariable=self.app_id_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # API Key
        row2 = ttk.Frame(main)
        row2.pack(fill=tk.X, pady=3)
        ttk.Label(row2, text='API Key:', width=12).pack(side=tk.LEFT)
        self.api_key_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self.api_key_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Secret Key
        row3 = ttk.Frame(main)
        row3.pack(fill=tk.X, pady=3)
        ttk.Label(row3, text='Secret Key:', width=12).pack(side=tk.LEFT)
        self.secret_key_var = tk.StringVar()
        ttk.Entry(row3, textvariable=self.secret_key_var, show='*').pack(
            side=tk.LEFT, fill=tk.X, expand=True)

        # 提示
        hint = ttk.Label(main, text=(
            '• 通用文字识别（标准版）免费额度：每天 5 万次\n'
            '• Key 保存在本地 baidu_ocr_config.json，不会上传\n'
            '• 填好后点击"保存"，程序会自动验证并缓存 token'
        ), foreground='gray', justify=tk.LEFT)
        hint.pack(anchor=tk.W, pady=(10, 5))

        # 按钮
        btn_frame = ttk.Frame(main)
        btn_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(btn_frame, text='保存', command=self._on_save).pack(side=tk.RIGHT, padx=4)
        ttk.Button(btn_frame, text='取消', command=self._on_cancel).pack(side=tk.RIGHT, padx=4)

    def _on_save(self):
        api_key = self.api_key_var.get().strip()
        secret_key = self.secret_key_var.get().strip()
        app_id = self.app_id_var.get().strip()
        if not api_key or not secret_key:
            messagebox.showwarning('提示', '请填写 API Key 和 Secret Key', parent=self.dialog)
            return
        BaiduOCRConfig.save(api_key, secret_key, app_id)
        self.result = True
        self.dialog.destroy()

    def _on_cancel(self):
        self.dialog.destroy()


# ──────────────────────────────────────────────
# 主界面
# ──────────────────────────────────────────────
class PhotoRenamerApp:
    """照片重命名工具主界面"""

    def __init__(self, root):
        self.root = root
        self.root.title('照片水印文字重命名工具 - 百度OCR版')
        self.root.geometry('1180x800')
        self.root.minsize(980, 660)

        try:
            self.root.iconbitmap(default='')
        except Exception:
            pass

        # 状态变量
        self.folder_path = tk.StringVar()
        self.is_running = False
        self.image_files = []
        self.stats = {'success': 0, 'skip': 0, 'error': 0}

        # 文件名清理配置
        self.keep_only_chinese_digit_dash = tk.BooleanVar(value=True)
        self.remove_isolated_english = tk.BooleanVar(value=True)
        self.remove_garbled_prefix = tk.BooleanVar(value=True)
        self.remove_garbled_suffix = tk.BooleanVar(value=True)
        self.normalize_dash = tk.BooleanVar(value=True)
        self.collapse_whitespace = tk.BooleanVar(value=True)

        # 预览相关
        self.current_preview_path = None
        self._orig_thumb_cache = {}
        self._preview_after_id = None

        self._build_ui()
        self._center_window()
        self._update_ocr_status()

    def _center_window(self):
        self.root.update_idletasks()
        w = self.root.winfo_width()
        h = self.root.winfo_height()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.root.geometry(f'{w}x{h}+{x}+{y}')

    def _build_ui(self):
        self.root.grid_rowconfigure(0, weight=0)
        self.root.grid_rowconfigure(1, weight=4)
        self.root.grid_rowconfigure(2, weight=0)
        self.root.grid_rowconfigure(3, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        # ── 顶部：文件夹选择 + 设置 ──
        top_frame = ttk.LabelFrame(self.root, text='选择文件夹', padding=10)
        top_frame.grid(row=0, column=0, sticky='ew', padx=10, pady=(10, 5))

        path_frame = ttk.Frame(top_frame)
        path_frame.pack(fill=tk.X)

        self.path_entry = ttk.Entry(path_frame, textvariable=self.folder_path, state='readonly')
        self.path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        self.select_btn = ttk.Button(path_frame, text='选择文件夹', command=self._select_folder)
        self.select_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.settings_btn = ttk.Button(path_frame, text='百度OCR设置', command=self._open_settings)
        self.settings_btn.pack(side=tk.LEFT)

        self.ocr_status_label = tk.Label(top_frame, text='', font=('', 9), fg='gray')
        self.ocr_status_label.pack(anchor=tk.W, pady=(5, 0))

        ttk.Label(top_frame,
                  text='支持格式: JPG / PNG / BMP / TIFF / WebP  |  整图识别，无需预处理',
                  foreground='gray').pack(anchor=tk.W)

        # ── 中部：左右分栏 ──
        mid_frame = ttk.Frame(self.root)
        mid_frame.grid(row=1, column=0, sticky='nsew', padx=10, pady=5)

        # 左侧：文件列表
        left_frame = ttk.Frame(mid_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 5))

        list_frame = ttk.LabelFrame(left_frame, text='文件列表（双击预览识别）', padding=10)
        list_frame.pack(fill=tk.BOTH, expand=True)

        columns = ('原文件名', '新文件名', '状态')
        self.tree = ttk.Treeview(list_frame, columns=columns, show='headings', height=12)
        self.tree.heading('原文件名', text='原文件名')
        self.tree.heading('新文件名', text='新文件名')
        self.tree.heading('状态', text='状态')
        self.tree.column('原文件名', width=280, minwidth=150)
        self.tree.column('新文件名', width=280, minwidth=150)
        self.tree.column('状态', width=80, minwidth=60)

        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind('<<TreeviewSelect>>', self._on_tree_select)
        self.tree.bind('<Double-1>', self._on_tree_double_click)

        # 右侧：预览 + 识别结果
        right_frame = ttk.Frame(mid_frame)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=False, padx=(5, 0))
        right_frame.config(width=430)

        # 原图预览
        preview_frame = ttk.LabelFrame(right_frame, text='原图预览', padding=5)
        preview_frame.pack(fill=tk.BOTH, expand=True)

        self.original_preview = tk.Label(preview_frame, text='选择文件查看原图',
                                          font=('', 10), relief=tk.FLAT,
                                          anchor=tk.CENTER, fg='gray')
        self.original_preview.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.original_preview.bind('<Configure>', lambda e: self._schedule_preview_update())

        # 识别结果
        result_frame = ttk.LabelFrame(
            right_frame, text='识别结果（绿底=推荐，灰字=噪声，点击行可选，可手动编辑）', padding=8)
        result_frame.pack(fill=tk.X, pady=(5, 0))

        # 识别行列表
        lines_container = ttk.Frame(result_frame)
        lines_container.pack(fill=tk.X)

        self.lines_tree = ttk.Treeview(lines_container, columns=('text', 'score'),
                                        show='headings', height=6, selectmode='browse')
        self.lines_tree.heading('text', text='识别到的文字')
        self.lines_tree.heading('score', text='评分')
        self.lines_tree.column('text', width=310, minwidth=200)
        self.lines_tree.column('score', width=60, minwidth=40)
        self.lines_tree.pack(side=tk.LEFT, fill=tk.X, expand=True)

        lines_scroll = ttk.Scrollbar(lines_container, orient=tk.VERTICAL,
                                      command=self.lines_tree.yview)
        self.lines_tree.configure(yscrollcommand=lines_scroll.set)
        lines_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.lines_tree.bind('<<TreeviewSelect>>', self._on_line_select)

        # 手动编辑框
        edit_frame = ttk.Frame(result_frame)
        edit_frame.pack(fill=tk.X, pady=(5, 0))
        ttk.Label(edit_frame, text='文件名:').pack(side=tk.LEFT)
        self.edit_var = tk.StringVar()
        self.edit_entry = ttk.Entry(edit_frame, textvariable=self.edit_var)
        self.edit_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

        self.preview_hint = ttk.Label(
            result_frame, text='双击文件列表中的图片开始识别',
            font=('', 8), foreground='#888888')
        self.preview_hint.pack(anchor=tk.W, pady=(3, 0))

        # 文件名清理设置
        sanitize_frame = ttk.LabelFrame(right_frame, text='文件名清理', padding=8)
        sanitize_frame.pack(fill=tk.X, pady=(5, 0))

        sanitize_opts = [
            ('仅保留中文/数字/-/_', self.keep_only_chinese_digit_dash),
            ('去除孤立英文字母', self.remove_isolated_english),
            ('去除开头乱码符号', self.remove_garbled_prefix),
            ('去除末尾乱码符号', self.remove_garbled_suffix),
            ('统一破折号为半角', self.normalize_dash),
            ('合并连续空白', self.collapse_whitespace),
        ]
        for i, (text, var) in enumerate(sanitize_opts):
            ttk.Checkbutton(sanitize_frame, text=text, variable=var).grid(
                row=i // 2, column=i % 2, sticky=tk.W, padx=2, pady=1)

        # ── 底部：进度和操作 ──
        bottom_frame = ttk.Frame(self.root, padding=10)
        bottom_frame.grid(row=2, column=0, sticky='ew', padx=10, pady=(0, 5))

        self.progress = ttk.Progressbar(bottom_frame, mode='determinate')
        self.progress.pack(fill=tk.X, pady=(0, 5))

        info_frame = ttk.Frame(bottom_frame)
        info_frame.pack(fill=tk.X, pady=(0, 5))

        self.status_label = ttk.Label(info_frame, text='就绪')
        self.status_label.pack(side=tk.LEFT)

        self.stats_label = ttk.Label(info_frame, text='', foreground='gray')
        self.stats_label.pack(side=tk.RIGHT)

        btn_frame = ttk.Frame(bottom_frame)
        btn_frame.pack(fill=tk.X)

        self.start_btn = ttk.Button(btn_frame, text='开始识别并重命名',
                                     command=self._start_processing, width=20)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.clear_btn = ttk.Button(btn_frame, text='清空列表',
                                     command=self._clear_list, width=12)
        self.clear_btn.pack(side=tk.LEFT)

        # ── 日志 ──
        log_frame = ttk.LabelFrame(self.root, text='处理日志', padding=5)
        log_frame.grid(row=3, column=0, sticky='nsew', padx=10, pady=(0, 10))

        self.log_text = tk.Text(log_frame, height=5, wrap=tk.WORD, state=tk.DISABLED)
        log_scrollbar = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scrollbar.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    # ──────────────────────────────────────────
    # OCR 状态与设置
    # ──────────────────────────────────────────
    def _update_ocr_status(self):
        if BaiduOCRConfig.is_configured():
            self.ocr_status_label.config(
                text=f'百度OCR已配置 (Key: {BaiduOCRConfig.masked_key()})', fg='green')
        else:
            self.ocr_status_label.config(
                text='百度OCR未配置，请点击"百度OCR设置"填写Key', fg='red')

    def _open_settings(self):
        dialog = BaiduOCRSettingsDialog(self.root)
        if dialog.result:
            self._update_ocr_status()
            self._log('百度OCR配置已保存')

    # ──────────────────────────────────────────
    # 日志
    # ──────────────────────────────────────────
    def _log(self, message):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, message + '\n')
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)
        self.root.update_idletasks()

    # ──────────────────────────────────────────
    # 文件夹与列表
    # ──────────────────────────────────────────
    def _select_folder(self):
        folder = filedialog.askdirectory(title='选择包含照片的文件夹')
        if folder:
            self.folder_path.set(folder)
            self._load_images()

    def _load_images(self):
        folder = self.folder_path.get()
        if not folder:
            return
        self.image_files = scan_images(folder)
        self._clear_list()
        self.current_preview_path = None
        self._orig_thumb_cache.clear()

        if not self.image_files:
            self._log('文件夹中没有找到支持的图片文件')
            self.status_label.config(text='未找到图片文件')
            return

        for img in self.image_files:
            self.tree.insert('', tk.END, values=(img.name, '', '等待处理'))

        self.status_label.config(text=f'找到 {len(self.image_files)} 张图片')
        self._log(f'已加载文件夹: {folder}')
        self._log(f'共找到 {len(self.image_files)} 张图片')
        self._update_stats()

        self.original_preview.config(image='', text='选择文件查看原图', fg='gray')
        self._clear_lines_tree()
        self.edit_var.set('')
        self.preview_hint.config(text='双击文件列表中的图片开始识别', foreground='#888888')

    def _clear_list(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.stats = {'success': 0, 'skip': 0, 'error': 0}
        self._update_stats()

    def _clear_lines_tree(self):
        for item in self.lines_tree.get_children():
            self.lines_tree.delete(item)

    def _update_stats(self):
        self.stats_label.config(
            text=f'成功: {self.stats["success"]}  |  跳过: {self.stats["skip"]}  |  失败: {self.stats["error"]}'
        )

    # ──────────────────────────────────────────
    # 预览
    # ──────────────────────────────────────────
    def _on_tree_select(self, event):
        """选中文件 → 显示原图缩略图"""
        selection = self.tree.selection()
        if not selection:
            return
        item = self.tree.item(selection[0])
        fname = str(item['values'][0])
        if not self.image_files:
            return
        for img in self.image_files:
            if img.name == fname:
                self.current_preview_path = str(img)
                self._schedule_preview_update()
                return

    def _on_tree_double_click(self, event):
        """双击 → 识别"""
        selection = self.tree.selection()
        if not selection:
            return
        item = self.tree.item(selection[0])
        fname = str(item['values'][0])
        for img in self.image_files:
            if img.name == fname:
                self._preview_recognize(img)
                return

    def _schedule_preview_update(self):
        if self._preview_after_id:
            try:
                self.root.after_cancel(self._preview_after_id)
            except Exception:
                pass
        self._preview_after_id = self.root.after(150, self._update_preview_display)

    def _update_preview_display(self):
        """更新原图缩略图"""
        self._preview_after_id = None
        if not self.current_preview_path:
            self.original_preview.config(image='', text='选择文件查看原图', fg='gray')
            return
        try:
            path = self.current_preview_path
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = 0
            cache_key = (path, mtime)
            orig_thumb = self._orig_thumb_cache.get(cache_key)
            if orig_thumb is None:
                orig_img = Image.open(path)
                orig_img.thumbnail((410, 290))
                orig_thumb = orig_img.copy()
                self._orig_thumb_cache[cache_key] = orig_thumb
                if len(self._orig_thumb_cache) > 30:
                    self._orig_thumb_cache.pop(next(iter(self._orig_thumb_cache)))

            buf = BytesIO()
            orig_thumb.save(buf, format='PNG')
            buf.seek(0)
            self.orig_photo = tk.PhotoImage(data=buf.read())
            self.original_preview.config(image=self.orig_photo, text='')
        except Exception as e:
            self._log(f'预览加载失败: {e}')
            self.original_preview.config(image='', text=f'无法加载\n{e}', fg='red')

    # ──────────────────────────────────────────
    # 预览识别（线程）
    # ──────────────────────────────────────────
    def _preview_recognize(self, img_path):
        if not BaiduOCRConfig.is_configured():
            messagebox.showwarning('提示', '请先在"百度OCR设置"里填写Key')
            return

        self.preview_hint.config(text='正在识别...', foreground='#0066cc')
        self._clear_lines_tree()
        self.edit_var.set('')
        self.root.update_idletasks()

        thread = threading.Thread(
            target=self._do_preview_recognize, args=(str(img_path),), daemon=True)
        thread.start()

    def _do_preview_recognize(self, img_path):
        """实际识别（子线程）"""
        try:
            client = get_client()
            lines = client.recognize(img_path)
            best, scored = select_watermark_line(lines)
            self.root.after(0, lambda: self._on_preview_recognized(
                img_path, len(lines), scored, best))
        except Exception as e:
            err = str(e)
            self.root.after(0, lambda: self._on_preview_error(err))

    def _on_preview_recognized(self, img_path, line_count, scored, best):
        """识别完成回调（主线程）"""
        # 填充识别行列表（按评分降序）
        for score, text in scored:
            if text == best and score >= 50:
                tag = 'best'
            elif score >= 50:
                tag = 'ok'
            else:
                tag = 'noise'
            self.lines_tree.insert('', tk.END, values=(text, score), tags=(tag,))

        self.lines_tree.tag_configure('best', background='#c8e6c9')    # 绿底=最佳
        self.lines_tree.tag_configure('ok', background='#e8f5e9')      # 浅绿=可选
        self.lines_tree.tag_configure('noise', foreground='#999999')   # 灰字=噪声

        # 自动选中最佳行
        if best:
            self.edit_var.set(best)
            self.preview_hint.config(text='已自动选中最佳行（评分最高）', foreground='#2e7d32')
            children = self.lines_tree.get_children()
            if children:
                self.lines_tree.selection_set(children[0])
        else:
            self.preview_hint.config(
                text='未识别到有效水印行，可手动选择或编辑', foreground='#ff8f00')

        self._log(f'预览识别 {Path(img_path).name}: 共{line_count}行, 最佳="{best}"')

    def _on_preview_error(self, err):
        self.preview_hint.config(text=f'识别失败: {err}', foreground='red')
        self._log(f'识别失败: {err}')

    def _on_line_select(self, event):
        """手动选择识别行"""
        selection = self.lines_tree.selection()
        if not selection:
            return
        item = self.lines_tree.item(selection[0])
        text = str(item['values'][0])
        self.edit_var.set(text)

    # ──────────────────────────────────────────
    # 批量处理
    # ──────────────────────────────────────────
    def _start_processing(self):
        if self.is_running:
            return
        if not self.image_files:
            messagebox.showwarning('提示', '请先选择包含照片的文件夹')
            return
        if not BaiduOCRConfig.is_configured():
            messagebox.showerror('错误', '百度OCR未配置，请先点击"百度OCR设置"填写Key')
            return

        self.is_running = True
        self.start_btn.config(text='处理中...', state=tk.DISABLED)
        self.select_btn.config(state=tk.DISABLED)
        self.settings_btn.config(state=tk.DISABLED)
        self.progress['value'] = 0
        self.progress['maximum'] = len(self.image_files)
        self.stats = {'success': 0, 'skip': 0, 'error': 0}
        self._clear_list()

        for img in self.image_files:
            self.tree.insert('', tk.END, values=(img.name, '', '等待处理'))

        self._log(f'开始处理 {len(self.image_files)} 张图片...')

        thread = threading.Thread(target=self._process_images, daemon=True)
        thread.start()

    def _process_images(self):
        """批量处理（子线程）"""
        sanitize_kwargs = {
            'keep_only_chinese_digit_dash': self.keep_only_chinese_digit_dash.get(),
            'remove_isolated_english': self.remove_isolated_english.get(),
            'remove_garbled_prefix': self.remove_garbled_prefix.get(),
            'remove_garbled_suffix': self.remove_garbled_suffix.get(),
            'normalize_dash': self.normalize_dash.get(),
            'collapse_whitespace': self.collapse_whitespace.get(),
        }

        try:
            client = get_client()
            for idx, img_path in enumerate(self.image_files):
                if not self.is_running:
                    break

                self.progress['value'] = idx + 1
                self.root.update_idletasks()

                item_id = self.tree.get_children()[idx]
                self.tree.set(item_id, '状态', '识别中...')
                self.root.update_idletasks()

                try:
                    lines = client.recognize(str(img_path))
                    best, _ = select_watermark_line(lines)
                    recognized_text = best
                except Exception as e:
                    self.tree.set(item_id, '状态', '失败')
                    self.tree.item(item_id, tags=('error',))
                    self.stats['error'] += 1
                    self._log(f'{img_path.name} - 识别异常: {e}')
                    self._update_stats()
                    self.status_label.config(
                        text=f'处理中 ({idx+1}/{len(self.image_files)})')
                    continue

                success, old_path, new_path, msg = rename_image_file(
                    img_path, recognized_text, **sanitize_kwargs)

                if success:
                    new_name = Path(new_path).name
                    self.tree.set(item_id, '新文件名', new_name)
                    self.tree.set(item_id, '状态', '成功')
                    self.tree.item(item_id, tags=('success',))
                    self.stats['success'] += 1
                    self._log(f'{Path(old_path).name} -> {new_name}')
                    self.image_files[idx] = Path(new_path)
                elif '未识别' in msg or '为空' in msg:
                    self.tree.set(item_id, '状态', '跳过')
                    self.tree.item(item_id, tags=('skip',))
                    self.stats['skip'] += 1
                    self._log(f'{img_path.name} - {msg}')
                else:
                    self.tree.set(item_id, '状态', '失败')
                    self.tree.item(item_id, tags=('error',))
                    self.stats['error'] += 1
                    self._log(f'{img_path.name} - {msg}')

                self._update_stats()
                self.status_label.config(
                    text=f'处理中 ({idx+1}/{len(self.image_files)})')

            self._processing_complete()
        except Exception as e:
            self._log(f'处理异常: {str(e)}')
            self._processing_complete()

    def _processing_complete(self):
        self.is_running = False
        self.root.after(0, self._reset_ui)

    def _reset_ui(self):
        self.start_btn.config(text='开始识别并重命名', state=tk.NORMAL)
        self.select_btn.config(state=tk.NORMAL)
        self.settings_btn.config(state=tk.NORMAL)
        self.status_label.config(text='处理完成')
        self._log('所有图片处理完成！')

        self.tree.tag_configure('success', foreground='#2e7d32')
        self.tree.tag_configure('skip', foreground='#ff8f00')
        self.tree.tag_configure('error', foreground='#c62828')


# ──────────────────────────────────────────────
# 程序入口
# ──────────────────────────────────────────────
def main():
    root = tk.Tk()
    PhotoRenamerApp(root)

    if not BaiduOCRConfig.is_configured():
        messagebox.showinfo('提示',
            '欢迎使用照片水印文字重命名工具！\n\n'
            '首次使用请点击"百度OCR设置"填写Key。\n'
            '（百度智能云通用文字识别，每天免费5万次）')

    root.mainloop()


if __name__ == '__main__':
    main()
