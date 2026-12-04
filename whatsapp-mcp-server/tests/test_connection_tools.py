"""Tests for the connection_status and link_with_phone_code bridge helpers."""

import pytest
import requests

import main as mcp_main
import whatsapp


class DummyResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not JSON")
        return self._payload


STATUS = {
    "state": "pairing",
    "connected": False,
    "paired": False,
    "message": "Scan this QR code from WhatsApp → Linked Devices → Link a Device.",
    "qrCode": "2@secret-qr",
    "qrExpiresAt": "2026-12-04T10:00:00Z",
    "updatedAt": "2026-12-04T09:59:00Z",
    "lastError": None,
}


@pytest.fixture(autouse=True)
def bridge_token(monkeypatch):
    monkeypatch.setenv("WHATSAPP_BRIDGE_TOKEN", "test-token")


def test_connection_status_strips_qr_data(monkeypatch):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append({"url": url, "headers": headers})
        return DummyResponse(payload=STATUS)

    monkeypatch.setattr(whatsapp.requests, "get", fake_get)

    result = whatsapp.get_connection_status()

    assert calls == [
        {"url": f"{whatsapp.WHATSAPP_API_BASE_URL}/connection", "headers": {"Authorization": "Bearer test-token"}}
    ]
    assert result == {
        "success": True,
        "state": "pairing",
        "connected": False,
        "paired": False,
        "message": STATUS["message"],
        "lastError": None,
        "updatedAt": "2026-12-04T09:59:00Z",
    }
    assert "secret-qr" not in repr(result)


def test_connection_status_reports_bridge_errors(monkeypatch):
    monkeypatch.setattr(
        whatsapp.requests, "get", lambda url, headers=None, timeout=None: DummyResponse(401, text="Unauthorized")
    )
    assert whatsapp.get_connection_status() == {"success": False, "message": "Error: HTTP 401 - Unauthorized"}

    def unreachable(url, headers=None, timeout=None):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(whatsapp.requests, "get", unreachable)
    result = whatsapp.get_connection_status()
    assert result["success"] is False
    assert "refused" in result["message"]


def test_request_pairing_code_returns_code_and_instruction(monkeypatch):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return DummyResponse(payload={"code": "ABCD-EFGH", "phone": "919876543210"})

    monkeypatch.setattr(whatsapp.requests, "post", fake_post)

    result = whatsapp.request_pairing_code("+91 98765 43210")

    assert calls[0]["url"] == f"{whatsapp.WHATSAPP_API_BASE_URL}/connection/pair-phone"
    assert calls[0]["json"] == {"phone": "+91 98765 43210"}
    assert calls[0]["headers"] == {"Authorization": "Bearer test-token"}
    # The bridge may wait ~30s for a linking session; don't give up before it does.
    assert calls[0]["timeout"] > 30
    assert result["success"] is True
    assert result["code"] == "ABCD-EFGH"
    assert result["phone"] == "919876543210"
    assert "Link with phone number instead" in result["instructions"]
    assert "\n" not in result["instructions"]


def test_request_pairing_code_when_already_linked(monkeypatch):
    linked = {**STATUS, "state": "connected", "connected": True, "paired": True, "qrCode": None}
    monkeypatch.setattr(
        whatsapp.requests,
        "post",
        lambda url, json=None, headers=None, timeout=None: DummyResponse(409, payload=linked),
    )

    result = whatsapp.request_pairing_code("919876543210")

    assert result["success"] is False
    assert "already linked" in result["message"]
    assert result["status"]["state"] == "connected"
    assert "qrCode" not in result["status"]


def test_request_pairing_code_error_never_leaks_qr(monkeypatch):
    body = {"error": "Timed out waiting for WhatsApp to offer phone linking. Retry shortly.", "status": STATUS}
    monkeypatch.setattr(
        whatsapp.requests,
        "post",
        lambda url, json=None, headers=None, timeout=None: DummyResponse(504, payload=body, text=str(body)),
    )

    result = whatsapp.request_pairing_code("919876543210")

    assert result["success"] is False
    assert "HTTP 504" in result["message"]
    assert "Timed out" in result["message"]
    assert result["status"]["state"] == "pairing"
    assert "secret-qr" not in repr(result)


def test_request_pairing_code_validation_error(monkeypatch):
    body = {"error": "phone must be the full international number"}
    monkeypatch.setattr(
        whatsapp.requests,
        "post",
        lambda url, json=None, headers=None, timeout=None: DummyResponse(400, payload=body),
    )

    result = whatsapp.request_pairing_code("123")

    assert result == {"success": False, "message": "Error: HTTP 400 - phone must be the full international number"}


def test_mcp_tools_delegate_to_bridge_helpers(monkeypatch):
    monkeypatch.setattr(mcp_main, "whatsapp_get_connection_status", lambda: {"success": True, "state": "connected"})
    monkeypatch.setattr(mcp_main, "whatsapp_request_pairing_code", lambda phone: {"success": True, "phone": phone})

    assert mcp_main.connection_status() == {"success": True, "state": "connected"}
    assert mcp_main.link_with_phone_code("919876543210") == {"success": True, "phone": "919876543210"}
