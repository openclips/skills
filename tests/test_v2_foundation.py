"""Tests for Phase 1 Slice 1.0: Storage adapter, SSRF network guard, and 4-level Account tenancy."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from adapters import host, network
from adapters.storage import LocalStorage, MemoryStorage, UnsafePathError, normalize_rel
from core import accounts, files
from core.answer import Refused
from core.workspace import Workspace


class TestStorageConfinement:
    def test_normalize_rel_rejects_traversal_and_absolute(self):
        assert normalize_rel("accounts/a_12345678/account.json") == "accounts/a_12345678/account.json"
        assert normalize_rel("./a/b") == "a/b"
        for bad in ("/etc/passwd", "../secret", "a/../../secret", "a\x00b", "C:/Windows"):
            with pytest.raises(UnsafePathError):
                normalize_rel(bad)

    def test_local_storage_roundtrip_and_symlink_escape_blocked(self, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        secret = outside / "secret.txt"
        secret.write_text("top-secret")

        root = tmp_path / "ws"
        root.mkdir()
        store = LocalStorage(root)
        store.write_json("nested/data.json", {"ok": True})
        assert store.exists("nested/data.json")
        assert store.read_json("nested/data.json") == {"ok": True}
        assert store.list_dir("nested") == ["data.json"]
        assert store.glob("nested/*.json") == ["nested/data.json"]

        link = root / "escape"
        link.symlink_to(outside)
        with pytest.raises(UnsafePathError):
            store.read_text("escape/secret.txt")
        with pytest.raises(UnsafePathError):
            store.write_text("escape/pwn.txt", "nope")
        assert store.delete("nested/data.json") is True
        assert store.exists("nested/data.json") is False

    def test_memory_storage_contract_matches_local(self):
        store = MemoryStorage()
        store.write_json("accounts/a_00000001/account.json", {"id": "a_00000001"})
        assert store.exists("accounts/a_00000001/account.json")
        assert store.read_json("accounts/a_00000001/account.json") == {"id": "a_00000001"}
        assert store.list_dir("accounts") == ["a_00000001"]
        assert store.glob("accounts/*/account.json") == ["accounts/a_00000001/account.json"]
        assert store.delete("accounts/a_00000001/account.json") is True
        with pytest.raises(UnsafePathError):
            store.read_text("../outside")


class TestNetworkSSRF:
    @pytest.mark.parametrize("url", [
        "http://example.com/font.ttf",
        "file:///etc/passwd",
        "https://localhost/admin",
        "https://127.0.0.1/secret",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/internal",
        "https://172.16.0.1/internal",
        "https://192.168.1.10/internal",
        "https://[::1]/secret",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://service.internal/api",
        "https://user:pass@example.com/file",
    ])
    def test_blocks_unsafe_urls(self, url):
        with pytest.raises(network.UnsafeURL):
            network.validate_url(url)

    def test_allows_public_https_url(self):
        assert network.validate_url("https://fonts.gstatic.com/s/inter/v1/Inter.ttf") == (
            "https://fonts.gstatic.com/s/inter/v1/Inter.ttf"
        )

    def test_resolve_dns_blocks_private_resolution(self, monkeypatch):
        monkeypatch.setattr(
            network.socket,
            "getaddrinfo",
            lambda host, port, type=0: [(network.socket.AF_INET, 1, 6, "", ("10.1.2.3", 443))],
        )
        with pytest.raises(network.UnsafeURL):
            network.validate_url("https://evil-rebind.example.com/a.png", resolve_dns=True)


class TestAccountsTenancy:
    def test_create_update_list_and_isolate_accounts(self, tmp_path):
        ws = Workspace(tmp_path, host.Local(tmp_path))
        acc1, path1 = accounts.create(
            ws,
            name="Tech YouTube",
            language="en",
            presenter_mode="real_person",
            voice={"strategy": "native"},
            audience="software founders",
            brand_id="42",
        )
        acc2, _ = accounts.create(
            ws,
            name="Balkan Reels",
            language="sr",
            presenter_mode="faceless_narrator",
            auto_approve_under=0.25,
        )
        assert path1.is_file()
        assert acc1["id"] != acc2["id"]
        assert acc1["auto_approve_under"] == 0.0
        assert acc2["auto_approve_under"] == 0.25

        updated, _ = accounts.update(ws, acc1["id"], name="Tech YT Pro", budget_ceiling=10.0)
        assert updated["name"] == "Tech YT Pro"
        assert updated["budget_ceiling"] == 10.0

        # Scoped Account workspaces isolate boards and runs completely
        ws1 = ws.for_account(acc1["id"])
        ws2 = ws.for_account(acc2["id"])
        b1 = ws1.mint("boards", "b")
        files.save_board(ws1, {
            "version": files.BOARD_VERSION, "id": b1, "name": "Dark Tech", "style": "plain",
            "references": [], "decisions": [], "by": "local", "at": "2026-11-26T00:00:00Z",
        })
        assert accounts.board_ids(ws, acc1["id"]) == [b1]
        assert accounts.board_ids(ws, acc2["id"]) == []
        assert ws1.top is ws
        assert ws2.top is ws

        listing = accounts.list_all(ws)
        assert len(listing) == 2
        by_id = {row["id"]: row for row in listing}
        assert by_id[acc1["id"]]["boards"] == 1
        assert by_id[acc2["id"]]["boards"] == 0

    @pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), -1.0, True])
    def test_rejects_invalid_budget_thresholds(self, tmp_path, bad_val):
        ws = Workspace(tmp_path, host.Local(tmp_path))
        with pytest.raises(Refused):
            accounts.create(ws, name="Bad Budget", auto_approve_under=bad_val)

    def test_rejects_invalid_presenter_mode_and_missing_account(self, tmp_path):
        ws = Workspace(tmp_path, host.Local(tmp_path))
        with pytest.raises(Refused):
            accounts.create(ws, name="Bad Mode", presenter_mode="hologram")
        with pytest.raises(Refused):
            accounts.get(ws, "a_deadbeef")

    def test_workspace_works_before_root_folder_exists(self, tmp_path):
        ws_dir = tmp_path / "brand-new-ws"
        assert not ws_dir.exists()
        ws = Workspace(ws_dir, host.Local(ws_dir))
        acc, path = accounts.create(ws, name="First Channel")
        assert path.is_file()
        assert accounts.get(ws, acc["id"])["name"] == "First Channel"

    def test_workspace_path_blocks_symlink_escape(self, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        ws_dir = tmp_path / "ws"
        ws_dir.mkdir()
        (ws_dir / "link").symlink_to(outside)
        ws = Workspace(ws_dir, host.Local(ws_dir))
        with pytest.raises(ValueError):
            ws.path("link", "evil.txt")
