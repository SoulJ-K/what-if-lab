"""Main application controller for Day in a Jar.

Coordinates:
- Multi-jar transparent window lifecycle & layout persistence
- Prod vs isolated Dev Test Mode (2 / 10 / 50 / 108 / multi_jar)
- Shared 24fps battery-friendly timer with occlusion/hidden/sleep auto-pause
- Midnight rollover (NSCalendarDayChanged + wake-from-sleep)
- NSStatusBar menu, per-jar right-click context menu, and minimal Edit menu for IME/Cmd+C/V
"""

from __future__ import annotations

import os
import time
from typing import Optional

import objc
from Cocoa import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSAlertStyleWarning,
    NSApp,
    NSApplicationDidChangeScreenParametersNotification,
    NSBundle,
    NSCalendarDayChangedNotification,
    NSEvent,
    NSEventMaskKeyDown,
    NSEventMaskLeftMouseDown,
    NSEventMaskRightMouseDown,
    NSImageLeft,
    NSImageOnly,
    NSMenu,
    NSNotificationCenter,
    NSObject,
    NSScreen,
    NSSquareStatusItemLength,
    NSStatusBar,
    NSTimer,
    NSVariableStatusItemLength,
    NSWindowDidChangeOcclusionStateNotification,
    NSWorkspace,
    NSWorkspaceApplicationKey,
    NSWorkspaceDidActivateApplicationNotification,
    NSWorkspaceScreensDidSleepNotification,
    NSWorkspaceScreensDidWakeNotification,
)

from .assets import SkinAssetBundle, SkinManifest, load_skin
from .firefly_engine import FireflyEngine, delete_entry_atomic, upsert_entry_atomic
from .jar_window import JarWindowController
from .memo_popover import (
    EntryListPanel,
    FireflyDetailPanel,
    GlowSettingsPanel,
    MemoComposePanel,
    StatusPillPanel,
    show_jar_editor_dialog,
)
from .menus import (
    SCALE_PRESETS,
    TEST_PRESETS,
    build_jar_context_menu,
    build_test_mode_submenu,
    rebuild_status_menu,
)
from .models import (
    AppState,
    Jar,
    JarLayout,
    active_entries,
    create_jar,
    get_active_entry,
    today_str,
    utc_now_iso,
)
from .storage import StorageManager, build_test_preset
from .sync import GitHubGistSync, SyncConfig, load_sync_config
from .sync_coordinator import (
    disable_sync,
    handle_gist_created,
    handle_sync_completed,
    open_sync_config_dialog,
    run_sync_in_background,
)
from .system_integration import (
    LAUNCH_AGENT_LABEL,
    LAUNCH_AGENT_PLIST,
    create_status_bar_icon,
    is_login_autostart_enabled,
    set_login_autostart_enabled,
    setup_minimal_edit_menu,
)


ACTIVE_FPS = 24.0
TIMER_TOLERANCE_ACTIVE = 0.012
IDLE_ICON_FPS = 12.0
TIMER_TOLERANCE_IDLE = 0.035
AUTO_SYNC_INTERVAL_SEC = 300.0
AUTO_SYNC_TOLERANCE_SEC = 30.0
FPS = ACTIVE_FPS


class DayInAJarController(NSObject):
    """Owns all windows, menus, storage, animation timer, and macOS lifecycle notifications."""

    def initWithTestPreset_(self, initial_test_preset: Optional[str]):
        self = objc.super(DayInAJarController, self).init()
        if self is None:
            return None

        self._initial_test_preset = initial_test_preset
        self._mode: str = "prod"
        self._active_test_preset: Optional[str] = None
        self.storage: StorageManager = StorageManager(mode="prod")
        self.state: AppState = AppState()

        self._skins: dict[str, SkinManifest] = {}
        self._bundles: dict[str, SkinAssetBundle] = {}
        self.jar_windows: dict[str, JarWindowController] = {}

        self._memo_panel: Optional[MemoComposePanel] = None
        self._detail_panel: Optional[FireflyDetailPanel] = None
        self._list_panel: Optional[EntryListPanel] = None
        self._status_pill: Optional[StatusPillPanel] = None
        self._status_pill_jar_id: Optional[str] = None
        self._glow_panel: Optional[GlowSettingsPanel] = None

        self._timer: Optional[NSTimer] = None
        self._timer_fps: Optional[float] = None
        self._sim_time: float = 0.0
        self._last_tick_mono: float = time.monotonic()
        self._current_today: str = today_str()
        self._screen_asleep: bool = False
        self._positions_dirty_at: Optional[float] = None
        self._always_on_top: bool = False
        self._expanded_jar_id: Optional[str] = None
        self._collapse_after_release_jar_id: Optional[str] = None
        self._outside_global_monitor = None
        self._outside_local_monitor = None

        self._sync_config: SyncConfig = load_sync_config()
        self._sync_client: GitHubGistSync = GitHubGistSync()
        self._sync_in_flight: bool = False
        self._sync_last_error: Optional[str] = None
        self._local_revision: int = 0
        self._sync_poll_timer: Optional[NSTimer] = None

        self.engine = FireflyEngine(on_positions_changed=self._on_engine_positions_changed)

        self._status_icon = None
        self.status_item = None
        self.status_menu = None

        setup_minimal_edit_menu()
        NSApp.setDelegate_(self)
        self._register_notifications()

        if self._initial_test_preset:
            self._enter_test_mode(self._initial_test_preset)
        else:
            self._enter_prod_mode()

        return self

    # ------------------------------------------------------------------
    # Skin & Asset Cache
    # ------------------------------------------------------------------
    def _get_skin(self, skin_id: str) -> tuple[SkinManifest, SkinAssetBundle]:
        if skin_id not in self._skins:
            manifest = load_skin(skin_id)
            self._skins[skin_id] = manifest
            self._bundles[skin_id] = SkinAssetBundle(manifest)
        return (self._skins[skin_id], self._bundles[skin_id])

    # ------------------------------------------------------------------
    # Mode Switching (Prod vs Isolated Dev Test Mode)
    # ------------------------------------------------------------------
    def _close_all_transient_panels(self) -> None:
        if self._memo_panel is not None:
            self._memo_panel.close(saved=False)
            self._memo_panel = None
        if self._detail_panel is not None:
            self._detail_panel.close()
            self._detail_panel = None
        if self._list_panel is not None:
            self._list_panel.close()
            self._list_panel = None
        if self._status_pill is not None:
            self._status_pill.close()
            self._status_pill = None
            self._status_pill_jar_id = None

    def _rebuild_all_windows(self) -> None:
        self._collapse_expanded_jar(instant=True)
        self._close_all_transient_panels()
        for jw in list(self.jar_windows.values()):
            jw.close()
        self.jar_windows.clear()

        for jar in self.state.jars:
            if not jar.is_deleted and jar.status == "active":
                self._create_window_for_jar(jar)

        self._update_status_bar_title()
        self._rebuild_status_menu()
        self._sync_timer_state()

    def _enter_prod_mode(self) -> None:
        self._flush_dirty_positions()
        self._mode = "prod"
        self._active_test_preset = None
        self.storage = StorageManager(mode="prod")
        self.state = self.storage.load(seed_default_if_empty=False)
        # Never launch into a completely invisible app if all active jars were previously hidden
        active_jars = [j for j in self.state.jars if not j.is_deleted and j.status == "active"]
        if active_jars and not any(j.is_visible for j in active_jars):
            active_jars[0].is_visible = True
            self._save_state()
            print(f"🔄 숨겨져 있던 유리병을 자동으로 표시합니다: {active_jars[0].name}", flush=True)
        self.engine = FireflyEngine(on_positions_changed=self._on_engine_positions_changed)
        self._rebuild_all_windows()

    def _enter_test_mode(self, preset_name: str) -> None:
        if self._mode == "prod":
            self._flush_dirty_positions()
        self._mode = "test"
        self._active_test_preset = preset_name
        # Strictly isolated in-memory test storage; never touches prod/
        self.storage = StorageManager(mode="test", in_memory=True)
        manifest, _ = self._get_skin("default")
        self.state = build_test_preset(preset_name, skin=manifest, today=self._current_today)
        self.storage.save(self.state)
        self.engine = FireflyEngine(on_positions_changed=self._on_engine_positions_changed)
        self._rebuild_all_windows()

    # ------------------------------------------------------------------
    # Jar Window Creation & Callbacks
    # ------------------------------------------------------------------
    def _create_window_for_jar(self, jar: Jar) -> JarWindowController:
        manifest, bundle = self._get_skin(jar.skin_id)
        callbacks = {
            "on_cork_click": self._handle_cork_click,
            "on_firefly_click": self._handle_firefly_click,
            "on_body_click": self._handle_body_click,
            "on_drag_finished": self._handle_drag_finished,
            "on_scale_changed": self._handle_scale_changed,
            "build_context_menu": self._build_jar_context_menu,
        }
        jw = JarWindowController(
            jar,
            manifest,
            bundle,
            self.engine,
            callbacks,
            always_on_top=self._always_on_top,
        )
        self.jar_windows[jar.id] = jw
        return jw

    def _save_state(self) -> tuple[bool, Optional[str]]:
        ok, err = self.storage.save(self.state)
        if ok and self._mode == "prod":
            self._local_revision += 1
        return (ok, err)

    def _on_engine_positions_changed(self, jar_id: str) -> None:
        # Debounce quiet wandering saves so disk isn't hit every second
        self._positions_dirty_at = time.monotonic()

    def _flush_dirty_positions(self) -> None:
        if self._positions_dirty_at is not None:
            self._positions_dirty_at = None
            self._save_state()

    def _handle_layout_changed(self, jar_id: str, x: float, y: float, scale: float) -> None:
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        jar.layout.x = round(x, 1)
        jar.layout.y = round(y, 1)
        jar.layout.scale = round(scale, 3)
        self._save_state()

    def _handle_drag_finished(self, jar_id: str, win_x: float, win_y: float, dx: float, dy: float) -> None:
        jw = self.jar_windows.get(jar_id)
        if jw is None:
            return
        rx, ry, sc = jw.handle_drag_finished(win_x, win_y, dx, dy)
        self._handle_layout_changed(jar_id, rx, ry, sc)

    def _handle_scale_changed(self, jar_id: str, new_scale: float) -> None:
        jw = self.jar_windows.get(jar_id)
        if jw is None:
            return
        if self._expanded_jar_id == jar_id:
            self._remove_expand_monitors()
            self._expanded_jar_id = None
        nx, ny, sc = jw.apply_scale(new_scale)
        self._handle_layout_changed(jar_id, nx, ny, sc)
        self._sync_timer_state()

    # ------------------------------------------------------------------
    # Smooth Click-to-Expand & Click-Outside / Esc Collapse
    # ------------------------------------------------------------------
    def _point_in_window(self, pt, win) -> bool:
        if win is None:
            return False
        wf = win.frame()
        return (
            wf.origin.x <= pt.x <= wf.origin.x + wf.size.width
            and wf.origin.y <= pt.y <= wf.origin.y + wf.size.height
        )

    def _install_expand_monitors(self) -> None:
        if self._outside_global_monitor is not None or self._outside_local_monitor is not None:
            return
        mouse_mask = NSEventMaskLeftMouseDown | NSEventMaskRightMouseDown

        def _on_global_mouse(event):
            self._check_outside_click_collapse()

        def _on_local_event(event):
            # Esc (keyCode 53) collapses expanded jar when no text panel is open
            if event.type() == 10 and event.keyCode() == 53:  # NSKeyDown
                if self._memo_panel is None and self._detail_panel is None and self._list_panel is None:
                    self._collapse_expanded_jar(instant=False)
                    return None
                return event
            if event.type() in (1, 3):  # LeftMouseDown / RightMouseDown
                self._check_outside_click_collapse()
            return event

        self._outside_global_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            mouse_mask, _on_global_mouse
        )
        self._outside_local_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            mouse_mask | NSEventMaskKeyDown, _on_local_event
        )

    def _remove_expand_monitors(self) -> None:
        if self._outside_global_monitor is not None:
            NSEvent.removeMonitor_(self._outside_global_monitor)
            self._outside_global_monitor = None
        if self._outside_local_monitor is not None:
            NSEvent.removeMonitor_(self._outside_local_monitor)
            self._outside_local_monitor = None

    def _check_outside_click_collapse(self) -> None:
        if self._expanded_jar_id is None:
            return
        # Never collapse while user is typing/reading/adjusting in a panel OR while fireflies are releasing
        if (
            self._memo_panel is not None
            or self._detail_panel is not None
            or self._list_panel is not None
            or self._glow_panel is not None
            or self.engine.is_releasing(self._expanded_jar_id)
        ):
            return
        jw = self.jar_windows.get(self._expanded_jar_id)
        if jw is None:
            self._remove_expand_monitors()
            self._expanded_jar_id = None
            self._sync_timer_state()
            return
        ms = NSEvent.mouseLocation()
        if self._point_in_window(ms, jw.window):
            return
        if self._status_pill is not None and self._point_in_window(ms, self._status_pill.panel):
            return
        self._collapse_expanded_jar(instant=False)

    def _expand_jar(self, jar_id: str, instant: bool = False) -> bool:
        jw = self.jar_windows.get(jar_id)
        if jw is None:
            return False
        if self._expanded_jar_id is not None and self._expanded_jar_id != jar_id:
            self._collapse_expanded_jar(instant=False)
        jw.expand(instant=instant)
        self._expanded_jar_id = jar_id
        self._install_expand_monitors()
        self._sync_timer_state()
        return True

    def _collapse_expanded_jar(self, instant: bool = False) -> None:
        if self._status_pill is not None:
            self._status_pill.close()
            self._status_pill = None
            self._status_pill_jar_id = None
        if self._expanded_jar_id is not None:
            jw = self.jar_windows.get(self._expanded_jar_id)
            if jw is not None:
                jw.collapse(instant=instant)
            self._expanded_jar_id = None
        self._remove_expand_monitors()
        self._sync_timer_state()

    # ------------------------------------------------------------------
    # Cork Click -> Firefly Release & Return (poetic animation, zero zoom jump)
    # ------------------------------------------------------------------
    def _handle_cork_click(self, jar_id: str) -> None:
        # Ignore duplicate cork clicks while this jar is already releasing
        if self.engine.is_releasing(jar_id):
            return
        jar = self.state.get_jar(jar_id)
        jw = self.jar_windows.get(jar_id)
        if jar is None or jw is None:
            return

        self._close_all_transient_panels()
        roam_bounds = jw.begin_release_canvas(len(active_entries(jar)))
        started = self.engine.start_release(
            jar=jar,
            mouth_point=jw.manifest.mouth_entry_point,
            sim_time=self._sim_time,
            roam_bounds=roam_bounds,
        )
        if not started:
            jw.end_release_canvas()
        self._sync_timer_state()

    # ------------------------------------------------------------------
    # Memo Compose (B1 + C1) — opened from Menu Bar or Right-Click Menu
    # ------------------------------------------------------------------
    def _open_memo_compose(self, jar_id: str) -> None:
        self._close_all_transient_panels()
        jar = self.state.get_jar(jar_id)
        jw = self.jar_windows.get(jar_id)
        if jar is None or jw is None:
            return

        if self.engine.is_releasing(jar_id) or jw.is_release_canvas_active():
            self.engine.cancel_release(jar_id)
            jw.end_release_canvas()

        if jw.can_click_expand():
            self._expand_jar(jar_id, instant=False)

        manifest = jw.manifest
        locked_today = today_str()
        self._current_today = locked_today

        # B1 step 1: lift cork smoothly
        jw.view.setCorkOpen_(True)

        anchor = jw.screen_point_for_norm(*manifest.mouth_entry_point)

        def _on_submit(target_date: str, text: str) -> tuple[bool, Optional[str]]:
            ok, err, is_new = upsert_entry_atomic(
                storage=self.storage,
                state=self.state,
                jar_id=jar.id,
                target_date=target_date,
                text=text,
                polygon=manifest.interior_polygon,
                moss_top_y=manifest.moss_top_y,
                engine=self.engine,
                mouth_point=manifest.mouth_entry_point,
                today=locked_today,
                reposition_existing=True,
            )
            if not ok:
                return (False, err)

            if self._mode == "prod":
                self._local_revision += 1
            if is_new:
                # B1 step 2: condense memo into glowing orb -> fly into jar -> close cork
                jw.view.triggerCondenseAnimation()
            else:
                jw.view.setCorkOpen_(False)
            self._rebuild_status_menu()
            self._trigger_background_sync_if_enabled()
            return (True, None)

        def _on_close(saved: bool) -> None:
            self._memo_panel = None
            if not saved:
                jw.view.setCorkOpen_(False)

        self._memo_panel = MemoComposePanel(
            jar=jar,
            locked_today=locked_today,
            anchor_screen_pt=anchor,
            on_submit=_on_submit,
            on_close=_on_close,
        )
        self._memo_panel.show()

    # ------------------------------------------------------------------
    # Firefly Click -> Expand (if tiny) or View/Edit/Delete + < 이전 / 다음 >
    # ------------------------------------------------------------------
    def _handle_firefly_click(self, jar_id: str, date_str: str) -> None:
        jar = self.state.get_jar(jar_id)
        jw = self.jar_windows.get(jar_id)
        entry = get_active_entry(jar, date_str) if jar is not None else None
        if jar is None or jw is None or entry is None:
            return

        if jw.can_click_expand():
            self._handle_body_click(jar_id)
            return

        self._close_all_transient_panels()

        u, v = self.engine.get_live_position(jar.id, entry)
        anchor = jw.screen_point_for_norm(u, v)

        def _on_save(d_str: str, text: str) -> tuple[bool, Optional[str]]:
            ok, err, _ = upsert_entry_atomic(
                storage=self.storage,
                state=self.state,
                jar_id=jar.id,
                target_date=d_str,
                text=text,
                polygon=jw.manifest.interior_polygon,
                moss_top_y=jw.manifest.moss_top_y,
                engine=self.engine,
                mouth_point=jw.manifest.mouth_entry_point,
                today=self._current_today,
                reposition_existing=False,
            )
            if ok:
                if self._mode == "prod":
                    self._local_revision += 1
                self._trigger_background_sync_if_enabled()
            return (ok, err)

        def _on_delete(d_str: str) -> tuple[bool, Optional[str]]:
            ok, err = delete_entry_atomic(self.storage, self.state, jar.id, d_str, engine=self.engine)
            if ok:
                if self._mode == "prod":
                    self._local_revision += 1
                self._rebuild_status_menu()
                self._trigger_background_sync_if_enabled()
            return (ok, err)

        def _on_close() -> None:
            self._detail_panel = None

        self._detail_panel = FireflyDetailPanel(
            jar=jar,
            date_str=date_str,
            today=self._current_today,
            anchor_screen_pt=anchor,
            on_save=_on_save,
            on_delete=_on_delete,
            on_close=_on_close,
        )
        self._detail_panel.show()

    # ------------------------------------------------------------------
    # Jar Body Click -> Smooth Expand (if tiny) + Transient Status Pill
    # ------------------------------------------------------------------
    def _handle_body_click(self, jar_id: str) -> None:
        jar = self.state.get_jar(jar_id)
        jw = self.jar_windows.get(jar_id)
        if jar is None or jw is None:
            return

        if jw.can_click_expand():
            self._close_all_transient_panels()
            self._expand_jar(jar_id, instant=False)
        else:
            was_same = self._status_pill is not None and self._status_pill_jar_id == jar_id
            self._close_all_transient_panels()
            if was_same:
                return

        anchor = jw.screen_point_for_norm(*jw.manifest.status_anchor)

        def _on_close() -> None:
            self._status_pill = None
            self._status_pill_jar_id = None

        self._status_pill_jar_id = jar_id
        self._status_pill = StatusPillPanel(jar, anchor, _on_close)
        self._status_pill.show()

    # ------------------------------------------------------------------
    # Per-Jar Right-Click Context Menu
    # ------------------------------------------------------------------
    def _build_jar_context_menu(self, jar_id: str) -> Optional[NSMenu]:
        return build_jar_context_menu(self, jar_id)

    def _build_test_mode_submenu(self) -> NSMenu:
        return build_test_mode_submenu(self)

    # ------------------------------------------------------------------
    # Menu Bar (NSStatusBar)
    # ------------------------------------------------------------------
    def _should_show_menubar_icon(self) -> bool:
        return bool(getattr(self.state, "show_menubar_icon", True))

    def _setup_status_bar(self) -> None:
        if self.status_item is not None:
            return
        self._status_icon = create_status_bar_icon()
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSSquareStatusItemLength)
        # Unique autosaveName prevents collision with other Python apps (e.g. ocean_app.py -> Item-0)
        self.status_item.setAutosaveName_("com.whatiflab.dayinajar.statusitem")
        self.status_item.setVisible_(self._should_show_menubar_icon())
        self.status_menu = NSMenu.alloc().init()
        self.status_item.setMenu_(self.status_menu)
        self._update_status_bar_title()
        self._rebuild_status_menu()

    def _update_status_bar_title(self) -> None:
        if self.status_item is None:
            return
        btn = self.status_item.button()
        if btn is not None:
            btn.setImage_(self._status_icon)
            if self._mode == "test":
                self.status_item.setLength_(NSVariableStatusItemLength)
                btn.setImagePosition_(NSImageLeft)
                btn.setTitle_(" TEST")
            else:
                self.status_item.setLength_(NSSquareStatusItemLength)
                btn.setImagePosition_(NSImageOnly)
                btn.setTitle_("")
            btn.setToolTip_("하루유리병 (Day in a Jar)")
        self.status_item.setVisible_(self._should_show_menubar_icon())

    def applicationDidFinishLaunching_(self, notification):
        # Create NSStatusItem after NSApp.run() connects to WindowServer (reliable on macOS 27)
        self._setup_status_bar()
        if self.status_item is not None:
            self.status_item.setVisible_(self._should_show_menubar_icon())
            btn = self.status_item.button()
            bf = btn.frame() if btn is not None else None
            wf = btn.window().frame() if (btn is not None and btn.window() is not None) else None
            bundle_id = NSBundle.mainBundle().bundleIdentifier()
            print(
                f"📌 status_item: bundleId={bundle_id} isVisible={bool(self.status_item.isVisible())} "
                f"length={self.status_item.length()} "
                f"btn_frame={(int(bf.size.width), int(bf.size.height)) if bf else None} "
                f"win_frame={(int(wf.origin.x), int(wf.origin.y), int(wf.size.width), int(wf.size.height)) if wf else None}",
                flush=True,
            )

        diag = []
        for jw in self.jar_windows.values():
            if jw.jar.is_visible and jw.jar.status == "active":
                jw.show()
            f = jw.window.frame()
            diag.append(
                f"{jw.jar.name}: jar_is_visible={jw.jar.is_visible} win_is_visible={bool(jw.window.isVisible())} "
                f"level={jw.window.level()} "
                f"frame=({int(f.origin.x)},{int(f.origin.y)},{int(f.size.width)}x{int(f.size.height)}) "
                f"assets={set(jw.bundle.loaded_layers())}"
            )
        print(f"🪟 applicationDidFinishLaunching: {'; '.join(diag)}", flush=True)

        # Schedule a 1s post-layout diagnostic & visibility re-assertion for NSStatusItem
        self._post_launch_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0, self, "onPostLaunchCheck:", None, False
        )
        # Periodic background sync check (every 5 minutes, generous tolerance for battery)
        self._start_auto_sync_timer()
        # Notify user calmly if a corrupt store.json was archived and recovered on launch
        if self._mode == "prod" and self.storage.last_recovery_notice:
            notice = self.storage.last_recovery_notice
            self.storage.last_recovery_notice = None
            print(f"⚠️ {notice}", flush=True)
            NSApp.activateIgnoringOtherApps_(True)
            alert = NSAlert.alloc().init()
            alert.setAlertStyle_(NSAlertStyleWarning)
            alert.setMessageText_("저장 파일을 안전하게 복구했습니다")
            alert.setInformativeText_(notice)
            alert.addButtonWithTitle_("확인")
            alert.runModal()
        if self._mode == "prod" and self.storage.last_skipped_notice:
            skip_notice = self.storage.last_skipped_notice
            self.storage.last_skipped_notice = None
            print(f"⚠️ {skip_notice}", flush=True)
            NSApp.activateIgnoringOtherApps_(True)
            alert = NSAlert.alloc().init()
            alert.setAlertStyle_(NSAlertStyleWarning)
            alert.setMessageText_("일부 항목을 따로 보관했습니다")
            alert.setInformativeText_(skip_notice)
            alert.addButtonWithTitle_("확인")
            alert.runModal()
        # Prompt for first jar name & period when starting on a brand-new empty store
        if self._mode == "prod" and self.storage.needs_first_jar_setup and not self.state.jars:
            self.storage.needs_first_jar_setup = False
            NSApp.activateIgnoringOtherApps_(True)
            res = show_jar_editor_dialog(
                title="✨ 첫 유리병 만들기",
                initial_name="",
                initial_start=today_str(),
                initial_end=None,
                initial_tone="clear",
                default_start=today_str(),
            )
            if res is not None:
                first_jar = create_jar(
                    name=res["name"],
                    start_date=res["start_date"],
                    end_date=res["end_date"],
                    glass_tone=res["glass_tone"],
                    layout=JarLayout(x=120.0, y=140.0, scale=1.0, display_id="main"),
                )
                self.state.jars.append(first_jar)
                self._create_window_for_jar(first_jar)
                self._save_state()
                self._rebuild_status_menu()
                self._sync_timer_state()
        # Automatically pull latest iPhone entries on app launch
        self._trigger_background_sync_if_enabled()

    def onPostLaunchCheck_(self, timer):
        self._post_launch_timer = None
        if self.status_item is not None:
            self.status_item.setVisible_(self._should_show_menubar_icon())
            btn = self.status_item.button()
            wf = btn.window().frame() if (btn is not None and btn.window() is not None) else None
            print(
                f"📌 status_item (after 1s): isVisible={bool(self.status_item.isVisible())} "
                f"win_frame={(int(wf.origin.x), int(wf.origin.y), int(wf.size.width), int(wf.size.height)) if wf else None}",
                flush=True,
            )

    def _rebuild_status_menu(self) -> None:
        rebuild_status_menu(self)

    # ------------------------------------------------------------------
    # Menu & Context Actions (ObjC selectors)
    # ------------------------------------------------------------------
    def _open_entry_list(self, jar_id: str) -> None:
        self._close_all_transient_panels()
        jar = self.state.get_jar(jar_id)
        jw = self.jar_windows.get(jar_id)
        if jar is None or jw is None:
            return
        anchor = jw.screen_point_for_norm(0.5, 0.5)

        def _on_select(date_str: str) -> None:
            if jw.can_click_expand():
                self._expand_jar(jar.id, instant=True)
            self._handle_firefly_click(jar.id, date_str)

        def _on_close() -> None:
            self._list_panel = None

        self._list_panel = EntryListPanel(
            jar=jar,
            anchor_screen_pt=anchor,
            on_select_date=_on_select,
            on_close=_on_close,
        )
        self._list_panel.show()

    def ctxOpenEntryList_(self, sender):
        self._open_entry_list(str(sender.representedObject()))

    def ctxOpenMemo_(self, sender):
        self._open_memo_compose(str(sender.representedObject()))

    def ctxReleaseFireflies_(self, sender):
        self._handle_cork_click(str(sender.representedObject()))

    def ctxSetGlassTone_(self, sender):
        jar_id, tone_val = sender.representedObject()
        jar = self.state.get_jar(str(jar_id))
        if jar is None:
            return
        jar.glass_tone = str(tone_val)
        jar.updated_at = utc_now_iso()
        jw = self.jar_windows.get(jar.id)
        if jw is not None:
            jw.view.invalidateStaticCache()
            jw.view.setNeedsDisplay_(True)
        self._save_state()
        self._trigger_background_sync_if_enabled()

    def ctxSetScale_(self, sender):
        jar_id, scale_val = sender.representedObject()
        self._handle_scale_changed(str(jar_id), float(scale_val))

    def ctxEditJar_(self, sender):
        jar_id = str(sender.representedObject())
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        res = show_jar_editor_dialog(
            title="유리병 정보 수정",
            initial_name=jar.name,
            initial_start=jar.start_date,
            initial_end=jar.end_date,
            initial_tone=jar.glass_tone,
            default_start=jar.start_date,
        )
        if res is None:
            return
        # Never delete existing entries when editing name/period!
        jar.name = res["name"]
        jar.start_date = res["start_date"]
        jar.end_date = res["end_date"]
        jar.glass_tone = res["glass_tone"]
        jar.updated_at = utc_now_iso()
        jw = self.jar_windows.get(jar.id)
        if jw is not None:
            jw.view.invalidateStaticCache()
            jw.view.setNeedsDisplay_(True)
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()

    def ctxHideJar_(self, sender):
        jar_id = str(sender.representedObject())
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        jar.is_visible = False
        jw = self.jar_windows.get(jar.id)
        if jw is not None:
            jw.hide()
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()
        self._sync_timer_state()

    def ctxArchiveJar_(self, sender):
        jar_id = str(sender.representedObject())
        self.performSelector_withObject_afterDelay_("deferredArchiveJar:", jar_id, 0.01)

    def deferredArchiveJar_(self, jar_id):
        jar_id = str(jar_id)
        if self._expanded_jar_id == jar_id:
            self._collapse_expanded_jar(instant=True)
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        now_iso = utc_now_iso()
        jar.status = "archived"
        jar.is_visible = False
        jar.archived_at = now_iso
        jar.updated_at = now_iso
        jw = self.jar_windows.pop(jar.id, None)
        if jw is not None:
            jw.close()
        self.engine.clear_jar(jar.id)
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()
        self._sync_timer_state()

    def ctxRestoreJar_(self, sender):
        jar_id = str(sender.representedObject())
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        jar.status = "active"
        jar.is_visible = True
        jar.archived_at = None
        jar.updated_at = utc_now_iso()
        if jar.id not in self.jar_windows:
            self._create_window_for_jar(jar)
        else:
            self.jar_windows[jar.id].show()
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()
        self._sync_timer_state()

    def ctxDeleteJar_(self, sender):
        jar_id = str(sender.representedObject())
        self.performSelector_withObject_afterDelay_("deferredDeleteJar:", jar_id, 0.01)

    def deferredDeleteJar_(self, jar_id):
        jar_id = str(jar_id)
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        NSApp.activateIgnoringOtherApps_(True)
        alert = NSAlert.alloc().init()
        alert.setAlertStyle_(NSAlertStyleWarning)
        alert.setMessageText_(f"'{jar.name}' 병을 영구 삭제할까요?")
        alert.setInformativeText_(f"이 병에 담긴 {len(active_entries(jar))}개의 반딧불이 기록이 모두 삭제되며 되돌릴 수 없습니다.")
        alert.addButtonWithTitle_("영구 삭제")
        alert.addButtonWithTitle_("취소")
        if alert.runModal() != NSAlertFirstButtonReturn:
            return

        if self._expanded_jar_id == jar.id:
            self._collapse_expanded_jar(instant=True)
        now_iso = utc_now_iso()
        jar.deleted_at = now_iso
        jar.updated_at = now_iso
        jar.is_visible = False
        jw = self.jar_windows.pop(jar.id, None)
        if jw is not None:
            jw.close()
        self.engine.clear_jar(jar.id)
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()
        self._sync_timer_state()

    def menuToggleJarVisible_(self, sender):
        jar_id = str(sender.representedObject())
        jar = self.state.get_jar(jar_id)
        if jar is None:
            return
        jar.is_visible = not jar.is_visible
        jw = self.jar_windows.get(jar.id)
        if jar.is_visible:
            if jw is None:
                self._create_window_for_jar(jar)
            else:
                jw.show()
        elif jw is not None:
            jw.hide()
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()
        self._sync_timer_state()

    def menuNewJar_(self, sender):
        res = show_jar_editor_dialog(
            title="새 유리병 만들기",
            default_start=today_str(),
        )
        if res is None:
            return
        # Offset new jar cleanly so it doesn't sit directly on top of existing jars
        offset = (len(self.jar_windows) % 5) * 42.0
        sc = NSScreen.mainScreen()
        vf = sc.visibleFrame() if sc else None
        base_x = (vf.origin.x + vf.size.width - 320.0 - offset) if vf else (160.0 + offset)
        base_y = (vf.origin.y + 120.0 + offset) if vf else (120.0 + offset)

        new_jar = create_jar(
            name=res["name"],
            start_date=res["start_date"],
            end_date=res["end_date"],
            glass_tone=res["glass_tone"],
            layout=JarLayout(x=base_x, y=base_y, scale=1.0),
        )
        self.state.jars.append(new_jar)
        self._create_window_for_jar(new_jar)
        self._save_state()
        self._rebuild_status_menu()
        self._trigger_background_sync_if_enabled()
        self._sync_timer_state()

    def menuToggleAlwaysOnTop_(self, sender):
        self._always_on_top = not self._always_on_top
        for jw in self.jar_windows.values():
            jw.set_always_on_top(self._always_on_top)
        self._rebuild_status_menu()

    def menuToggleLoginAutostart_(self, sender):
        want_enable = not is_login_autostart_enabled()
        ok, err = set_login_autostart_enabled(want_enable)
        if not ok:
            print(f"⚠️ 로그인 자동 실행 설정 실패: {err}", flush=True)
        self._rebuild_status_menu()

    # ------------------------------------------------------------------
    # Optional Private GitHub Gist Sync (iPhone <-> Mac)
    # ------------------------------------------------------------------
    def _trigger_background_sync_if_enabled(self) -> None:
        if self._mode != "prod":
            return
        if not self._sync_config.is_configured() or self._sync_in_flight:
            return
        self._run_sync_in_background(manual=False)

    def _start_auto_sync_timer(self) -> None:
        if self._sync_poll_timer is not None:
            return
        t = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            AUTO_SYNC_INTERVAL_SEC, self, "onAutoSyncTimer:", None, True
        )
        t.setTolerance_(AUTO_SYNC_TOLERANCE_SEC)
        self._sync_poll_timer = t

    def onAutoSyncTimer_(self, timer):
        if self._screen_asleep:
            return
        self._trigger_background_sync_if_enabled()

    def _run_sync_in_background(self, manual: bool = False) -> None:
        run_sync_in_background(self, manual=manual)

    def onSyncCompleted_(self, payload):
        handle_sync_completed(self, payload)

    def menuSyncNow_(self, sender):
        run_sync_in_background(self, manual=True)

    def menuConfigureSync_(self, sender):
        open_sync_config_dialog(self)

    def onCreateGistCompleted_(self, payload):
        handle_gist_created(self, payload)

    def menuDisableSync_(self, sender):
        disable_sync(self)

    def menuOpenGlowSettings_(self, sender):
        if self._glow_panel is not None:
            self._glow_panel.close()
            self._glow_panel = None
            return

        changed = False

        def _on_change() -> None:
            nonlocal changed
            changed = True
            self._save_state()

        def _on_close() -> None:
            self._glow_panel = None
            if changed:
                self._trigger_background_sync_if_enabled()

        self._glow_panel = GlowSettingsPanel(self.state.firefly_config, _on_change, _on_close)
        self._glow_panel.show()

    def menuSelectTestPreset_(self, sender):
        preset = str(sender.representedObject())
        # Defer to next runloop turn so NSMenu.popUpContextMenu_ unwinds safely before closing windows
        self.performSelector_withObject_afterDelay_("deferredSelectTestPreset:", preset, 0.01)

    def deferredSelectTestPreset_(self, preset):
        self._enter_test_mode(str(preset))

    def menuReturnToProd_(self, sender):
        self.performSelector_withObject_afterDelay_("deferredReturnToProd:", None, 0.01)

    def deferredReturnToProd_(self, _arg):
        self._enter_prod_mode()

    def menuToggleMenubarIcon_(self, sender):
        self.state.show_menubar_icon = not self.state.show_menubar_icon
        if self.status_item is not None:
            self.status_item.setVisible_(self._should_show_menubar_icon())
        self._save_state()
        self._rebuild_status_menu()
        if not self.state.show_menubar_icon:
            alert = NSAlert.alloc().init()
            alert.setMessageText_("상단 메뉴바 아이콘을 숨겼습니다")
            alert.setInformativeText_(
                "유리병은 바탕화면에 그대로 남아 있습니다.\n"
                "다시 메뉴바에 표시하려면 유리병을 우클릭 → '📌 상단 메뉴바 아이콘 표시'를 눌러 주세요."
            )
            alert.addButtonWithTitle_("확인")
            alert.runModal()

    def applicationWillTerminate_(self, notification):
        self._flush_dirty_positions()

    def menuQuit_(self, sender):
        self._flush_dirty_positions()
        NSApp.terminate_(None)

    # ------------------------------------------------------------------
    # Timer, Occlusion, Sleep/Wake, Display Changes, Midnight Rollover
    # ------------------------------------------------------------------
    def _has_active_visible_window(self) -> bool:
        if self._screen_asleep:
            return False
        for jw in self.jar_windows.values():
            if not jw.jar.is_visible or jw.jar.status != "active":
                continue
            if not jw.window.isVisible():
                continue
            if int(jw.window.occlusionState()) == 0:
                continue
            return True
        return False

    def _desired_fps(self) -> float:
        """Use 24fps when any visible jar is expanded/animating/releasing, else 12fps idle icon."""
        for jw in self.jar_windows.values():
            if not jw.jar.is_visible or jw.jar.status != "active":
                continue
            if (
                jw.is_expanded
                or jw.is_animating_scale()
                or self.engine.is_releasing(jw.jar.id)
                or jw.view.isAnimatingCorkOrCondense()
            ):
                return ACTIVE_FPS
        return IDLE_ICON_FPS

    def _sync_timer_state(self) -> None:
        should_run = self._has_active_visible_window()
        if not should_run:
            if self._timer is not None:
                self._timer.invalidate()
                self._timer = None
                self._timer_fps = None
            return

        target_fps = self._desired_fps()
        if self._timer is not None and self._timer_fps == target_fps:
            return

        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None

        self._last_tick_mono = time.monotonic()
        self._timer_fps = target_fps
        self._timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0 / target_fps, self, "tick:", None, True
        )
        tol = TIMER_TOLERANCE_ACTIVE if target_fps >= ACTIVE_FPS else TIMER_TOLERANCE_IDLE
        self._timer.setTolerance_(tol)

    def _check_midnight_rollover(self) -> None:
        now_day = today_str()
        if now_day != self._current_today:
            old_day = self._current_today
            self._current_today = now_day
            for jar in self.state.jars:
                if jar.status == "active":
                    self.engine.trigger_midnight_rollover(jar.id, old_day, now_day)
            if self._mode == "prod":
                self.storage.ensure_daily_backup(date_str=now_day)

    def tick_(self, timer):
        now_mono = time.monotonic()
        dt = min(0.1, max(0.001, now_mono - self._last_tick_mono))
        self._last_tick_mono = now_mono
        self._sim_time += dt

        self._check_midnight_rollover()

        # Debounced persistence for organic wandering positions
        if self._positions_dirty_at is not None and (now_mono - self._positions_dirty_at) >= 3.0:
            self._flush_dirty_positions()

        for jw in list(self.jar_windows.values()):
            if not jw.jar.is_visible or jw.jar.status != "active":
                continue
            if not jw.window.isVisible() or int(jw.window.occlusionState()) == 0:
                continue
            jw.step_scale_animation(dt)
            jw.view.stepFrame(dt, self._sim_time, self._current_today, self.state.firefly_config)
            if jw.is_release_canvas_active() and not self.engine.is_releasing(jw.jar.id):
                jw.end_release_canvas()
                if self._collapse_after_release_jar_id == jw.jar.id:
                    self._collapse_after_release_jar_id = None
                    if self._expanded_jar_id == jw.jar.id:
                        self._collapse_expanded_jar(instant=False)

        # Dynamically step down to 12fps once animations finish
        if self._timer is not None and self._timer_fps != self._desired_fps():
            self._sync_timer_state()

    def _register_notifications(self) -> None:
        nc = NSNotificationCenter.defaultCenter()
        nc.addObserver_selector_name_object_(
            self, "onCalendarDayChanged:", NSCalendarDayChangedNotification, None
        )
        nc.addObserver_selector_name_object_(
            self, "onScreenParamsChanged:", NSApplicationDidChangeScreenParametersNotification, None
        )
        nc.addObserver_selector_name_object_(
            self, "onWindowOcclusionChanged:", NSWindowDidChangeOcclusionStateNotification, None
        )

        ws_nc = NSWorkspace.sharedWorkspace().notificationCenter()
        ws_nc.addObserver_selector_name_object_(
            self, "onScreensDidSleep:", NSWorkspaceScreensDidSleepNotification, None
        )
        ws_nc.addObserver_selector_name_object_(
            self, "onScreensDidWake:", NSWorkspaceScreensDidWakeNotification, None
        )
        ws_nc.addObserver_selector_name_object_(
            self, "onWorkspaceAppActivated:", NSWorkspaceDidActivateApplicationNotification, None
        )

    def onWorkspaceAppActivated_(self, notification):
        if self._always_on_top:
            return
        user_info = notification.userInfo() if notification is not None else None
        activated_app = user_info.get(NSWorkspaceApplicationKey) if user_info else None
        if activated_app is not None and int(activated_app.processIdentifier()) == os.getpid():
            return

        # Another app became active: close transient panels and never stay floating above it
        self._close_all_transient_panels()
        if self._expanded_jar_id is not None:
            exp_id = self._expanded_jar_id
            jw = self.jar_windows.get(exp_id)
            if self.engine.is_releasing(exp_id) and jw is not None:
                jw.demote_to_desktop_level()
                self._collapse_after_release_jar_id = exp_id
            else:
                self._collapse_expanded_jar(instant=False)

    def onCalendarDayChanged_(self, notification):
        self._check_midnight_rollover()

    def onScreenParamsChanged_(self, notification):
        for jw in self.jar_windows.values():
            jw.clamp_to_screens()
        self._save_state()

    def onWindowOcclusionChanged_(self, notification):
        self._sync_timer_state()

    def onScreensDidSleep_(self, notification):
        self._screen_asleep = True
        self._flush_dirty_positions()
        self._sync_timer_state()

    def onScreensDidWake_(self, notification):
        self._screen_asleep = False
        self._check_midnight_rollover()
        self._sync_timer_state()
        self._trigger_background_sync_if_enabled()
