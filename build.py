"""打包脚本 - 构建内置 ffmpeg 的独立 exe

功能：
1. 自动下载 ffmpeg 静态构建版本到 bin/ 目录
2. 调用 PyInstaller 打包为单文件 exe
3. 产物：dist/特斯拉行车记录视频水印工具.exe

使用：
    python build.py

依赖：
    pip install pyinstaller
"""
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

# 项目根目录
ROOT = Path(__file__).parent
# ffmpeg 二进制存放目录（打包时由此嵌入）
BIN_DIR = ROOT / "bin"
# ffmpeg 下载地址（gyan.dev 的 essentials 静态构建，仅含必需组件，体积较小）
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
# 备用下载地址（BtbN 的 GPL 构建）
FFMPEG_FALLBACK_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"

# 打包产物名称
APP_NAME = "特斯拉行车记录视频水印工具"
ENTRY_SCRIPT = "main.py"


def download_ffmpeg():
    """下载并解压 ffmpeg 静态构建到 bin/ 目录

    若 bin/ffmpeg.exe 已存在则跳过下载。
    """
    ffmpeg_exe = BIN_DIR / "ffmpeg.exe"
    ffprobe_exe = BIN_DIR / "ffprobe.exe"

    if ffmpeg_exe.exists() and ffprobe_exe.exists():
        print(f"[跳过] bin/ 下已存在 ffmpeg.exe 和 ffprobe.exe")
        return True

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = BIN_DIR / "ffmpeg_download.zip"

    # 依次尝试主地址和备用地址
    urls = [FFMPEG_URL, FFMPEG_FALLBACK_URL]
    for url in urls:
        try:
            print(f"[下载] {url}")
            # 使用 urlretrieve 支持进度回调
            urllib.request.urlretrieve(url, zip_path)
            print(f"[下载] 完成：{zip_path}")
            break
        except Exception as e:
            print(f"[下载] 失败：{e}")
            if zip_path.exists():
                zip_path.unlink()
            continue
    else:
        print("[错误] 所有下载地址均失败，请手动下载 ffmpeg 并解压到 bin/ 目录")
        print(f"  主地址：{FFMPEG_URL}")
        print(f"  备用：{FFMPEG_FALLBACK_URL}")
        return False

    # 解压并提取 ffmpeg.exe / ffprobe.exe
    print(f"[解压] {zip_path}")
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            # ffmpeg 压缩包结构：ffmpeg-*/bin/ffmpeg.exe
            for name in zf.namelist():
                lower = name.lower()
                if lower.endswith('bin/ffmpeg.exe'):
                    # 提取到 bin/ffmpeg.exe
                    with zf.open(name) as src, open(ffmpeg_exe, 'wb') as dst:
                        dst.write(src.read())
                    print(f"[解压] 提取 ffmpeg.exe -> {ffmpeg_exe}")
                elif lower.endswith('bin/ffprobe.exe'):
                    with zf.open(name) as src, open(ffprobe_exe, 'wb') as dst:
                        dst.write(src.read())
                    print(f"[解压] 提取 ffprobe.exe -> {ffprobe_exe}")
    finally:
        if zip_path.exists():
            zip_path.unlink()

    if not ffmpeg_exe.exists() or not ffprobe_exe.exists():
        print("[错误] 解压后未找到 ffmpeg.exe 或 ffprobe.exe")
        return False

    print("[完成] ffmpeg 已就绪")
    return True


def check_pyinstaller():
    """检查 PyInstaller 是否已安装"""
    try:
        import PyInstaller  # noqa: F401
        return True
    except ImportError:
        return False


def build_exe():
    """调用 PyInstaller 打包为单文件 exe

    打包参数说明：
    - --onefile：单文件模式，用户双击即用
    - --windowed：无控制台窗口（GUI 应用）
    - --name：产物名称
    - --add-data：将 bin/ 目录嵌入打包（运行时解压到 _MEIPASS/bin/）
    - --hidden-import：显式声明隐式导入的模块
    """
    if not check_pyinstaller():
        print("[错误] 未安装 PyInstaller，请执行：pip install pyinstaller")
        return False

    print(f"[打包] 开始构建 {APP_NAME}.exe")

    # 清理旧的构建产物
    build_dir = ROOT / "build"
    dist_dir = ROOT / "dist"
    spec_file = ROOT / f"{APP_NAME}.spec"

    # 构造 PyInstaller 命令
    # Windows 下 --add-data 分隔符为 ';'，类 Unix 为 ':'
    sep = ';' if os.name == 'nt' else ':'
    bin_src = str(BIN_DIR)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile",
        "--windowed",
        "--name", APP_NAME,
        "--clean",
        "--noconfirm",
        # 嵌入 ffmpeg 二进制到打包内（运行时解压到 _MEIPASS/bin/）
        f"--add-data={bin_src}{sep}bin",
        # 显式声明隐式导入的模块
        "--hidden-import=ffmpeg",
        "--hidden-import=PIL._tkinter_finder",
        # 排除不需要的大模块以减小体积
        "--exclude-module=pytest",
        "--exclude-module=unittest",
        "--exclude-module=tkinter.test",
        ENTRY_SCRIPT,
    ]

    print(f"[打包] 执行：{' '.join(cmd)}")
    try:
        subprocess.run(cmd, check=True, cwd=str(ROOT))
    except subprocess.CalledProcessError as e:
        print(f"[错误] PyInstaller 打包失败：{e}")
        return False

    exe_path = dist_dir / f"{APP_NAME}.exe"
    if exe_path.exists():
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"[成功] 产物：{exe_path}（{size_mb:.1f} MB）")
        return True
    else:
        print(f"[错误] 未找到产物：{exe_path}")
        return False


def main():
    """打包主流程：下载 ffmpeg -> 检查依赖 -> 构建 exe"""
    print("=" * 60)
    print(f"  构建 {APP_NAME} - 内置 ffmpeg 独立 exe")
    print("=" * 60)

    # 1. 下载 ffmpeg
    if not download_ffmpeg():
        sys.exit(1)

    # 2. 构建 exe
    if not build_exe():
        sys.exit(1)

    print()
    print("[完成] 打包成功！")
    print(f"  产物位置：{ROOT / 'dist' / f'{APP_NAME}.exe'}")
    print("  可直接分发，目标机器无需安装 Python 或 ffmpeg。")


if __name__ == "__main__":
    main()
