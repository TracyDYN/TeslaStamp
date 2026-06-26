"""水印生成模块 - 生成 ASS 字幕文件用于时间水印叠加

采用 ASS（Advanced SubStation Alpha）字幕格式，可精确控制
水印位置（右下角）、字体、颜色、描边等样式，符合原画质要求
（字幕作为叠加层，不重编码影响画质）。

水印内容：基于文件名起始时间 + 视频内时间偏移，逐秒显示真实日期时间
"""
from datetime import datetime, timedelta
from pathlib import Path


# ASS 颜色格式为 &HAABBGGRR（十六进制，AA=不透明度，BBGGRR=BGR分量）
# &H00FFFFFF = 不透明白色；&H00000000 = 不透明黑色描边
ASS_COLOR_WHITE = "&H00FFFFFF"
ASS_COLOR_BLACK = "&H00000000"

# ASS 对齐方式：1-3 底部，7-9 顶部；奇数左，偶数中，+1右
# 3 = 底部右对齐（右下角）
ALIGNMENT_BOTTOM_RIGHT = 3


def _format_ass_time(seconds: float) -> str:
    """将秒数转换为 ASS 时间格式 H:MM:SS.cc（百分秒）"""
    total_ms = int(seconds * 1000)
    hrs = total_ms // 3_600_000
    mins = (total_ms % 3_600_000) // 60_000
    secs = (total_ms % 60_000) // 1000
    cs = (total_ms % 1000) // 10
    return f"{hrs:d}:{mins:02d}:{secs:02d}.{cs:02d}"


def generate_ass_subtitle(
    start_time: datetime,
    duration: float,
    output_path: Path,
    interval: float = 0.5,
    font_size: int = 96,
    margin_v: int = 50,
    margin_r: int = 60,
) -> Path:
    """生成 ASS 字幕文件，逐 interval 秒显示对应真实时间

    Args:
        start_time: 视频起始真实时间（来自文件名）
        duration: 视频总时长（秒）
        output_path: ASS 文件输出路径
        interval: 字幕更新间隔（秒），0.5 表示每 0.5 秒更新一次显示
        font_size: 字号（基于 2896x1876 基准，subtitles 滤镜按 PlayResX/Y 缩放）
        margin_v: 垂直边距（像素，随字号同步调整）
        margin_r: 右侧边距（像素，随字号同步调整）

    Returns:
        ASS 文件路径
    """
    # ASS 文件头：PlayResX/Y 决定字幕坐标系基准
    # 设为视频实际分辨率 2896x1876，字号 1:1 显示无需缩放，保证大字体清晰
    header = (
        "[Script Info]\n"
        "; 特斯拉行车记录时间水印\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 2896\n"
        "PlayResY: 1876\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Watermark,Arial,{font_size},{ASS_COLOR_WHITE},"
        f"&H000000FF,{ASS_COLOR_BLACK},&H64000000,1,0,0,0,100,100,0,0,"
        f"1,2,1,{ALIGNMENT_BOTTOM_RIGHT},10,{margin_r},{margin_v},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
    )

    # 逐 interval 秒生成一条字幕，显示该时刻对应的真实日期时间
    entries = []
    current = 0.0
    while current < duration:
        end = min(current + interval, duration)
        # 当前视频时间对应的真实时间 = 起始时间 + 视频内偏移
        real_time = start_time + timedelta(seconds=current)
        time_str = real_time.strftime("%Y-%m-%d %H:%M:%S")
        entries.append(
            f"Dialogue: 0,{_format_ass_time(current)},"
            f"{_format_ass_time(end)},Watermark,,0,0,0,,{time_str}\n"
        )
        current = end

    output_path.write_text(header + "".join(entries), encoding='utf-8')
    return output_path
