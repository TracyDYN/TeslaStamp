"""GUI 界面模块 - 基于 Tkinter 的特斯拉行车记录视频水印应用

界面结构：
- 顶部：视频文件选择与文件名解析信息
- 中部：视频帧预览（拖动滑块查看任意时间点，预览右下角时间水印效果）
- 时间控制：预览位置 / 片段开始 / 片段结束 三个滑块
- 底部：导出按钮 + 进度条 + 状态栏
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import timedelta
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageTk
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

from filename_parser import get_camera, parse_filename
from video_processor import (
    check_ffmpeg_python,
    ensure_ffmpeg_in_path,
    export_clip_with_watermark,
    extract_frame,
    find_ffmpeg,
    get_video_info,
    validate_ffmpeg,
)
from watermark import generate_ass_subtitle


class WatermarkApp:
    """水印应用主界面"""

    # 预览画面最大尺寸（像素）—— 适配 2896x1876 高分辨率视频
    # 严格限制高度上限，保证时间选择与导出按钮始终可见
    PREVIEW_MAX_W = 1040
    PREVIEW_MAX_H = 260

    @staticmethod
    def _get_config_dir() -> Path:
        """获取用户配置目录（持久化配置文件的存放位置）

        打包后脚本目录为 PyInstaller 临时解压目录（_MEIPASS），不可写入；
        因此配置文件统一存放在用户目录下的 AppData/Local/TeslaWatermarkTool
        （Windows）或 ~/.tesla_watermark_tool（其他系统）。

        Returns:
            配置目录 Path（若不存在则自动创建）
        """
        if os.name == 'nt':
            base = os.environ.get('LOCALAPPDATA') or Path.home()
            config_dir = Path(base) / 'TeslaWatermarkTool'
        else:
            config_dir = Path.home() / '.tesla_watermark_tool'
        config_dir.mkdir(parents=True, exist_ok=True)
        return config_dir

    @property
    def FFMPEG_CONFIG_FILE(self) -> Path:
        """ffmpeg 路径配置文件（持久化用户手动选择）"""
        return self._get_config_dir() / ".ffmpeg_path"

    @property
    def EXPORT_DIR_CONFIG_FILE(self) -> Path:
        """默认导出目录配置文件（持久化，避免每次导出重新选择）"""
        return self._get_config_dir() / ".export_dir"

    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("特斯拉行车记录视频水印工具")
        root.geometry("1180x720")
        root.minsize(1000, 640)

        # === 应用状态 ===
        self.video_path: Path | None = None
        self.start_time = None  # 文件名解析的起始时间 datetime
        self.camera: str | None = None
        self.video_info: dict | None = None
        self.ffmpeg_cmd: str | None = None
        self.duration: float = 0.0
        self.export_dir: Path | None = None  # 用户设置的默认导出目录
        self._preview_aspect: float | None = None  # 视频宽高比，用于动态匹配预览区
        self._adjusting_aspect = False  # 防止尺寸调整递归触发

        # 临时目录（存放预览帧与字幕文件）
        self._temp_dir = Path(tempfile.mkdtemp(prefix="tesla_wm_"))
        self._temp_frame = self._temp_dir / "preview.png"
        self._temp_subtitle = self._temp_dir / "watermark.ass"

        # 预览相关
        self._preview_photo = None  # 保持引用防止 GC
        self._seek_after_id = None  # 防抖定时器
        self._export_thread = None
        self._cancel_export = False

        # 环境检查（优先读取用户配置的 ffmpeg 路径）
        self.ffmpeg_cmd = self._load_ffmpeg_config() or find_ffmpeg()
        self.has_ffmpeg_python = check_ffmpeg_python()
        # 将 ffmpeg 所在目录加入进程 PATH，使 ffmpeg-python 能找到 ffprobe
        if self.ffmpeg_cmd:
            ensure_ffmpeg_in_path(self.ffmpeg_cmd)

        # 加载持久化的默认导出目录
        self.export_dir = self._load_export_dir()

        # 配置主题样式（必须在构建 UI 前完成）
        self._setup_style()
        self._build_ui()
        self._update_env_status()

    # ------------------------------------------------------------------
    # 主题与样式
    # ------------------------------------------------------------------
    # 主题色板：深色专业感 + 蓝色强调 + 绿色导出 + 红色取消
    COLOR_BG = "#1e2330"          # 主背景（深蓝灰）
    COLOR_SURFACE = "#272d3d"     # 面板背景
    COLOR_SURFACE_ALT = "#2f3649" # 次级面板
    COLOR_BORDER = "#3a4358"      # 边框
    COLOR_TEXT = "#e8ecf3"        # 主文本
    COLOR_TEXT_MUTED = "#9aa3b8"  # 次级文本
    COLOR_ACCENT = "#4a9eff"      # 强调蓝（标题/滑块）
    COLOR_EXPORT = "#22c55e"      # 导出绿（主操作）
    COLOR_EXPORT_HOVER = "#16a34a"
    COLOR_CANCEL = "#ef4444"      # 取消红
    COLOR_CANCEL_HOVER = "#dc2626"
    FONT_FAMILY = "Microsoft YaHei UI"  # 中文友好字体
    FONT_TITLE = ("Microsoft YaHei UI", 11, "bold")
    FONT_BODY = ("Microsoft YaHei UI", 10)
    FONT_MONO = ("Consolas", 10, "bold")  # 时间码等

    def _setup_style(self):
        """配置 ttk 主题样式，建立深色专业视觉层次

        - 主背景深蓝灰，面板分层
        - 导出按钮：绿色强调 + 加粗大字号，视觉最突出
        - 取消按钮：红色警示
        - 普通按钮：蓝色边框次级操作
        """
        style = ttk.Style(self.root)
        # 使用 clam 作为基础主题，颜色可控性最强
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass

        # ---- 全局背景与文本 ----
        style.configure('.', background=self.COLOR_BG,
                        foreground=self.COLOR_TEXT,
                        fieldbackground=self.COLOR_SURFACE,
                        bordercolor=self.COLOR_BORDER,
                        lightcolor=self.COLOR_BORDER,
                        darkcolor=self.COLOR_BORDER,
                        font=self.FONT_BODY)

        # ---- LabelFrame：面板分层 ----
        style.configure('TLabelframe', background=self.COLOR_SURFACE,
                        bordercolor=self.COLOR_BORDER, borderwidth=1,
                        relief='solid')
        style.configure('TLabelframe.Label', background=self.COLOR_SURFACE,
                        foreground=self.COLOR_ACCENT, font=self.FONT_TITLE)

        # ---- Label：分主/次/强调三种 ----
        style.configure('TLabel', background=self.COLOR_SURFACE,
                        foreground=self.COLOR_TEXT, font=self.FONT_BODY)
        style.configure('Muted.TLabel', background=self.COLOR_SURFACE,
                        foreground=self.COLOR_TEXT_MUTED)
        style.configure('Accent.TLabel', background=self.COLOR_SURFACE,
                        foreground=self.COLOR_ACCENT, font=self.FONT_TITLE)
        style.configure('Title.TLabel', background=self.COLOR_BG,
                        foreground=self.COLOR_TEXT, font=self.FONT_TITLE)
        # 贴在主背景上的 Label（非面板内）
        style.configure('Bg.TLabel', background=self.COLOR_BG,
                        foreground=self.COLOR_TEXT, font=self.FONT_BODY)
        style.configure('BgMuted.TLabel', background=self.COLOR_BG,
                        foreground=self.COLOR_TEXT_MUTED)
        style.configure('BgAccent.TLabel', background=self.COLOR_BG,
                        foreground=self.COLOR_ACCENT, font=self.FONT_TITLE)
        # 顶层状态栏 Label（贴在主背景上）
        style.configure('Status.TLabel', background=self.COLOR_SURFACE_ALT,
                        foreground=self.COLOR_TEXT_MUTED, font=self.FONT_BODY)

        # ---- 普通按钮：透明感次级操作 ----
        style.configure('TButton', background=self.COLOR_SURFACE_ALT,
                        foreground=self.COLOR_TEXT, font=self.FONT_BODY,
                        borderwidth=0, focusthickness=2,
                        focuscolor=self.COLOR_ACCENT, padding=(10, 6))
        style.map('TButton',
                  background=[('active', self.COLOR_BORDER),
                              ('disabled', self.COLOR_SURFACE)],
                  foreground=[('disabled', self.COLOR_TEXT_MUTED)])

        # ---- 导出按钮：绿色强调，最突出 ----
        style.configure('Export.TButton', background=self.COLOR_EXPORT,
                        foreground='white',
                        font=("Microsoft YaHei UI", 11, "bold"),
                        borderwidth=0, focusthickness=3,
                        focuscolor='white', padding=(24, 12))
        style.map('Export.TButton',
                  background=[('active', self.COLOR_EXPORT_HOVER),
                              ('disabled', '#4b5563')],
                  foreground=[('disabled', '#9ca3af')])

        # ---- 取消按钮：红色警示 ----
        style.configure('Cancel.TButton', background=self.COLOR_CANCEL,
                        foreground='white',
                        font=("Microsoft YaHei UI", 10, "bold"),
                        borderwidth=0, padding=(14, 8))
        style.map('Cancel.TButton',
                  background=[('active', self.COLOR_CANCEL_HOVER),
                              ('disabled', '#4b5563')],
                  foreground=[('disabled', '#9ca3af')])

        # ---- 滑块：蓝色强调 ----
        style.configure('TScale', background=self.COLOR_SURFACE,
                        troughcolor=self.COLOR_SURFACE_ALT,
                        bordercolor=self.COLOR_BORDER,
                        lightcolor=self.COLOR_ACCENT,
                        darkcolor=self.COLOR_ACCENT)
        style.map('TScale',
                  troughcolor=[('active', self.COLOR_BORDER)])

        # ---- 进度条：蓝色填充 ----
        style.configure('TProgressbar', background=self.COLOR_ACCENT,
                        troughcolor=self.COLOR_SURFACE_ALT,
                        bordercolor=self.COLOR_BORDER,
                        lightcolor=self.COLOR_ACCENT,
                        darkcolor=self.COLOR_ACCENT, thickness=14)

        # ---- Entry/Combobox ----
        style.configure('TEntry', fieldbackground=self.COLOR_SURFACE_ALT,
                        foreground=self.COLOR_TEXT,
                        bordercolor=self.COLOR_BORDER, insertcolor=self.COLOR_TEXT)

        # ---- 根窗口背景 ----
        self.root.configure(bg=self.COLOR_BG)

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _build_ui(self):
        # 主容器使用 grid 左右分栏：左侧仅预览，右侧集中所有控制操作
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=3)              # 左侧预览可水平扩展
        main.columnconfigure(1, weight=0, minsize=340)  # 右侧控制区固定最小宽度
        main.rowconfigure(0, weight=1)                 # 内容区可垂直扩展

        # === 左侧：视频预览区（独占全部剩余空间） ===
        left_frame = ttk.Frame(main)
        left_frame.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 12))
        left_frame.rowconfigure(0, weight=1)
        left_frame.columnconfigure(0, weight=1)

        self.preview_frame = ttk.LabelFrame(
            left_frame, text="  视频预览（右下角为时间水印效果预览）  ", padding=8)
        self.preview_frame.grid(row=0, column=0, sticky=tk.NSEW)
        self.preview_frame.rowconfigure(0, weight=1)
        self.preview_frame.columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(self.preview_frame, bg="#0a0d14",
                                 highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky=tk.NSEW)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self._show_placeholder("请选择视频文件")

        # === 右侧：控制区（文件选择 + 信息 + 时间选择 + 导出） ===
        right_frame = ttk.Frame(main)
        right_frame.grid(row=0, column=1, sticky=tk.NSEW)

        # -- 视频文件选择 --
        file_frame = ttk.LabelFrame(right_frame, text="  视频文件  ", padding=10)
        file_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Button(file_frame, text="选择视频…",
                   command=self.select_video).pack(side=tk.LEFT)
        self.lbl_file = ttk.Label(file_frame, text="未选择文件",
                                   style='Muted.TLabel')
        self.lbl_file.pack(side=tk.LEFT, padx=(12, 0), fill=tk.X, expand=True)

        # 文件名解析信息（紧凑垂直排列在右侧）
        info_frame = ttk.Frame(right_frame)
        info_frame.pack(fill=tk.X, pady=(0, 10))
        self.lbl_start_time = ttk.Label(
            info_frame, text="文件名起始时间：—", style='BgAccent.TLabel')
        self.lbl_start_time.pack(anchor=tk.W, pady=(0, 4))
        info_row2 = ttk.Frame(info_frame)
        info_row2.pack(fill=tk.X)
        self.lbl_camera = ttk.Label(info_row2, text="", style='BgMuted.TLabel')
        self.lbl_camera.pack(side=tk.LEFT)
        self.lbl_duration = ttk.Label(info_row2, text="", style='BgMuted.TLabel')
        self.lbl_duration.pack(side=tk.LEFT, padx=(16, 0))
        self.lbl_resolution = ttk.Label(info_row2, text="", style='BgMuted.TLabel')
        self.lbl_resolution.pack(side=tk.LEFT, padx=(16, 0))

        # -- 时间选择 --
        ctrl_frame = ttk.LabelFrame(
            right_frame, text="  时间选择（可任意选择片段）  ", padding=10)
        ctrl_frame.pack(fill=tk.X, pady=(0, 10))

        # 预览位置滑块
        ttk.Label(ctrl_frame, text="预览位置：").grid(
            row=0, column=0, sticky=tk.W, pady=4)
        self.scale_preview = ttk.Scale(
            ctrl_frame, from_=0, to=100, orient=tk.HORIZONTAL,
            command=self._on_preview_seek)
        self.scale_preview.grid(row=0, column=1, sticky=tk.EW, padx=8, pady=4)
        self.lbl_preview_time = ttk.Label(
            ctrl_frame, text="00:00", width=10, style='Accent.TLabel',
            font=self.FONT_MONO)
        self.lbl_preview_time.grid(row=0, column=2, pady=4)

        # 片段开始滑块
        ttk.Label(ctrl_frame, text="片段开始：").grid(
            row=1, column=0, sticky=tk.W, pady=4)
        self.scale_start = ttk.Scale(
            ctrl_frame, from_=0, to=100, orient=tk.HORIZONTAL,
            command=self._on_start_change)
        self.scale_start.grid(row=1, column=1, sticky=tk.EW, padx=8, pady=4)
        self.lbl_start_sel = ttk.Label(
            ctrl_frame, text="00:00", width=10, style='Accent.TLabel',
            font=self.FONT_MONO)
        self.lbl_start_sel.grid(row=1, column=2, pady=4)

        # 片段结束滑块
        ttk.Label(ctrl_frame, text="片段结束：").grid(
            row=2, column=0, sticky=tk.W, pady=4)
        self.scale_end = ttk.Scale(
            ctrl_frame, from_=0, to=100, orient=tk.HORIZONTAL,
            command=self._on_end_change)
        self.scale_end.grid(row=2, column=1, sticky=tk.EW, padx=8, pady=4)
        self.lbl_end_sel = ttk.Label(
            ctrl_frame, text="00:00", width=10, style='Accent.TLabel',
            font=self.FONT_MONO)
        self.lbl_end_sel.grid(row=2, column=2, pady=4)

        ctrl_frame.columnconfigure(1, weight=1)

        # 选中片段时长
        bottom_row = ttk.Frame(ctrl_frame)
        bottom_row.grid(row=3, column=0, columnspan=3, pady=(8, 0),
                        sticky=tk.EW)
        self.lbl_clip_duration = ttk.Label(
            bottom_row, text="选中片段：00:00", style='Accent.TLabel',
            font=("Microsoft YaHei UI", 10, "bold"))
        self.lbl_clip_duration.pack(side=tk.LEFT)

        # -- 导出 --
        export_frame = ttk.LabelFrame(right_frame, text="  导出  ", padding=10)
        export_frame.pack(fill=tk.X)

        # 导出目录设置行
        dir_row = ttk.Frame(export_frame)
        dir_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(dir_row, text="默认导出目录：").pack(side=tk.LEFT)
        self.lbl_export_dir = ttk.Label(
            dir_row, text="未设置（导出时将询问）", style='Muted.TLabel')
        self.lbl_export_dir.pack(side=tk.LEFT, fill=tk.X, expand=True,
                                  padx=(8, 8))
        ttk.Button(dir_row, text="更改…",
                   command=self._select_export_dir).pack(side=tk.LEFT)
        self._refresh_export_dir_label()

        # 导出操作行
        op_row = ttk.Frame(export_frame)
        op_row.pack(fill=tk.X)
        self.btn_export = ttk.Button(
            op_row, text="  ▶  导出带水印片段  ", command=self.export,
            state=tk.DISABLED, style='Export.TButton')
        self.btn_export.pack(side=tk.LEFT)
        self.btn_cancel = ttk.Button(
            op_row, text="取消", command=self.cancel_export,
            state=tk.DISABLED, style='Cancel.TButton')
        self.btn_cancel.pack(side=tk.LEFT, padx=(10, 0))
        self.progress = ttk.Progressbar(
            op_row, orient=tk.HORIZONTAL, mode='determinate')
        self.progress.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(14, 8))
        self.lbl_progress = ttk.Label(
            op_row, text="", width=9, style='Accent.TLabel',
            font=self.FONT_MONO)
        self.lbl_progress.pack(side=tk.LEFT)

        # 状态栏
        self.lbl_status = ttk.Label(self.root, text="就绪",
                                     style='Status.TLabel',
                                     anchor=tk.W, padding=(10, 4))
        self.lbl_status.pack(side=tk.BOTTOM, fill=tk.X)

    # ------------------------------------------------------------------
    # 环境与状态
    # ------------------------------------------------------------------
    def _load_ffmpeg_config(self):
        """从配置文件读取用户手动指定的 ffmpeg 路径

        Returns:
            验证通过的 ffmpeg 路径；无效或不存在返回 None
        """
        try:
            if self.FFMPEG_CONFIG_FILE.exists():
                path = self.FFMPEG_CONFIG_FILE.read_text(
                    encoding='utf-8').strip()
                if path:
                    return validate_ffmpeg(path)
        except Exception:
            pass
        return None

    def _save_ffmpeg_config(self, path: str):
        """持久化用户选择的 ffmpeg 路径到配置文件"""
        try:
            self.FFMPEG_CONFIG_FILE.write_text(path, encoding='utf-8')
        except Exception:
            pass

    def _load_export_dir(self):
        """从配置文件读取用户设置的默认导出目录

        Returns:
            存在且有效的目录 Path；否则返回 None
        """
        try:
            if self.EXPORT_DIR_CONFIG_FILE.exists():
                dir_str = self.EXPORT_DIR_CONFIG_FILE.read_text(
                    encoding='utf-8').strip()
                if dir_str:
                    p = Path(dir_str)
                    if p.is_dir():
                        return p
        except Exception:
            pass
        return None

    def _save_export_dir(self, dir_path: Path):
        """持久化默认导出目录到配置文件"""
        try:
            self.EXPORT_DIR_CONFIG_FILE.write_text(
                str(dir_path), encoding='utf-8')
        except Exception:
            pass

    def _select_export_dir(self):
        """让用户选择默认导出目录并持久化"""
        init_dir = str(self.export_dir) if self.export_dir else \
            (str(self.video_path.parent) if self.video_path else None)
        chosen = filedialog.askdirectory(
            title="选择默认导出目录", initialdir=init_dir)
        if not chosen:
            return
        self.export_dir = Path(chosen)
        self._save_export_dir(self.export_dir)
        self._refresh_export_dir_label()
        self._set_status(f"默认导出目录已设置为：{self.export_dir}")

    def _refresh_export_dir_label(self):
        """刷新导出目录显示标签"""
        if hasattr(self, 'lbl_export_dir'):
            text = str(self.export_dir) if self.export_dir else "未设置（导出时将询问）"
            self.lbl_export_dir.config(text=text)

    def _update_env_status(self):
        """环境依赖检查与状态更新

        ffmpeg 通过打包内置或脚本同目录提供，不再检查系统安装状态；
        仅检查 Python 库依赖（ffmpeg-python、Pillow）。
        """
        msgs = []
        if not self.has_ffmpeg_python:
            msgs.append("未安装 ffmpeg-python（pip install ffmpeg-python）")
        if not _HAS_PIL:
            msgs.append("未安装 Pillow（pip install Pillow）")
        if msgs:
            self._set_status("⚠ 环境警告：" + "；".join(msgs))
        elif not self.ffmpeg_cmd:
            # ffmpeg 未就绪（理论上打包后不会出现）
            self._set_status("⚠ 未找到 ffmpeg，请重新获取程序")

    def _set_status(self, msg: str):
        self.lbl_status.config(text=msg)

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def _show_placeholder(self, text: str):
        """预览区显示占位文字"""
        self.canvas.delete("all")
        w = max(self.canvas.winfo_width(), 100)
        h = max(self.canvas.winfo_height(), 60)
        self.canvas.create_text(
            w // 2, h // 2, text=text, fill="#5a6378",
            font=("Microsoft YaHei UI", 13))

    @staticmethod
    def _format_time(seconds: float) -> str:
        """秒数格式化为 MM:SS 或 HH:MM:SS"""
        s = max(0, int(seconds))
        hrs, rem = divmod(s, 3600)
        mins, secs = divmod(rem, 60)
        if hrs > 0:
            return f"{hrs:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    # ------------------------------------------------------------------
    # 文件选择与加载
    # ------------------------------------------------------------------
    def select_video(self):
        path = filedialog.askopenfilename(
            title="选择特斯拉行车记录视频",
            filetypes=[
                ("视频文件", "*.mp4 *.mov *.avi *.mkv"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            self._load_video(Path(path))

    def _load_video(self, path: Path):
        # 环境前置检查
        if not self.ffmpeg_cmd:
            messagebox.showerror(
                "缺少 ffmpeg",
                "未找到 ffmpeg，无法加载视频。\n\n"
                "程序内置 ffmpeg 丢失，请重新获取程序。")
            return
        if not self.has_ffmpeg_python:
            messagebox.showerror("错误",
                                 "未安装 ffmpeg-python，无法读取视频信息")
            return

        # 解析文件名
        start_time = parse_filename(path.name)
        camera = get_camera(path.name)
        if start_time is None:
            if not messagebox.askyesno(
                "文件名格式不符",
                f"无法从文件名解析日期时间：\n{path.name}\n\n"
                "期望格式：2026-06-22_06-59-49-front.mp4\n"
                "将无法生成时间水印，是否仍加载该视频？",
            ):
                return

        # 读取视频信息
        info = get_video_info(path)
        if not info or info['duration'] <= 0:
            messagebox.showerror("错误", "无法读取视频信息，请检查文件")
            return

        # 保存状态
        self.video_path = path
        self.start_time = start_time
        self.camera = camera
        self.video_info = info
        self.duration = info['duration']
        # 记录视频宽高比，用于动态匹配预览区比例（消除黑边）
        if info.get('width') and info.get('height') and info['height'] > 0:
            self._preview_aspect = info['width'] / info['height']
        else:
            self._preview_aspect = None

        # 更新 UI（已加载文件用主文本色，区别于未加载的次级色）
        self.lbl_file.config(text=path.name, style='TLabel')
        if start_time:
            self.lbl_start_time.config(
                text=f"文件名起始时间："
                     f"{start_time.strftime('%Y-%m-%d %H:%M:%S')}")
        else:
            self.lbl_start_time.config(text="文件名起始时间：解析失败")
        self.lbl_camera.config(
            text=f"摄像头：{camera}" if camera else "")
        self.lbl_duration.config(
            text=f"时长：{self._format_time(self.duration)}")
        if info['width'] and info['height']:
            self.lbl_resolution.config(
                text=f"分辨率：{info['width']}x{info['height']}")

        # 重置滑块
        max_val = max(self.duration, 0.001)
        for sc in (self.scale_preview, self.scale_start, self.scale_end):
            sc.config(from_=0, to=max_val)
        self.scale_preview.set(0)
        self.scale_start.set(0)
        self.scale_end.set(self.duration)
        self.lbl_preview_time.config(text="00:00")
        self.lbl_start_sel.config(text="00:00")
        self.lbl_end_sel.config(text=self._format_time(self.duration))
        self._update_clip_duration()

        # 提取首帧预览
        self._seek_preview(0)
        # 首帧加载前先按视频比例调整预览区高度，避免首帧黑边
        self.root.after(50, self._apply_preview_aspect)

        # 启用导出按钮（需有起始时间才能生成水印）
        self.btn_export.config(
            state=tk.NORMAL if start_time else tk.DISABLED)
        self._set_status(f"已加载：{path.name}")

    # ------------------------------------------------------------------
    # 预览与帧提取
    # ------------------------------------------------------------------
    def _on_preview_seek(self, _value):
        """预览滑块拖动，200ms 防抖"""
        if self._seek_after_id:
            self.root.after_cancel(self._seek_after_id)
        self._seek_after_id = self.root.after(200, self._do_seek)

    def _do_seek(self):
        self._seek_after_id = None
        if not self.video_path:
            return
        t = float(self.scale_preview.get())
        self.lbl_preview_time.config(text=self._format_time(t))
        self._seek_preview(t)

    def _seek_preview(self, time: float):
        """后台线程提取指定时间帧并显示"""
        if not self.video_path or not self.ffmpeg_cmd:
            return

        def worker():
            ok = extract_frame(
                self.ffmpeg_cmd, self.video_path, time, self._temp_frame)
            if ok:
                self.root.after(0, lambda: self._display_frame(time))
            else:
                self.root.after(
                    0, lambda: self._show_placeholder("无法提取该时间点的帧"))

        threading.Thread(target=worker, daemon=True).start()

    def _display_frame(self, time: float):
        """在 Canvas 上显示预览帧，并叠加模拟水印"""
        if not _HAS_PIL or not self._temp_frame.exists():
            return
        try:
            img = Image.open(self._temp_frame)
            cw = max(self.canvas.winfo_width(), 100)
            ch = max(self.canvas.winfo_height(), 60)
            # 等比缩放至预览区域（thumbnail 保持视频原始比例不变形）
            img.thumbnail((cw, ch), Image.LANCZOS)
            self._preview_photo = ImageTk.PhotoImage(img)
            self.canvas.delete("all")
            # 计算图像实际显示尺寸（thumbnail 后的尺寸），用于精确定位水印
            img_w, img_h = img.size
            # 图像居中显示，计算其在 Canvas 中的实际边界
            img_left = (cw - img_w) // 2
            img_top = (ch - img_h) // 2
            img_right = img_left + img_w
            img_bottom = img_top + img_h
            # 居中绘制图像
            self.canvas.create_image(
                cw // 2, ch // 2, image=self._preview_photo, anchor=tk.CENTER)
            # 模拟水印：绘制在【视频画面】右下角而非 Canvas 右下角
            # 水印位置基于图像实际边界，边距按图像宽度比例计算
            if self.start_time:
                real = self.start_time + timedelta(seconds=time)
                text = real.strftime("%Y-%m-%d %H:%M:%S")
                # 字号与边距随图像实际显示宽度动态计算
                font_size = max(14, min(28, img_w // 50))
                margin = max(8, img_w // 60)
                self.canvas.create_text(
                    img_right - margin, img_bottom - margin,
                    text=text, fill="white",
                    font=("Arial", font_size, "bold"), anchor="se")
        except Exception as e:
            self._show_placeholder(f"显示失败：{e}")

    def _apply_preview_aspect(self):
        """根据视频宽高比动态调整 Canvas 高度，使预览区比例与视频一致

        消除黑边：Canvas 高度 = 当前宽度 / 视频宽高比
        防递归：通过 _adjusting_aspect 标志位避免 <Configure> 回调死循环
        同时限制 preview_frame 的 grid 行高度，防止左侧过度扩张挤压右侧
        """
        if self._adjusting_aspect or not self._preview_aspect:
            return
        cw = self.canvas.winfo_width()
        if cw < 50:
            return
        target_h = int(cw / self._preview_aspect)
        # 限制最大高度，避免左侧预览区过高导致窗口纵向膨胀
        target_h = min(target_h, self.PREVIEW_MAX_H)
        # 同时设置最小高度，避免视频比例极端时预览区过小
        target_h = max(target_h, 160)
        cur_h = self.canvas.winfo_height()
        if abs(cur_h - target_h) > 2:
            self._adjusting_aspect = True
            try:
                self.canvas.config(height=target_h)
                # 限制 preview_frame 的 grid 行最小高度，防止 grid 分配过多空间
                self.preview_frame.rowconfigure(0, minsize=target_h)
            finally:
                self._adjusting_aspect = False

    def _on_canvas_resize(self, event):
        """画布尺寸变化时：先按视频比例调整高度，再重绘当前帧"""
        if self._preview_aspect and not self._adjusting_aspect:
            self._apply_preview_aspect()
        if self.video_path:
            self._display_frame(float(self.scale_preview.get()))

    # ------------------------------------------------------------------
    # 片段时间选择
    # ------------------------------------------------------------------
    def _on_start_change(self, value):
        t = float(value)
        self.lbl_start_sel.config(text=self._format_time(t))
        if t > float(self.scale_end.get()):
            self.scale_end.set(t)
            self.lbl_end_sel.config(text=self._format_time(t))
        self._update_clip_duration()

    def _on_end_change(self, value):
        t = float(value)
        self.lbl_end_sel.config(text=self._format_time(t))
        if t < float(self.scale_start.get()):
            self.scale_start.set(t)
            self.lbl_start_sel.config(text=self._format_time(t))
        self._update_clip_duration()

    def _update_clip_duration(self):
        s = float(self.scale_start.get())
        e = float(self.scale_end.get())
        d = max(0.0, e - s)
        self.lbl_clip_duration.config(
            text=f"选中片段：{self._format_time(d)}（{d:.2f} 秒）")

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------
    def export(self):
        if not self.video_path or not self.start_time:
            return

        s = float(self.scale_start.get())
        e = float(self.scale_end.get())
        if e - s < 0.1:
            messagebox.showwarning("提示", "选中片段过短，请调整开始/结束时间")
            return

        # 默认输出文件名：原文件名_wm_起始秒-结束秒.mp4
        stem = self.video_path.stem
        out_name = f"{stem}_wm_{int(s):04d}-{int(e):04d}.mp4"

        # 已设置默认导出目录：直接拼接路径，不再每次询问
        # 同名文件存在时自动追加序号避免覆盖
        if self.export_dir and self.export_dir.is_dir():
            base = self.export_dir / out_name
            out_path = base
            n = 1
            while out_path.exists():
                out_path = self.export_dir / \
                    f"{stem}_wm_{int(s):04d}-{int(e):04d}_{n}.mp4"
                n += 1
        else:
            # 未设置目录：首次询问并保存为默认目录
            chosen = filedialog.asksaveasfilename(
                title="保存带水印视频（将保存所在目录为默认导出目录）",
                defaultextension=".mp4",
                initialfile=out_name,
                initialdir=str(self.video_path.parent),
                filetypes=[("MP4 视频", "*.mp4"), ("所有文件", "*.*")],
            )
            if not chosen:
                return
            out_path = Path(chosen)
            # 记住所选目录供下次使用
            self.export_dir = out_path.parent
            self._save_export_dir(self.export_dir)
            self._refresh_export_dir_label()

        # 生成 ASS 字幕：基准时间 = 文件名起始时间 + 片段开始偏移
        # 截取后的片段时间从 0 开始，字幕偏移从 0 计，显示文本为基准时间+偏移
        clip_base = self.start_time + timedelta(seconds=s)
        generate_ass_subtitle(
            start_time=clip_base,
            duration=e - s,
            output_path=self._temp_subtitle,
        )

        # 切换至导出中状态
        self.btn_export.config(state=tk.DISABLED)
        self.btn_cancel.config(state=tk.NORMAL)
        self._cancel_export = False
        self.progress['value'] = 0
        self.lbl_progress.config(text="0%")
        self._set_status("正在导出…")

        def worker():
            def on_progress(p):
                if self._cancel_export:
                    return False
                self.root.after(0, lambda: self._update_progress(p))
                return None

            ok, err = export_clip_with_watermark(
                self.ffmpeg_cmd,
                self.video_path,
                self._temp_subtitle,
                out_path,
                s, e,
                progress_callback=on_progress,
            )
            self.root.after(
                0, lambda: self._on_export_done(ok, err, out_path))

        self._export_thread = threading.Thread(target=worker, daemon=True)
        self._export_thread.start()

    def _update_progress(self, p: float):
        pct = int(p * 100)
        self.progress['value'] = pct
        self.lbl_progress.config(text=f"{pct}%")

    def _on_export_done(self, ok: bool, err: str, out_path: Path):
        self.btn_export.config(state=tk.NORMAL)
        self.btn_cancel.config(state=tk.DISABLED)
        if ok:
            self.progress['value'] = 100
            self.lbl_progress.config(text="100%")
            self._set_status(f"导出完成：{out_path}")
            if messagebox.askyesno(
                "导出成功",
                f"已导出带水印视频：\n{out_path}\n\n是否打开所在文件夹？",
            ):
                self._reveal_in_explorer(out_path)
        else:
            self._set_status(f"导出失败：{err}")
            messagebox.showerror("导出失败", err)

    @staticmethod
    def _reveal_in_explorer(path: Path):
        """在文件管理器中定位文件"""
        try:
            if os.name == 'nt':
                subprocess.Popen(['explorer', '/select,', str(path)])
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', '-R', str(path)])
            else:
                subprocess.Popen(['xdg-open', str(path.parent)])
        except Exception:
            pass

    def cancel_export(self):
        self._cancel_export = True
        self._set_status("正在取消导出…")

    # ------------------------------------------------------------------
    # 清理
    # ------------------------------------------------------------------
    def cleanup(self):
        """清理临时目录"""
        shutil.rmtree(self._temp_dir, ignore_errors=True)


def launch_app():
    """启动 GUI 应用"""
    root = tk.Tk()
    app = WatermarkApp(root)

    def on_close():
        app.cleanup()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()
