"""视频处理模块 - 使用 ffmpeg 进行视频信息探测、帧提取与片段导出

设计说明：
- 视频信息探测使用 ffmpeg-python 库（封装 ffprobe）
- 实际导出使用 subprocess 直接调用 ffmpeg，以精确控制滤镜参数
  与字幕路径转义（ffmpeg-python 对 subtitles 滤镜路径转义支持有限）

原画质策略：
- 视频流：libx264 编码，CRF=18（业界视觉无损标准），preset=slow
- 音频流：直接 copy（不重编码）
- 若需严格数学无损可将 crf 改为 0（文件体积显著增大）

打包支持：
- PyInstaller 打包后，资源文件解压到 sys._MEIPASS 临时目录
- 通过 get_bundled_resource_path() 统一获取打包内资源路径
- find_ffmpeg() 优先查找打包内的 bin/ffmpeg.exe
"""
import glob
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

try:
    import ffmpeg
    _HAS_FFMPEG_PYTHON = True
except ImportError:
    _HAS_FFMPEG_PYTHON = False


# Windows 下隐藏子进程控制台窗口的关键字参数
# subprocess.run() 用 creationflags=Popen.CREATE_NO_WINDOW
# subprocess.Popen() 直接用 creationflags
if os.name == 'nt':
    _NO_WINDOW_KW = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
    _POPEN_NO_WINDOW_KW = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
else:
    _NO_WINDOW_KW = {}
    _POPEN_NO_WINDOW_KW = {}


def _patch_subprocess_no_window():
    """Monkey-patch subprocess 强制隐藏子进程控制台窗口（仅 Windows）

    ffmpeg-python 内部调用 subprocess.Popen 启动 ffprobe/ffmpeg 时
    未传递 CREATE_NO_WINDOW，会在 Windows 下弹出黑色控制台窗口。
    通过 patch subprocess.Popen 注入 creationflags，让所有子进程
    （包括第三方库启动的 ffmpeg）都隐藏窗口。
    """
    if os.name != 'nt':
        return
    flag = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    _orig_popen = subprocess.Popen

    def _patched_popen(*args, **kwargs):
        kwargs.setdefault('creationflags', flag)
        return _orig_popen(*args, **kwargs)

    subprocess.Popen = _patched_popen


# 模块导入时立即应用 patch
_patch_subprocess_no_window()


def get_bundled_resource_path(relative_path: str) -> Path:
    """获取打包内资源的实际路径

    PyInstaller 打包后，资源文件解压到 sys._MEIPASS 临时目录；
    开发环境下则使用脚本所在目录。

    Args:
        relative_path: 相对于项目根的资源路径，如 "bin/ffmpeg.exe"

    Returns:
        资源的绝对路径 Path 对象
    """
    if hasattr(sys, '_MEIPASS'):
        # PyInstaller 打包环境：资源解压在 _MEIPASS 临时目录
        return Path(sys._MEIPASS) / relative_path
    # 开发环境：脚本所在目录
    return Path(__file__).parent / relative_path


def _candidate_ffmpeg_paths():
    """枚举 ffmpeg 可能的安装位置（Windows 优先，兼顾其他系统）"""
    candidates = []
    # 0. PyInstaller 打包内的 bin 目录（最高优先级，确保离线可用）
    bundled_bin = get_bundled_resource_path('bin')
    if os.name == 'nt':
        candidates.append(bundled_bin / 'ffmpeg.exe')
    else:
        candidates.append(bundled_bin / 'ffmpeg')
    # 1. 脚本同目录
    candidates.append(Path(__file__).parent / 'ffmpeg.exe')
    candidates.append(Path(__file__).parent / 'ffmpeg')

    if os.name == 'nt':
        # 2. 常见 Windows 安装目录
        program_files = os.environ.get('ProgramFiles', r'C:\Program Files')
        program_files_x86 = os.environ.get(
            'ProgramFiles(x86)', r'C:\Program Files (x86)')
        userprofile = os.environ.get('USERPROFILE', '')
        local_appdata = os.environ.get('LOCALAPPDATA', '')
        common_dirs = [
            program_files,
            program_files_x86,
            r'C:\ffmpeg',
            r'D:\ffmpeg',
            os.path.join(userprofile, 'ffmpeg'),
            os.path.join(local_appdata, 'ffmpeg'),
            # 包管理器安装位置
            os.path.join(userprofile, 'scoop', 'apps', 'ffmpeg',
                         'current', 'bin'),
            r'C:\ProgramData\chocolatey\bin',
        ]
        for d in common_dirs:
            candidates.append(Path(d) / 'ffmpeg.exe')
            candidates.append(Path(d) / 'bin' / 'ffmpeg.exe')

        # 3. WinGet 安装的 ffmpeg（版本号可变，用通配匹配，升级后仍可发现）
        if local_appdata:
            winget_pattern = os.path.join(
                local_appdata, 'Microsoft', 'WinGet', 'Packages',
                'Gyan.FFmpeg_*', 'ffmpeg-*', 'bin', 'ffmpeg.exe')
            for p in glob.glob(winget_pattern):
                candidates.append(Path(p))
    else:
        # 3. 类 Unix 常见路径
        for d in ['/usr/local/bin', '/usr/bin', '/opt/homebrew/bin',
                  '/opt/local/bin']:
            candidates.append(Path(d) / 'ffmpeg')
    return candidates


def find_ffmpeg():
    """查找 ffmpeg 可执行文件

    查找顺序：
    1) 环境变量 FFMPEG_PATH（用户自定义）
    2) PATH 环境变量中的 ffmpeg
    3) 脚本同目录
    4) 常见安装目录（Program Files、scoop、chocolatey 等）

    Returns:
        ffmpeg 可执行文件路径字符串；未找到返回 None
    """
    # 1. 用户通过环境变量指定的路径
    env_path = os.environ.get('FFMPEG_PATH')
    if env_path and Path(env_path).exists():
        return env_path

    # 2. 检查 PATH
    try:
        subprocess.run(['ffmpeg', '-version'],
                       capture_output=True, check=True,
                       **_NO_WINDOW_KW)
        return 'ffmpeg'
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass

    # 3 & 4. 遍历候选路径
    for p in _candidate_ffmpeg_paths():
        if p.exists():
            try:
                subprocess.run([str(p), '-version'],
                               capture_output=True, check=True,
                               **_NO_WINDOW_KW)
                return str(p)
            except (subprocess.CalledProcessError, FileNotFoundError):
                continue
    return None


def validate_ffmpeg(path_str: str):
    """验证指定路径是否为可运行的 ffmpeg

    Returns:
        验证通过返回该路径字符串；失败返回 None
    """
    if not path_str:
        return None
    try:
        subprocess.run([path_str, '-version'],
                       capture_output=True, check=True,
                       **_NO_WINDOW_KW)
        return path_str
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def ensure_ffmpeg_in_path(ffmpeg_cmd: str):
    """将 ffmpeg 所在目录加入进程级 PATH

    ffmpeg-python 库内部通过 PATH 查找 ffprobe/ffmpeg；
    当 ffmpeg 来自非 PATH 位置（如 WinGet 包目录）时，
    需将其所在目录加入 PATH，否则 probe 等操作会失败。

    仅影响当前进程，不修改系统环境变量。
    """
    if not ffmpeg_cmd or ffmpeg_cmd == 'ffmpeg':
        return
    ffmpeg_path = Path(ffmpeg_cmd)
    if not ffmpeg_path.is_absolute():
        return
    bin_dir = str(ffmpeg_path.parent)
    current_path = os.environ.get('PATH', '')
    if bin_dir not in current_path.split(os.pathsep):
        os.environ['PATH'] = bin_dir + os.pathsep + current_path


def check_ffmpeg_python():
    """检查 ffmpeg-python 库是否已安装"""
    return _HAS_FFMPEG_PYTHON


def get_video_info(video_path: Path):
    """获取视频基本信息

    Returns:
        dict: {duration: float, width: int, height: int}；失败返回 None
    """
    if not _HAS_FFMPEG_PYTHON:
        return None
    try:
        probe = ffmpeg.probe(str(video_path))
        stream = next(
            (s for s in probe['streams'] if s['codec_type'] == 'video'),
            None
        )
        if stream is None:
            return None
        return {
            'duration': float(probe['format'].get('duration', 0)),
            'width': int(stream.get('width', 0)),
            'height': int(stream.get('height', 0)),
        }
    except Exception:
        return None


def extract_frame(ffmpeg_cmd, video_path: Path, time: float,
                  output_path: Path) -> bool:
    """提取指定时间点的视频帧用于预览

    Args:
        ffmpeg_cmd: ffmpeg 可执行文件路径
        video_path: 视频文件路径
        time: 提取时间点（秒）
        output_path: 输出图片路径

    Returns:
        是否成功
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_cmd, '-y', '-loglevel', 'error',
        '-ss', f'{time:.3f}',
        '-i', str(video_path),
        '-frames:v', '1',
        '-f', 'image2',
        str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, **_NO_WINDOW_KW)
    return result.returncode == 0 and output_path.exists()


def export_clip_with_watermark(
    ffmpeg_cmd,
    video_path: Path,
    subtitle_path: Path,
    output_path: Path,
    start: float,
    end: float,
    crf: int = 18,
    progress_callback=None,
):
    """导出带时间水印的视频片段（视觉无损原画质）

    使用 subtitles 滤镜叠加 ASS 字幕，右下角显示真实时间。
    视频流 libx264 重编码（CRF 视觉无损），音频流直接 copy。

    路径处理策略：将工作目录(cwd)设为字幕文件所在目录，滤镜中以相对
    文件名引用字幕，规避 Windows 绝对路径中冒号/反斜杠的转义难题。

    Args:
        ffmpeg_cmd: ffmpeg 可执行文件路径
        video_path: 源视频路径（绝对路径）
        subtitle_path: ASS 字幕文件路径
        output_path: 输出视频路径（绝对路径）
        start: 片段开始时间（秒）
        end: 片段结束时间（秒）
        crf: 编码质量因子（18=视觉无损，0=数学无损），默认 18
        progress_callback: 进度回调 progress_callback(0.0~1.0)；
            若返回 False 则终止导出

    Returns:
        (bool 成功, str 错误信息)
    """
    duration = max(0.0, end - start)
    if duration <= 0:
        return False, "片段时长必须大于 0"

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 滤镜以相对文件名引用字幕，配合 cwd 避免绝对路径转义
    sub_filename = subtitle_path.name
    vf = f"subtitles='{sub_filename}'"

    # 使用 -ss 在 -i 之前实现快速精确 seek（accurate_seek 默认开启）
    # 通过 -progress pipe:1 获取结构化进度
    cmd_progress = [ffmpeg_cmd, '-y', '-progress', 'pipe:1',
                    '-loglevel', 'error',
                    '-ss', f'{start:.3f}',
                    '-i', str(video_path),
                    '-t', f'{duration:.3f}',
                    '-vf', vf,
                    '-c:v', 'libx264',
                    '-preset', 'slow',
                    '-crf', str(crf),
                    '-pix_fmt', 'yuv420p',
                    '-c:a', 'copy',
                    '-movflags', '+faststart',
                    str(output_path)]

    proc = subprocess.Popen(
        cmd_progress,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding='utf-8',
        errors='replace',
        cwd=str(subtitle_path.parent),
        **_POPEN_NO_WINDOW_KW,
    )

    # 单独线程消费 stderr，避免缓冲区满导致死锁
    stderr_chunks: list[str] = []

    def _drain_stderr():
        try:
            for chunk in iter(lambda: proc.stderr.readline(), ''):
                stderr_chunks.append(chunk)
        except Exception:
            pass

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    # 解析 stdout 进度输出（key=value 形式）
    out_time_re = re.compile(r'^out_time_ms=(\d+)$')
    try:
        for line in proc.stdout:
            line = line.strip()
            m = out_time_re.match(line)
            if m:
                # out_time_ms 单位为微秒（μs），转换为秒
                done = int(m.group(1)) / 1_000_000 / duration
                done = min(max(done, 0.0), 1.0)
                if progress_callback:
                    if progress_callback(done) is False:
                        proc.terminate()
                        return False, "用户取消导出"
            elif line == 'progress=end':
                break
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.terminate()
        stderr_thread.join(timeout=1.0)

    if proc.returncode == 0 and output_path.exists():
        if progress_callback:
            progress_callback(1.0)
        return True, ""
    err = ''.join(stderr_chunks) or "未知错误"
    return False, f"ffmpeg 错误: {err}"
