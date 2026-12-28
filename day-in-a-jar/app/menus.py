"""Menu builders for the Day in a Jar macOS status bar and per-jar right-click menu."""

from __future__ import annotations

from typing import Optional

from Cocoa import NSMenu, NSMenuItem

from .models import status_label
from .system_integration import is_login_autostart_enabled

SCALE_PRESETS = [
    ("작게 (80%)", 0.80),
    ("데스크탑 아이콘 크기 (기본 · 100%)", 1.00),
    ("중간 (180%)", 1.80),
    ("감상용 크게 (440%)", 4.40),
]
TEST_PRESETS = [
    ("2마리 보기", "2"),
    ("10마리 보기", "10"),
    ("50마리 보기", "50"),
    ("108마리 보기 (만병)", "108"),
    ("여러 병 동시에 보기 (3개)", "multi_jar"),
]


def build_test_mode_submenu(controller) -> NSMenu:
    """Build the isolated Developer Test Mode submenu."""
    test_menu = NSMenu.alloc().init()
    if controller._mode == "test":
        back_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "↩️ 실제 데이터로 돌아가기", "menuReturnToProd:", ""
        )
        back_item.setTarget_(controller)
        test_menu.addItem_(back_item)
        test_menu.addItem_(NSMenuItem.separatorItem())

    for label, preset_key in TEST_PRESETS:
        pi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label, "menuSelectTestPreset:", "")
        pi.setTarget_(controller)
        pi.setRepresentedObject_(preset_key)
        pi.setState_(1 if (controller._mode == "test" and controller._active_test_preset == preset_key) else 0)
        test_menu.addItem_(pi)
    return test_menu


def build_jar_context_menu(controller, jar_id: str) -> Optional[NSMenu]:
    """Build the compact per-jar right-click context menu."""
    jar = controller.state.get_jar(jar_id)
    if jar is None:
        return None

    menu = NSMenu.alloc().init()
    hdr = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(status_label(jar), None, "")
    hdr.setEnabled_(False)
    menu.addItem_(hdr)
    menu.addItem_(NSMenuItem.separatorItem())

    # Top 4 quick actions
    item_memo = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("✍️ 메모 쓰기...", "ctxOpenMemo:", "")
    item_memo.setTarget_(controller)
    item_memo.setRepresentedObject_(jar.id)
    menu.addItem_(item_memo)

    item_list = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("📖 기록 목록 보기...", "ctxOpenEntryList:", "")
    item_list.setTarget_(controller)
    item_list.setRepresentedObject_(jar.id)
    menu.addItem_(item_list)

    new_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("➕ 새 유리병 만들기...", "menuNewJar:", "")
    new_item.setTarget_(controller)
    menu.addItem_(new_item)

    item_release = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "✨ 코르크 열기 (반딧불이 날리기)", "ctxReleaseFireflies:", ""
    )
    item_release.setTarget_(controller)
    item_release.setRepresentedObject_(jar.id)
    menu.addItem_(item_release)

    menu.addItem_(NSMenuItem.separatorItem())

    # Submenu 1: 이 병 설정
    jar_cfg_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("🫙 이 병 설정", None, "")
    jar_cfg_menu = NSMenu.alloc().init()

    tone_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("유리 톤", None, "")
    tone_menu = NSMenu.alloc().init()
    for label, tone_val in [("투명 유리 (Clear)", "clear"), ("은은한 스모크 (Smoked)", "smoked")]:
        ti = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label, "ctxSetGlassTone:", "")
        ti.setTarget_(controller)
        ti.setRepresentedObject_((jar.id, tone_val))
        ti.setState_(1 if jar.glass_tone == tone_val else 0)
        tone_menu.addItem_(ti)
    tone_item.setSubmenu_(tone_menu)
    jar_cfg_menu.addItem_(tone_item)

    size_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("크기 조절", None, "")
    size_menu = NSMenu.alloc().init()
    for label, sc in SCALE_PRESETS:
        si = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label, "ctxSetScale:", "")
        si.setTarget_(controller)
        si.setRepresentedObject_((jar.id, sc))
        si.setState_(1 if abs(jar.layout.scale - sc) < 0.04 else 0)
        size_menu.addItem_(si)
    size_item.setSubmenu_(size_menu)
    jar_cfg_menu.addItem_(size_item)

    item_edit = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("✏️ 병 이름 · 기간 수정...", "ctxEditJar:", "")
    item_edit.setTarget_(controller)
    item_edit.setRepresentedObject_(jar.id)
    jar_cfg_menu.addItem_(item_edit)

    item_hide = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("👁️ 이 병 숨기기", "ctxHideJar:", "")
    item_hide.setTarget_(controller)
    item_hide.setRepresentedObject_(jar.id)
    jar_cfg_menu.addItem_(item_hide)

    item_archive = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("📦 병 보관하기", "ctxArchiveJar:", "")
    item_archive.setTarget_(controller)
    item_archive.setRepresentedObject_(jar.id)
    jar_cfg_menu.addItem_(item_archive)

    jar_cfg_menu.addItem_(NSMenuItem.separatorItem())

    item_del = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("🗑️ 병 영구 삭제...", "ctxDeleteJar:", "")
    item_del.setTarget_(controller)
    item_del.setRepresentedObject_(jar.id)
    jar_cfg_menu.addItem_(item_del)

    jar_cfg_root.setSubmenu_(jar_cfg_menu)
    menu.addItem_(jar_cfg_root)

    # Submenu 2: 앱 설정
    app_cfg_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("⚙️ 앱 설정", None, "")
    app_cfg_menu = NSMenu.alloc().init()

    glow_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "✨ 반딧불이 밝기 · 글로우 조절...", "menuOpenGlowSettings:", ""
    )
    glow_item.setTarget_(controller)
    app_cfg_menu.addItem_(glow_item)

    icon_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "📌 상단 메뉴바 아이콘 표시", "menuToggleMenubarIcon:", ""
    )
    icon_item.setTarget_(controller)
    icon_item.setState_(1 if controller.state.show_menubar_icon else 0)
    app_cfg_menu.addItem_(icon_item)

    test_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("🧪 개발자 테스트 모드", None, "")
    test_root.setSubmenu_(build_test_mode_submenu(controller))
    app_cfg_menu.addItem_(test_root)

    if controller._mode == "prod":
        sync_title = "🔄 동기화 중..." if controller._sync_in_flight else "🔄 지금 동기화"
        sync_now_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(sync_title, "menuSyncNow:", "")
        sync_now_item.setTarget_(controller)
        sync_now_item.setEnabled_(controller._sync_config.is_configured() and not controller._sync_in_flight)
        app_cfg_menu.addItem_(sync_now_item)

    app_cfg_root.setSubmenu_(app_cfg_menu)
    menu.addItem_(app_cfg_root)

    menu.addItem_(NSMenuItem.separatorItem())

    quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("❌ 하루유리병 종료", "menuQuit:", "")
    quit_item.setTarget_(controller)
    menu.addItem_(quit_item)

    return menu


def rebuild_status_menu(controller) -> None:
    """Populate the macOS top menu bar dropdown menu."""
    if controller.status_menu is None:
        return
    menu = controller.status_menu
    menu.removeAllItems()

    mode_text = (
        f"⚠️ 테스트 모드 ({controller._active_test_preset}) · 실제 기록 분리됨"
        if controller._mode == "test"
        else "✨ 하루유리병 · 실제 기록 모드"
    )
    mode_hdr = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(mode_text, None, "")
    mode_hdr.setEnabled_(False)
    menu.addItem_(mode_hdr)
    menu.addItem_(NSMenuItem.separatorItem())

    active_jars = [j for j in controller.state.jars if not j.is_deleted and j.status == "active"]
    if len(active_jars) == 1:
        memo_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("✍️ 메모 쓰기...", "ctxOpenMemo:", "")
        memo_item.setTarget_(controller)
        memo_item.setRepresentedObject_(active_jars[0].id)
        menu.addItem_(memo_item)

        list_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("📖 기록 목록 보기...", "ctxOpenEntryList:", "")
        list_item.setTarget_(controller)
        list_item.setRepresentedObject_(active_jars[0].id)
        menu.addItem_(list_item)
        menu.addItem_(NSMenuItem.separatorItem())
    elif len(active_jars) > 1:
        memo_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("✍️ 메모 쓰기", None, "")
        memo_sub = NSMenu.alloc().init()
        for jar in active_jars:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(status_label(jar), "ctxOpenMemo:", "")
            mi.setTarget_(controller)
            mi.setRepresentedObject_(jar.id)
            memo_sub.addItem_(mi)
        memo_root.setSubmenu_(memo_sub)
        menu.addItem_(memo_root)

        list_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("📖 기록 목록 보기", None, "")
        list_sub = NSMenu.alloc().init()
        for jar in active_jars:
            li = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(status_label(jar), "ctxOpenEntryList:", "")
            li.setTarget_(controller)
            li.setRepresentedObject_(jar.id)
            list_sub.addItem_(li)
        list_root.setSubmenu_(list_sub)
        menu.addItem_(list_root)
        menu.addItem_(NSMenuItem.separatorItem())

    if not active_jars:
        empty_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("(활성 유리병 없음)", None, "")
        empty_item.setEnabled_(False)
        menu.addItem_(empty_item)
    else:
        for jar in active_jars:
            ji = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                status_label(jar), "menuToggleJarVisible:", ""
            )
            ji.setTarget_(controller)
            ji.setRepresentedObject_(jar.id)
            ji.setState_(1 if jar.is_visible else 0)
            menu.addItem_(ji)

    menu.addItem_(NSMenuItem.separatorItem())

    new_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("➕ 새 유리병 만들기...", "menuNewJar:", "n")
    new_item.setTarget_(controller)
    menu.addItem_(new_item)

    archived_jars = [j for j in controller.state.jars if not j.is_deleted and j.status == "archived"]
    arch_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        f"📦 보관한 병 ({len(archived_jars)})", None, ""
    )
    arch_menu = NSMenu.alloc().init()
    if not archived_jars:
        none_i = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("보관한 병이 없습니다", None, "")
        none_i.setEnabled_(False)
        arch_menu.addItem_(none_i)
    else:
        for jar in archived_jars:
            sub_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(status_label(jar), None, "")
            sub = NSMenu.alloc().init()
            r_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("바탕화면으로 꺼내기", "ctxRestoreJar:", "")
            r_item.setTarget_(controller)
            r_item.setRepresentedObject_(jar.id)
            sub.addItem_(r_item)

            d_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("영구 삭제...", "ctxDeleteJar:", "")
            d_item.setTarget_(controller)
            d_item.setRepresentedObject_(jar.id)
            sub.addItem_(d_item)
            sub_root.setSubmenu_(sub)
            arch_menu.addItem_(sub_root)
    arch_root.setSubmenu_(arch_menu)
    menu.addItem_(arch_root)

    glow_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "✨ 반딧불이 밝기 · 글로우 조절...", "menuOpenGlowSettings:", ""
    )
    glow_item.setTarget_(controller)
    menu.addItem_(glow_item)

    top_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "📌 항상 위에 표시 (기본: 바탕화면 위)", "menuToggleAlwaysOnTop:", ""
    )
    top_item.setTarget_(controller)
    top_item.setState_(1 if controller._always_on_top else 0)
    menu.addItem_(top_item)

    autostart_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "🚀 맥북 로그인 시 자동 실행", "menuToggleLoginAutostart:", ""
    )
    autostart_item.setTarget_(controller)
    autostart_item.setState_(1 if is_login_autostart_enabled() else 0)
    menu.addItem_(autostart_item)

    icon_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "📌 상단 메뉴바 아이콘 표시", "menuToggleMenubarIcon:", ""
    )
    icon_item.setTarget_(controller)
    icon_item.setState_(1 if controller.state.show_menubar_icon else 0)
    menu.addItem_(icon_item)

    if controller._mode == "prod":
        sync_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("🔄 iPhone 동기화", None, "")
        sync_sub = NSMenu.alloc().init()

        if controller._sync_in_flight:
            st_txt = "동기화 중..."
        elif controller._sync_last_error:
            st_txt = f"⚠️ {controller._sync_last_error}"
        elif controller._sync_config.is_configured():
            last_t = controller._sync_config.last_synced_at or "아직 동기화 전"
            st_txt = f"연결됨 · {last_t}"
        else:
            st_txt = "미설정 (오프라인 로컬 모드)"

        st_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(st_txt, None, "")
        st_item.setEnabled_(False)
        sync_sub.addItem_(st_item)
        sync_sub.addItem_(NSMenuItem.separatorItem())

        now_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("🔄 지금 동기화", "menuSyncNow:", "")
        now_item.setTarget_(controller)
        now_item.setEnabled_(controller._sync_config.is_configured() and not controller._sync_in_flight)
        sync_sub.addItem_(now_item)

        cfg_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("⚙️ 동기화 설정...", "menuConfigureSync:", "")
        cfg_item.setTarget_(controller)
        sync_sub.addItem_(cfg_item)

        if controller._sync_config.is_configured():
            sync_sub.addItem_(NSMenuItem.separatorItem())
            off_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "🔌 동기화 끄기 / 삭제...", "menuDisableSync:", ""
            )
            off_item.setTarget_(controller)
            sync_sub.addItem_(off_item)

        sync_root.setSubmenu_(sync_sub)
        menu.addItem_(sync_root)

    menu.addItem_(NSMenuItem.separatorItem())

    test_root = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("🧪 개발자 테스트 모드", None, "")
    test_root.setSubmenu_(build_test_mode_submenu(controller))
    menu.addItem_(test_root)

    menu.addItem_(NSMenuItem.separatorItem())

    quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("❌ 하루유리병 종료", "menuQuit:", "q")
    quit_item.setTarget_(controller)
    menu.addItem_(quit_item)
