"""What the files of a run say: where each item of its plan stands, what the plan costs as it
would be sent now, what is made, and what is stale.

Nothing here is stored as a state. A paid item is **current** when a job of the run that is not
at a dead end holds the very request that the item would send now. Else a yes starts it, in a new
round, so no file that a model made is written over. `run.json` keeps each take that a yes asked
for, with the job that makes it and the digests that it is made from; the manifest gets the
take's row once its file is in the workspace.

The estimate covers every paid item of the plan as it would be sent now, the made ones too, and
names the plan's digest and the fingerprint of each thing of the board that the plan stands on.
So its digest is the same before and after its yes paid: the same yes again finds every request
already started. `to_pay_usd` is what a yes would still start.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from adapters import audio as audio_adapter, face, pictures, video_engine
from core import files, jobs, media, outputs, plans, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

DEAD = ("refused", "failed")   # a job that ended with no file: its yes is used up
UNRECORDED = "made, and not in the manifest yet"   # the state of an item between its job's end and its row


def scope(run_id: str) -> str:
    """A run as the scope of its paid jobs: its folder, from the workspace's root."""
    return outputs.scope(run_id)


LETTERS = "abcdefghijklmnopqrstuvwxyz"[:files.MOST_TAKES]   # the takes of one round of an item


def take_id(item: str, round_: int, letter: str = "a") -> str:
    """The name of one take of an item, which its row and its file carry. A round is never used twice."""
    return f"{item}-r{round_}-{letter}"


def reused_row_id(item: str, sha: str) -> str:
    """Stable manifest row id for an item explicitly reused from an earlier Run."""
    return f"{item}-reused-{sha[:8]}"


def materialize_reused(ws: Workspace, run_id: str, checked: dict) -> list[dict]:
    """Copy verified reused artifacts into this run's `raw/` folder and record $0 manifest rows.
    Idempotent: existing rows with matching files on disk are kept without rewriting.
    Caller holds the run lease."""
    manifest = files.manifest(ws, run_id)
    known = {row["id"]: row for row in manifest["rows"]}
    new: list[dict] = []
    for paid in checked.get("paid") or ():
        reused = paid.get("reused")
        if not isinstance(reused, dict):
            continue
        rid = reused_row_id(paid["item"], reused["sha256"])
        src_path = ws.path(reused["source_rel"])
        if not src_path.is_file():
            continue
        ext = src_path.suffix or Path(str(reused.get("file") or "")).suffix
        dest = ws.path(scope(run_id), "raw", f"{rid}{ext}")
        if not dest.is_file() or files.sha256(dest) != reused["sha256"]:
            ws.write(dest, src_path.read_bytes())
        if rid in known:
            continue
        row = {
            "id": rid,
            "item": paid["item"],
            "job": paid["kind"],
            "source": "reused",
            "reused_from": {"run": reused["run"], "row": reused["row"], "sha256": reused["sha256"]},
            "file": dest.relative_to(ws.path(scope(run_id))).as_posix(),
            "sha256": reused["sha256"],
            "bytes": dest.stat().st_size,
            "width": reused.get("width"),
            "height": reused.get("height"),
            **({"seconds": reused["seconds"]} if reused.get("seconds") is not None else {}),
            **(reused.get("meta") or {}),
            "model": reused.get("model") or paid["model"],
            "usd": 0.0,
            "record": reused.get("film") or f"reused:{reused['run']}/{reused['row']}",
            "from": {**made_from(checked, paid, ()), "item": reused.get("made_from") or paid["digest"]},   # what the take says, also when the item changed
            "at": workspace.now(),
        }
        new.append(row)
        known[rid] = row
    if new:
        files.save_manifest(ws, run_id, {**manifest, "rows": manifest["rows"] + new})
    return new


def _resolve_manifest_row(run: dict, rows_by_id: dict[str, dict], item_id: str, *, require_pick: bool = False) -> dict | None:
    """Return the active manifest row for `item_id` (honouring pick when required or recorded)."""
    picked = (run.get("picks") or {}).get(item_id)
    if picked and picked.get("row") in rows_by_id:
        row = rows_by_id[picked["row"]]
        if row.get("sha256") == picked.get("sha256"):
            return row
    if require_pick:
        return None
    for row in reversed(list(rows_by_id.values())):
        if row.get("item") == item_id:
            return row
    return None


def materialize_derived(ws: Workspace, run_id: str, run: dict, checked: dict) -> list[dict]:
    """Deterministically materialize zero-cost `crop` and `paste` image items into `manifest.json`
    whenever their upstream source photo or manifest rows are present on disk."""
    manifest = files.manifest(ws, run_id)
    rows_by_id = {row["id"]: row for row in manifest["rows"]}
    by_item_paid = {p["item"]: p for p in checked.get("paid") or ()}
    sc = scope(run_id)
    new_rows: list[dict] = []

    def _resolve_src(item_ref: str | None, file_ref: dict | None) -> tuple[Path, str, str | None, dict | None] | None:
        if isinstance(file_ref, dict) and file_ref.get("file"):
            p = ws.path(file_ref["file"])
            if p.is_file():
                return p, files.sha256(p), None, None
            return None
        if not item_ref:
            return None
        up_paid = by_item_paid.get(item_ref) or {}
        row = _resolve_manifest_row(run, rows_by_id, item_ref, require_pick=bool(up_paid.get("pick")))
        if row is None:
            return None
        p = ws.path(sc, row["file"])
        if not p.is_file():
            return None
        return p, row["sha256"], row["id"], row

    for paid in checked.get("paid") or ():
        derived = paid.get("derived")
        if not isinstance(derived, dict):
            continue
        kind = derived.get("kind")
        if kind == "crop":
            src = _resolve_src(derived.get("source_image"), derived.get("source_file"))
            if src is None:
                continue
            src_path, src_sha, src_rid, _ = src
            key_sha = files.digest({"item": paid["digest"], "src": src_sha})[:8]
            rid = f"{paid['item']}-derived-{key_sha}"
            rel_dst = f"raw/{rid}.png"
            dst_path = ws.path(sc, rel_dst)
            if rid in rows_by_id and dst_path.is_file():
                continue
            crop_cfg = derived["crop"]
            meta = pictures.crop_zoom(
                src_path,
                dst_path,
                cx=float(crop_cfg["cx"]),
                top=float(crop_cfg["top"]),
                width=float(crop_cfg["width"]),
            )
            blob = dst_path.read_bytes()
            w, h = media.size(blob) or (None, None)
            used = [src_rid] if src_rid else []
            row = {
                "id": rid,
                "item": paid["item"],
                "job": "image",
                "source": "derived",
                "file": rel_dst,
                "sha256": files.sha256(dst_path),
                "bytes": dst_path.stat().st_size,
                "width": w,
                "height": h,
                "crop_box": meta,
                "model": paid["model"],
                "usd": 0.0,
                "record": "derived",
                "from": made_from(checked, paid, used),
                "at": workspace.now(),
            }
            rows_by_id[rid] = row
            new_rows.append(row)
        elif kind == "paste":
            wide = _resolve_src(derived.get("wide"), derived.get("wide_file"))
            close = _resolve_src(derived.get("close"), derived.get("close_file"))
            if wide is None or close is None:
                continue
            wide_path, wide_sha, wide_rid, _ = wide
            close_path, close_sha, close_rid, _ = close
            box_arg = None
            box_sig = None
            crop_rid = None
            if derived.get("from_crop"):
                crop_src = _resolve_src(derived["from_crop"], None)
                if crop_src is None:
                    continue
                crop_path, _, crop_rid, crop_row = crop_src
                box_file = crop_path.with_suffix(".box.json")
                if box_file.is_file():
                    box_arg = box_file
                    box_sig = files.sha256(box_file)
                elif isinstance((crop_row or {}).get("crop_box"), dict) and crop_row["crop_box"].get("box"):
                    box_arg = list(crop_row["crop_box"]["box"])
                    box_sig = box_arg
                else:
                    continue
            elif derived.get("box"):
                box_arg = list(derived["box"])
                box_sig = box_arg
            else:
                continue
            key_sha = files.digest({
                "item": paid["digest"],
                "wide": wide_sha,
                "close": close_sha,
                "box": box_sig,
            })[:8]
            rid = f"{paid['item']}-derived-{key_sha}"
            rel_dst = f"raw/{rid}.png"
            dst_path = ws.path(sc, rel_dst)
            if rid in rows_by_id and dst_path.is_file():
                continue
            pictures.paste_zoom(
                wide_path,
                close_path,
                box_arg,
                dst_path,
                feather=float(derived.get("feather", 0.03)),
            )
            blob = dst_path.read_bytes()
            w, h = media.size(blob) or (None, None)
            used = [r for r in (wide_rid, close_rid, crop_rid) if r]
            row = {
                "id": rid,
                "item": paid["item"],
                "job": "image",
                "source": "derived",
                "file": rel_dst,
                "sha256": files.sha256(dst_path),
                "bytes": dst_path.stat().st_size,
                "width": w,
                "height": h,
                "model": paid["model"],
                "usd": 0.0,
                "record": "derived",
                "from": made_from(checked, paid, used),
                "at": workspace.now(),
            }
            rows_by_id[rid] = row
            new_rows.append(row)

    if new_rows:
        files.save_manifest(ws, run_id, {**manifest, "rows": [*manifest["rows"], *new_rows]})
    return new_rows


def _ask(run_id: str, paid: dict, round_: int, letter: str, job: dict) -> dict:
    """What one take of a paid item asks of the gate."""
    return {"item": paid["item"], "take": f"r{round_}-{letter}", "letter": letter, "kind": paid["kind"], "model": paid["model"], "job": job,
            "faces": paid.get("faces", False), "frame_faces": paid.get("frame_faces", False),
            "end_frame_faces": paid.get("end_frame_faces", False),
            "makes": f"{scope(run_id)}/raw/{take_id(paid['item'], round_, letter)}"}


def stand(ws: Workspace, run: dict, plan: dict, checked: dict, live: jobs.Asking | None = None, keep: bool = True) -> dict:
    """Where a run stands for a plan that passed its check: each item's state, the estimate, and
    the requests that a yes would start (`sends`, each with the take it would be). `live` and
    `keep` say whether live prices are asked for and kept (`jobs.quote`).

    The kinds of job are made in their one order: a request of a later kind waits (`waits`)
    while an item of an earlier kind is not made, and the same yes starts it on a later call. A
    clip that starts on a still waits for that still, and for the person's pick of it where its
    item asks for one. Until then its request has no first frame: it is priced, and no yes pays
    it. Once the still is there, the clip's request holds it, and so the estimate is another one,
    with the still among the files that leave: a yes names the files that leave."""
    found = jobs.records(ws, scope(run["id"]))
    by_id = {job["id"]: job for job in found}
    rows = {row["id"]: row for row in files.manifest(ws, run["id"])["rows"]}
    order = sorted(checked["paid"], key=lambda paid: files.JOBS.index(paid["kind"]))   # a still before the clip that starts on it
    asks, state = [], {}
    for paid in order:
        job, waits, used = paid["job"], None, []
        if paid.get("reused"):
            reused = paid["reused"]
            rid = reused_row_id(paid["item"], reused["sha256"])
            avoided = float(reused.get("usd") or 0.0)
            try:
                hyp_gate, _ = jobs.quote(ws, scope(run["id"]), [_ask(run["id"], paid, 1, "a", job)])
                avoided = max(avoided, float(hyp_gate.get("total_usd") or 0.0))
            except Exception:
                pass
            state[paid["item"]] = {
                "round": 1,
                "slots": {},
                "waits": None,
                "rows": [],
                "current": [{"id": rid}],
                "takes": 1,
                "pick": False,
                "kind": paid["kind"],
                "reused": reused,
                "reused_row": rid,
                "saved_usd": round(avoided, 4),
            }
            continue
        if paid.get("derived"):
            derived = paid["derived"]
            d_kind = derived.get("kind")
            sc = scope(run["id"])

            def _dep_ready(dep_id: str | None, dep_file: dict | None) -> tuple[str | None, str | None]:
                if isinstance(dep_file, dict) and dep_file.get("file"):
                    p = ws.path(dep_file["file"])
                    return (files.sha256(p), None) if p.is_file() else (None, dep_file["file"])
                if not dep_id:
                    return None, None
                up = state.get(dep_id) or {}
                if up.get("reused"):
                    r_row = rows.get(up["reused_row"])
                    return (r_row["sha256"] if r_row else up["reused"]["sha256"]), None
                if up.get("derived"):
                    rid_d = up.get("derived_row")
                    return (rows[rid_d]["sha256"], None) if (rid_d and rid_d in rows) else (None, dep_id)
                picked_d = (run.get("picks") or {}).get(dep_id)
                if up.get("pick"):
                    ready_d = [t for t in up.get("current", ()) if t["id"] in rows and picked_d and t["id"] == picked_d["row"] and rows[t["id"]]["sha256"] == picked_d["sha256"]]
                else:
                    ready_d = [t for t in up.get("current", ()) if t["id"] in rows]
                if not ready_d:
                    return None, dep_id
                return rows[ready_d[0]["id"]]["sha256"], None

            d_rid = None
            d_wait = None
            if d_kind == "crop":
                src_sha, miss = _dep_ready(derived.get("source_image"), derived.get("source_file"))
                if src_sha is None:
                    d_wait = {"for": "derived", "item": miss or derived.get("source_image")}
                else:
                    cand_rid = f"{paid['item']}-derived-{files.digest({'item': paid['digest'], 'src': src_sha})[:8]}"
                    if cand_rid in rows and ws.path(sc, rows[cand_rid]["file"]).is_file():
                        d_rid = cand_rid
                    else:
                        d_wait = {"for": "derived", "item": paid["item"]}
            elif d_kind == "paste":
                w_sha, w_miss = _dep_ready(derived.get("wide"), derived.get("wide_file"))
                c_sha, c_miss = _dep_ready(derived.get("close"), derived.get("close_file"))
                box_sig = None
                b_miss = None
                if derived.get("from_crop"):
                    up_c = state.get(derived["from_crop"]) or {}
                    c_row_id = up_c.get("derived_row") or (up_c.get("current", [{}])[0].get("id") if up_c.get("current") else None)
                    c_row = rows.get(c_row_id) if c_row_id else None
                    if c_row is None:
                        b_miss = derived["from_crop"]
                    else:
                        bfile = ws.path(sc, c_row["file"]).with_suffix(".box.json")
                        if bfile.is_file():
                            box_sig = files.sha256(bfile)
                        elif isinstance(c_row.get("crop_box"), dict) and c_row["crop_box"].get("box"):
                            box_sig = list(c_row["crop_box"]["box"])
                        else:
                            b_miss = derived["from_crop"]
                elif derived.get("box"):
                    box_sig = list(derived["box"])
                if w_sha is None:
                    d_wait = {"for": "derived", "item": w_miss or derived.get("wide")}
                elif c_sha is None:
                    d_wait = {"for": "derived", "item": c_miss or derived.get("close")}
                elif box_sig is None:
                    d_wait = {"for": "derived", "item": b_miss or derived.get("from_crop")}
                else:
                    cand_rid = f"{paid['item']}-derived-{files.digest({'item': paid['digest'], 'wide': w_sha, 'close': c_sha, 'box': box_sig})[:8]}"
                    if cand_rid in rows and ws.path(sc, rows[cand_rid]["file"]).is_file():
                        d_rid = cand_rid
                    else:
                        d_wait = {"for": "derived", "item": paid["item"]}
            state[paid["item"]] = {
                "round": 1,
                "slots": {},
                "waits": d_wait,
                "rows": [],
                "current": [{"id": d_rid}] if d_rid else [],
                "takes": 1,
                "pick": False,
                "kind": paid["kind"],
                "derived": derived,
                "derived_row": d_rid,
            }
            continue

        def _resolve_still_ref(ref_id: str, wait_kind: str) -> tuple[dict | None, str | None, dict | None]:
            still = state[ref_id]
            picked = (run.get("picks") or {}).get(ref_id)
            if still.get("reused"):
                r_row = rows.get(still["reused_row"])
                if r_row is not None:
                    return {"file": f"{scope(run['id'])}/{r_row['file']}", "sha256": r_row["sha256"]}, r_row["id"], None
                return {"file": still["reused"]["source_rel"], "sha256": still["reused"]["sha256"]}, still["reused_row"], None
            if still.get("derived"):
                rid_d = still.get("derived_row")
                if rid_d and rid_d in rows:
                    row_d = rows[rid_d]
                    return {"file": f"{scope(run['id'])}/{row_d['file']}", "sha256": row_d["sha256"]}, row_d["id"], None
                return None, None, {"for": wait_kind, "item": ref_id}
            if still.get("pick"):
                ready_s = [take for take in still["current"] if take["id"] in rows and picked and take["id"] == picked["row"]
                           and rows[take["id"]]["sha256"] == picked["sha256"]]
            else:
                ready_s = [take for take in still["current"] if take["id"] in rows]
            if not ready_s:
                return None, None, {"for": "pick" if still.get("pick") else wait_kind, "item": ref_id}
            row_s = rows[ready_s[0]["id"]]
            return {"file": f"{scope(run['id'])}/{row_s['file']}", "sha256": row_s["sha256"]}, row_s["id"], None

        if paid.get("source_image") or paid.get("source_file"):
            if paid.get("source_file"):
                src_pic = dict(paid["source_file"])
                src_rid, src_wait = None, None
            else:
                src_pic, src_rid, src_wait = _resolve_still_ref(paid["source_image"], "source_image")
            if src_pic is None:
                waits = waits or src_wait
                # An edit will consume one input even before its source has a file.
                # Price that dependency without inventing an upload or disclosing a path.
                job = {**job, "pending_pictures": 1}
            else:
                if paid.get("crop"):
                    crop_cfg = paid["crop"]
                    crop_name = f"{paid['item']}-src-{files.digest({'sha': src_pic['sha256'], 'crop': crop_cfg})[:8]}.png"
                    crop_dst = files.edit_folder(ws, run["id"]) / crop_name
                    if not crop_dst.is_file():
                        pictures.crop_zoom(
                            ws.path(src_pic["file"]),
                            crop_dst,
                            cx=float(crop_cfg["cx"]),
                            top=float(crop_cfg["top"]),
                            width=float(crop_cfg["width"]),
                        )
                    src_pic = {"file": ws.rel(crop_dst), "sha256": files.sha256(crop_dst)}
                job = {**job, "pictures": [{**src_pic, "role": "reference"}, *(job.get("pictures") or ())]}
                if src_rid:
                    used.append(src_rid)
        if paid.get("frame"):
            frame_pic, frame_rid, frame_wait = _resolve_still_ref(paid["frame"], "pick")
            if frame_pic is None:
                waits = waits or frame_wait
            else:
                if paid.get("frame_as_ref"):
                    job = {**job, "pictures": [{**frame_pic, "role": "reference"}, *(job.get("pictures") or ())]}
                else:
                    job = {**job, "frame": frame_pic}
                if frame_rid:
                    used.append(frame_rid)
        if paid.get("end_frame"):
            end_pic, end_rid, end_wait = _resolve_still_ref(paid["end_frame"], "end_frame")
            if end_pic is None:
                waits = waits or end_wait
            else:
                job = {**job, "end_frame": end_pic}
                if end_rid:
                    used.append(end_rid)
        if paid.get("ref"):
            upstream = state[paid["ref"]]
            if upstream.get("reused"):
                r_row = rows.get(upstream["reused_row"])
                if r_row is not None:
                    ref_file, ref_sha, ref_sec = f"{scope(run['id'])}/{r_row['file']}", r_row["sha256"], r_row.get("seconds")
                    used.append(r_row["id"])
                else:
                    ref_file, ref_sha, ref_sec = upstream["reused"]["source_rel"], upstream["reused"]["sha256"], upstream["reused"].get("seconds")
                    used.append(upstream["reused_row"])
                job = {
                    **job,
                    "audio": {"file": ref_file, "sha256": ref_sha},
                    **({"seconds": ref_sec} if ref_sec else {}),
                }
            else:
                picked = (run.get("picks") or {}).get(paid["ref"])
                if upstream.get("pick"):
                    ready_src = [take for take in upstream["current"] if take["id"] in rows and picked and take["id"] == picked["row"]
                                 and rows[take["id"]]["sha256"] == picked["sha256"]]
                else:
                    ready_src = [take for take in upstream["current"] if take["id"] in rows]
                if not ready_src:
                    waits = waits or {"for": "ref", "item": paid["ref"]}
                else:
                    row = rows[ready_src[0]["id"]]
                    job = {
                        **job,
                        "audio": {"file": f"{scope(run['id'])}/{row['file']}", "sha256": row["sha256"]},
                        **({"seconds": row["seconds"]} if row.get("seconds") else {}),
                    }
                    used.append(row["id"])
        if paid.get("audio_ref"):
            upstream_a = state[paid["audio_ref"]]
            audio_ready_meta: tuple[str, str, float | None, str] | None = None
            if upstream_a.get("reused"):
                r_row = rows.get(upstream_a["reused_row"])
                if r_row is not None:
                    audio_ready_meta = (f"{scope(run['id'])}/{r_row['file']}", r_row["sha256"], r_row.get("seconds"), r_row["id"])
                else:
                    audio_ready_meta = (
                        upstream_a["reused"]["source_rel"],
                        upstream_a["reused"]["sha256"],
                        upstream_a["reused"].get("seconds"),
                        upstream_a["reused_row"],
                    )
            else:
                picked_a = (run.get("picks") or {}).get(paid["audio_ref"])
                if upstream_a.get("pick"):
                    ready_a = [take for take in upstream_a["current"] if take["id"] in rows and picked_a and take["id"] == picked_a["row"]
                               and rows[take["id"]]["sha256"] == picked_a["sha256"]]
                else:
                    ready_a = [take for take in upstream_a["current"] if take["id"] in rows]
                if ready_a:
                    row = rows[ready_a[0]["id"]]
                    audio_ready_meta = (f"{scope(run['id'])}/{row['file']}", row["sha256"], row.get("seconds"), row["id"])
            if audio_ready_meta is None:
                waits = waits or {"for": "audio_ref", "item": paid["audio_ref"]}
            else:
                audio_rel, audio_sha, audio_secs, audio_row_id = audio_ready_meta
                if paid.get("tight_cut"):
                    src_audio = ws.path(audio_rel)
                    if src_audio.is_file():
                        pause_max = float(paid.get("pause_max_s") or 0.25)
                        tight_name = f"{paid['audio_ref']}-tight-{audio_sha[:10]}.wav"
                        tight_path = files.edit_folder(ws, run["id"]) / tight_name
                        if not tight_path.is_file():
                            tight_path.parent.mkdir(parents=True, exist_ok=True)
                            try:
                                res_tc = audio_adapter.apply_tight_cuts(
                                    src_audio, tight_path, max_pause_s=pause_max,
                                )
                                audio_secs = res_tc.get("trimmed_s") or audio_secs
                            except Exception:
                                tight_path.unlink(missing_ok=True)
                        if tight_path.is_file():
                            audio_rel = ws.rel(tight_path)
                            audio_sha = files.sha256(tight_path)
                            measured_tc = audio_adapter.probe_duration(tight_path)
                            if measured_tc:
                                audio_secs = measured_tc
                job = {
                    **job,
                    "audio": {"file": audio_rel, "sha256": audio_sha},
                    **({"seconds": audio_secs} if audio_secs else {}),
                }
                used.append(audio_row_id)
        if paid.get("video_ref"):
            upstream_v = state[paid["video_ref"]]
            if upstream_v.get("reused"):
                r_row = rows.get(upstream_v["reused_row"])
                if r_row is not None:
                    job = {**job, "video": {"file": f"{scope(run['id'])}/{r_row['file']}", "sha256": r_row["sha256"]}}
                    used.append(r_row["id"])
                else:
                    job = {**job, "video": {"file": upstream_v["reused"]["source_rel"], "sha256": upstream_v["reused"]["sha256"]}}
                    used.append(upstream_v["reused_row"])
            else:
                picked_v = (run.get("picks") or {}).get(paid["video_ref"])
                if upstream_v.get("pick"):
                    ready_v = [take for take in upstream_v["current"] if take["id"] in rows and picked_v and take["id"] == picked_v["row"]
                               and rows[take["id"]]["sha256"] == picked_v["sha256"]]
                else:
                    ready_v = [take for take in upstream_v["current"] if take["id"] in rows]
                if not ready_v:
                    waits = waits or {"for": "video_ref", "item": paid["video_ref"]}
                else:
                    row = rows[ready_v[0]["id"]]
                    job = {**job, "video": {"file": f"{scope(run['id'])}/{row['file']}", "sha256": row["sha256"]}}
                    used.append(row["id"])
        mine = [take for take in run["takes"] if take["item"] == paid["item"]]
        round_ = max((take["round"] for take in mine), default=0) + 1   # a new take gets a round that was never used
        slots = {}
        words_alone = job
        for n, letter in enumerate(LETTERS[:paid["takes"]], 1):
            # Several voices from the same words are the same request, and the service answers one request with one voice.
            job = {**words_alone, "take": n} if n > 1 and paid["kind"] == "voice" else words_alone
            theirs = [take for take in mine if take.get("letter", "a") == letter]
            current = next((take for take in reversed(theirs) if take["job"] in by_id and _alive(ws, by_id[take["job"]])
                            and by_id[take["job"]]["key"] == _key(ws, run["id"], paid, take["round"], letter, job)), None)
            if current is None and paid.get("compose_panel_decoupled"):
                # Editing only downstream panel logo options (`logo_placement`, `logo_pill_bg`, `logo_max_width_pct`,
                # or removing/adding `panel.assets`) must re-composite for $0.00 instead of re-paying image generation
                # whenever the image item itself, board style, bound picture set, and model are unchanged.
                want_from = made_from(checked, paid, used)
                want_pic_shas = {p["sha256"] for p in (job.get("pictures") or ()) if isinstance(p, dict) and p.get("sha256")}
                current = next(
                    (
                        take for take in reversed(theirs)
                        if take["job"] in by_id
                        and by_id[take["job"]].get("state") == "done"
                        and _alive(ws, by_id[take["job"]])
                        and by_id[take["job"]].get("model") == paid["model"]
                        and take.get("from") == want_from
                        and {
                            lv["sha256"]
                            for lv in (by_id[take["job"]].get("leaves") or ())
                            if isinstance(lv, dict) and lv.get("sha256")
                        } == want_pic_shas
                    ),
                    None,
                )
            made = [take for take in theirs if take["id"] in rows]
            last = by_id.get(theirs[-1]["job"]) if theirs else None
            # The newest take has no job: the call that wrote it was cut off before the job's record. Nothing was sent
            # under its name, so the take keeps it, and the estimate is the one that its yes named.
            left = theirs[-1] if theirs and not current and last is None else None
            slots[letter] = {"take": current, "job": by_id[current["job"]] if current else None, "left": left,
                             "round": current["round"] if current else left["round"] if left else round_,
                             "stale": made[-1] if made and not current else None,
                             "no": last if last and last["state"] in DEAD and not current else None}
            asks.append({**_ask(run["id"], paid, slots[letter]["round"], letter, job),
                         "paid": slots[letter]["job"], "stopped": slots[letter]["no"]})
        current = [slot["take"] for slot in slots.values() if slot["job"] is not None and slot["job"]["state"] == "done"]
        state[paid["item"]] = {"round": round_, "slots": slots, "waits": waits, "rows": used, "current": current,
                               "takes": paid["takes"], "pick": paid.get("pick", False), "kind": paid["kind"]}
    gate, sends = jobs.quote(ws, scope(run["id"]), asks, live, keep)
    # The first kind of job that still has an item to make: a request of a later kind waits for it.
    # `speech` and `sfx` depend only on explicit refs, and optional `music` must never stall unrelated
    # `video` / `presenter` takes (e.g., if music fails or is refused by a provider).
    open_ = [
        files.JOBS.index(at["kind"])
        for at in state.values()
        if len(at["current"]) < at["takes"] and at["kind"] != "music"
    ]
    first = min(open_, default=len(files.JOBS))
    for send in sends:
        at = state[send["ask"]["item"]]
        slot = at["slots"][send["ask"]["letter"]]
        order_wait = (
            None
            if at["kind"] in ("speech", "sfx") and at["waits"] is None
            else ({"for": "order", "kind": files.JOBS[first]} if files.JOBS.index(at["kind"]) > first else None)
        )
        send["slot"], send["waits"] = slot, at["waits"] or order_wait
    lines, items = [], []
    by_item = {}
    for row, send in zip(gate["rows"], sends):
        by_item.setdefault(row["item"], []).append((row, send))
    for item in plan["items"]:
        if item["id"] in state and state[item["id"]].get("reused"):
            at = state[item["id"]]
            reused = at["reused"]
            rid = at["reused_row"]
            rf_meta = {"run": reused["run"], "row": reused["row"], "sha256": reused["sha256"]}
            lines.append({
                "item": item["id"],
                "take": "reused",
                "kind": item["job"],
                "model": reused.get("model"),
                "provider": None,
                "usd": 0.0,
                "basis": f"reused from {reused['run']}/{reused['row']}",
                "price_read": None,
                "pays": False,
                "waits": None,
                "leaves": [],
                "reused_from": rf_meta,
            })
            mat_row = rows.get(rid)
            mat_exists = bool(mat_row and ws.path(scope(run["id"]), mat_row["file"]).is_file())
            item_rows = [r["id"] for r in rows.values() if r["item"] == item["id"]]
            items.append({
                "id": item["id"],
                "job": item["job"],
                "state": "made" if mat_exists else "stale" if mat_row else "made",
                "row": rid if mat_exists else None,
                "current": [rid] if mat_exists else [],
                "waits": None,
                "rows": item_rows,
                "reused_from": rf_meta,
            })
            continue
        if item["id"] in state and state[item["id"]].get("derived"):
            at = state[item["id"]]
            d_rid = at.get("derived_row")
            d_exists = bool(d_rid and d_rid in rows and ws.path(scope(run["id"]), rows[d_rid]["file"]).is_file())
            item_rows = [r["id"] for r in rows.values() if r["item"] == item["id"]]
            lines.append({
                "item": item["id"],
                "take": "derived",
                "kind": item["job"],
                "model": f"deterministic-{at['derived']['kind']}",
                "provider": None,
                "usd": 0.0,
                "basis": "deterministic",
                "price_read": None,
                "pays": False,
                "waits": _waits(at["waits"]) if not d_exists else None,
                "leaves": [],
            })
            items.append({
                "id": item["id"],
                "job": item["job"],
                "state": "made" if d_exists else "waits",
                "row": d_rid if d_exists else None,
                "current": [d_rid] if d_exists else [],
                "waits": None if d_exists else at["waits"],
                "rows": item_rows,
            })
            continue
        if item["id"] not in by_item:   # a model makes none of it: `edit` lays it out, and that is free
            lines.append({"item": item["id"], "take": None, "kind": item["job"], "model": None, "provider": None, "usd": 0.0,
                          "basis": "free", "price_read": None, "pays": False, "waits": None, "leaves": []})
            items.append({"id": item["id"], "job": item["job"], "state": "free", "row": None, "rows": [], "current": [], "waits": None})
            continue
        at, stands = state[item["id"]], []
        for row, send in by_item[item["id"]]:
            slot, frame = send["slot"], _on_frame(send)
            lines.append({**row, "pays": slot["take"] is None and not frame, "waits": _waits(send["waits"]) if slot["take"] is None else None,
                          "leaves": [gone["file"] for gone in send["leaves"]]})
            if slot["job"] is None:
                stands.append("stale" if slot["stale"] else "waits" if frame else "to pay")
            elif slot["job"]["state"] == "done":
                stands.append("made" if slot["take"]["id"] in rows else UNRECORDED)
            else:
                stands.append("uncertain" if slot["job"]["state"] == "uncertain" else "on its way")
        recorded = [take["id"] for take in at["current"] if take["id"] in rows]
        picked = (run.get("picks") or {}).get(item["id"])
        # `row` is the row of the plan as it is now: its one take, or the take that the person picked.
        # An older row of the item stays in the manifest as what was made before.
        one = recorded[0] if at["takes"] == 1 and recorded else picked["row"] if picked and picked["row"] in recorded else None
        items.append({"id": item["id"], "job": item["job"], "state": next(s for s in STANDS if s in stands), "row": one,
                      "current": recorded, "waits": at["waits"],
                      "rows": [take["id"] for take in run["takes"] if take["item"] == item["id"] and take["id"] in rows]})
    left = [send for send in sends if send["slot"]["take"] is None and not _on_frame(send)]
    seen = []   # one file that goes with two requests leaves once
    for gone in gate["leaves"]:
        seen += [gone] if gone not in seen else []
    reused_items = [
        {
            "item": item_id,
            "run": at["reused"]["run"],
            "row": at["reused"]["row"],
            "sha256": at["reused"]["sha256"],
            "saved_usd": at["saved_usd"],
        }
        for item_id, at in state.items()
        if at.get("reused")
    ]
    saved_usd = round(sum(entry["saved_usd"] for entry in reused_items), 4)
    digest_payload = {"gate": gate["digest"], "plan": checked["digest"], "board": checked["seen"]}
    if reused_items:
        digest_payload["reused"] = [(e["item"], e["run"], e["row"], e["sha256"]) for e in reused_items]
    estimate = {
        "digest": files.digest(digest_payload)[:16],
        "plan": checked["digest"],
        "board": checked["seen"],
        "total_usd": gate["total_usd"],
        "to_pay_usd": round(sum(send["usd"] for send in left), 4),
        **({"saved_usd": saved_usd, "reused_items": reused_items} if reused_items else {}),
        "rows": lines,
        "leaves": seen,
        **({"note": said} if (said := jobs.note(lines)) else {}),
    }
    ready, deferred = _ready_wave(left, found)
    return {"estimate": estimate, "sends": left, "ready": ready, "deferred": deferred, "items": items, "state": state}


def to_start(estimate: dict) -> float:
    """What the work of an estimate that is not started yet costs, with what waits for a pick."""
    return round(sum(row["usd"] for row in estimate["rows"] if row["pays"] or row["waits"]), 4)


def rest_approved(ws: Workspace, run: dict, estimate: dict) -> float:
    """How much of the work that is not started yet the saved yes still covers: nothing once the plan was changed beyond it. The
    budget of an Account keeps that much free (`jobs.keep_at_most`)."""
    saved = run.get("approval")
    if not isinstance(saved, dict) or not isinstance(saved.get("ceiling_usd"), (int, float)):
        return 0.0
    edited = saved.get("plan") != estimate["plan"] or saved.get("board") != estimate["board"]
    left, rest = round(saved["ceiling_usd"] - spent(jobs.records(ws, scope(run["id"]))), 4), to_start(estimate)
    if (saved.get("board") or {}).get(files.STYLE) != estimate["board"].get(files.STYLE) or edited and rest > left + 1e-6 \
            or _beyond(ws, run, saved, estimate, edited):
        return 0.0
    return max(0.0, min(rest, left))


def _ready_wave(left: list[dict], found: list[dict]) -> tuple[list[dict], dict]:
    """Apply per-model limits after pricing. The Run lease serializes selection through reservation.

    Count every held request of this Run, even an older take or one whose acceptance is uncertain.
    A deferred take retains its key, file disclosure and price without acquiring a job or a hold.
    """
    active = Counter(job["model"] for job in found if job["state"] in jobs.HELD)
    ready, deferred = [], {}
    for send in left:
        if send["waits"]:
            continue
        record = send["record"]
        model, limit = record["name"], record.get("max_concurrent")
        if limit is not None:
            if type(limit) is not int or limit < 1:
                raise Refused(fault("model", "max_concurrent", f"The concurrency limit for {model} must be positive.",
                                    limit, "Set max_concurrent to a positive integer or omit it from the model record."))
            if active[model] >= limit:
                deferred.setdefault(model, {"limit": limit, "waiting": 0})["waiting"] += 1
                continue
            active[model] += 1
        ready.append(send)
    return ready, deferred


def lets_out(estimate: dict, before: dict | None = None) -> dict:
    """What a yes to an estimate lets out besides money: the providers that are paid, and each file
    with the provider that it goes to. `before` is what earlier yeses of the same Run let out."""
    before = before or {}
    gone = {(file["file"], file["sha256"], file["to"]) for file in [*(before.get("files") or ()), *estimate["leaves"]]}
    providers = {*(before.get("providers") or ()), *(row["provider"] for row in estimate["rows"] if row.get("provider"))}
    payers = {*(before.get("workspaces") or ()), *_payers(estimate)} - {""}   # one that could not be found is no workspace
    return {"providers": sorted(providers), **({"workspaces": sorted(payers)} if payers else {}), "files": [{"file": file, "sha256": sha256, "to": to} for file, sha256, to in sorted(gone)]}


def _payers(estimate: dict) -> dict[str, str]:
    """The workspaces that pay for what an estimate would still start, each by its id with its name."""
    return {str(row["workspace"]["id"]): row["workspace"].get("name") or str(row["workspace"]["id"])
            for row in estimate["rows"] if row.get("workspace") and (row.get("pays", True) or row.get("waits"))}


def _own(ws: Workspace, run: dict) -> tuple[set, set]:
    """What the paid jobs of a Run made: the checksums of its files, with the crops of them, and the
    names of the voices that were tightened from them. They came from a provider of the yes."""
    rows = files.manifest(ws, run["id"])["rows"]
    made = {row["id"]: row for row in rows if row["source"] == "generated"}
    crops = {row["sha256"] for row in rows if row["source"] == "derived" and row.get("crop_box")
             and row["from"]["rows"] and set(row["from"]["rows"]) <= set(made)}
    tight = {ws.rel(files.edit_folder(ws, run["id"]) / f"{row['item']}-tight-{row['sha256'][:10]}.wav") for row in made.values()}
    return {row["sha256"] for row in made.values()} | crops, tight


def _beyond(ws: Workspace, run: dict, saved: dict, estimate: dict, edited: bool) -> str | None:
    """What an estimate sends out that the yes to a ceiling never named, or None. A yes covers files
    and providers as well as money. For the plan that it was given for, only a file that was replaced
    since is new. For an edited plan every file and provider is held against the yes, and what the
    Run's own jobs made may go back. An older yes that recorded neither covers no edit."""
    told = saved.get("lets_out")
    if not isinstance(told, dict):
        return "the plan changed, and that yes did not record which files and providers it covered" if edited else None
    known = {(file["sha256"], file["to"]) for file in told["files"]}
    new = [file for file in estimate["leaves"] if (file["sha256"], file["to"]) not in known]
    if not edited:
        names = {(file["file"], file["to"]) for file in told["files"]}
        swapped = [file["file"] for file in new if (file["file"], file["to"]) in names]
        return f"another file is now at {', '.join(dict.fromkeys(swapped))}" if swapped else None
    if other := sorted({row["provider"] for row in estimate["rows"] if row.get("provider")} - set(told["providers"])):
        return f"the changed plan also pays {', '.join(other)}"
    made, tight = _own(ws, run)
    new = [file["file"] for file in new if file["sha256"] not in made and file["file"] not in tight]
    return f"the changed plan also sends {', '.join(dict.fromkeys(new))}" if new else None


def standing_yes(ws: Workspace, run: dict, estimate: dict) -> tuple[dict | None, str | None]:
    """The saved yes of a Run when it still covers what an estimate would start: the `approval`, the
    `projected_usd` of the whole Run, and whether the plan was `edited` since. Else None, with the
    reason when the person had set a ceiling, so that the next question can say why it is asked.

    - The money of the Run (spent, held, uncertain and still to pay) stays within `ceiling_usd`.
    - No job of the Run is uncertain: it may run already, so a person settles it first.
    - Every live price of what starts now could be read. A snapshot instead needs a yes of its own.
    - The style of the board is the one that they said yes to.
    - The workspace that pays is one that they said yes to.
    - Without a ceiling of their own, the plan, its Cast and the picks are unchanged too.
    - With one, picks and edits of the plan are covered while it pays no new provider, sends no
      file that they were not told about (`_beyond`), and nothing under that yes was refused or
      failed: a changed request must not send again what was refused.
    """
    saved = run.get("approval")
    if not isinstance(saved, dict):
        return None, None
    ceiling, own = saved.get("ceiling_usd"), saved.get("explicit_ceiling") is True
    if isinstance(ceiling, bool) or not isinstance(ceiling, (int, float)):
        return None, None
    edited = saved.get("plan") != estimate["plan"] or saved.get("board") != estimate["board"]
    if not own and (edited or dict(run.get("picks") or {}) != dict(saved.get("picks") or {})):
        return None, None
    found = jobs.records(ws, scope(run["id"]))
    projected = round(spent(found) + float(estimate["to_pay_usd"]), 4)
    chain = saved.get("chain") or [{"estimate": saved.get("estimate"), "carried": False}]
    last_yes = max((i for i, link in enumerate(chain) if not link["carried"]), default=0)
    under_it = {link["estimate"] for link in chain[last_yes:]}
    why = None
    if (saved.get("board") or {}).get(files.STYLE) != estimate["board"].get(files.STYLE):
        why = "the style of the board changed"
    elif any(job["state"] == "uncertain" for job in found):
        why = "a paid job of this run lost its answer and waits to be settled"
    elif unread := jobs.unread(estimate):
        why = f"the live price of {', '.join(unread)} could not be read, and only a snapshot is there"
    elif (other := {k: v for k, v in _payers(estimate).items() if k not in ((saved.get("lets_out") or {}).get("workspaces") or ())}):
        why = "the workspace that pays could not be found" if "" in other else \
            f"another workspace would pay now ({', '.join(other.values())})" if (saved.get("lets_out") or {}).get("workspaces") else \
            f"that yes did not say which workspace pays, and now it is {', '.join(other.values())}"
    elif projected > float(ceiling) + 1e-6:
        why = f"the run would come to {jobs.dollars(projected)}"
    elif edited and any(job["state"] in DEAD and job["approval"]["estimate"] in under_it for job in found):
        why = "a request under that yes was refused or failed"
    elif own:
        why = _beyond(ws, run, saved, estimate, edited)
    if why:
        return None, f"The person's yes to {jobs.dollars(ceiling)} does not cover this: {why}." if own else None
    return {"approval": saved, "projected_usd": projected, "edited": edited}, None


def spent(found: list[dict]) -> float:
    """The money that the jobs of a Run hold or cost, with what may still be billed."""
    return sum(float(usd) for usd in jobs.money(found).values())


def carried_approval(
    ws: Workspace,
    run: dict,
    estimate: dict,
    ready: list[dict],
    *,
    submitted_approve: dict | None = None,
    shown: str | None = None,
) -> tuple[dict | None, str | None]:
    """The saved yes of a Run as a yes to a later estimate of it, with a note that says so, or None.

    It holds while `standing_yes` does, and never for a request that failed or was refused: that one
    always needs a new yes. A yes that the agent sent along must name an estimate that the saved one
    was already used for, or the one that the last answer showed (`shown`): the live prices of this
    call can make it another one, and then `standing_yes` says whether the saved yes covers them.
    """
    if not ready or any(send.get("slot", {}).get("no") is not None for send in ready):
        return None, None
    standing, _ = standing_yes(ws, run, estimate)
    if standing is None:
        return None, None
    saved = standing["approval"]
    used_for = {saved.get("estimate"), *(link["estimate"] for link in saved.get("chain") or ())}
    if submitted_approve is not None and submitted_approve.get("estimate") not in {*used_for, shown}:
        return None, None
    ceiling = float(saved["ceiling_usd"])
    carried: dict = {"estimate": estimate["digest"], "said": str(saved["said"]), "how": saved.get("how", "told"), "by": saved["by"], "at": workspace.now()}
    if saved.get("explicit_ceiling"):
        carried["ceiling_usd"] = ceiling
    covers = f"({jobs.dollars(ceiling)} approved covers {jobs.dollars(standing['projected_usd'])} projected total)"
    if standing["edited"]:
        return carried, (f"Carried forward prior approval {covers} for the changed plan: it pays the same providers and sends no "
                         "file that the person was not told about. Tell them what changed and what starts now.")
    return carried, f"Carried forward prior approval {covers} for the unchanged plan."


# The state of an item from the states of its takes: the first of these that one of its takes is in.
STANDS = ("uncertain", "on its way", UNRECORDED, "stale", "to pay", "waits", "made")


def _on_frame(send: dict) -> bool:
    """Whether a request waits for the still that it starts on: no yes pays it before that."""
    return bool(send["waits"]) and send["waits"]["for"] != "order"


def _waits(waits: dict | None) -> str | None:
    """Why a request is not started yet, in words."""
    if not waits:
        return None
    if waits["for"] == "order":
        return f"it is started once the items of the job `{waits['kind']}` are made: {plans.ORDER}"
    if waits["for"] == "ref":
        return f"it transcribes `{waits['item']}` once that item is made"
    if waits["for"] == "audio_ref":
        return f"it animates the presenter once the audio of `{waits['item']}` is made"
    if waits["for"] == "video_ref":
        return f"it runs once the reference video `{waits['item']}` is made"
    if waits["for"] == "source_image":
        return f"it edits `{waits['item']}` once that image is made"
    if waits["for"] == "end_frame":
        return f"it lands on `{waits['item']}` once that image is made"
    if waits["for"] == "derived":
        return f"it derives deterministically once `{waits['item']}` is made"
    return f"it starts on the take of `{waits['item']}` that a person picks"


def _alive(ws: Workspace, job: dict) -> bool:
    """Whether a job still stands for its item: it is not at a dead end, and the file that it
    made is in the workspace. A file that someone removed is made again only with a new yes."""
    return job["state"] not in DEAD and (job["state"] != "done" or ws.path(job["files"][0]["file"]).is_file())


def _key(ws: Workspace, run_id: str, paid: dict, round_: int, letter: str, job: dict) -> str:
    """The key of the request that one take of an item would be now."""
    return jobs.quote(ws, scope(run_id), [_ask(run_id, paid, round_, letter, job)])[1][0]["key"]


def made_from(checked: dict, paid: dict, rows: list[str] = ()) -> dict:
    """The digests that a take of an item is made from, as the plan and the board are now, and
    the rows whose files go with it: the still that a clip starts on."""
    return {"item": paid["digest"], "style": checked["seen"][files.STYLE], "assets": paid["assets"], "rows": list(rows)}


def _measure_video_shots(path: Path, duration_s: float | None) -> list[list[float]]:
    """Best-effort OpenCV shot-boundary scan on a collected raw video take."""
    if duration_s is None or duration_s <= 0:
        return []
    try:
        scanned = video_engine.scan_video(path)
    except Exception:
        return []
    if not isinstance(scanned, dict):
        return []
    raw_cuts = scanned.get("cuts")
    if not isinstance(raw_cuts, list):
        return []
    dur = round(float(duration_s), 3)
    cuts = sorted({
        round(float(c), 3)
        for c in raw_cuts
        if isinstance(c, (int, float)) and not isinstance(c, bool) and 0.05 < float(c) < dur - 0.05
    })
    if not cuts:
        try:
            if path.stat().st_size < 512:
                return []
        except OSError:
            return []
        return [[0.0, dur]]
    edges = [0.0, *cuts, dur]
    return [[edges[i], edges[i + 1]] for i in range(len(edges) - 1) if edges[i + 1] > edges[i]]


def _audit_presenter_take(path: Path, height: int | None) -> dict:
    """Best-effort YuNet eye-band audit & auto safe-framing calculation on a collected presenter take."""
    if not face.available():
        return {}
    try:
        audit = face.audit_video_eyes(path)
    except Exception:
        return {}
    if not isinstance(audit, dict) or int(audit.get("detected") or 0) <= 0:
        return {}
    summary = {
        "sampled": int(audit.get("sampled") or 0),
        "detected": int(audit.get("detected") or 0),
        "outside_frames": int(audit.get("outside_frames") or 0),
        "min_eye_ratio": audit.get("min_eye_ratio"),
        "max_eye_ratio": audit.get("max_eye_ratio"),
        "ok": bool(audit.get("ok")),
    }
    extra: dict = {"eye_audit": summary}
    if summary["outside_frames"] > 0 and isinstance(height, int) and height > 0:
        ratios = audit.get("eye_ratios")
        if not isinstance(ratios, list) or not ratios:
            ratios = [
                float(r)
                for r in (summary["min_eye_ratio"], summary["max_eye_ratio"])
                if isinstance(r, (int, float)) and not isinstance(r, bool)
            ]
        if ratios:
            try:
                extra["safe_framing"] = face.compute_safe_framing(
                    [float(r) for r in ratios],
                    source_h=height,
                    target_h=height,
                )
            except Exception:
                pass
    return extra


def _audit_caption_face(path: Path, *, is_video: bool) -> dict:
    """Best-effort YuNet check whether a face/mouth overlaps the lower caption band."""
    if not face.available():
        return {}
    try:
        chk = face.check_face_in_caption_band(path, is_video=is_video)
    except Exception:
        return {}
    if isinstance(chk, dict) and chk.get("collides"):
        return {"caption_face_collision": chk}
    return {}


def _audit_letterbox(path: Path) -> dict:
    """Best-effort scan for full-width near-black letterbox bands on collected images."""
    try:
        lb = pictures.detect_letterbox_bands(path)
    except Exception:
        return {}
    if isinstance(lb, dict) and lb.get("flagged"):
        return {"letterbox": lb}
    return {}


def _analyze_music_take(path: Path, job: dict) -> dict:
    """Best-effort music onset, opening-silence, lift, and active-end analysis."""
    req_s = None
    req = job.get("request") if isinstance(job.get("request"), dict) else {}
    if isinstance(req.get("seconds"), (int, float)) and not isinstance(req.get("seconds"), bool):
        req_s = float(req["seconds"])
    try:
        info = audio_adapter.analyze_music_structure(path, requested_s=req_s)
    except Exception:
        return {}
    if isinstance(info, dict) and info.get("duration_s", 0) > 0:
        return {"music_analysis": info}
    return {}


def _presenter_take_warnings(plan: dict, rows: list[dict], current_row_ids: set[str]) -> list[str]:
    """Compare collected presenter takes against their paired voice item and plan frame size."""
    if not isinstance(plan, dict) or plan.get("kind") != "video":
        return []
    items_by_id = {
        str(it.get("id")): it
        for it in (plan.get("items") or ())
        if isinstance(it, dict) and it.get("id")
    }
    current_by_item = {
        str(r.get("item")): r
        for r in rows
        if isinstance(r, dict) and r.get("id") in current_row_ids and r.get("item")
    }
    size_px: list[int] | None = None
    sizes = plan.get("sizes")
    if isinstance(sizes, list) and sizes and isinstance(sizes[0], str):
        from core import frames
        rec = frames.size(sizes[0])
        if rec and isinstance(rec.get("px"), list) and len(rec["px"]) == 2:
            size_px = [int(rec["px"][0]), int(rec["px"][1])]

    warnings_out: list[str] = []
    for item_id, row in current_by_item.items():
        if row.get("job") != "presenter":
            continue
        item = items_by_id.get(item_id) or {}
        pres_s = row.get("seconds")
        pres_fps = float(row.get("fps") or 25.0)
        frame_s = 1.0 / max(1.0, pres_fps)
        audio_ref = item.get("audio_ref")
        voice_row = current_by_item.get(str(audio_ref)) if isinstance(audio_ref, str) else None
        if voice_row is None:
            voice_row = next((r for r in current_by_item.values() if r.get("job") == "voice"), None)
        if (
            isinstance(pres_s, (int, float))
            and voice_row is not None
            and isinstance(voice_row.get("seconds"), (int, float))
            and float(voice_row["seconds"]) - float(pres_s) > frame_s
        ):
            short_by = round(float(voice_row["seconds"]) - float(pres_s), 3)
            warnings_out.append(
                f"Presenter take `{row['id']}` is {float(pres_s):.2f} s, shorter than voice `{voice_row['id']}` "
                f"({float(voice_row['seconds']):.2f} s) by {short_by:.2f} s (> 1 frame): set chapter/edit "
                f"`talk_s: {float(pres_s):.2f}` so the presenter does not freeze on the last frame."
            )
        if size_px and row.get("width") and row.get("height"):
            pw, ph = int(row["width"]), int(row["height"])
            if ph != size_px[1] or pw != size_px[0]:
                warnings_out.append(
                    f"Presenter take `{row['id']}` returned {pw}x{ph} while plan size expects "
                    f"{size_px[0]}x{size_px[1]}: check framing/scaling before delivery."
                )
    return warnings_out


def _audit_flf_clip(ws: Workspace, path: Path, job: dict) -> dict:
    """Best-effort zero-cost FLF QA when a recorded video job bound both first_frame and last_frame."""
    req = job.get("request") if isinstance(job.get("request"), dict) else {}
    imgs = req.get("images") if isinstance(req.get("images"), list) else []
    first_rel = next((im.get("file") for im in imgs if isinstance(im, dict) and im.get("role") == "first_frame" and im.get("file")), None)
    last_rel = next((im.get("file") for im in imgs if isinstance(im, dict) and im.get("role") == "last_frame" and im.get("file")), None)
    if not (first_rel and last_rel):
        content = req.get("content") if isinstance(req.get("content"), list) else []
        for part in content:
            if not isinstance(part, dict):
                continue
            iu = part.get("image_url") if isinstance(part.get("image_url"), dict) else {}
            if part.get("role") == "first_frame" and iu.get("file"):
                first_rel = iu["file"]
            elif part.get("role") == "last_frame" and iu.get("file"):
                last_rel = iu["file"]
    if not (first_rel and last_rel):
        return {}
    try:
        qa = video_engine.measure_flf_clip(
            path,
            start_frame_path=ws.path(first_rel),
            end_frame_path=ws.path(last_rel),
        )
        return {"flf_qa": qa} if isinstance(qa, dict) else {}
    except Exception:
        return {}


def record(ws: Workspace, run: dict) -> list[dict]:
    """Write the manifest row of each take whose file is in the workspace and that has no row
    yet, and return the new rows. A row is written once: the numbers are measured from the file,
    and `from` is what the take was made from when its yes was given. The caller holds the run."""
    manifest = files.manifest(ws, run["id"])
    known = {row["id"] for row in manifest["rows"]}
    by_id = {job["id"]: job for job in jobs.records(ws, scope(run["id"]))}
    new = []
    for take in run["takes"]:
        job = by_id.get(take["job"])
        if take["id"] in known or job is None or job["state"] != "done" or not ws.path(job["files"][0]["file"]).is_file():
            continue   # a file that is gone gets no row: nobody can measure it
        path = ws.path(job["files"][0]["file"])
        blob = path.read_bytes()
        clip = media.measure(blob) if media.clip(blob[:16]) else None   # a clip: its length and the size of its picture
        aud = media.measure_audio(blob) if (clip is None and media.audio(blob[:16])) else None
        width, height = (clip["width"], clip["height"]) if clip else (None, None) if aud else media.size(blob) or (None, None)
        seconds = clip["seconds"] if clip else aud["seconds"] if aud else None
        measured_extra: dict = {}
        if job["kind"] == "video":
            shots_measured = _measure_video_shots(path, seconds)
            if shots_measured:
                measured_extra["shots_measured"] = shots_measured
            if seconds and seconds > 0.2:
                try:
                    strip_dir = files.edit_folder(ws, run["id"]) / "strips" / take["id"]
                    step_s = 0.25 if seconds <= 12.0 else max(0.5, round(seconds / 36.0, 2))
                    grid = video_engine.build_transcript_grid(
                        path, strip_dir, every_s=step_s, cols=4, rows=3, cell_w=360,
                    )
                    run_root = ws.path(scope(run["id"]))
                    rel_sheets = [Path(p).resolve().relative_to(run_root.resolve()).as_posix() for p in (grid.get("files") or ()) if Path(p).is_file()]
                    if rel_sheets:
                        measured_extra["contact_sheets"] = rel_sheets
                except Exception:
                    pass
            measured_extra.update(_audit_caption_face(path, is_video=True))
            measured_extra.update(_audit_flf_clip(ws, path, job))
        elif job["kind"] == "image":
            measured_extra.update(_audit_letterbox(path))
            measured_extra.update(_audit_caption_face(path, is_video=False))
        elif job["kind"] == "presenter":
            measured_extra.update(_audit_presenter_take(path, height))
        elif job["kind"] == "music":
            measured_extra.update(_analyze_music_take(path, job))
        new.append({"id": take["id"], "item": take["item"], "job": job["kind"], "source": "generated",
                    "file": path.relative_to(ws.path(scope(run["id"]))).as_posix(), "sha256": files.sha256(path),
                    "bytes": path.stat().st_size, "width": width, "height": height,
                    **({"seconds": seconds} if seconds is not None else {}),
                    **measured_extra,
                    "model": job["model"], "usd": job["usd"], "record": f"jobs/{job['id']}.json", "from": take["from"],
                    "at": workspace.now()})
    if new:
        files.save_manifest(ws, run["id"], {**manifest, "rows": manifest["rows"] + new})
    return new


def view(ws: Workspace, run_id: str) -> dict:
    """One run as every answer shows it: its plan and whether it still passes, each item, the
    estimate as it is now, what is stale, the jobs that are not at their end, and its money."""
    run, plan = files.run(ws, run_id), files.plan(ws, run_id)
    checked = plans.check(ws, plan)
    head = {"id": run_id, "board": plan.get("board"), "format": plan.get("format"), "kind": plan.get("kind"), "plan": checked["digest"]}
    found = jobs.records(ws, scope(run_id))
    rows = files.manifest(ws, run_id)["rows"]
    base = {"run": head, "errors": checked["errors"], "warnings": checked["warnings"], "pending": checked.get("pending"),
            "items": [], "estimate": None, "sends": [],
            "ready": [], "picks": run.get("picks") or {},
            "rows": rows, "stale": [], "no": [], "unrecorded": [], "outputs": [], "report": None, "verdicts": {}, "waits": [],
            "left": [], "tests": [], "trial": [],
            "jobs": [jobs.brief(job) for job in found if job["state"] in jobs.HELD], "money": jobs.money(found)}
    if checked["errors"]:
        first = checked["errors"][0]
        return {**base, "stale": [{"what": "plan", "why": f"it does not pass its check any more: {first['rule']} ({first['field']})"}]}
    now = stand(ws, run, plan, checked)
    stale = []
    for paid in checked["paid"]:
        at = now["state"][paid["item"]]
        for was in [slot["stale"] for slot in at["slots"].values() if slot["stale"]][:1]:   # the item once, by its first stale take
            gone = not ws.path(scope(run_id), next(row["file"] for row in rows if row["id"] == was["id"])).is_file()
            stale += [{"what": paid["item"], "why": "its file is gone from the workspace" if gone else _why(checked, paid, was["from"], at)}]
        stale += [{"what": slot["stale"]["id"], "why": f"it was made from `{paid['item']}` as it was before"}
                  for slot in at["slots"].values() if slot["stale"]]
    planned = {item["id"] for item in plan["items"]}
    stale += [{"what": row["id"], "why": f"its item `{row['item']}` is no longer in the plan"} for row in rows if row["item"] not in planned]
    if run["estimate"]["digest"] != now["estimate"]["digest"]:
        stale.append({"what": "estimate", "why": "the plan, a price or the board changed after the estimate was shown"})
    done = {job["id"] for job in found if job["state"] == "done" and ws.path(job["files"][0]["file"]).is_file()}
    known = {row["id"] for row in rows}
    built = (
        outputs.view(ws, run, plan, current_rows(now["items"], rows))
        if plan["kind"] == "static"
        else outputs.video_view(ws, run, plan)
        if plan["kind"] == "video" and ("edit" in plan or run.get("video_outputs"))
        else {}
    )
    stale += [{"what": out["id"], "why": out["why"]} for out in built.get("outputs", ()) if out["state"] == "stale"]
    if built.get("report") and not built["report"]["holds"]:
        stale.append({"what": "verify", "why": "a finished file was built again, or changed, after it was measured"})
    left = [slot["left"]["id"] for at in now["state"].values() for slot in at["slots"].values() if slot["left"]]
    # A clip that needs what nobody has tried on its model: the short test comes first (`tests`), or this clip is it (`trial`).
    tests, trial = ([{"item": paid["item"], "model": paid["model"], "untried": paid["untried"]} for paid in checked["paid"]
                     if paid.get("test") == which and not paid.get("reused")] for which in ("first", "this"))
    # Surface collected take hygiene warnings (unexpected mid-clip cuts, letterbox bands, face in caption box)
    take_warnings: list[str] = []
    plan_items_by_id = {
        str(it.get("id")): it
        for it in (plan.get("items") or ())
        if isinstance(it, dict) and it.get("id")
    }
    current_row_ids = {rid for it in now["items"] for rid in (it.get("current") or ())}
    for row in rows:
        if row.get("id") not in current_row_ids:
            continue
        if row.get("job") == "video":
            sm = row.get("shots_measured")
            p_item = plan_items_by_id.get(str(row.get("item") or "")) or {}
            planned_shots = len(p_item.get("shots") or ())
            if isinstance(sm, list) and len(sm) > 1 and planned_shots <= 1:
                take_warnings.append(
                    f"Take `{row['id']}` has {len(sm)} measured shot spans ({sm}) for a single-shot item: "
                    "unexpected mid-clip cut detected — inspect its contact sheet or regenerate before assembly."
                )
        lb = row.get("letterbox") if isinstance(row.get("letterbox"), dict) else None
        if lb and lb.get("flagged"):
            take_warnings.append(
                f"Take `{row['id']}` flagged for letterbox bars ({lb.get('reason', 'near-black top/bottom band')}): "
                "pick another take or redraw without borders."
            )
        fc = row.get("caption_face_collision") if isinstance(row.get("caption_face_collision"), dict) else None
        if fc and fc.get("collides"):
            band = fc.get("caption_band") or [0.58, 0.72]
            take_warnings.append(
                f"Take `{row['id']}` places a face/mouth inside the caption band ({int(band[0] * 100)}–{int(band[1] * 100)}% height, "
                f"max face bottom {int(float(fc.get('max_face_bottom_ratio') or 0) * 100)}%): pick another take or reframe."
            )
        ma = row.get("music_analysis") if isinstance(row.get("music_analysis"), dict) else None
        if ma and ma.get("warnings"):
            for mw in ma["warnings"]:
                take_warnings.append(f"Take `{row['id']}`: {mw}")
        fqa = row.get("flf_qa") if isinstance(row.get("flf_qa"), dict) else None
        if fqa and fqa.get("warnings"):
            for fw in fqa["warnings"]:
                take_warnings.append(f"Take `{row['id']}` (FLF QA): {fw}")
    take_warnings.extend(_presenter_take_warnings(plan, rows, current_row_ids))
    return {**base, **built, "items": now["items"], "estimate": now["estimate"], "sends": now["sends"], "ready": now["ready"],
            "stale": stale, "left": left, "warnings": [*base["warnings"], *take_warnings, *([left_over(left)] if left else [])],
            "tests": tests, "trial": trial,
            "no": [jobs.brief(slot["no"]) for at in now["state"].values() for slot in at["slots"].values() if slot["no"]],
            "unrecorded": [take["id"] for take in run["takes"] if take["job"] in done and take["id"] not in known]}


def left_over(takes: list[str]) -> str:
    """What is said of takes that a call wrote before it was cut off, and that no job has."""
    return (f"{', '.join(takes)} {'was' if len(takes) == 1 else 'were'} left over: the call that asked for {'it' if len(takes) == 1 else 'them'} "
            "was cut off before the job's record was saved, so nothing was sent. The yes that named this "
            "estimate starts each of them once.")


def current_rows(items: list[dict], rows: list[dict]) -> dict:
    """The manifest row of each item of the plan as it is now: the file that a panel shows."""
    by_id = {row["id"]: row for row in rows}
    return {item["id"]: by_id[item["row"]] for item in items if item["row"]}


def _why(checked: dict, paid: dict, was: dict, at: dict) -> str:
    """Why an item that was made is stale: which of the things that it was made from changed."""
    if was["item"] != paid["digest"]:
        return "the item changed in the plan after its file was made"
    if was["style"] != checked["seen"][files.STYLE]:
        return "the board's style changed after its file was made"
    changed = sorted(name for name in {*was["assets"], *paid["assets"]} if was["assets"].get(name) != paid["assets"].get(name))
    if changed:
        return f"{', '.join(changed)} changed on the board after its file was made"
    if paid.get("frame") and was["rows"] != at["rows"]:
        return f"the picture of `{paid['frame']}` that it starts on is another one now"
    if paid.get("ref") and was["rows"] != at["rows"]:
        return f"the audio of `{paid['ref']}` that it transcribes is another one now"
    if paid.get("audio_ref") and was["rows"] != at["rows"]:
        return f"the audio of `{paid['audio_ref']}` that drives the presenter is another one now"
    if paid.get("video_ref") and was["rows"] != at["rows"]:
        return f"the reference video of `{paid['video_ref']}` is another one now"
    return "the model, what it needs in a prompt, or the layout that shows the picture changed after its file was made"


def steps(shown: dict) -> dict:
    """The state of each step of a run, from its view: the plan, what `generate` made of it,
    the finished files that `edit` built, what `verify` measured and what a person said."""
    after = {"edit": {"state": "waiting"}, "verify": {"state": "waiting"}, "verdict": {"state": "waiting"}}
    if shown["errors"]:
        return {"plan": {"state": "failed"}, "generate": {"state": "waiting"}, **after}
    paid = [item for item in shown["items"] if item["state"] != "free"]
    made = [item["id"] for item in paid if item["state"] == "made"]
    left = [item["id"] for item in paid if item["state"] != "made"]
    state = "done" if not left else "running" if shown["jobs"] or shown["unrecorded"] else "waiting"
    built = [out["id"] for out in shown["outputs"] if out["state"] == "built"]
    unbuilt = [out["id"] for out in shown["outputs"] if out["state"] != "built"]
    report = shown["report"] if shown["report"] and shown["report"]["holds"] else None
    judged = bool(built) and not unbuilt and not shown["waits"]
    return {"plan": {"state": "done"},
            "generate": {"state": state, "made": made, "left": left, "waiting_for": [job["id"] for job in shown["jobs"]],
                         "spent_usd": shown["money"]["spent_usd"]},
            "edit": {"state": "done" if built and not unbuilt else "waiting", "built": built, "left": unbuilt},
            "verify": {"state": report["status"] if report else "waiting"},
            "verdict": {"state": "done" if judged else "waiting", "waits_for": shown["waits"]}}
