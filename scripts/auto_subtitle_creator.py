#!/usr/bin/env python3
"""
auto-subtitle-creator: 動画から自動的にSRTファイルを生成するスクリプト

使用方法:
  python auto_subtitle_creator.py <input_video> <output_dir> [--burn-subtitles]

引数:
  input_video: 入力動画ファイルのパス
  output_dir: 出力ディレクトリのパス
  --burn-subtitles: 字幕を動画に焼き込む（オプション）

出力:
  - <video_name>_auto_telops.srt（Shift-JIS版）
  - <video_name>_auto_telops_utf8.srt（UTF-8版）
  - <video_name>_burned_subtitles.mp4（--burn-subtitlesオプション時）
"""

import os
import sys
import base64
import subprocess
import argparse
from pathlib import Path
from anthropic import Anthropic
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

def parse_srt(path):
    """SRTファイルをパース（エンコーディング自動検出）"""
    import chardet

    # ファイルのエンコーディングを自動検出
    with open(path, 'rb') as f:
        raw = f.read()
        result = chardet.detect(raw)
        encoding = result.get('encoding', 'utf-8')

    # 検出されたエンコーディングで読み込む
    with open(path, 'r', encoding=encoding) as f:
        content = f.read()

    subtitles = []
    blocks = content.strip().split('\n\n')
    for block in blocks:
        lines = block.strip().split('\n')
        if len(lines) >= 3:
            time_range = lines[1]
            text = '\n'.join(lines[2:])
            start_str, end_str = time_range.split(' --> ')

            def time_to_sec(t):
                h, m, s = t.replace(',', '.').split(':')
                return int(h)*3600 + int(m)*60 + float(s)

            start = time_to_sec(start_str)
            end = time_to_sec(end_str)
            subtitles.append({'start': start, 'end': end, 'text': text})
    return subtitles

def seconds_to_srt_time(seconds):
    """秒数をSRT形式の時刻に変換"""
    h = int(seconds) // 3600
    m = (int(seconds) % 3600) // 60
    s = int(seconds) % 60
    return f"{h:02d}:{m:02d}:{s:02d},000"

def generate_telops(input_video, temp_frames_dir):
    """動画からフレームを抽出してテロップを生成"""
    print("🎬 フレームを抽出中...")
    temp_frames_dir.mkdir(parents=True, exist_ok=True)

    subprocess.run([
        "ffmpeg", "-i", input_video,
        "-vf", "fps=1/3",
        str(temp_frames_dir / "frame_%03d.jpg"),
        "-hide_banner", "-loglevel", "error"
    ], check=True)

    frames = sorted(temp_frames_dir.glob("frame_*.jpg"))
    print(f"✅ {len(frames)}個のフレームを抽出しました")

    # Claude APIでテロップを生成
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        # .envファイルから読み込む
        env_path = Path(".env")
        if env_path.exists():
            with open(env_path) as f:
                for line in f:
                    line = line.strip()
                    if line and "=" in line and not line.startswith("#"):
                        key, value = line.split("=", 1)
                        os.environ[key] = value
            api_key = os.environ.get("ANTHROPIC_API_KEY")

    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY が設定されていません")

    client = Anthropic(api_key=api_key)
    telops = []

    for i, frame_path in enumerate(frames):
        start_time = i * 3
        end_time = min((i + 1) * 3, 30)

        with open(frame_path, "rb") as f:
            image_data = base64.standard_b64encode(f.read()).decode("utf-8")

        print(f"🤖 フレーム {i+1}/{len(frames)} を分析中... ({start_time}秒～{end_time}秒)")

        message = client.messages.create(
            model="claude-opus-4-7",
            max_tokens=100,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": image_data,
                            },
                        },
                        {
                            "type": "text",
                            "text": "このフレームを見て、画面に表示されている内容を1～2語の簡潔な日本語で説明してください。色や形など視覚的な特徴を表す単語を1つ選んでください。例：『青』『緑』『赤』『円』『四角』など。1語だけで答えてください。"
                        }
                    ],
                }
            ],
        )

        telop_text = message.content[0].text.strip()
        telops.append({
            'start': start_time,
            'end': end_time,
            'text': telop_text
        })
        print(f"   → テロップ: '{telop_text}'")

    return telops

def create_srt_files(telops, output_dir, video_name):
    """SRTファイルを作成（UTF-8とShift-JIS両方）"""
    # UTF-8版
    srt_utf8_path = output_dir / f"{video_name}_auto_telops_utf8.srt"
    with open(srt_utf8_path, "w", encoding="utf-8") as f:
        for i, telop in enumerate(telops, 1):
            start = seconds_to_srt_time(telop['start'])
            end = seconds_to_srt_time(telop['end'])
            f.write(f"{i}\n{start} --> {end}\n{telop['text']}\n\n")

    # Shift-JIS版
    srt_sjis_path = output_dir / f"{video_name}_auto_telops.srt"
    with open(srt_sjis_path, "w", encoding="shift_jis") as f:
        for i, telop in enumerate(telops, 1):
            start = seconds_to_srt_time(telop['start'])
            end = seconds_to_srt_time(telop['end'])
            f.write(f"{i}\n{start} --> {end}\n{telop['text']}\n\n")

    print(f"✅ SRTファイルを生成しました:")
    print(f"   - {srt_sjis_path} (Shift-JIS版)")
    print(f"   - {srt_utf8_path} (UTF-8版)")

    return srt_sjis_path, srt_utf8_path

def burn_subtitles(input_video, srt_file, output_video):
    """字幕を動画に焼き込む"""
    print("🎬 フレームに字幕を描画中...")

    subs = parse_srt(srt_file)
    cap = cv2.VideoCapture(input_video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    print(f"動画情報: {width}x{height}, {fps}fps, {total_frames}フレーム")

    temp_dir = Path(output_video).parent / "temp_frames_burn"
    temp_dir.mkdir(exist_ok=True)

    frame_count = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        current_time = frame_count / fps
        active_text = None
        for sub in subs:
            if sub['start'] <= current_time < sub['end']:
                active_text = sub['text']
                break

        if active_text:
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            pil_image = Image.fromarray(frame_rgb)
            draw = ImageDraw.Draw(pil_image)

            try:
                font = ImageFont.truetype("/System/Library/Fonts/ヒラギノ角ゴ Pro W3.otf", 60)
            except:
                try:
                    font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 60)
                except:
                    font = ImageFont.load_default()

            bbox = draw.textbbox((0, 0), active_text, font=font)
            text_width = bbox[2] - bbox[0]
            text_height = bbox[3] - bbox[1]

            x = (width - text_width) // 2
            y = height - 100

            draw.rectangle(
                [(x - 20, y - 20), (x + text_width + 20, y + text_height + 20)],
                fill=(0, 0, 0)
            )

            draw.text((x, y), active_text, font=font, fill=(255, 255, 255))
            frame = cv2.cvtColor(np.array(pil_image), cv2.COLOR_RGB2BGR)

        frame_path = temp_dir / f"frame_{frame_count:06d}.png"
        cv2.imwrite(str(frame_path), frame)

        if frame_count % 25 == 0:
            print(f"  {frame_count}/{total_frames} フレーム処理中...")

        frame_count += 1

    cap.release()

    print(f"✅ {total_frames}個のフレームを処理しました")
    print(f"🎞️ 動画を再構成中...")

    cmd = [
        'ffmpeg',
        '-framerate', str(fps),
        '-i', str(temp_dir / 'frame_%06d.png'),
        '-c:v', 'libx264',
        '-preset', 'fast',
        '-y',
        output_video
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"❌ エラー: {result.stderr}")
        return False

    print(f"✅ 字幕付き動画を作成しました: {output_video}")
    return True

def main():
    parser = argparse.ArgumentParser(description="動画から自動的にSRTファイルを生成する")
    parser.add_argument("input_video", help="入力動画ファイルのパス")
    parser.add_argument("output_dir", help="出力ディレクトリのパス")
    parser.add_argument("--burn-subtitles", action="store_true", help="字幕を動画に焼き込む")

    args = parser.parse_args()

    input_video = Path(args.input_video)
    output_dir = Path(args.output_dir)

    if not input_video.exists():
        print(f"❌ エラー: {input_video} が見つかりません")
        sys.exit(1)

    output_dir.mkdir(parents=True, exist_ok=True)
    video_name = input_video.stem

    # テロップを生成
    temp_frames_dir = output_dir / "temp_frames"
    telops = generate_telops(str(input_video), temp_frames_dir)

    # SRTファイルを作成
    srt_sjis, srt_utf8 = create_srt_files(telops, output_dir, video_name)

    # 字幕付き動画を作成（オプション）
    if args.burn_subtitles:
        burned_video = output_dir / f"{video_name}_burned_subtitles.mp4"
        # UTF-8版を使用（エンコーディングトラブルを避けるため）
        burn_subtitles(str(input_video), str(srt_utf8), str(burned_video))

    print("\n✅ 完了！")
    print(f"📋 生成されたテロップ:")
    for telop in telops:
        print(f"   {telop['start']}秒～{telop['end']}秒: {telop['text']}")

if __name__ == "__main__":
    main()
