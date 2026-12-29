#!/bin/zsh
# macOS용 하루유리병(Day in a Jar) 원클릭 설치 및 실행 스크립트
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================================"
echo "✨ 하루유리병 (Day in a Jar · macOS) 설치 및 실행을 시작합니다!"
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

# 2. 전용 가상환경(.venv) 생성 및 라이브러리 설치
if [ ! -d "$SCRIPT_DIR/.venv" ]; then
  echo "📦 전용 가상환경(.venv)을 만드는 중..."
  python3 -m venv "$SCRIPT_DIR/.venv"
fi

if "$SCRIPT_DIR/.venv/bin/python" -c "import Cocoa, Quartz" >/dev/null 2>&1; then
  echo "✅ PyObjC 라이브러리 이미 설치됨 (설치 생략)"
else
  echo "📦 필요한 라이브러리(PyObjC)를 설치/확인하는 중..."
  "$SCRIPT_DIR/.venv/bin/pip" install --quiet --upgrade pip
  "$SCRIPT_DIR/.venv/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.txt"
fi

# 3. 현재 폴더 경로에 맞춘 하루유리병.app 번들 생성
APP_TARGET="/Applications/하루유리병.app"
if [ ! -w "/Applications" ]; then
  APP_TARGET="$SCRIPT_DIR/하루유리병.app"
fi

echo "🫙 맥 앱 번들 생성 중: $APP_TARGET"
"$SCRIPT_DIR/.venv/bin/python" - "$SCRIPT_DIR" "$APP_TARGET" <<'PYEOF'
import os
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
from Cocoa import (
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSGradient,
    NSGraphicsContext,
    NSMakePoint,
    NSMakeRect,
    NSPNGFileType,
)

project_dir = sys.argv[1]
app_dir = sys.argv[2]
macos_dir = os.path.join(app_dir, "Contents", "MacOS")
res_dir = os.path.join(app_dir, "Contents", "Resources")
os.makedirs(macos_dir, exist_ok=True)
os.makedirs(res_dir, exist_ok=True)


def render_icon_png(px):
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(ctx)

    # 밤하늘 톤 둥근 아이콘 배경
    pad = px * 0.08
    rect = NSMakeRect(pad, pad, px - pad * 2, px - pad * 2)
    rad = (px - pad * 2) * 0.225
    bg_path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, rad, rad)
    top_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.13, 0.17, 0.27, 1.0)
    bot_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.06, 0.09, 0.16, 1.0)
    NSGradient.alloc().initWithStartingColor_endingColor_(bot_c, top_c).drawInBezierPath_angle_(bg_path, 90.0)

    # 유리병 본체 실루엣
    jar_w = px * 0.44
    jar_h = px * 0.50
    jar_x = (px - jar_w) * 0.5
    jar_y = px * 0.17
    jar_rect = NSMakeRect(jar_x, jar_y, jar_w, jar_h)
    jar_path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(jar_rect, jar_w * 0.26, jar_w * 0.26)
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.88, 0.94, 1.0, 0.16).setFill()
    jar_path.fill()
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.90, 0.95, 1.0, 0.58).setStroke()
    jar_path.setLineWidth_(max(1.5, px * 0.018))
    jar_path.stroke()

    # 코르크 마개
    cork_w = px * 0.24
    cork_h = px * 0.11
    cork_x = (px - cork_w) * 0.5
    cork_y = jar_y + jar_h - px * 0.015
    cork_path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        NSMakeRect(cork_x, cork_y, cork_w, cork_h), cork_h * 0.24, cork_h * 0.24
    )
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.68, 0.51, 0.34, 1.0).setFill()
    cork_path.fill()

    # 바닥 이끼
    moss_rect = NSMakeRect(jar_x + jar_w * 0.08, jar_y + jar_h * 0.03, jar_w * 0.84, jar_h * 0.18)
    moss_path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(moss_rect, jar_w * 0.16, jar_w * 0.12)
    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.22, 0.42, 0.24, 0.88).setFill()
    moss_path.fill()

    # 따뜻한 반딧불이 3마리
    orbs = [
        (0.50, 0.46, 0.095, 1.0),
        (0.41, 0.36, 0.068, 0.78),
        (0.59, 0.39, 0.060, 0.72),
    ]
    for ox, oy, rr, alpha in orbs:
        cx, cy, r = px * ox, px * oy, px * rr
        glow_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.82, 0.36, alpha * 0.55)
        edge_c = NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.78, 0.25, 0.0)
        glow_path = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r * 2.0, cy - r * 2.0, r * 4.0, r * 4.0))
        NSGradient.alloc().initWithStartingColor_endingColor_(glow_c, edge_c).drawInBezierPath_relativeCenterPosition_(
            glow_path, NSMakePoint(0.0, 0.0)
        )
        NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.96, 0.78, alpha).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r * 0.55, cy - r * 0.55, r * 1.1, r * 1.1)).fill()

    NSGraphicsContext.restoreGraphicsState()
    return bytes(rep.representationUsingType_properties_(NSPNGFileType, None))


chunks = []
for tag, px in [(b"ic07", 128), (b"ic08", 256), (b"ic09", 512)]:
    png_b = render_icon_png(px)
    chunks.append(tag + struct.pack(">I", len(png_b) + 8) + png_b)
body = b"".join(chunks)
with open(os.path.join(res_dir, "AppIcon.icns"), "wb") as f:
    f.write(b"icns" + struct.pack(">I", len(body) + 8) + body)

info_plist = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>하루유리병</string>
    <key>CFBundleDisplayName</key>
    <string>하루유리병</string>
    <key>CFBundleIdentifier</key>
    <string>com.whatiflab.dayinajar</string>
    <key>CFBundleVersion</key>
    <string>1.0.0</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleExecutable</key>
    <string>DayInAJar</string>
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

launcher_path = os.path.join(macos_dir, "DayInAJar")

# 네이티브 Mach-O 런처 컴파일 (NSBundle bundleIdentifier == com.whatiflab.dayinajar 유지 → macOS 27 메뉴 막대 정상 등록)
fw_prefix = sysconfig.get_config_var("PYTHONFRAMEWORKPREFIX") or ""
ldlib = sysconfig.get_config_var("LDLIBRARY") or ""
lib_candidates = []
if fw_prefix and ldlib:
    lib_candidates.append(os.path.join(fw_prefix, ldlib))
if sysconfig.get_config_var("LIBDIR") and ldlib:
    lib_candidates.append(os.path.join(sysconfig.get_config_var("LIBDIR"), ldlib))
lib_python = next((p for p in lib_candidates if os.path.exists(p)), None)
clang_bin = shutil.which("clang")

compiled_native = False
if clang_bin and lib_python:
    def _c_escape(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    venv_dir = os.path.join(project_dir, ".venv")
    venv_python = os.path.join(venv_dir, "bin", "python")
    main_py = os.path.join(project_dir, "main.py")
    c_src = f'''
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

typedef int (*py_bytes_main_fn)(int, char **);

int main(int argc, char **argv) {{
    (void)argc;
    (void)argv;
    int log_fd = open("/tmp/day_in_a_jar.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (log_fd >= 0) {{
        dup2(log_fd, STDOUT_FILENO);
        dup2(log_fd, STDERR_FILENO);
        close(log_fd);
    }}
    setenv("LANG", "ko_KR.UTF-8", 1);
    setenv("PYTHONUNBUFFERED", "1", 1);
    setenv("VIRTUAL_ENV", "{_c_escape(venv_dir)}", 1);
    if (chdir("{_c_escape(project_dir)}") != 0) {{
        perror("chdir");
        return 1;
    }}
    void *h = dlopen("{_c_escape(lib_python)}", RTLD_NOW | RTLD_GLOBAL);
    if (!h) {{
        fprintf(stderr, "dlopen failed: %s\\n", dlerror());
        return 1;
    }}
    py_bytes_main_fn py_main = (py_bytes_main_fn)dlsym(h, "Py_BytesMain");
    if (!py_main) {{
        fprintf(stderr, "dlsym Py_BytesMain failed: %s\\n", dlerror());
        return 1;
    }}
    char *py_argv[] = {{
        "{_c_escape(venv_python)}",
        "-u",
        "{_c_escape(main_py)}",
        NULL
    }};
    return py_main(3, py_argv);
}}
'''
    c_tmp = os.path.join(tempfile.gettempdir(), "day_in_a_jar_launcher.c")
    try:
        with open(c_tmp, "w", encoding="utf-8") as cf:
            cf.write(c_src)
        subprocess.check_call([clang_bin, "-O2", "-o", launcher_path, c_tmp])
        os.chmod(launcher_path, 0o755)
        compiled_native = True
    except Exception as exc:
        print(f"⚠️  네이티브 런처 컴파일 실패(쉘 런처로 대체): {exc}")
    finally:
        if os.path.exists(c_tmp):
            try:
                os.remove(c_tmp)
            except OSError:
                pass

if not compiled_native:
    launcher_script = f"""#!/bin/zsh
export LANG=ko_KR.UTF-8
export PYTHONUNBUFFERED=1
PROJECT_DIR="{project_dir}"
cd "$PROJECT_DIR" || exit 1
exec "$PROJECT_DIR/.venv/bin/python" -u "$PROJECT_DIR/main.py" >/tmp/day_in_a_jar.log 2>&1
"""
    with open(launcher_path, "w", encoding="utf-8") as f:
        f.write(launcher_script)
    os.chmod(launcher_path, 0o755)
PYEOF

# 앱 번들 ad-hoc 서명 (macOS 27 메뉴 막대·시스템 설정에서 하루유리병 번들 ID 정상 인식)
if command -v codesign >/dev/null 2>&1; then
  codesign --force --sign - "$APP_TARGET" >/dev/null 2>&1 || true
fi

# 4. 기존 실행 중인 하루유리병 프로세스가 있으면 정상 종료(SIGTERM) 후 재시작
LOCK_FILE="$HOME/Library/Application Support/DayInAJar/day_in_a_jar.lock"
for PID_FILE in "$LOCK_FILE" "/tmp/day_in_a_jar.pid"; do
  if [ -f "$PID_FILE" ]; then
    OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
      echo "🔄 기존 실행 중인 하루유리병(PID $OLD_PID)을 종료하고 새로 시작합니다..."
      kill -TERM "$OLD_PID" 2>/dev/null || true
      for _ in 1 2 3 4 5 6 7 8; do
        if ! kill -0 "$OLD_PID" 2>/dev/null; then
          break
        fi
        sleep 0.2
      done
      if kill -0 "$OLD_PID" 2>/dev/null; then
        kill -KILL "$OLD_PID" 2>/dev/null || true
        sleep 0.2
      fi
    fi
  fi
done
rm -f "/tmp/day_in_a_jar.pid"
pkill -TERM -f "$SCRIPT_DIR/main.py" 2>/dev/null || true
# macOS 한글 경로 자모 분리(NFD/NFC)와 무관하게 영문 실행 파일명으로 정확히 종료
pkill -TERM -x "DayInAJar" 2>/dev/null || true
sleep 0.3

echo ""
echo "✅ 설치 완료! 하루유리병을 실행합니다."
echo "   • 유리병은 바탕화면(열린 앱 창 뒤)에 아이콘 크기로 조용히 놓입니다. 한 번 클릭하면 크게 확대됩니다."
echo "   • 코르크 클릭: 반딧불이 방출 · 귀환 감상 연출"
echo "   • 메모 쓰기: 상단 메뉴바 유리병 아이콘 또는 유리병 우클릭 → ✍️ 메모 쓰기..."
echo "   • 반딧불이 클릭(확대 상태): 그날의 기록 보기 · 수정 · 이전/다음 날짜 이동"
echo ""

open "$APP_TARGET"
