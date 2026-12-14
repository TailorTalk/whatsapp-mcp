"""download_media's copy into WHATSAPP_MEDIA_EXPORT_DIR, for a client that can't read the bridge's store."""

import os
import sqlite3
import stat
import time

import main
import whatsapp

MESSAGE_ID = "3EB046F1971B1FE064765A"
CHAT = "919945826127@s.whatsapp.net"


def _store_file(tmp_path, content=b"%PDF-1.7 report"):
    store = tmp_path / "store" / CHAT
    store.mkdir(parents=True)
    path = store / f"document_20261214_081051_{MESSAGE_ID}"
    path.write_bytes(content)
    return path


def _messages_db(tmp_path, monkeypatch, filename, message_id=MESSAGE_ID):
    db_path = tmp_path / "messages.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE messages (id TEXT, chat_jid TEXT, media_type TEXT, filename TEXT)")
    conn.execute("INSERT INTO messages VALUES (?, ?, 'document', ?)", (message_id, CHAT, filename))
    conn.commit()
    conn.close()
    monkeypatch.setattr(whatsapp, "MESSAGES_DB_PATH", str(db_path))


def test_without_an_export_dir_the_path_is_the_bridges_own(tmp_path, monkeypatch):
    source = _store_file(tmp_path)
    monkeypatch.delenv("WHATSAPP_MEDIA_EXPORT_DIR", raising=False)
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *_args: str(source))

    result = main.download_media(MESSAGE_ID, CHAT)

    assert result == {"success": True, "message": "Media downloaded successfully", "file_path": str(source)}


def test_a_document_is_copied_under_its_own_name_and_group_readable(tmp_path, monkeypatch):
    source = _store_file(tmp_path)
    export = tmp_path / "export"
    export.mkdir()
    _messages_db(tmp_path, monkeypatch, "Weekly Report (Dec).pdf")
    monkeypatch.setenv("WHATSAPP_MEDIA_EXPORT_DIR", str(export))
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *_args: str(source))

    result = main.download_media(MESSAGE_ID, CHAT)

    copy = export / f"{MESSAGE_ID}-Weekly_Report_Dec_.pdf"
    assert result["success"] is True
    assert result["file_path"] == str(copy)
    assert copy.read_bytes() == b"%PDF-1.7 report"
    assert stat.S_IMODE(copy.stat().st_mode) == 0o640


def test_a_file_name_cannot_leave_the_export_dir(tmp_path, monkeypatch):
    source = _store_file(tmp_path)
    export = tmp_path / "export"
    export.mkdir()
    _messages_db(tmp_path, monkeypatch, "../../etc/cron.d/x.pdf", message_id="../../" + MESSAGE_ID)
    monkeypatch.setenv("WHATSAPP_MEDIA_EXPORT_DIR", str(export))
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *_args: str(source))

    result = main.download_media("../../" + MESSAGE_ID, CHAT)

    assert os.path.dirname(result["file_path"]) == str(export)
    assert os.listdir(export) == [f"{MESSAGE_ID}-x.pdf"]


def test_media_without_a_stored_name_keeps_the_bridges_name(tmp_path, monkeypatch):
    source = _store_file(tmp_path)
    export = tmp_path / "export"
    export.mkdir()
    _messages_db(tmp_path, monkeypatch, None)
    monkeypatch.setenv("WHATSAPP_MEDIA_EXPORT_DIR", str(export))
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *_args: str(source))

    result = main.download_media(MESSAGE_ID, CHAT)

    assert result["file_path"] == str(export / f"{MESSAGE_ID}-{source.name}")


def test_copies_older_than_a_week_are_deleted(tmp_path, monkeypatch):
    source = _store_file(tmp_path)
    export = tmp_path / "export"
    export.mkdir()
    old, recent = export / "old-a.pdf", export / "recent-b.pdf"
    old.write_bytes(b"old")
    recent.write_bytes(b"recent")
    eight_days_ago = time.time() - 8 * 24 * 60 * 60
    os.utime(old, (eight_days_ago, eight_days_ago))
    _messages_db(tmp_path, monkeypatch, "c.pdf")
    monkeypatch.setenv("WHATSAPP_MEDIA_EXPORT_DIR", str(export))
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *_args: str(source))

    main.download_media(MESSAGE_ID, CHAT)

    assert sorted(os.listdir(export)) == [f"{MESSAGE_ID}-c.pdf", "recent-b.pdf"]


def test_a_copy_that_fails_is_reported_not_hidden_behind_the_stores_path(tmp_path, monkeypatch):
    source = _store_file(tmp_path)
    _messages_db(tmp_path, monkeypatch, "c.pdf")
    monkeypatch.setenv("WHATSAPP_MEDIA_EXPORT_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *_args: str(source))

    result = main.download_media(MESSAGE_ID, CHAT)

    assert result["success"] is False
    assert "could not copy it to" in result["message"]
    assert "file_path" not in result
