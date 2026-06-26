# 特斯拉行车记录视频水印工具

给特斯拉行车记录仪视频添加时间水印的桌面工具。从文件名自动解析拍摄时间，任意选择片段导出带水印的视频。

## 功能

- **文件名解析**：自动从文件名（如 `2026-06-22_06-59-49-front.mp4`）提取日期时间和摄像头方位
- **视频预览**：拖动滑块实时预览任意时间点，水印位置与导出效果一致
- **片段选择**：自由选择开始/结束时间，支持精确到毫秒
- **原画质导出**：CRF=18 视觉无损编码，保留原始分辨率与音频
- **时间水印**：右下角叠加实时时间戳（精确到秒），字体大小适配高分辨率视频
- **深色主题**：专业暗色界面，保护视力

## 截图

![界面截图](docs/screenshot.png)

## 快速使用

### 方式一：运行源码

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 确保 ffmpeg 已安装
#    Windows: winget install Gyan.FFmpeg
#    macOS:   brew install ffmpeg
#    Linux:   sudo apt install ffmpeg

# 3. 启动
python main.py
```

### 方式二：打包为独立 exe（无需安装 ffmpeg）

```bash
# 1. 安装打包依赖
pip install -r requirements.txt

# 2. 执行打包
python build.py

# 3. 产物在 dist/ 目录
#    dist/特斯拉行车记录视频水印工具.exe
```

打包后的 exe 内置了 ffmpeg，目标机器无需安装任何依赖。

## 使用方法

1. **选择视频**：点击「选择视频…」按钮，打开一个特斯拉行车记录视频
2. **预览调整**：拖动「预览位置」滑块查看不同时间点，水印效果实时显示在预览区右下角
3. **选择片段**：分别拖动「片段开始」和「片段结束」滑块确定导出范围
4. **导出**：点击「▶ 导出带水印片段」按钮，选择保存路径即可

## 文件结构

```
├── main.py                  # 程序入口
├── gui.py                   # GUI 界面（Tkinter）
├── video_processor.py       # 视频处理（ffmpeg 封装）
├── watermark.py             # ASS 字幕水印生成
├── filename_parser.py       # 文件名解析
├── build.py                 # 打包脚本（PyInstaller + 内置 ffmpeg）
├── requirements.txt         # Python 依赖
├── bin/                     # ffmpeg 二进制文件（打包用，自动下载）
└── dist/                    # 打包产物输出
```

## 技术栈

- **GUI**：Tkinter（Python 标准库）
- **视频处理**：ffmpeg + ffmpeg-python
- **水印**：ASS 字幕格式（支持精确时间定位、自定义字体与位置）
- **打包**：PyInstaller + 内置 ffmpeg 静态构建

## 注意事项

- 视频文件名格式必须符合特斯拉行车记录仪命名规范：`YYYY-MM-DD_HH-MM-SS-摄像头.mp4`
- 默认导出为 MP4（H.264 编码），音频直接复制不重编码
- 导出时使用相对路径策略避免 Windows 路径转义问题
