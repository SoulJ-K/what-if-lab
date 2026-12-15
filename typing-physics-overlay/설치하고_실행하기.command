#!/bin/zsh
# macOS용 바다오버레이 원클릭 설치 및 실행 스크립트
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================================"
echo "🌊 바다오버레이 (macOS) 자동 설치 및 실행을 시작합니다!"
echo "============================================================"

# 1. Python 3 확인
if ! command -v python3 >/dev/null 2>&1; then
  echo ""
  echo "❌ Python 3가 설치되어 있지 않습니다."
  echo "   https://www.python.org/downloads/ 에서 macOS용 Python 3를 먼저 설치해 주세요."
  echo ""
  read "?창을 닫으려면 Enter를 누르세요..."
  exit 1
fi

echo "✅ Python 확인: $(python3 --version)"

# 2. 가상환경(.venv) 생성 및 라이브러리 설치
if [ ! -d "$SCRIPT_DIR/.venv" ]; then
  echo "📦 전용 가상환경(.venv)을 만드는 중..."
  python3 -m venv "$SCRIPT_DIR/.venv"
fi

echo "📦 필요한 라이브러리(pymunk, PyObjC)를 설치/확인하는 중..."
"$SCRIPT_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$SCRIPT_DIR/.venv/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.txt"

# 3. 현재 폴더 경로에 맞춘 바다오버레이.app 생성
APP_TARGET="/Applications/바다오버레이.app"
if [ ! -w "/Applications" ]; then
  APP_TARGET="$SCRIPT_DIR/바다오버레이.app"
fi

echo "🐢 맥 앱 번들 생성 중: $APP_TARGET"
"$SCRIPT_DIR/.venv/bin/python" - "$SCRIPT_DIR" "$APP_TARGET" <<'PYEOF'
import os
import struct
import sys
from Cocoa import (
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSMakeRect,
    NSPNGFileType,
    NSZeroRect,
)

project_dir = sys.argv[1]
app_dir = sys.argv[2]
macos_dir = os.path.join(app_dir, "Contents", "MacOS")
res_dir = os.path.join(app_dir, "Contents", "Resources")
os.makedirs(macos_dir, exist_ok=True)
os.makedirs(res_dir, exist_ok=True)

# 거북이 아이콘(.icns) 생성
turtle_path = os.path.join(project_dir, "assets", "sea_turtle.png")
turtle_img = NSImage.alloc().initWithContentsOfFile_(turtle_path)
if turtle_img is not None:
    def render_png_bytes(px):
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, px, px, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
        )
        ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(ctx)

        pad = px * 0.08
        rect = NSMakeRect(pad, pad, px - pad * 2, px - pad * 2)
        rad = (px - pad * 2) * 0.225
        bg_path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, rad, rad)
        top_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.42, 0.86, 1.0, 1.0)
        bot_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.08, 0.50, 0.85, 1.0)
        grad = NSGradient.alloc().initWithStartingColor_endingColor_(bot_c, top_c)
        grad.drawInBezierPath_angle_(bg_path, 90.0)

        t_pad = px * 0.14
        turtle_img.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(t_pad, t_pad, px - t_pad * 2, px - t_pad * 2),
            NSZeroRect,
            2,
            1.0,
        )
        NSGraphicsContext.restoreGraphicsState()
        return bytes(rep.representationUsingType_properties_(NSPNGFileType, None))

    chunks = []
    for tag, px in [(b"ic07", 128), (b"ic08", 256), (b"ic09", 512)]:
        png_b = render_png_bytes(px)
        chunks.append(tag + struct.pack(">I", len(png_b) + 8) + png_b)
    body = b"".join(chunks)
    with open(os.path.join(res_dir, "AppIcon.icns"), "wb") as f:
        f.write(b"icns" + struct.pack(">I", len(body) + 8) + body)

info_plist = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>바다오버레이</string>
    <key>CFBundleDisplayName</key>
    <string>바다오버레이</string>
    <key>CFBundleIdentifier</key>
    <string>com.whatiflab.oceanoverlay</string>
    <key>CFBundleVersion</key>
    <string>1.0.0</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleExecutable</key>
    <string>OceanOverlay</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
"""
with open(os.path.join(app_dir, "Contents", "Info.plist"), "w", encoding="utf-8") as f:
    f.write(info_plist)

launcher_path = os.path.join(macos_dir, "OceanOverlay")
launcher_script = f"""#!/bin/zsh
export LANG=ko_KR.UTF-8
PROJECT_DIR="{project_dir}"
cd "$PROJECT_DIR" || exit 1
exec "$PROJECT_DIR/.venv/bin/python" "$PROJECT_DIR/ocean_app.py" >/tmp/ocean_overlay.log 2>&1
"""
with open(launcher_path, "w", encoding="utf-8") as f:
    f.write(launcher_script)
os.chmod(launcher_path, 0o755)
PYEOF

echo ""
echo "✅ 설치 완료! 바다오버레이를 실행합니다."
echo "   • 종료/비우기: 화면 오른쪽 아래 거북이 버튼 우클릭"
echo "   • 최초 1회 타자 감지 권한: 거북이 버튼 우클릭 > 타자 감지 권한 설정 열기"
echo "     (바다오버레이와 Python 스위치를 켜고 앱을 껐다 다시 켜주세요)"
echo ""

open "$APP_TARGET"
