"""特斯拉行车记录视频水印工具 - 主入口

功能：
1. 从文件名读取日期时间（如 2026-06-22_06-59-49-front.mp4）
2. GUI 界面预览视频，可拖动滑块查看任意时间点
3. 任意选择片段开始/结束时间
4. 导出带右下角时间水印的视频片段（原画质视觉无损输出）

运行：python main.py
依赖：ffmpeg（系统）、ffmpeg-python、Pillow
"""
from gui import launch_app


if __name__ == "__main__":
    launch_app()
