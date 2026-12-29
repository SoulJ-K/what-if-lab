"""Sync orchestration helpers keeping DayInAJarController clean and focused."""

from __future__ import annotations

import threading
from typing import Optional

from Cocoa import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSAlertStyleWarning,
    NSApp,
    NSFont,
    NSMakeRect,
    NSPasteboard,
    NSPasteboardTypeString,
    NSSecureTextField,
    NSTextAlignmentLeft,
    NSTextField,
    NSView,
)

from .models import AppState, utc_now_iso
from .sync import SyncConfig, merge_app_states, save_sync_config

SYNC_GIST_REVISION_NOTICE = (
    "삭제한 기록은 앱과 최신 Gist에서는 지워지지만, Gist 수정 이력에는 남을 수 있습니다."
)


def run_sync_in_background(controller, manual: bool = False) -> None:
    """Launch background Private Gist sync roundtrip (no disk writes off main thread)."""
    if (
        controller._mode != "prod"
        or controller._sync_in_flight
        or not controller._sync_config.is_configured()
    ):
        return
    controller._sync_in_flight = True
    controller._sync_last_error = None
    controller._rebuild_status_menu()

    cfg_copy = SyncConfig.from_dict(controller._sync_config.to_dict())
    state_snapshot = AppState.from_dict(controller.state.to_dict())
    start_revision = controller._local_revision

    def _worker() -> None:
        ok, merged, err = controller._sync_client.sync_roundtrip(cfg_copy, state_snapshot)
        payload = {
            "ok": ok,
            "merged": merged,
            "err": err,
            "last_synced_at": cfg_copy.last_synced_at,
            "manual": manual,
            "start_revision": start_revision,
            "skipped_remote": list(controller._sync_client.last_skipped_remote),
        }
        controller.performSelectorOnMainThread_withObject_waitUntilDone_(
            "onSyncCompleted:", payload, False
        )

    threading.Thread(target=_worker, daemon=True).start()


def handle_sync_completed(controller, payload: dict) -> None:
    """Re-merge sync result on the main thread so concurrent edits are never lost."""
    controller._sync_in_flight = False
    ok = bool(payload.get("ok"))
    manual = bool(payload.get("manual"))
    err = payload.get("err")
    merged = payload.get("merged")
    start_revision = payload.get("start_revision", controller._local_revision)
    dirty_during_flight = controller._local_revision != start_revision

    if ok and merged is not None:
        controller._sync_last_error = None
        controller._sync_config.last_synced_at = payload.get("last_synced_at")
        save_sync_config(controller._sync_config)
        if controller._mode == "prod":
            skipped_remote = payload.get("skipped_remote") or []
            if skipped_remote:
                controller.storage.archive_skipped_items(skipped_remote, source="remote")
            old_snapshot = controller.state.to_dict()
            final_merged = merge_app_states(controller.state, merged)
            ok_save, save_err = controller.storage.save(final_merged)
            if ok_save:
                controller.state = final_merged
                new_snapshot = final_merged.to_dict()
                if (
                    old_snapshot != new_snapshot
                    and controller._memo_panel is None
                    and controller._detail_panel is None
                    and controller._list_panel is None
                ):
                    controller._rebuild_all_windows()
            else:
                controller._sync_last_error = save_err or "병합 결과를 로컬에 저장하지 못했어요."
        if manual and not controller._sync_last_error:
            NSApp.activateIgnoringOtherApps_(True)
            alert = NSAlert.alloc().init()
            alert.setMessageText_("🔄 iPhone 동기화 완료")
            alert.setInformativeText_("맥북과 iPhone의 유리병 기록이 안전하게 병합되었습니다.")
            alert.runModal()
    else:
        controller._sync_last_error = str(err or "동기화에 실패했습니다.")
        if manual:
            NSApp.activateIgnoringOtherApps_(True)
            alert = NSAlert.alloc().init()
            alert.setAlertStyle_(NSAlertStyleWarning)
            alert.setMessageText_("동기화 실패")
            alert.setInformativeText_(controller._sync_last_error)
            alert.runModal()

    controller._rebuild_status_menu()
    if ok and dirty_during_flight and controller._mode == "prod" and controller._sync_config.is_configured():
        controller._trigger_background_sync_if_enabled()


def open_sync_config_dialog(controller) -> None:
    """Show the Private GitHub Gist sync configuration dialog."""
    if controller._mode != "prod":
        return
    NSApp.activateIgnoringOtherApps_(True)
    alert = NSAlert.alloc().init()
    alert.setMessageText_("🔄 iPhone 동기화 설정 (Private Gist)")
    alert.setInformativeText_(
        "비공개 GitHub Gist로 맥북과 아이폰을 동기화합니다.\n"
        "Gist ID를 비워 두면 새 비공개 Gist를 자동으로 생성합니다.\n"
        "(토큰은 macOS 키체인에 안전하게 보관됩니다.)\n\n"
        f"안내: {SYNC_GIST_REVISION_NOTICE}"
    )
    alert.addButtonWithTitle_("저장 및 연결")
    alert.addButtonWithTitle_("취소")

    acc = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 320, 76))
    lbl_tok = NSTextField.labelWithString_("GitHub 토큰 (출입증)")
    lbl_tok.setFrame_(NSMakeRect(0, 50, 125, 20))
    lbl_tok.setAlignment_(NSTextAlignmentLeft)
    lbl_tok.setFont_(NSFont.systemFontOfSize_(11.5))
    acc.addSubview_(lbl_tok)

    tok_tf = NSSecureTextField.alloc().initWithFrame_(NSMakeRect(130, 48, 186, 24))
    tok_tf.setStringValue_(controller._sync_config.token)
    tok_tf.setPlaceholderString_("gist 권한 토큰")
    acc.addSubview_(tok_tf)

    lbl_gid = NSTextField.labelWithString_("Gist ID (선택)")
    lbl_gid.setFrame_(NSMakeRect(0, 14, 125, 20))
    lbl_gid.setAlignment_(NSTextAlignmentLeft)
    lbl_gid.setFont_(NSFont.systemFontOfSize_(11.5))
    acc.addSubview_(lbl_gid)

    gid_tf = NSTextField.alloc().initWithFrame_(NSMakeRect(130, 12, 186, 24))
    gid_tf.setStringValue_(controller._sync_config.gist_id)
    gid_tf.setPlaceholderString_("비워두면 자동 생성")
    acc.addSubview_(gid_tf)

    alert.setAccessoryView_(acc)
    if alert.runModal() != NSAlertFirstButtonReturn:
        return

    token = str(tok_tf.stringValue()).strip()
    gist_id = str(gid_tf.stringValue()).strip()
    if not token:
        err_a = NSAlert.alloc().init()
        err_a.setMessageText_("GitHub 토큰(출입증)을 입력해 주세요.")
        err_a.runModal()
        return

    if gist_id:
        controller._sync_config = SyncConfig(
            enabled=True,
            gist_id=gist_id,
            token=token,
            last_synced_at=controller._sync_config.last_synced_at,
        )
        save_sync_config(controller._sync_config)
        controller._rebuild_status_menu()
        run_sync_in_background(controller, manual=True)
        return

    controller._sync_in_flight = True
    controller._sync_last_error = None
    controller._rebuild_status_menu()
    state_snapshot = AppState.from_dict(controller.state.to_dict())

    def _create_worker() -> None:
        ok, new_gist_id, err = controller._sync_client.create_private_gist(token, state_snapshot)
        controller.performSelectorOnMainThread_withObject_waitUntilDone_(
            "onCreateGistCompleted:",
            {"ok": ok, "gist_id": new_gist_id, "err": err, "token": token},
            False,
        )

    threading.Thread(target=_create_worker, daemon=True).start()


def handle_gist_created(controller, payload: dict) -> None:
    """Persist newly created Private Gist ID and offer 1-click clipboard copy."""
    controller._sync_in_flight = False
    ok = bool(payload.get("ok"))
    new_gist_id: Optional[str] = payload.get("gist_id")
    err = payload.get("err")
    token = str(payload.get("token") or "").strip()

    if ok and new_gist_id:
        controller._sync_last_error = None
        controller._sync_config = SyncConfig(
            enabled=True,
            gist_id=str(new_gist_id),
            token=token,
            last_synced_at=utc_now_iso(),
        )
        save_sync_config(controller._sync_config)
        controller._rebuild_status_menu()
        NSApp.activateIgnoringOtherApps_(True)
        done_a = NSAlert.alloc().init()
        done_a.setMessageText_("✨ 비공개 Gist 연결 완료")
        done_a.setInformativeText_(
            f"Gist ID: {new_gist_id}\n\n"
            "아이폰 하루유리병의 '동기화' 화면에 이 Gist ID와 GitHub 토큰을 입력해 주세요."
        )
        done_a.addButtonWithTitle_("Gist ID 복사")
        done_a.addButtonWithTitle_("닫기")
        if done_a.runModal() == NSAlertFirstButtonReturn:
            pb = NSPasteboard.generalPasteboard()
            pb.clearContents()
            pb.setString_forType_(str(new_gist_id), NSPasteboardTypeString)
    else:
        controller._sync_last_error = str(err or "Gist 생성에 실패했습니다.")
        controller._rebuild_status_menu()
        NSApp.activateIgnoringOtherApps_(True)
        err_a = NSAlert.alloc().init()
        err_a.setAlertStyle_(NSAlertStyleWarning)
        err_a.setMessageText_("비공개 Gist 생성 실패")
        err_a.setInformativeText_(controller._sync_last_error)
        err_a.runModal()


def disable_sync(controller) -> None:
    """Confirm and disconnect Private GitHub Gist sync."""
    NSApp.activateIgnoringOtherApps_(True)
    alert = NSAlert.alloc().init()
    alert.setAlertStyle_(NSAlertStyleWarning)
    alert.setMessageText_("iPhone 동기화를 끄고 설정을 삭제할까요?")
    alert.setInformativeText_("로컬 유리병 기록은 그대로 유지되며, 저장된 토큰과 Gist 연결만 해제됩니다.")
    alert.addButtonWithTitle_("연결 해제")
    alert.addButtonWithTitle_("취소")
    if alert.runModal() != NSAlertFirstButtonReturn:
        return
    controller._sync_config = SyncConfig(enabled=False, gist_id="", token="", last_synced_at=None)
    save_sync_config(controller._sync_config)
    controller._sync_last_error = None
    controller._rebuild_status_menu()
