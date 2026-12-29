"""Transient floating panels & dialogs for Day in a Jar.

Includes:
- KeyablePanel: borderless NSPanel subclass that accepts keyboard focus & Korean IME
- MiniCalendarView: inline date picker restricted to [start_date, min(today, end_date)]
- MemoComposePanel: C1 paper memo card with date chip, 2-4 line text area, Cmd+Enter save
- FireflyDetailPanel: view/edit/delete firefly entry with < 이전 / 다음 > navigation
- StatusPillPanel: transient jar progress pill (zero idle chrome)
- GlowSettingsPanel: sliders for firefly brightness & glow radius
- show_jar_editor_dialog: modal dialog for creating/editing a jar
"""

from __future__ import annotations

import calendar
import datetime as _dt
from typing import Callable, Optional

import objc
from Cocoa import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSAlertStyleWarning,
    NSApp,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSButton,
    NSButtonTypeSwitch,
    NSColor,
    NSEvent,
    NSEventModifierFlagCommand,
    NSFloatingWindowLevel,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSMakePoint,
    NSMakeRect,
    NSMakeSize,
    NSObject,
    NSPanel,
    NSPopUpButton,
    NSScreen,
    NSScrollView,
    NSSlider,
    NSString,
    NSTextAlignmentCenter,
    NSTextAlignmentLeft,
    NSTextAlignmentRight,
    NSTextField,
    NSTextView,
    NSView,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)

from .models import (
    FireflyConfig,
    Jar,
    active_entries,
    allowed_date_bounds,
    can_record_date,
    get_active_entry,
    is_past_end_date,
    parse_date,
    sorted_entry_dates,
    status_label,
    today_str,
)


def _clamp_panel_origin(x: float, y: float, w: float, h: float) -> tuple[float, float]:
    """Keep transient panels fully inside the nearest screen's visible frame."""
    screens = NSScreen.screens() or []
    target_screen = NSScreen.mainScreen()
    cx, cy = x + w * 0.5, y + h * 0.5
    for sc in screens:
        vf = sc.visibleFrame()
        if vf.origin.x <= cx <= vf.origin.x + vf.size.width and vf.origin.y <= cy <= vf.origin.y + vf.size.height:
            target_screen = sc
            break
    if target_screen is None:
        return (x, y)
    vf = target_screen.visibleFrame()
    pad = 12.0
    clamped_x = max(vf.origin.x + pad, min(vf.origin.x + vf.size.width - w - pad, x))
    clamped_y = max(vf.origin.y + pad, min(vf.origin.y + vf.size.height - h - pad, y))
    return (clamped_x, clamped_y)


def _format_korean_date(date_str: str, today: str) -> str:
    try:
        d = parse_date(date_str)
        base = f"{d.year}.{d.month:02d}.{d.day:02d}"
    except ValueError:
        base = date_str
    if date_str == today:
        return f"{base} 오늘"
    return base


class KeyablePanel(NSPanel):
    """Borderless translucent NSPanel that accepts keyboard input & IME."""

    def canBecomeKeyWindow(self):
        return True

    def canBecomeMainWindow(self):
        return True


class PaperCardView(NSView):
    """Warm cream paper card background with subtle border."""

    def initWithFrame_radius_(self, frame, radius=14.0):
        self = objc.super(PaperCardView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._radius = float(radius)
        return self

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        bounds = self.bounds()
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, self._radius, self._radius)
        # Warm parchment paper tone
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.99, 0.975, 0.945, 0.97).setFill()
        path.fill()
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.72, 0.62, 0.55).setStroke()
        path.setLineWidth_(1.0)
        path.stroke()


class MemoTextView(NSTextView):
    """NSTextView supporting Cmd+Enter to submit and Esc to cancel (Korean IME safe)."""

    def initWithFrame_(self, frame):
        self = objc.super(MemoTextView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._on_submit: Optional[Callable[[], None]] = None
        self._on_cancel: Optional[Callable[[], None]] = None
        return self

    def setCallbacks_cancel_(self, on_submit, on_cancel):
        self._on_submit = on_submit
        self._on_cancel = on_cancel

    def keyDown_(self, event):
        key_code = event.keyCode()
        flags = event.modifierFlags()
        has_cmd = bool(flags & NSEventModifierFlagCommand)
        # Cmd + Return (36) or Cmd + NumPad Enter (76) -> submit
        if has_cmd and key_code in (36, 76):
            if self._on_submit is not None:
                self._on_submit()
            return
        # Esc (53) -> cancel (only when not composing IME)
        if key_code == 53 and not self.hasMarkedText():
            if self._on_cancel is not None:
                self._on_cancel()
            return
        objc.super(MemoTextView, self).keyDown_(event)


class MiniCalendarView(NSView):
    """Compact inline calendar restricted to [min_date, max_date] with recorded-day dots."""

    def initWithFrame_(self, frame):
        self = objc.super(MiniCalendarView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._min_date = _dt.date.today()
        self._max_date = _dt.date.today()
        self._selected_date = _dt.date.today()
        self._recorded_dates: set[str] = set()
        self._year = self._selected_date.year
        self._month = self._selected_date.month
        self._on_select: Optional[Callable[[str], None]] = None
        self._day_cells: list[tuple[tuple[float, float, float, float], str, bool]] = []
        self._prev_rect = (8.0, 4.0, 26.0, 22.0)
        self._next_rect = (frame.size.width - 34.0, 4.0, 26.0, 22.0)
        return self

    def isFlipped(self):
        return True

    @objc.python_method
    def configure(
        self,
        min_date_str: str,
        max_date_str: str,
        selected_date_str: str,
        recorded_dates: set[str],
        on_select: Callable[[str], None],
    ) -> None:
        self._min_date = parse_date(min_date_str)
        self._max_date = parse_date(max_date_str)
        self._selected_date = parse_date(selected_date_str)
        self._recorded_dates = set(recorded_dates)
        self._year = self._selected_date.year
        self._month = self._selected_date.month
        self._on_select = on_select
        self.setNeedsDisplay_(True)

    def _shift_month(self, delta: int) -> None:
        m = self._month + delta
        y = self._year
        while m < 1:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        self._year, self._month = y, m
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        w = self.bounds().size.width
        h = self.bounds().size.height
        self._prev_rect = (8.0, 4.0, 26.0, 22.0)
        self._next_rect = (w - 34.0, 4.0, 26.0, 22.0)

        # Subtle calendar backdrop
        bg = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, w, h), 9.0, 9.0)
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.95, 0.925, 0.88, 0.95).setFill()
        bg.fill()
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.80, 0.74, 0.65, 0.50).setStroke()
        bg.setLineWidth_(0.8)
        bg.stroke()

        # Header: <  YYYY년 M월  >
        hdr_attrs = {
            NSFontAttributeName: NSFont.boldSystemFontOfSize_(11.5),
            NSForegroundColorAttributeName: NSColor.colorWithCalibratedRed_green_blue_alpha_(0.24, 0.20, 0.16, 1.0),
        }
        arrow_attrs = {
            NSFontAttributeName: NSFont.boldSystemFontOfSize_(12.0),
            NSForegroundColorAttributeName: NSColor.colorWithCalibratedRed_green_blue_alpha_(0.40, 0.34, 0.27, 0.95),
        }
        NSString.stringWithString_("‹").drawAtPoint_withAttributes_(NSMakePoint(16.0, 6.0), arrow_attrs)
        NSString.stringWithString_("›").drawAtPoint_withAttributes_(NSMakePoint(w - 24.0, 6.0), arrow_attrs)

        title = NSString.stringWithString_(f"{self._year}년 {self._month}월")
        ts = title.sizeWithAttributes_(hdr_attrs)
        title.drawAtPoint_withAttributes_(NSMakePoint((w - ts.width) * 0.5, 7.0), hdr_attrs)

        # Weekday labels (Sun..Sat)
        weekdays = ["일", "월", "화", "수", "목", "금", "토"]
        col_w = (w - 12.0) / 7.0
        wd_attrs = {
            NSFontAttributeName: NSFont.systemFontOfSize_(9.5),
            NSForegroundColorAttributeName: NSColor.colorWithCalibratedRed_green_blue_alpha_(0.50, 0.45, 0.39, 0.9),
        }
        for i, wd in enumerate(weekdays):
            ns_wd = NSString.stringWithString_(wd)
            ws = ns_wd.sizeWithAttributes_(wd_attrs)
            ns_wd.drawAtPoint_withAttributes_(NSMakePoint(6.0 + i * col_w + (col_w - ws.width) * 0.5, 28.0), wd_attrs)

        # Days grid
        cal = calendar.Calendar(firstweekday=6)  # Sunday first
        weeks = cal.monthdatescalendar(self._year, self._month)
        row_h = 22.0
        start_y = 44.0
        self._day_cells = []

        for r_idx, week in enumerate(weeks[:6]):
            for c_idx, day_obj in enumerate(week):
                if day_obj.month != self._month:
                    continue
                iso = day_obj.isoformat()
                allowed = self._min_date <= day_obj <= self._max_date
                is_selected = day_obj == self._selected_date
                has_entry = iso in self._recorded_dates

                cx = 6.0 + c_idx * col_w
                cy = start_y + r_idx * row_h
                self._day_cells.append(((cx, cy, col_w, row_h), iso, allowed))

                if is_selected:
                    sel_r = min(col_w, row_h) * 0.46
                    sel_rect = NSMakeRect(cx + col_w * 0.5 - sel_r, cy + row_h * 0.5 - sel_r - 1.0, sel_r * 2, sel_r * 2)
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(0.88, 0.65, 0.22, 0.92).setFill()
                    NSBezierPath.bezierPathWithOvalInRect_(sel_rect).fill()
                    txt_color = NSColor.whiteColor()
                elif allowed:
                    txt_color = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.22, 0.18, 0.14, 1.0)
                else:
                    txt_color = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.65, 0.60, 0.54, 0.55)

                day_attrs = {
                    NSFontAttributeName: NSFont.systemFontOfSize_(10.5),
                    NSForegroundColorAttributeName: txt_color,
                }
                ns_d = NSString.stringWithString_(str(day_obj.day))
                ds = ns_d.sizeWithAttributes_(day_attrs)
                ns_d.drawAtPoint_withAttributes_(
                    NSMakePoint(cx + (col_w - ds.width) * 0.5, cy + (row_h - ds.height) * 0.5 - 2.0),
                    day_attrs,
                )

                if has_entry:
                    dot_color = (
                        NSColor.whiteColor()
                        if is_selected
                        else NSColor.colorWithCalibratedRed_green_blue_alpha_(0.92, 0.64, 0.14, 0.95)
                    )
                    dot_color.setFill()
                    NSBezierPath.bezierPathWithOvalInRect_(
                        NSMakeRect(cx + col_w * 0.5 - 1.8, cy + row_h - 4.2, 3.6, 3.6)
                    ).fill()

    def mouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        px, py = pt.x, pt.y

        x0, y0, w0, h0 = self._prev_rect
        if x0 <= px <= x0 + w0 and y0 <= py <= y0 + h0:
            self._shift_month(-1)
            return
        x1, y1, w1, h1 = self._next_rect
        if x1 <= px <= x1 + w1 and y1 <= py <= y1 + h1:
            self._shift_month(1)
            return

        for (cx, cy, cw, ch), iso, allowed in self._day_cells:
            if allowed and cx <= px <= cx + cw and cy <= py <= cy + ch:
                self._selected_date = parse_date(iso)
                self.setNeedsDisplay_(True)
                if self._on_select is not None:
                    self._on_select(iso)
                return


class _PanelDelegate(NSObject):
    """Handles window resign-key / button actions for transient panels."""

    def initWithCallbacks_(self, callbacks: dict):
        self = objc.super(_PanelDelegate, self).init()
        if self is None:
            return None
        self._callbacks = callbacks
        return self

    def onToggleCalendar_(self, sender):
        cb = self._callbacks.get("toggle_calendar")
        if cb:
            cb()

    def onSave_(self, sender):
        cb = self._callbacks.get("save")
        if cb:
            cb()

    def onCancel_(self, sender):
        cb = self._callbacks.get("cancel")
        if cb:
            cb()

    def onPrev_(self, sender):
        cb = self._callbacks.get("prev")
        if cb:
            cb()

    def onNext_(self, sender):
        cb = self._callbacks.get("next")
        if cb:
            cb()

    def onDelete_(self, sender):
        cb = self._callbacks.get("delete")
        if cb:
            cb()

    def onSliderChanged_(self, sender):
        cb = self._callbacks.get("slider_changed")
        if cb:
            cb()

    def windowDidResignKey_(self, notification):
        cb = self._callbacks.get("resign_key")
        if cb:
            cb()


class MemoComposePanel:
    """C1 minimal paper card for writing/editing a daily firefly memo."""

    CARD_W = 264.0
    BASE_H = 198.0
    CAL_H = 182.0

    def __init__(
        self,
        jar: Jar,
        locked_today: str,
        anchor_screen_pt: tuple[float, float],
        on_submit: Callable[[str, str], tuple[bool, Optional[str]]],
        on_close: Callable[[bool], None],
    ) -> None:
        self.jar = jar
        self.locked_today = locked_today
        self._on_submit = on_submit
        self._on_close = on_close
        self._calendar_open = False
        self._closed = False
        self._anchor_pt = anchor_screen_pt

        min_d, max_d = allowed_date_bounds(jar, today=locked_today)
        self._min_date = min_d
        self._max_date = max_d
        self._past_end = is_past_end_date(jar, today=locked_today)

        # Default target date: locked_today if within bounds, else latest date in [min_d, max_d]
        if self._past_end:
            self.target_date = self._pick_default_retroactive_date(min_d, max_d)
        else:
            ok, _ = can_record_date(jar, locked_today, today=locked_today)
            self.target_date = locked_today if ok else max_d

        self._delegate = _PanelDelegate.alloc().initWithCallbacks_(
            {
                "toggle_calendar": self._toggle_calendar,
                "save": self._submit,
                "cancel": lambda: self.close(saved=False),
                "resign_key": self._handle_resign_key,
            }
        )

        px, py = _clamp_panel_origin(
            anchor_screen_pt[0] - self.CARD_W * 0.5,
            anchor_screen_pt[1] + 10.0,
            self.CARD_W,
            self.BASE_H,
        )
        self.panel = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(px, py, self.CARD_W, self.BASE_H),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel + 2)
        self.panel.setDelegate_(self._delegate)

        self.card = PaperCardView.alloc().initWithFrame_radius_(NSMakeRect(0, 0, self.CARD_W, self.BASE_H), 14.0)
        self.panel.setContentView_(self.card)

        self._build_ui()
        self._load_target_date(self.target_date)

    def _pick_default_retroactive_date(self, min_d: str, max_d: str) -> str:
        cur = parse_date(max_d)
        low = parse_date(min_d)
        live = active_entries(self.jar)
        while cur >= low:
            iso = cur.isoformat()
            if iso not in live:
                return iso
            cur -= _dt.timedelta(days=1)
        return max_d

    def _build_ui(self) -> None:
        pad = 14.0
        w = self.CARD_W

        # Top row: Date chip button + subtle status badge
        self.date_btn = NSButton.alloc().initWithFrame_(NSMakeRect(pad, 12.0, 146.0, 24.0))
        self.date_btn.setBezelStyle_(12)  # NSBezelStyleRoundedDisclosure / recessed pill feel
        self.date_btn.setBordered_(False)
        self.date_btn.setFont_(NSFont.boldSystemFontOfSize_(11.5))
        self.date_btn.setTarget_(self._delegate)
        self.date_btn.setAction_("onToggleCalendar:")
        self.card.addSubview_(self.date_btn)

        self.mode_badge = NSTextField.labelWithString_("")
        self.mode_badge.setFrame_(NSMakeRect(w - pad - 96.0, 15.0, 96.0, 18.0))
        self.mode_badge.setAlignment_(NSTextAlignmentRight)
        self.mode_badge.setFont_(NSFont.systemFontOfSize_(10.0))
        self.mode_badge.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.56, 0.44, 0.25, 0.95))
        self.card.addSubview_(self.mode_badge)

        # Past-end notice (shown only if jar is past end_date)
        self.notice_label = NSTextField.labelWithString_("기간 완료 · 지난 날짜 기록")
        self.notice_label.setFrame_(NSMakeRect(pad, 36.0, w - pad * 2, 15.0))
        self.notice_label.setFont_(NSFont.systemFontOfSize_(10.0))
        self.notice_label.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.62, 0.43, 0.20, 0.95))
        self.notice_label.setHidden_(not self._past_end)
        self.card.addSubview_(self.notice_label)

        # Inline mini calendar (initially hidden)
        self.calendar_view = MiniCalendarView.alloc().initWithFrame_(NSMakeRect(pad, 40.0, w - pad * 2, self.CAL_H))
        self.calendar_view.setHidden_(True)
        self.card.addSubview_(self.calendar_view)

        # Text area (NSScrollView + MemoTextView)
        self.scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(pad, 44.0, w - pad * 2, 86.0))
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setAutohidesScrollers_(True)
        self.scroll.setBorderType_(0)
        self.scroll.setDrawsBackground_(True)
        self.scroll.setBackgroundColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.992, 0.975, 1.0))

        self.text_view = MemoTextView.alloc().initWithFrame_(NSMakeRect(0, 0, w - pad * 2 - 4.0, 86.0))
        self.text_view.setMinSize_(NSMakeSize(0.0, 86.0))
        self.text_view.setMaxSize_(NSMakeSize(1e5, 1e5))
        self.text_view.setVerticallyResizable_(True)
        self.text_view.setHorizontallyResizable_(False)
        self.text_view.setFont_(NSFont.systemFontOfSize_(13.0))
        self.text_view.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.18, 0.15, 0.12, 1.0))
        self.text_view.setDrawsBackground_(False)
        self.text_view.setTextContainerInset_(NSMakeSize(6.0, 6.0))
        self.text_view.setCallbacks_cancel_(self._submit, lambda: self.close(saved=False))
        self.scroll.setDocumentView_(self.text_view)
        self.card.addSubview_(self.scroll)

        # Inline error label
        self.error_label = NSTextField.labelWithString_("")
        self.error_label.setFrame_(NSMakeRect(pad, 134.0, w - pad * 2, 18.0))
        self.error_label.setFont_(NSFont.systemFontOfSize_(10.5))
        self.error_label.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.22, 0.18, 1.0))
        self.error_label.setHidden_(True)
        self.card.addSubview_(self.error_label)

        # Bottom row: Cancel & Save (Cmd+Enter)
        self.cancel_btn = NSButton.alloc().initWithFrame_(NSMakeRect(pad, 158.0, 64.0, 26.0))
        self.cancel_btn.setTitle_("취소")
        self.cancel_btn.setBezelStyle_(1)
        self.cancel_btn.setFont_(NSFont.systemFontOfSize_(11.5))
        self.cancel_btn.setTarget_(self._delegate)
        self.cancel_btn.setAction_("onCancel:")
        self.card.addSubview_(self.cancel_btn)

        self.save_btn = NSButton.alloc().initWithFrame_(NSMakeRect(w - pad - 108.0, 158.0, 108.0, 26.0))
        self.save_btn.setTitle_("완료 (⌘↩)")
        self.save_btn.setBezelStyle_(1)
        self.save_btn.setFont_(NSFont.boldSystemFontOfSize_(11.5))
        self.save_btn.setTarget_(self._delegate)
        self.save_btn.setAction_("onSave:")
        self.card.addSubview_(self.save_btn)

        self._relayout()

    def _relayout(self) -> None:
        pad = 14.0
        w = self.CARD_W
        extra_notice = 16.0 if self._past_end else 0.0
        cal_offset = (self.CAL_H + 8.0) if self._calendar_open else 0.0
        total_h = self.BASE_H + extra_notice + cal_offset

        frame = self.panel.frame()
        # Keep top edge roughly anchored while expanding downward/upward safely
        new_x, new_y = _clamp_panel_origin(frame.origin.x, frame.origin.y + (frame.size.height - total_h), w, total_h)
        self.panel.setFrame_display_(NSMakeRect(new_x, new_y, w, total_h), True)
        self.card.setFrame_(NSMakeRect(0, 0, w, total_h))

        y = 40.0 + extra_notice
        self.calendar_view.setFrame_(NSMakeRect(pad, y, w - pad * 2, self.CAL_H))
        self.calendar_view.setHidden_(not self._calendar_open)
        if self._calendar_open:
            y += self.CAL_H + 8.0

        self.scroll.setFrame_(NSMakeRect(pad, y, w - pad * 2, 86.0))
        self.error_label.setFrame_(NSMakeRect(pad, y + 90.0, w - pad * 2, 18.0))
        self.cancel_btn.setFrame_(NSMakeRect(pad, y + 114.0, 64.0, 26.0))
        self.save_btn.setFrame_(NSMakeRect(w - pad - 108.0, y + 114.0, 108.0, 26.0))

    def _load_target_date(self, date_str: str) -> None:
        self.target_date = date_str
        chip = f"{_format_korean_date(date_str, self.locked_today)} ▾"
        self.date_btn.setTitle_(chip)

        existing = get_active_entry(self.jar, date_str)
        if existing is not None:
            self.text_view.setString_(existing.text)
            self.mode_badge.setStringValue_("수정 모드")
            self.save_btn.setTitle_("수정 저장 (⌘↩)")
        else:
            self.text_view.setString_("")
            self.mode_badge.setStringValue_("새 반딧불이")
            self.save_btn.setTitle_("완료 (⌘↩)")

        self.error_label.setHidden_(True)
        self.calendar_view.configure(
            self._min_date,
            self._max_date,
            self.target_date,
            set(active_entries(self.jar).keys()),
            self._on_calendar_date_selected,
        )

    def _on_calendar_date_selected(self, iso_date: str) -> None:
        self._calendar_open = False
        self._relayout()
        self._load_target_date(iso_date)
        self.panel.makeFirstResponder_(self.text_view)

    def _toggle_calendar(self) -> None:
        self._calendar_open = not self._calendar_open
        if self._calendar_open:
            self.calendar_view.configure(
                self._min_date,
                self._max_date,
                self.target_date,
                set(active_entries(self.jar).keys()),
                self._on_calendar_date_selected,
            )
        self._relayout()

    def _submit(self) -> None:
        if self._closed:
            return
        text = str(self.text_view.string())
        if not text.strip():
            self.error_label.setStringValue_("내용을 한 줄 이상 입력해 주세요.")
            self.error_label.setHidden_(False)
            return

        ok, err = self._on_submit(self.target_date, text)
        if not ok:
            self.error_label.setStringValue_(err or "저장에 실패했습니다. 다시 시도해 주세요.")
            self.error_label.setHidden_(False)
            return
        self.close(saved=True)

    def _handle_resign_key(self) -> None:
        if not self._closed:
            self.close(saved=False)

    def show(self) -> None:
        NSApp.activateIgnoringOtherApps_(True)
        self.panel.makeKeyAndOrderFront_(None)
        self.panel.makeFirstResponder_(self.text_view)

    def close(self, saved: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        self.panel.setDelegate_(None)
        self.panel.orderOut_(None)
        self._on_close(saved)


class FireflyDetailPanel:
    """View/Edit/Delete popover for an existing firefly with < 이전 / 다음 > date navigation."""

    CARD_W = 268.0
    CARD_H = 204.0

    def __init__(
        self,
        jar: Jar,
        date_str: str,
        today: str,
        anchor_screen_pt: tuple[float, float],
        on_save: Callable[[str, str], tuple[bool, Optional[str]]],
        on_delete: Callable[[str], tuple[bool, Optional[str]]],
        on_close: Callable[[], None],
    ) -> None:
        self.jar = jar
        self.current_date = date_str
        self.today = today
        self._on_save = on_save
        self._on_delete = on_delete
        self._on_close = on_close
        self._closed = False
        self._suppress_resign = False

        self._delegate = _PanelDelegate.alloc().initWithCallbacks_(
            {
                "save": self._save,
                "cancel": self.close,
                "prev": lambda: self._navigate(-1),
                "next": lambda: self._navigate(1),
                "delete": self._delete,
                "resign_key": self._handle_resign_key,
            }
        )

        px, py = _clamp_panel_origin(
            anchor_screen_pt[0] - self.CARD_W * 0.5,
            anchor_screen_pt[1] + 12.0,
            self.CARD_W,
            self.CARD_H,
        )
        self.panel = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(px, py, self.CARD_W, self.CARD_H),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel + 2)
        self.panel.setDelegate_(self._delegate)

        self.card = PaperCardView.alloc().initWithFrame_radius_(NSMakeRect(0, 0, self.CARD_W, self.CARD_H), 14.0)
        self.panel.setContentView_(self.card)

        self._build_ui()
        self._load_date(self.current_date)

    def _build_ui(self) -> None:
        pad = 14.0
        w = self.CARD_W

        self.prev_btn = NSButton.alloc().initWithFrame_(NSMakeRect(pad, 10.0, 52.0, 24.0))
        self.prev_btn.setTitle_("‹ 이전")
        self.prev_btn.setBezelStyle_(1)
        self.prev_btn.setFont_(NSFont.systemFontOfSize_(10.5))
        self.prev_btn.setTarget_(self._delegate)
        self.prev_btn.setAction_("onPrev:")
        self.card.addSubview_(self.prev_btn)

        self.date_label = NSTextField.labelWithString_("")
        self.date_label.setFrame_(NSMakeRect(pad + 54.0, 14.0, w - pad * 2 - 108.0, 18.0))
        self.date_label.setAlignment_(NSTextAlignmentCenter)
        self.date_label.setFont_(NSFont.boldSystemFontOfSize_(11.5))
        self.date_label.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.24, 0.20, 0.15, 1.0))
        self.card.addSubview_(self.date_label)

        self.next_btn = NSButton.alloc().initWithFrame_(NSMakeRect(w - pad - 52.0, 10.0, 52.0, 24.0))
        self.next_btn.setTitle_("다음 ›")
        self.next_btn.setBezelStyle_(1)
        self.next_btn.setFont_(NSFont.systemFontOfSize_(10.5))
        self.next_btn.setTarget_(self._delegate)
        self.next_btn.setAction_("onNext:")
        self.card.addSubview_(self.next_btn)

        self.scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(pad, 42.0, w - pad * 2, 92.0))
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setAutohidesScrollers_(True)
        self.scroll.setBorderType_(0)
        self.scroll.setDrawsBackground_(True)
        self.scroll.setBackgroundColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.992, 0.975, 1.0))

        self.text_view = MemoTextView.alloc().initWithFrame_(NSMakeRect(0, 0, w - pad * 2 - 4.0, 92.0))
        self.text_view.setMinSize_(NSMakeSize(0.0, 92.0))
        self.text_view.setMaxSize_(NSMakeSize(1e5, 1e5))
        self.text_view.setVerticallyResizable_(True)
        self.text_view.setHorizontallyResizable_(False)
        self.text_view.setFont_(NSFont.systemFontOfSize_(13.0))
        self.text_view.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.18, 0.15, 0.12, 1.0))
        self.text_view.setDrawsBackground_(False)
        self.text_view.setTextContainerInset_(NSMakeSize(6.0, 6.0))
        self.text_view.setCallbacks_cancel_(self._save, self.close)
        self.scroll.setDocumentView_(self.text_view)
        self.card.addSubview_(self.scroll)

        self.error_label = NSTextField.labelWithString_("")
        self.error_label.setFrame_(NSMakeRect(pad, 138.0, w - pad * 2, 18.0))
        self.error_label.setFont_(NSFont.systemFontOfSize_(10.5))
        self.error_label.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.22, 0.18, 1.0))
        self.error_label.setHidden_(True)
        self.card.addSubview_(self.error_label)

        self.delete_btn = NSButton.alloc().initWithFrame_(NSMakeRect(pad, 162.0, 56.0, 26.0))
        self.delete_btn.setTitle_("삭제")
        self.delete_btn.setBezelStyle_(1)
        self.delete_btn.setFont_(NSFont.systemFontOfSize_(11.0))
        self.delete_btn.setTarget_(self._delegate)
        self.delete_btn.setAction_("onDelete:")
        self.card.addSubview_(self.delete_btn)

        self.save_btn = NSButton.alloc().initWithFrame_(NSMakeRect(w - pad - 102.0, 162.0, 102.0, 26.0))
        self.save_btn.setTitle_("저장 (⌘↩)")
        self.save_btn.setBezelStyle_(1)
        self.save_btn.setFont_(NSFont.boldSystemFontOfSize_(11.5))
        self.save_btn.setTarget_(self._delegate)
        self.save_btn.setAction_("onSave:")
        self.card.addSubview_(self.save_btn)

    def _load_date(self, date_str: str) -> None:
        self.current_date = date_str
        dates = sorted_entry_dates(self.jar)
        idx = dates.index(date_str) if date_str in dates else -1
        self.prev_btn.setEnabled_(idx > 0)
        self.next_btn.setEnabled_(0 <= idx < len(dates) - 1)
        self.date_label.setStringValue_(_format_korean_date(date_str, self.today))
        entry = get_active_entry(self.jar, date_str)
        self.text_view.setString_(entry.text if entry is not None else "")
        self.error_label.setHidden_(True)

    def _navigate(self, step: int) -> None:
        dates = sorted_entry_dates(self.jar)
        if self.current_date not in dates:
            return
        idx = dates.index(self.current_date) + step
        if 0 <= idx < len(dates):
            self._load_date(dates[idx])

    def _save(self) -> None:
        text = str(self.text_view.string())
        if not text.strip():
            self.error_label.setStringValue_("내용을 한 줄 이상 입력해 주세요.")
            self.error_label.setHidden_(False)
            return
        ok, err = self._on_save(self.current_date, text)
        if not ok:
            self.error_label.setStringValue_(err or "저장에 실패했습니다.")
            self.error_label.setHidden_(False)
            return
        self.close()

    def _delete(self) -> None:
        self._suppress_resign = True
        try:
            alert = NSAlert.alloc().init()
            alert.setAlertStyle_(NSAlertStyleWarning)
            alert.setMessageText_(f"{self.current_date} 기록을 삭제할까요?")
            alert.setInformativeText_("이 날짜의 반딧불이와 메모가 병에서 제거됩니다.")
            alert.addButtonWithTitle_("삭제")
            alert.addButtonWithTitle_("취소")
            resp = alert.runModal()
        finally:
            self._suppress_resign = False

        if resp == NSAlertFirstButtonReturn:
            ok, err = self._on_delete(self.current_date)
            if not ok:
                self.error_label.setStringValue_(err or "삭제에 실패했습니다.")
                self.error_label.setHidden_(False)
                return
            self.close()
        else:
            self.panel.makeKeyAndOrderFront_(None)

    def _handle_resign_key(self) -> None:
        if not self._closed and not self._suppress_resign:
            self.close()

    def show(self) -> None:
        NSApp.activateIgnoringOtherApps_(True)
        self.panel.makeKeyAndOrderFront_(None)
        self.panel.makeFirstResponder_(self.text_view)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.panel.setDelegate_(None)
        self.panel.orderOut_(None)
        self._on_close()


class _StatusPillView(NSView):
    def initWithFrame_text_(self, frame, text: str):
        self = objc.super(_StatusPillView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._text = text
        return self

    def drawRect_(self, rect):
        bounds = self.bounds()
        r = bounds.size.height * 0.5
        pill = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, r, r)
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.11, 0.13, 0.17, 0.86).setFill()
        pill.fill()
        NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.92, 0.72, 0.30).setStroke()
        pill.setLineWidth_(1.0)
        pill.stroke()

        attrs = {
            NSFontAttributeName: NSFont.systemFontOfSize_(12.0),
            NSForegroundColorAttributeName: NSColor.colorWithCalibratedRed_green_blue_alpha_(0.98, 0.96, 0.90, 0.98),
        }
        ns_s = NSString.stringWithString_(self._text)
        sz = ns_s.sizeWithAttributes_(attrs)
        ns_s.drawAtPoint_withAttributes_(
            NSMakePoint((bounds.size.width - sz.width) * 0.5, (bounds.size.height - sz.height) * 0.5 - 0.5),
            attrs,
        )


class StatusPillPanel:
    """Transient status pill shown on jar body click (zero idle chrome)."""

    def __init__(self, jar: Jar, anchor_screen_pt: tuple[float, float], on_close: Callable[[], None]) -> None:
        self._on_close = on_close
        self._closed = False
        label = status_label(jar)
        attrs = {NSFontAttributeName: NSFont.systemFontOfSize_(12.0)}
        sz = NSString.stringWithString_(label).sizeWithAttributes_(attrs)
        w = max(110.0, sz.width + 28.0)
        h = 28.0

        px, py = _clamp_panel_origin(anchor_screen_pt[0] - w * 0.5, anchor_screen_pt[1] - h - 6.0, w, h)
        self.panel = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(px, py, w, h),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel + 1)

        self._delegate = _PanelDelegate.alloc().initWithCallbacks_({"resign_key": self.close})
        self.panel.setDelegate_(self._delegate)
        self.panel.setContentView_(_StatusPillView.alloc().initWithFrame_text_(NSMakeRect(0, 0, w, h), label))

    def show(self) -> None:
        NSApp.activateIgnoringOtherApps_(True)
        self.panel.makeKeyAndOrderFront_(None)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.panel.setDelegate_(None)
        self.panel.orderOut_(None)
        self._on_close()


class GlowSettingsPanel:
    """Compact floating panel with sliders for firefly brightness & glow radius."""

    W = 264.0
    H = 192.0

    def __init__(self, config: FireflyConfig, on_change: Callable[[], None], on_close: Callable[[], None]) -> None:
        self.config = config
        self._on_change = on_change
        self._on_close = on_close
        self._closed = False

        self._delegate = _PanelDelegate.alloc().initWithCallbacks_(
            {
                "slider_changed": self._apply_sliders,
                "cancel": self.close,
                "resign_key": self.close,
            }
        )

        sc = NSScreen.mainScreen()
        vf = sc.visibleFrame() if sc else NSMakeRect(0, 0, 1280, 800)
        px = vf.origin.x + vf.size.width - self.W - 24.0
        py = vf.origin.y + vf.size.height - self.H - 24.0

        self.panel = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(px, py, self.W, self.H),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel + 3)
        self.panel.setDelegate_(self._delegate)

        card = PaperCardView.alloc().initWithFrame_radius_(NSMakeRect(0, 0, self.W, self.H), 14.0)
        self.panel.setContentView_(card)

        title = NSTextField.labelWithString_("✨ 반딧불이 빛 조절")
        title.setFrame_(NSMakeRect(14.0, 12.0, self.W - 28.0, 20.0))
        title.setFont_(NSFont.boldSystemFontOfSize_(12.5))
        card.addSubview_(title)

        self._s_today = self._add_slider(card, "오늘 반딧불이 밝기", 42.0, 0.55, 1.0, config.today_brightness)
        self._s_past = self._add_slider(card, "지난 반딧불이 최대 밝기", 82.0, 0.40, 0.94, config.past_max_brightness)
        self._s_glow = self._add_slider(card, "빛 번짐 크기 (Glow)", 122.0, 6.0, 26.0, config.glow_radius_pt)

        close_btn = NSButton.alloc().initWithFrame_(NSMakeRect(self.W - 76.0, 158.0, 62.0, 24.0))
        close_btn.setTitle_("닫기")
        close_btn.setBezelStyle_(1)
        close_btn.setTarget_(self._delegate)
        close_btn.setAction_("onCancel:")
        card.addSubview_(close_btn)

    def _add_slider(self, parent, label_text: str, y: float, min_v: float, max_v: float, val: float):
        lbl = NSTextField.labelWithString_(label_text)
        lbl.setFrame_(NSMakeRect(14.0, y, self.W - 28.0, 16.0))
        lbl.setFont_(NSFont.systemFontOfSize_(10.5))
        parent.addSubview_(lbl)

        slider = NSSlider.alloc().initWithFrame_(NSMakeRect(14.0, y + 16.0, self.W - 28.0, 20.0))
        slider.setMinValue_(min_v)
        slider.setMaxValue_(max_v)
        slider.setDoubleValue_(val)
        slider.setContinuous_(True)
        slider.setTarget_(self._delegate)
        slider.setAction_("onSliderChanged:")
        parent.addSubview_(slider)
        return slider

    def _apply_sliders(self) -> None:
        self.config.today_brightness = float(self._s_today.doubleValue())
        self.config.past_max_brightness = float(self._s_past.doubleValue())
        self.config.glow_radius_pt = float(self._s_glow.doubleValue())
        self.config.updated_at = utc_now_iso()
        self.config.normalize()
        self._on_change()

    def show(self) -> None:
        NSApp.activateIgnoringOtherApps_(True)
        self.panel.makeKeyAndOrderFront_(None)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.panel.setDelegate_(None)
        self.panel.orderOut_(None)
        self._on_close()


def show_jar_editor_dialog(
    title: str,
    initial_name: str = "",
    initial_start: str = "",
    initial_end: Optional[str] = None,
    initial_tone: str = "clear",
    default_start: str = "",
) -> Optional[dict]:
    """Modal NSAlert dialog to create or edit a jar (name, start, optional end, glass tone)."""
    NSApp.activateIgnoringOtherApps_(True)
    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_("종료일을 비워 두면 기간 제한 없이 계속 기록하는 병이 됩니다.\n(기간을 바꿔도 기존 기록은 삭제되지 않습니다.)")
    alert.addButtonWithTitle_("저장")
    alert.addButtonWithTitle_("취소")

    acc = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 300, 138))

    def _lbl(text, y):
        f = NSTextField.labelWithString_(text)
        f.setFrame_(NSMakeRect(0, y, 82, 22))
        f.setAlignment_(NSTextAlignmentLeft)
        f.setFont_(NSFont.systemFontOfSize_(12.0))
        acc.addSubview_(f)

    def _input(val, placeholder, y):
        tf = NSTextField.alloc().initWithFrame_(NSMakeRect(86, y, 210, 24))
        tf.setStringValue_(val)
        tf.setPlaceholderString_(placeholder)
        acc.addSubview_(tf)
        return tf

    _lbl("병 이름", 108)
    name_tf = _input(initial_name, "예: 독서 기록, 프로젝트 100일", 106)

    _lbl("시작일", 74)
    start_tf = _input(initial_start or default_start, "YYYY-MM-DD", 72)

    _lbl("종료일 (선택)", 40)
    end_tf = _input(initial_end or "", "비워두면 계속 기록", 38)

    _lbl("유리 톤", 6)
    tone_pop = NSPopUpButton.alloc().initWithFrame_(NSMakeRect(86, 4, 210, 26))
    tone_pop.addItemsWithTitles_(["투명 유리 (Clear)", "은은한 스모크 (Smoked)"])
    tone_pop.selectItemAtIndex_(1 if initial_tone == "smoked" else 0)
    acc.addSubview_(tone_pop)

    alert.setAccessoryView_(acc)
    resp = alert.runModal()
    if resp != NSAlertFirstButtonReturn:
        return None

    name = str(name_tf.stringValue()).strip()
    start_s = str(start_tf.stringValue()).strip()
    end_s = str(end_tf.stringValue()).strip() or None
    tone = "smoked" if tone_pop.indexOfSelectedItem() == 1 else "clear"

    if not name:
        err_alert = NSAlert.alloc().init()
        err_alert.setMessageText_("병 이름을 입력해 주세요.")
        err_alert.runModal()
        return None

    try:
        sd = parse_date(start_s)
        if end_s is not None:
            ed = parse_date(end_s)
            if ed < sd:
                raise ValueError("종료일은 시작일보다 빠를 수 없습니다.")
    except ValueError as exc:
        err_alert = NSAlert.alloc().init()
        err_alert.setMessageText_("날짜 형식을 확인해 주세요.")
        err_alert.setInformativeText_(f"YYYY-MM-DD 형식으로 입력해 주세요. ({exc})")
        err_alert.runModal()
        return None

    return {
        "name": name,
        "start_date": start_s,
        "end_date": end_s,
        "glass_tone": tone,
    }


class _FlippedListContentView(NSView):
    def isFlipped(self):
        return True


class _EntryListDelegate(NSObject):
    def initWithOwner_(self, owner):
        self = objc.super(_EntryListDelegate, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def onClose_(self, sender):
        if self.owner is not None:
            self.owner.close()

    def onSelectRow_(self, sender):
        if self.owner is not None:
            date_str = str(sender.representedObject() or "")
            if date_str:
                self.owner._select_date(date_str)

    def controlTextDidChange_(self, notification):
        if self.owner is not None:
            self.owner._rebuild_rows()

    def windowDidResignKey_(self, notification):
        if self.owner is not None and not self.owner._closed:
            self.owner.close()


class EntryListPanel:
    """Warm paper card listing all active entries for a jar (newest first, searchable)."""

    CARD_W = 320.0
    CARD_H = 380.0

    def __init__(
        self,
        jar: Jar,
        anchor_screen_pt: tuple[float, float],
        on_select_date: Callable[[str], None],
        on_close: Callable[[], None],
    ) -> None:
        self.jar = jar
        self._on_select_date = on_select_date
        self._on_close = on_close
        self._closed = False
        self.today = today_str()

        x, y = _clamp_panel_origin(
            anchor_screen_pt[0] - self.CARD_W * 0.5,
            anchor_screen_pt[1] - self.CARD_H * 0.5,
            self.CARD_W,
            self.CARD_H,
        )

        self.panel = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, self.CARD_W, self.CARD_H),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel)
        self.panel.setReleasedWhenClosed_(False)

        self._delegate = _EntryListDelegate.alloc().initWithOwner_(self)
        self.panel.setDelegate_(self._delegate)

        self.card = PaperCardView.alloc().initWithFrame_radius_(
            NSMakeRect(0, 0, self.CARD_W, self.CARD_H), 14.0
        )
        self.panel.setContentView_(self.card)

        self._build_ui()
        self._rebuild_rows()

    def _build_ui(self) -> None:
        pad = 14.0
        w = self.CARD_W

        # Header
        count = len(active_entries(self.jar))
        title = NSTextField.labelWithString_(f"📖 {self.jar.name} · 기록 {count}개")
        title.setFrame_(NSMakeRect(pad, 12.0, w - pad * 2 - 44.0, 20.0))
        title.setFont_(NSFont.boldSystemFontOfSize_(13.0))
        title.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.22, 0.19, 0.15, 0.96))
        self.card.addSubview_(title)

        close_btn = NSButton.alloc().initWithFrame_(NSMakeRect(w - pad - 44.0, 9.0, 44.0, 24.0))
        close_btn.setTitle_("닫기")
        close_btn.setBordered_(False)
        close_btn.setFont_(NSFont.systemFontOfSize_(11.5))
        close_btn.setTarget_(self._delegate)
        close_btn.setAction_("onClose:")
        self.card.addSubview_(close_btn)

        # Search bar
        self.search_field = NSTextField.alloc().initWithFrame_(NSMakeRect(pad, 40.0, w - pad * 2, 24.0))
        self.search_field.setPlaceholderString_("날짜 또는 내용으로 검색...")
        self.search_field.setFont_(NSFont.systemFontOfSize_(12.0))
        self.search_field.setDelegate_(self._delegate)
        self.card.addSubview_(self.search_field)

        # Scrollable list
        scroll_y = 74.0
        scroll_h = self.CARD_H - scroll_y - 12.0
        self.scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(pad, scroll_y, w - pad * 2, scroll_h))
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setDrawsBackground_(False)
        self.scroll.setBorderType_(0)

        self.doc_view = _FlippedListContentView.alloc().initWithFrame_(NSMakeRect(0, 0, w - pad * 2, scroll_h))
        self.scroll.setDocumentView_(self.doc_view)
        self.card.addSubview_(self.scroll)

    def _rebuild_rows(self) -> None:
        for sub in list(self.doc_view.subviews()):
            sub.removeFromSuperview()

        query = str(self.search_field.stringValue()).strip().lower()
        live = active_entries(self.jar)
        dates_desc = sorted(live.keys(), reverse=True)

        filtered: list[tuple[str, str]] = []
        for d in dates_desc:
            text = live[d].text
            preview = " ".join(text.splitlines()).strip()
            if query and (query not in d.lower() and query not in preview.lower()):
                continue
            filtered.append((d, preview))

        inner_w = self.CARD_W - 28.0
        if not filtered:
            msg = "검색 결과가 없어요." if query else "아직 작성한 기록이 없어요."
            empty_lbl = NSTextField.labelWithString_(msg)
            empty_lbl.setFrame_(NSMakeRect(0.0, 28.0, inner_w, 22.0))
            empty_lbl.setAlignment_(NSTextAlignmentCenter)
            empty_lbl.setFont_(NSFont.systemFontOfSize_(12.0))
            empty_lbl.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.42, 0.37, 0.30, 0.85))
            self.doc_view.addSubview_(empty_lbl)
            self.doc_view.setFrame_(NSMakeRect(0, 0, inner_w, 80.0))
            return

        row_h = 52.0
        gap = 6.0
        y = 2.0
        for d, preview in filtered:
            card_btn = NSButton.alloc().initWithFrame_(NSMakeRect(0.0, y, inner_w, row_h))
            card_btn.setWantsLayer_(True)
            card_btn.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.72).CGColor()
            )
            card_btn.layer().setCornerRadius_(9.0)
            card_btn.layer().setBorderWidth_(0.5)
            card_btn.layer().setBorderColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(0.60, 0.52, 0.40, 0.25).CGColor()
            )
            card_btn.setBordered_(False)
            card_btn.setTitle_("")
            card_btn.setTarget_(self._delegate)
            card_btn.setAction_("onSelectRow:")
            card_btn.setRepresentedObject_(d)

            d_lbl = NSTextField.labelWithString_(_format_korean_date(d, self.today))
            d_lbl.setFrame_(NSMakeRect(10.0, 6.0, inner_w - 20.0, 16.0))
            d_lbl.setFont_(NSFont.boldSystemFontOfSize_(11.0))
            d_lbl.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.45, 0.34, 0.18, 0.95))
            card_btn.addSubview_(d_lbl)

            short_txt = preview if len(preview) <= 34 else preview[:33] + "…"
            t_lbl = NSTextField.labelWithString_(short_txt)
            t_lbl.setFrame_(NSMakeRect(10.0, 25.0, inner_w - 20.0, 18.0))
            t_lbl.setFont_(NSFont.systemFontOfSize_(12.0))
            t_lbl.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.22, 0.19, 0.16, 0.95))
            card_btn.addSubview_(t_lbl)

            self.doc_view.addSubview_(card_btn)
            y += row_h + gap

        self.doc_view.setFrame_(NSMakeRect(0, 0, inner_w, max(y + 4.0, self.scroll.frame().size.height)))

    def _select_date(self, date_str: str) -> None:
        if self._closed:
            return
        cb = self._on_select_date
        self.close()
        cb(date_str)

    def show(self) -> None:
        NSApp.activateIgnoringOtherApps_(True)
        self.panel.makeKeyAndOrderFront_(None)
        self.panel.makeFirstResponder_(self.search_field)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.panel.orderOut_(None)
        self.panel.close()
        self._on_close()
