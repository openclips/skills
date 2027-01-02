"""Phase 3 End-to-End Integration Tests:
1. Full 16:9 YouTube multi-chapter long-form episode pipeline:
   youtube-editorial fork -> long-episode plan (3 chapters, interactive HTML screen beat,
   final-chapter end card) -> render both -> incremental chapter-cache rebuild -> verify ready
   -> human verdict -> OpenClips reflection -> FTS5 recall.
2. Full Local <-> Cloud Account Export/Import Sync -> Live Streamable HTTP MCP continuation
   over hardened Starlette ASGI (`GET /ready`, `X-Request-Id`, `POST /mcp` `context` & `recall`).
3. Cloud scale stack cohesion: CloudStorage multi-tenant isolation, cloud_renderer worker_manifest
   font shelf checksum verification, OpenClips Elements + `raw` pass-through, and video_engine
   chapter concatenation.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from starlette.testclient import TestClient

from adapters import cloud_renderer, cloud_storage, face, video_engine
from adapters.providers import openclips_api
from adapters.storage import Storage
from core import chapters, files, mcp, memory, sync, tools
from tests import corekit
from tests.corekit import mp4, png


def _install_fake_episode_engine(monkeypatch):
    """Mock video_engine render/concat/measure/strips cleanly while running real engine routing."""
    render_calls: list[dict] = []
    concat_calls: list[dict] = []

    def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
        choice = video_engine.choose_engine(tl, requested=requested_engine, effectcraft_ok=True, hyperframes_ok=True)
        canvas = tl["canvas"]
        w, h = int(canvas["width"]), int(canvas["height"])
        dur = float(tl.get("duration_s") or 12.0)
        blob = mp4(dur, w, h)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(blob)
        rec = {
            "engine": choice["engine"],
            "version": video_engine.EFFECTCRAFT_VERSION if choice["engine"] == "effectcraft" else video_engine.HYPERFRAMES_VERSION,
            "reason": choice["reason"],
            "fallback": choice["fallback"],
            "file": str(out_mp4),
            "bytes": len(blob),
            "duration_s": dur,
            "width": w,
            "height": h,
            "fps": float(canvas["fps"]),
        }
        render_calls.append({"timeline": tl, "out_mp4": out_mp4, "choice": choice, "rec": rec})
        return rec

    def fake_concat(part_paths: list[Path], out_mp4: Path, *, work_dir: Path | None = None, target_lufs: float | None = None) -> dict:
        assert part_paths and all(p.is_file() for p in part_paths)
        total_dur = 12.0 * len(part_paths)
        blob = mp4(total_dur, 1920, 1080)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(blob)
        rec = {
            "file": str(out_mp4),
            "parts": len(part_paths),
            "bytes": len(blob),
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "duration_s": total_dur,
        }
        concat_calls.append({"parts": [p.name for p in part_paths], "out": out_mp4, "rec": rec})
        return rec

    def fake_measure(path: Path, *, black_threshold: float = 0.98) -> dict:
        return {
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "duration_s": 36.0,
            "has_audio": True,
            "integrated_lufs": -14.0,
            "black_spans": [],
            "bytes": path.stat().st_size,
        }

    def fake_strips(video_path: Path, cut_times: list[float], out_dir: Path, **_kwargs) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        made = []
        for idx, t in enumerate(cut_times):
            p = out_dir / f"cut-{idx:02d}-{t:.2f}s.png"
            p.write_bytes(png((24, 60, 110), 16))
            made.append(p)
        return made

    monkeypatch.setattr(video_engine, "render_timeline", fake_render)
    monkeypatch.setattr(video_engine, "concat_videos", fake_concat)
    monkeypatch.setattr(video_engine, "measure_video", fake_measure)
    monkeypatch.setattr(video_engine, "cut_review_strips", fake_strips)
    monkeypatch.setattr(face, "available", lambda: False)
    return render_calls, concat_calls


def _long_episode_plan(board: str, *, ch2_headline: str = "LIVE METRICS DASHBOARD") -> dict:
    return {
        "version": 1,
        "kind": "video",
        "format": "long-episode",
        "board": board,
        "sizes": ["youtube/video-1080p"],
        "items": [
            {"id": "still-intro", "job": "image", "shape": "16:9", "seen": "Clean studio desk in warm editorial side light."},
        ],
        "edit": {
            "fps": 30,
            "opener": {"device": "title", "duration_s": 2.5},
            "end_card": {
                "enabled": True,
                "duration_s": 4.0,
                "headline": "SUBSCRIBE FOR MORE",
                "cta": "Watch the architecture guide",
                "bullets": ["Multi-chapter caching", "16:9 safe margins"],
                "url": "openclips.ai",
            },
            "chapters": [
                {
                    "id": "hook-intro",
                    "title": "Opening Promise",
                    "visuals": [
                        {"id": "still-intro", "duration_s": 6.0, "framing": "full"},
                        {"id": "broll-1", "duration_s": 6.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "h1", "device": "title", "placement": "room", "start": 6.0, "end": 12.0, "headline": "THREE ARCHITECTURAL SHIFTS"},
                    ],
                },
                {
                    "id": "product-walkthrough",
                    "title": "Live Product Walkthrough",
                    "visuals": [
                        {"id": "ui-1", "duration_s": 6.0, "framing": "split"},
                        {"id": "ui-2", "duration_s": 6.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "s1", "device": "screen", "placement": "room", "start": 2.5, "end": 12.0, "headline": ch2_headline},
                    ],
                },
                {
                    "id": "takeaways",
                    "title": "Key Takeaways",
                    "visuals": [
                        {"id": "wrap-1", "duration_s": 4.0, "framing": "full"},
                        {"id": "wrap-2", "duration_s": 4.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "t1", "device": "list", "placement": "room", "start": 4.0, "end": 8.0, "headline": "NEXT STEPS", "items": ["SHIP", "MEASURE"]},
                    ],
                },
            ],
        },
    }


class TestPhase3LongFormEpisodeAndSyncE2E:
    def test_youtube_16_9_multi_chapter_episode_incremental_cache_verify_and_memory_loop(self, tmp_path, monkeypatch):
        corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
        render_calls, concat_calls = _install_fake_episode_engine(monkeypatch)
        ws = corekit.stage(tmp_path / "local_ws")

        acc = tools.call(ws, "account", {
            "action": "create", "name": "Alex YouTube Channel", "language": "sr",
            "presenter_mode": "real_person", "voice": {"strategy": "native"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]

        plan = _long_episode_plan(board)
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        assert not any("aspect" in str(w).lower() for w in checked["warnings"])
        run_id = checked["run"]["id"]

        # 0. Generate the 16:9 opening still via Money Gate & record manifest row
        gen = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert gen["ok"] and len(gen["started"]) == 1
        corekit.work(ws)
        rec = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert rec["ok"] and len(rec["recorded"]) == 1

        # 1. Full build + verify in one v2 call (`action: both`)
        res = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert res["ok"], res
        assert res["status"] == "ready"
        assert res["engine"]["engine"] == "hyperframes"
        assert res["engine"]["fallback"] is False
        assert res["chapters_rendered"] == ["hook-intro", "product-walkthrough", "takeaways"]
        assert res["chapters_cached"] == []
        assert len(render_calls) == 3
        assert len(concat_calls) == 1
        assert concat_calls[0]["parts"] == ["01-hook-intro.mp4", "02-product-walkthrough.mp4", "03-takeaways.mp4"]
        assert any(f.endswith("episode.json") for f in res["files"])
        assert any(f.endswith("chapters.txt") for f in res["files"])
        assert any("strips-" in f for f in res["files"])
        assert res["next"]["tool"] == "verdict"

        # Verify chapters.txt timestamps start at 00:00 with all 3 chapters
        acc_ws = ws.for_account(acc)
        txt = chapters.chapters_txt_file(acc_ws, run_id).read_text(encoding="utf-8").strip().splitlines()
        assert txt == [
            "00:00 Opening Promise",
            "00:12 Live Product Walkthrough",
            "00:24 Key Takeaways",
        ]
        # Verify final chapter has end card while chapters 1 and 2 do NOT
        ep_doc = chapters.read_episode(acc_ws, run_id)
        assert ep_doc["chapters"][0]["timeline"]["tracks"]["end_card"]["enabled"] is False
        assert ep_doc["chapters"][1]["timeline"]["tracks"]["end_card"]["enabled"] is False
        assert ep_doc["chapters"][2]["timeline"]["tracks"]["end_card"]["enabled"] is True

        # 2. Incremental chapter cache: edit ONLY chapter 2 and rebuild -> ONLY chapter 2 renders!
        updated_plan = _long_episode_plan(board, ch2_headline="REVENUE ANALYTICS V2")
        files.save_plan(acc_ws, run_id, updated_plan)
        rebuilt = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert rebuilt["ok"], rebuilt
        assert rebuilt["chapters_rendered"] == ["product-walkthrough"]
        assert rebuilt["chapters_cached"] == ["hook-intro", "takeaways"]
        assert len(render_calls) == 4   # 3 initial + ONLY 1 incremental rebuild!
        assert len(concat_calls) == 2   # re-joined cleanly with cached + rebuilt parts

        # 3. Verify updated output & record human verdict -> OpenClips reflection + FTS5 recall
        verified = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "verify"})
        assert verified["ok"] and verified["status"] == "ready"
        out_id = verified["next"]["args"]["output"]
        seen_sha = verified["next"]["args"]["seen"]

        verd = tools.call(ws, "verdict", {
            "account": acc, "run": run_id, "output": out_id, "seen": seen_sha,
            "status": "accepted",
            "said": "Odličan 16:9 long-form ritam poglavlja i čist UI ekran u drugom poglavlju.",
            "ratings": [{"part": "chapters", "rating": "good"}, {"part": "screens", "rating": "good"}],
        })
        assert verd["ok"], verd

        # Persist bounded ACCOUNT.md memory on local workspace before cloud transfer
        mem = tools.call(ws, "account", {
            "action": "memory_patch", "account": acc, "scope": "account", "mode": "replace",
            "content": "- 16:9 YouTube episodes: keep interactive UI screens crisp in chapter 2.",
            "reason": "approved long-form chapter cadence",
        })
        assert mem["ok"], mem

        # 4. Local -> Cloud Account Export/Import Sync -> Continue live over Cloud Streamable HTTP MCP!
        bundle_path = tmp_path / "alex-youtube.zip"
        exported = sync.export_account(ws, acc, bundle_path)
        assert exported["ok"] and exported["episodes"] >= 1 and board in exported["boards"]

        cloud_root = tmp_path / "cloud_tenants"
        cloud_tenant_dir = cloud_root / "ws-prod-163"
        cloud_ws = corekit.stage(cloud_tenant_dir)
        imported = sync.import_account(cloud_ws, bundle_path)
        assert imported["ok"] and imported["action"] == "imported" and imported["account_id"] == acc

        # Mount hardened Cloud Streamable HTTP MCP ASGI app over the imported cloud workspace
        test_bearer = "-".join(("test", "cloud", "e2e", "bearer"))
        app = mcp.http_app(
            mcp._multi_tenant_resolver(cloud_root),
            bearer_token=test_bearer,
            max_body_bytes=1_000_000,
            max_concurrent_per_tenant=4,
        )
        client = TestClient(app)

        # Readiness probe + X-Request-Id header
        ready_resp = client.get("/ready", headers={"X-Request-Id": "e2e-req-001"})
        assert ready_resp.status_code == 200
        assert ready_resp.json()["ready"] is True
        assert ready_resp.headers["x-request-id"] == "e2e-req-001"

        # Call `context` over Streamable HTTP MCP and confirm imported account + ACCOUNT.md + Board
        rpc_headers = {
            "Authorization": f"Bearer {test_bearer}",
            "X-Workspace-Id": "ws-prod-163",
            "X-Request-Id": "e2e-req-002",
        }
        ctx_resp = client.post("/mcp", headers=rpc_headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "context", "arguments": {"account": acc}},
        })
        assert ctx_resp.status_code == 200
        assert ctx_resp.headers["x-request-id"] == "e2e-req-002"
        ctx_payload = json.loads(ctx_resp.json()["result"]["content"][0]["text"])
        assert ctx_payload["ok"] is True
        assert "16:9 YouTube episodes" in ctx_payload["memory_snapshot"]["snapshot"]
        assert any(b["id"] == board for b in ctx_payload["boards"])

        # Call `account(action="recall")` over HTTP MCP -> finds the verdict recorded locally!
        rec_resp = client.post("/mcp", headers=rpc_headers, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "account", "arguments": {"action": "recall", "account": acc, "query": "long-form ritam"}},
        })
        assert rec_resp.status_code == 200
        rec_payload = json.loads(rec_resp.json()["result"]["content"][0]["text"])
        assert rec_payload["ok"] is True
        assert len(rec_payload["episodes"]) == 1
        assert "drugom poglavlju" in rec_payload["episodes"][0]["said"]


class TestPhase3CloudScaleCohesion:
    def test_cloud_storage_worker_manifest_elements_raw_and_concat_videos(self, tmp_path, monkeypatch):
        # 1. CloudStorage multi-tenant isolation + Storage protocol compliance
        store = cloud_storage.InMemoryObjectStore(bucket="openclips-prod")
        tenant_a = cloud_storage.CloudStorage(store, tenant_id="ws-163")
        tenant_b = cloud_storage.CloudStorage(store, tenant_id="ws-999")
        assert isinstance(tenant_a, Storage)
        tenant_a.write_json("accounts/a_00000001/account.json", {"name": "Tenant A"})
        assert tenant_a.exists("accounts/a_00000001/account.json")
        assert not tenant_b.exists("accounts/a_00000001/account.json")
        assert tenant_a.signed_read_url("accounts/a_00000001/account.json").startswith("https://")

        # 2. Cloud Linux render worker manifest verifies real bundled font shelf checksums
        manifest = cloud_renderer.worker_manifest()
        assert manifest["os"] == "linux"
        assert manifest["font_shelf"]["machine_fonts_allowed"] is False
        assert manifest["all_fonts_verified"] is True
        assert manifest["engines"]["default"]["version"] == video_engine.EFFECTCRAFT_VERSION
        assert manifest["engines"]["html_fallback"]["version"] == video_engine.HYPERFRAMES_VERSION

        # 3. OpenClips Elements ref + per-job `raw: True` end-to-end prepare/submit contract
        ref = openclips_api.element_ref(88, 3)
        assert ref == "element:88:look:3"
        rec = {"api_id": "seedream-5.0-flash", "makes": {"sizes": {"16:9": "2560x1440"}}}
        prepared = openclips_api.prepare(rec, {
            "prompt": "Editorial keynote studio scene.",
            "shape": "16:9",
            "raw": True,
            "element_refs": [ref],
        })
        assert prepared["raw"] is True
        assert prepared["element_refs"] == ["element:88:look:3"]

        # 4. `video_engine.concat_videos` invokes ffmpeg concat demuxer cleanly with lossless copy
        p1 = tmp_path / "01-intro.mp4"
        p2 = tmp_path / "02-demo.mp4"
        p1.write_bytes(mp4(5.0, 1920, 1080))
        p2.write_bytes(mp4(5.0, 1920, 1080))
        ffmpeg_cmds: list[list[str]] = []

        def fake_ffmpeg(args: list[str], *, timeout: float = 600):
            ffmpeg_cmds.append(list(args))
            out_target = Path(args[-1])
            out_target.write_bytes(mp4(10.0, 1920, 1080))
            return subprocess.CompletedProcess(args, 0, "", "")

        monkeypatch.setattr(video_engine, "_run_ffmpeg", fake_ffmpeg)
        monkeypatch.setattr(video_engine, "probe_video", lambda p: {
            "width": 1920, "height": 1080, "fps": 30.0, "duration_s": 10.0, "has_audio": True, "codec": "h264", "bytes": p.stat().st_size,
        })
        joined = video_engine.concat_videos([p1, p2], tmp_path / "master.mp4", work_dir=tmp_path / "work")
        assert joined["parts"] == 2 and joined["width"] == 1920 and joined["duration_s"] == 10.0
        assert "-f" in ffmpeg_cmds[0] and "concat" in ffmpeg_cmds[0] and "-c" in ffmpeg_cmds[0] and "copy" in ffmpeg_cmds[0]
