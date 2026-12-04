"""list_messages exposes and filters on messages.mentions_me (own-account @-mentions)."""

import sqlite3

import pytest

import main as mcp_main
import whatsapp

GROUP = "120363000000000001@g.us"

MESSAGES_COLUMNS = """
        id TEXT,
        chat_jid TEXT,
        sender TEXT,
        content TEXT,
        timestamp TIMESTAMP,
        is_from_me BOOLEAN,
        media_type TEXT,
        filename TEXT,
        url TEXT,
        media_key BLOB,
        file_sha256 BLOB,
        file_enc_sha256 BLOB,
        file_length INTEGER,
        deleted_at TIMESTAMP,
        quoted_message_id TEXT,
"""

MESSAGES = [
    # (id, content, timestamp, mentions_me)
    ("before", "hi all", "2026-12-01 10:00:00+00:00", 0),
    ("tagged", "@support can you help?", "2026-12-01 10:01:00+00:00", 1),
    ("after", "thanks", "2026-12-01 10:02:00+00:00", 0),
]


def _make_db(path, *, with_mentions_me: bool):
    mentions_column = "mentions_me INTEGER NOT NULL DEFAULT 0," if with_mentions_me else ""
    conn = sqlite3.connect(path)
    conn.executescript(
        f"""
        CREATE TABLE chats (jid TEXT PRIMARY KEY, name TEXT, last_message_time TIMESTAMP);
        CREATE TABLE messages (
            {MESSAGES_COLUMNS}
            {mentions_column}
            PRIMARY KEY (id, chat_jid)
        );
        """
    )
    conn.execute("INSERT INTO chats VALUES (?, ?, ?)", (GROUP, "Support", MESSAGES[-1][2]))
    for msg_id, content, timestamp, mentions_me in MESSAGES:
        conn.execute(
            "INSERT INTO messages (id, chat_jid, sender, content, timestamp, is_from_me) VALUES (?, ?, ?, ?, ?, 0)",
            (msg_id, GROUP, "15551234567", content, timestamp),
        )
        if with_mentions_me:
            conn.execute("UPDATE messages SET mentions_me = ? WHERE id = ?", (mentions_me, msg_id))
    conn.commit()
    conn.close()


@pytest.fixture
def mentions_db(tmp_path, monkeypatch):
    db_path = tmp_path / "messages.db"
    _make_db(str(db_path), with_mentions_me=True)
    monkeypatch.setattr(whatsapp, "MESSAGES_DB_PATH", str(db_path))
    return db_path


@pytest.fixture
def legacy_db(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy.db"
    _make_db(str(db_path), with_mentions_me=False)
    monkeypatch.setattr(whatsapp, "MESSAGES_DB_PATH", str(db_path))
    return db_path


def _flags(messages):
    return {m["id"]: m["mentions_me"] for m in messages}


def test_list_messages_reports_mentions_me(mentions_db):
    flags = _flags(whatsapp.list_messages(include_context=False))
    assert flags == {"before": False, "tagged": True, "after": False}
    assert all(type(flag) is bool for flag in flags.values())


def test_mentions_me_only_filters_matches(mentions_db):
    messages = whatsapp.list_messages(mentions_me_only=True, include_context=False)
    assert [m["id"] for m in messages] == ["tagged"]


def test_mentions_me_only_keeps_context_with_accurate_flags(mentions_db):
    messages = whatsapp.list_messages(mentions_me_only=True, context_before=1, context_after=1)
    assert _flags(messages) == {"before": False, "tagged": True, "after": False}


def test_message_context_reports_mentions_me(mentions_db):
    context = whatsapp.get_message_context("tagged", before=1, after=1)
    assert context.message.mentions_me is True
    assert [m.mentions_me for m in context.before + context.after] == [False, False]


def test_store_without_mentions_me_column_still_reads(legacy_db):
    """A messages.db from a bridge that predates the column must keep working."""
    assert _flags(whatsapp.list_messages(include_context=False)) == {"before": False, "tagged": False, "after": False}
    assert _flags(whatsapp.list_messages()) == {"before": False, "tagged": False, "after": False}
    assert whatsapp.list_messages(mentions_me_only=True) == []
    assert whatsapp.get_message_context("tagged").message.mentions_me is False


def test_tool_passes_mentions_me_only(monkeypatch):
    seen = {}
    monkeypatch.setattr(mcp_main, "whatsapp_list_messages", lambda **kwargs: seen.update(kwargs) or [])

    mcp_main.list_messages(mentions_me_only=True)
    assert seen["mentions_me_only"] is True

    mcp_main.list_messages()
    assert seen["mentions_me_only"] is False
