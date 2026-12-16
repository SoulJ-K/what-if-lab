#!/bin/zsh
# macOS용 바다오버레이 독립 실행(.app) 원클릭 설치 및 실행 스크립트
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================================"
echo "🌊 바다오버레이 (macOS) 독립 앱 자동 설치를 시작합니다!"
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

# 2. 설치 위치 결정 (/Applications 우선, 쓰기 불가 시 현재 폴더)
APP_TARGET="/Applications/바다오버레이.app"
if [ ! -w "/Applications" ]; then
  APP_TARGET="$SCRIPT_DIR/바다오버레이.app"
fi

APP_CONTENTS="$APP_TARGET/Contents"
APP_MACOS="$APP_CONTENTS/MacOS"
APP_RES="$APP_CONTENTS/Resources"
APP_SRC="$APP_RES/app"
APP_VENV="$APP_RES/venv"

echo "🐢 독립 앱 번들 준비 중: $APP_TARGET"
mkdir -p "$APP_MACOS" "$APP_RES"

# 3. 모든 Python 소스(.py)와 assets/를 번들 내부 Resources/app/으로 복사
rm -rf "$APP_SRC"
mkdir -p "$APP_SRC"
for pyfile in "$SCRIPT_DIR"/*.py; do
  if [ -f "$pyfile" ]; then
    cp "$pyfile" "$APP_SRC/"
  fi
done
if [ -f "$SCRIPT_DIR/requirements.txt" ]; then
  cp "$SCRIPT_DIR/requirements.txt" "$APP_SRC/"
fi
if [ -d "$SCRIPT_DIR/assets" ]; then
  cp -R "$SCRIPT_DIR/assets" "$APP_SRC/assets"
fi

# 4. 번들 내부 전용 가상환경(Contents/Resources/venv) 생성 및 라이브러리 설치
if [ ! -x "$APP_VENV/bin/python" ]; then
  echo "📦 번들 내부 전용 가상환경(Contents/Resources/venv)을 만드는 중..."
  python3 -m venv "$APP_VENV"
fi

echo "📦 필요한 라이브러리(pymunk, PyObjC)를 번들 내부에 설치/확인하는 중..."
"$APP_VENV/bin/pip" install --quiet --upgrade pip
"$APP_VENV/bin/pip" install --quiet -r "$APP_SRC/requirements.txt"

# 5. 아이콘(.icns), Info.plist, 상대 경로 런처 생성
"$APP_VENV/bin/python" - "$APP_TARGET" <<'PYEOF'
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

app_dir = sys.argv[1]
macos_dir = os.path.join(app_dir, "Contents", "MacOS")
res_dir = os.path.join(app_dir, "Contents", "Resources")
app_src_dir = os.path.join(res_dir, "app")
os.makedirs(macos_dir, exist_ok=True)
os.makedirs(res_dir, exist_ok=True)

# 거북이 아이콘(.icns) 생성
turtle_path = os.path.join(app_src_dir, "assets", "sea_turtle.png")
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
    <string>2.0.0</string>
    <key>CFBundleShortVersionString</key>
    <string>2.0</string>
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
launcher_script = """#!/bin/zsh
export LANG=ko_KR.UTF-8
MACOS_DIR="$(cd "$(dirname "$0")" && pwd)"
RES_DIR="$(cd "$MACOS_DIR/../Resources" && pwd)"
APP_DIR="$RES_DIR/app"
VENV_PY="$RES_DIR/venv/bin/python"
cd "$APP_DIR" || exit 1
exec "$VENV_PY" "$APP_DIR/ocean_app.py" "$@" >/tmp/typing_physics_overlay.log 2>&1
"""
with open(launcher_path, "w", encoding="utf-8") as f:
    f.write(launcher_script)
os.chmod(launcher_path, 0o755)
PYEOF

echo ""
echo "✅ 독립 설치 완료! (원본 소스 폴더를 옮기거나 삭제해도 앱이 정상 실행됩니다)"
echo "   • 상단 메뉴바 아이콘 또는 화면 오른쪽 아래 버튼 우클릭으로 테마 전환/설정/종료"
echo "   • 최초 1회 타자 감지 권한: 메뉴 > 타자 감지 권한 설정 열기"
echo ""

open "$APP_TARGET"
