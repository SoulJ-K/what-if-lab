"""macOS system integration helpers: LaunchAgent autostart, menu bar icon, minimal Edit menu."""

from __future__ import annotations

import os
import plistlib
from pathlib import Path
from typing import Optional

from Cocoa import (
    NSApp,
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSGraphicsContext,
    NSImage,
    NSMakeRect,
    NSMakeSize,
    NSMenu,
    NSMenuItem,
)

LAUNCH_AGENT_LABEL = "com.whatiflab.dayinajar.autostart"
LAUNCH_AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.whatiflab.dayinajar.plist"


def is_login_autostart_enabled(plist_path: Optional[Path] = None) -> bool:
    """Return True if the user LaunchAgent plist for macOS login auto-start exists."""
    target = plist_path or LAUNCH_AGENT_PLIST
    return target.is_file()


def set_login_autostart_enabled(
    enabled: bool,
    plist_path: Optional[Path] = None,
    app_path: str = "/Applications/하루유리병.app",
) -> tuple[bool, Optional[str]]:
    """Create or remove the user LaunchAgent plist cleanly."""
    target = plist_path or LAUNCH_AGENT_PLIST
    try:
        if enabled:
            target.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "Label": LAUNCH_AGENT_LABEL,
                "ProgramArguments": ["/usr/bin/open", app_path],
                "RunAtLoad": True,
                "LimitLoadToSessionType": "Aqua",
            }
            tmp_path = target.with_suffix(".plist.tmp")
            with tmp_path.open("wb") as f:
                plistlib.dump(payload, f, fmt=plistlib.FMT_XML)
            os.replace(tmp_path, target)
        else:
            if target.exists():
                target.unlink()
        return (True, None)
    except OSError as exc:
        return (False, str(exc))


def create_status_bar_icon() -> NSImage:
    """Create a crisp 18x18pt (@2x) monochrome template NSImage of a tiny glass jar."""
    pt_w, pt_h = 18.0, 18.0
    sf = 2
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, int(pt_w * sf), int(pt_h * sf), 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    rep.setSize_(NSMakeSize(pt_w, pt_h))
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    try:
        NSGraphicsContext.setCurrentContext_(ctx)
        NSColor.blackColor().setStroke()
        NSColor.blackColor().setFill()

        # Tiny cork on top (bottom-left AppKit coords: y=13.6..16.2)
        cork = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(6.5, 13.5, 5.0, 2.7), 0.9, 0.9
        )
        cork.fill()

        # Jar rim
        rim = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(5.2, 11.8, 7.6, 1.8), 0.7, 0.7
        )
        rim.setLineWidth_(1.15)
        rim.stroke()

        # Jar body outline
        body = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(3.4, 1.8, 11.2, 10.2), 3.0, 3.0
        )
        body.setLineWidth_(1.35)
        body.stroke()

        # Two tiny glowing firefly dots inside
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(6.6, 6.4, 2.2, 2.2)).fill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(9.8, 4.4, 1.7, 1.7)).fill()
        ctx.flushGraphics()
    finally:
        NSGraphicsContext.restoreGraphicsState()

    img = NSImage.alloc().initWithSize_(NSMakeSize(pt_w, pt_h))
    img.addRepresentation_(rep)
    img.setTemplate_(True)
    return img


def setup_minimal_edit_menu() -> None:
    """Install a minimal Edit menu so Cmd+C/V/X/A/Z work inside Accessory-mode panels."""
    main_menu = NSMenu.alloc().init()
    app_item = NSMenuItem.alloc().init()
    main_menu.addItem_(app_item)

    edit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Edit", None, "")
    edit_menu = NSMenu.alloc().initWithTitle_("Edit")
    for title, action, key in [
        ("실행 취소", "undo:", "z"),
        ("다시 실행", "redo:", "Z"),
        ("오려두기", "cut:", "x"),
        ("복사", "copy:", "c"),
        ("붙여넣기", "paste:", "v"),
        ("모두 선택", "selectAll:", "a"),
    ]:
        edit_menu.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key))
    edit_item.setSubmenu_(edit_menu)
    main_menu.addItem_(edit_item)
    NSApp.setMainMenu_(main_menu)
