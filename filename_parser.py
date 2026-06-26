"""文件名解析模块 - 从特斯拉行车记录视频文件名提取日期时间

文件名格式示例：2026-06-22_06-59-49-front.mp4
- 日期：YYYY-MM-DD
- 时间：HH-MM-SS（分隔符为 - 而非 :）
- 摄像头标识：front / back / left / right / rear 等
"""
import re
from datetime import datetime
from pathlib import Path

# 特斯拉行车记录文件名匹配模式
# 分组：年、月、日、时、分、秒、摄像头标识
FILENAME_PATTERN = re.compile(
    r'(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})-([a-zA-Z]+)'
)


def parse_filename(filename: str):
    """从文件名解析起始日期时间

    Args:
        filename: 文件名或完整路径

    Returns:
        起始时间 datetime 对象；解析失败返回 None
    """
    # 仅取文件名部分，避免路径干扰
    name = Path(filename).name
    match = FILENAME_PATTERN.search(name)
    if not match:
        return None
    year, month, day, hour, minute, second, _camera = match.groups()
    try:
        return datetime(
            int(year), int(month), int(day),
            int(hour), int(minute), int(second)
        )
    except ValueError:
        # 非法日期（如 06-31）
        return None


def get_camera(filename: str):
    """从文件名提取摄像头标识（如 front/back）

    Returns:
        摄像头标识小写字符串；解析失败返回 None
    """
    name = Path(filename).name
    match = FILENAME_PATTERN.search(name)
    if match:
        return match.group(7).lower()
    return None
