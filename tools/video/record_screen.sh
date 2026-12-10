#!/usr/bin/env bash
# 录主桌面（2K）实机画面：60 fps，NVENC 硬件编码，每 5 分钟一个文件，只存本地 user_data/video/raw/。
# 用法：bash tools/video/record_screen.sh [显示器序号，默认 0]；停止：结束该 ffmpeg 进程（q 或 taskkill）。
cd "$(dirname "$0")/../.."
idx="${1:-0}"
stamp=$(date +%Y%m%d_%H%M%S)
exec ffmpeg -hide_banner -loglevel warning -f lavfi -i "ddagrab=output_idx=${idx}:framerate=60:draw_mouse=0,hwdownload,format=bgra" \
  -c:v h264_nvenc -preset p5 -rc vbr -cq 19 -b:v 0 -pix_fmt yuv420p \
  -f segment -segment_format matroska -segment_time 300 -reset_timestamps 1 "user_data/video/raw/demo_${stamp}_%03d.mkv"
