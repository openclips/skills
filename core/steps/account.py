"""Step `account`: Account CRUD, OpenClips bounded Memory updates/undo, FTS5 episodic recall,
Account-scoped scout research, Idea Bank, and post-publish performance diagnostics."""
from __future__ import annotations

import math
from pathlib import Path

from adapters import network as adapter_network
from adapters.perf import connectors as perf_connectors, csv_import
from adapters.research import brand_crawl, extract as research_extract, sources as research_sources
from core import accounts, memory, perf, research, scope
from core.answer import Refused, agent, answer, fault, person
from core.workspace import Workspace

_SCOUT_SUB_ACTIONS = (
    "ingest",
    "ingest_url",
    "query",
    "estimate",
    "fetch",
    "rescore",
    "trend_gate",
    "teardown",
    "brand_crawl",
)
_IDEAS_SUB_ACTIONS = ("create", "list", "rate", "campaign_plan")
_PERF_SUB_ACTIONS = ("record", "import_csv", "fetch", "diagnose", "leaderboard")
_INGEST_KEYS = ("profile", "items", "ads", "demand", "voc_comments", "transcripts", "teardowns")


def _compact_scout_summary(ingested: dict) -> dict:
    """Keep `scout fetch` responses compact for MCP context windows while all full rows stay in SQLite."""
    out = dict(ingested)
    truncated = False
    for key, cap in (("items", 8), ("clusters", 8), ("demand", 8), ("teardowns", 5)):
        val = out.get(key)
        if isinstance(val, list):
            if len(val) > cap:
                val = val[:cap]
                truncated = True
            if key == "items":
                trimmed_items = []
                for row in val:
                    if isinstance(row, dict):
                        r = dict(row)
                        if isinstance(r.get("description"), str) and len(r["description"]) > 240:
                            r["description"] = r["description"][:240] + "..."
                            truncated = True
                        trimmed_items.append(r)
                    else:
                        trimmed_items.append(row)
                val = trimmed_items
            out[key] = val
    ads = out.get("ads")
    if isinstance(ads, list) and len(ads) > 8:
        out["ads"] = ads[:8]
        truncated = True
    elif isinstance(ads, dict):
        compact_ads = dict(ads)
        for akey, cap in (("ads", 8), ("clusters", 8)):
            aval = compact_ads.get(akey)
            if isinstance(aval, list) and len(aval) > cap:
                compact_ads[akey] = aval[:cap]
                truncated = True
        out["ads"] = compact_ads
    voc = out.get("voc")
    if isinstance(voc, dict):
        compact_voc = dict(voc)
        def _trim_voc_row(row):
            if isinstance(row, dict):
                r = dict(row)
                if isinstance(r.get("verbatim"), str) and len(r["verbatim"]) > 200:
                    r["verbatim"] = r["verbatim"][:200] + "..."
                    nonlocal truncated
                    truncated = True
                return r
            if isinstance(row, str) and len(row) > 200:
                truncated = True
                return row[:200] + "..."
            return row
        for vkey, cap in (("items", 10), ("classified", 10), ("questions", 10), ("verbatim_phrases", 15)):
            vval = compact_voc.get(vkey)
            if isinstance(vval, list):
                if len(vval) > cap:
                    vval = vval[:cap]
                    truncated = True
                compact_voc[vkey] = [_trim_voc_row(x) for x in vval]
        for bkey in ("buckets", "by_bucket"):
            by_bucket = compact_voc.get(bkey)
            if isinstance(by_bucket, dict):
                compact_buckets = {}
                for bname, bitems in by_bucket.items():
                    if isinstance(bitems, list):
                        if len(bitems) > 3:
                            bitems = bitems[:3]
                            truncated = True
                        compact_buckets[bname] = [_trim_voc_row(x) for x in bitems]
                    else:
                        compact_buckets[bname] = bitems
                compact_voc[bkey] = compact_buckets
        out["voc"] = compact_voc
    transcripts = out.get("transcripts")
    if isinstance(transcripts, list):
        if len(transcripts) > 5:
            transcripts = transcripts[:5]
            truncated = True
        trimmed_tr = []
        for tr in transcripts:
            if isinstance(tr, dict):
                copy_tr = dict(tr)
                if isinstance(copy_tr.get("full_text"), str) and len(copy_tr["full_text"]) > 400:
                    copy_tr["full_text"] = copy_tr["full_text"][:400] + "..."
                    truncated = True
                if isinstance(copy_tr.get("segments"), list) and len(copy_tr["segments"]) > 8:
                    copy_tr["segments"] = copy_tr["segments"][:8]
                    truncated = True
                trimmed_tr.append(copy_tr)
        out["transcripts"] = trimmed_tr
    if truncated:
        out["summary_truncated"] = True
        out["query_hint"] = "Full rows are stored in research.sqlite; call `account` (`action: scout`, `sub_action: query`) to paginate."
    return out


def _parse_limit(payload: dict, args: dict, default: int = 20) -> int:
    raw = payload.get("limit") if payload.get("limit") is not None else args.get("limit")
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise Refused(fault("shape", "limit", "`limit` must be a positive integer", raw,
                            "Set `limit` to an integer >= 1."))
    return raw


def _approval_person_step(account_id: str, payload: dict, est: dict) -> dict:
    return person(
        f"Approve paid scout fetch from `{est['source']}` "
        f"(${est['total_usd']:.2f}, {est['count']} items, digest `{est['digest']}`)?",
        tool="account",
        args={
            "action": "scout",
            "account": account_id,
            "sub_action": "fetch",
            "payload": payload,
            "approve": {"estimate": est["digest"]},
        },
        fill=["approve.said"],
    )


def _run_scout(top: Workspace, account_id: str, args: dict) -> dict:
    sub = args.get("sub_action") or "query"
    payload = dict(args.get("payload") or {})
    implicit_source_warns: list[str] = []
    if sub in ("estimate", "fetch"):
        if args.get("query") and not payload.get("query"):
            payload["query"] = args["query"]
        if args.get("language") and not payload.get("language"):
            payload["language"] = args["language"]
        if args.get("limit") is not None and "limit" not in payload:
            payload["limit"] = args["limit"]
        if payload.get("query") and not payload.get("source"):
            implicit_source_warns.append(
                "No `payload.source` was named for this scout query, so it defaulted to `agent_ingest` ($0 local ingest). "
                "For live free video discovery pass `payload: {\"source\": \"yt_free\", \"query\": \"...\"}`."
            )

    if sub == "ingest":
        res = research.ingest_scout_data(top, account_id, payload)
        counts = ", ".join(f"{k}={v}" for k, v in (res.get("ingested") or {}).items()) or "nothing"
        step = agent(
            "account",
            "Promote validated market signals into scored ideas in the Idea Bank.",
            args={"action": "ideas", "account": account_id, "sub_action": "create"},
            fill=["payload"],
        )
        return answer(
            f"account scout ingest: stored {counts}",
            step,
            files=[res["db"]] if res.get("db") else [],
            account=account_id,
            scout=res,
        )

    if sub == "query":
        kind = str(payload.get("kind") or args.get("kind") or "items")
        limit = _parse_limit(payload, args, default=20)
        min_outlier = payload.get("min_outlier")
        if min_outlier is not None:
            if isinstance(min_outlier, bool) or not isinstance(min_outlier, (int, float)):
                raise Refused(fault("shape", "payload.min_outlier", "`min_outlier` must be a number", min_outlier,
                                    "Pass a numeric threshold in `payload.min_outlier`."))
            min_outlier = float(min_outlier)
        language = str(payload.get("language") or args.get("language") or "")
        res = research.query_scout_data(
            top, account_id, kind=kind, limit=limit, min_outlier=min_outlier, language=language,
        )
        if res["count"] == 0:
            step = agent(
                "account",
                "No scout data stored yet. Crawl the brand website (`brand_crawl`) or estimate a free search first.",
                args={"action": "scout", "account": account_id, "sub_action": "brand_crawl"},
                fill=["payload"],
            )
        else:
            step = agent(
                "account",
                "Promote top scout findings into scored Idea Bank entries.",
                args={"action": "ideas", "account": account_id, "sub_action": "create"},
                fill=["payload"],
            )
        return answer(
            f"account scout query: {res['count']} {res['kind']} record(s)",
            step,
            account=account_id,
            scout=res,
        )

    if sub == "estimate":
        est = research.estimate_scout_fetch(top, account_id, payload)
        warnings: list[str] = list(implicit_source_warns)
        if est.get("exceeds_budget"):
            warnings.append(
                f"Estimate (${est['total_usd']:.2f}) exceeds account budget_ceiling (${float(est['budget_ceiling']):.2f})."
            )
        if est["total_usd"] > 0 and not est.get("eligible_auto_approve"):
            step = _approval_person_step(account_id, payload, est)
        else:
            step = agent(
                "account",
                f"Execute scout fetch from `{est['source']}` (${est['total_usd']:.2f}).",
                args={"action": "scout", "account": account_id, "sub_action": "fetch", "payload": payload},
            )
        db_rel = top.rel(research.research_db_path(top, account_id))
        return answer(
            f"account scout estimate: `{est['source']}` ${est['total_usd']:.2f} (digest {est['digest']})",
            step,
            warnings=warnings,
            files=[db_rel],
            account=account_id,
            estimate=est,
        )

    if sub == "fetch":
        est = research.estimate_scout_fetch(top, account_id, payload)
        approve = args.get("approve")
        try:
            gate = research.check_scout_approval(top, account_id, est, approve, consume=True)
        except Refused as no:
            if any(err.get("class") == "budget" for err in no.errors):
                raise
            step = _approval_person_step(account_id, payload, est)
            if approve is None and all(err.get("class") == "approval" for err in no.errors):
                return answer(
                    f"account scout fetch: nothing spent; a yes is needed for `{est['source']}` (${est['total_usd']:.2f})",
                    step,
                    account=account_id,
                    estimate=est,
                )
            return answer(
                f"account scout fetch: nothing spent; approval did not match estimate `{est['digest']}`",
                step,
                errors=no.errors,
                account=account_id,
                estimate=est,
            )
        if not gate.get("approved"):
            step = _approval_person_step(account_id, payload, est)
            return answer(
                f"account scout fetch: nothing spent; a yes is needed for `{est['source']}` (${est['total_usd']:.2f})",
                step,
                account=account_id,
                estimate=est,
            )

        source = est["source"]
        raw_query_spec = est.get("query_spec")
        if isinstance(raw_query_spec, dict):
            query_spec = dict(raw_query_spec)
        else:
            query_spec, _ = research.normalize_scout_query(payload, paid=bool(est.get("paid", False)))
        query_spec["count"] = int(est["count"])

        raw_cap = gate.get("clamped_max_usd")
        if raw_cap is None:
            raw_cap = est.get("max_usd", 0.0)
            effective_max_usd = float(raw_cap if raw_cap is not None else 0.0)
            if isinstance(approve, dict) and approve.get("ceiling_usd") is not None:
                effective_max_usd = min(effective_max_usd, float(approve["ceiling_usd"]))
        else:
            effective_max_usd = float(raw_cap)
        effective_max_usd = max(0.0, effective_max_usd)

        try:
            fetched = research_sources.fetch_source(source, query_spec, max_usd=effective_max_usd)
        except research_sources.SpendCapError as exc:
            raise Refused(fault("budget", "max_usd", str(exc), est["total_usd"],
                                "Lower `count` or raise `max_usd` within the per-run cap."))
        except (ValueError, TypeError) as exc:
            raise Refused(fault("shape", "payload", str(exc), source,
                                "Check the query fields required by this research source."))
        except (adapter_network.HttpError, adapter_network.Failed, *adapter_network.TRANSIENT) as exc:
            raise Refused(fault("network", "source", str(exc), source,
                                "Check the target URL and network availability, then retry."))
        except (RuntimeError, OSError) as exc:
            raise Refused(fault("missing", "source", str(exc), source,
                                "Check source credentials or runtime availability and retry."))

        fetched_payload = {k: fetched[k] for k in _INGEST_KEYS if k in fetched and fetched[k] is not None}
        for opt_key in ("must_match", "language"):
            if opt_key not in fetched_payload and opt_key in payload:
                fetched_payload[opt_key] = payload[opt_key]
        ingested = research.ingest_scout_data(top, account_id, fetched_payload)
        scout_out = _compact_scout_summary(ingested)
        scout_out["source"] = source
        scout_out["cost_usd"] = fetched.get("cost_usd", est["total_usd"])
        for passthrough in ("brand", "data", "openapi_spec", "actor", "run_id"):
            if passthrough in fetched:
                scout_out[passthrough] = fetched[passthrough]

        step = agent(
            "account",
            "Promote fetched scout signals into scored ideas in the Idea Bank.",
            args={"action": "ideas", "account": account_id, "sub_action": "create"},
            fill=["payload"],
        )
        fetch_warnings = [*implicit_source_warns, *list(gate.get("warnings") or ())] + [
            str(w) for w in (fetched.get("warnings") or ()) if str(w).strip()
        ]
        return answer(
            f"account scout fetch: fetched `{source}` (${float(scout_out['cost_usd']):.2f})",
            step,
            warnings=fetch_warnings,
            files=[ingested["db"]] if ingested.get("db") else [],
            account=account_id,
            scout=scout_out,
            estimate=est,
            approval=gate,
        )

    if sub == "rescore":
        kind = str(payload.get("kind") or args.get("kind") or "all")
        res = research.rescore_stored(top, account_id, kind=kind)
        db_path = research.research_db_path(top, account_id)
        files_out = [res["db"]] if isinstance(res, dict) and res.get("db") else (
            [top.rel(db_path)] if db_path.is_file() else []
        )
        counts_bit = ""
        if isinstance(res, dict) and isinstance(res.get("rescored"), dict):
            counts_bit = " (" + ", ".join(f"{k}={v}" for k, v in res["rescored"].items()) + ")"
        step = agent(
            "account",
            "Query rescored scout findings or promote top outliers into the Idea Bank.",
            args={"action": "scout", "account": account_id, "sub_action": "query"},
        )
        return answer(
            f"account scout rescore: rescored `{kind}`{counts_bit}",
            step,
            files=files_out,
            account=account_id,
            scout=res,
        )

    if sub == "trend_gate":
        candidate = payload["candidate"] if isinstance(payload.get("candidate"), dict) else payload
        res = research.evaluate_trend_gate(candidate)
        if res["decision"] == "go":
            step = agent(
                "account",
                "Trend cleared FIT -> SAFETY -> TIMING. Create a scored Idea Bank entry.",
                args={"action": "ideas", "account": account_id, "sub_action": "create"},
                fill=["payload"],
            )
        else:
            step = agent(
                "account",
                "Trend did not clear GO gate. Query other scout signals or test another candidate.",
                args={"action": "scout", "account": account_id, "sub_action": "query"},
            )
        blocked_bit = f" (blocked at {res['blocked_at']})" if res.get("blocked_at") else ""
        return answer(
            f"account scout trend_gate: {res['decision']}{blocked_bit}",
            step,
            account=account_id,
            trend_gate=res,
        )

    if sub == "teardown":
        td_obj = payload["teardown"] if isinstance(payload.get("teardown"), dict) else payload
        save_flag = payload.get("save", td_obj.get("save", True))
        ev = research.evaluate_teardown(td_obj)
        if not ev.get("valid"):
            raise Refused(fault(
                "shape",
                "payload",
                "; ".join(str(e) for e in (ev.get("errors") or ("invalid teardown",))),
                td_obj,
                "Pass `drivers: [{element, classification: DRIVER|SUPPORTING|INCIDENTAL|CONFOUND, "
                "counterfactual_reason}]`, `share_triggers: [...]`, and `sample_size: <int>`.",
            ))
        files_out: list[str] = []
        saved = None
        if save_flag:
            saved = research.ingest_scout_data(top, account_id, {"teardowns": [td_obj]})
            if saved.get("db"):
                files_out = [saved["db"]]
        step = agent(
            "account",
            "Use verified DRIVER factors from this teardown to create scored ideas.",
            args={"action": "ideas", "account": account_id, "sub_action": "create"},
            fill=["payload"],
        )
        return answer(
            f"account scout teardown: valid={ev['valid']}, confidence={ev['confidence']}, replicable={ev['replicable']}",
            step,
            warnings=list(ev.get("warnings") or ()),
            files=files_out,
            account=account_id,
            teardown=ev,
            **({"saved": saved} if saved is not None else {}),
        )

    if sub == "brand_crawl":
        url = payload.get("url")
        if not isinstance(url, str) or not url.strip():
            raise Refused(fault("shape", "payload.url", "`brand_crawl` requires a non-empty `url`", url,
                                "Pass `payload: {'url': 'https://example.com'}`."))
        raw_subpages = payload.get("max_subpages")
        if raw_subpages is None:
            max_subpages = 2
        elif isinstance(raw_subpages, bool) or not isinstance(raw_subpages, int):
            raise Refused(fault("shape", "payload.max_subpages", "`max_subpages` must be an integer", raw_subpages,
                                "Pass an integer between 0 and 5 for `payload.max_subpages`."))
        else:
            max_subpages = max(0, min(5, raw_subpages))

        raw_timeout = payload.get("timeout")
        if raw_timeout is None:
            timeout = 10.0
        elif isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)) or not math.isfinite(float(raw_timeout)):
            raise Refused(fault("shape", "payload.timeout", "`timeout` must be a finite number", raw_timeout,
                                "Pass a number between 1.0 and 15.0 for `payload.timeout`."))
        else:
            timeout = max(1.0, min(15.0, float(raw_timeout)))

        try:
            crawled = brand_crawl.crawl_brand_site(
                url.strip(),
                max_subpages=max_subpages,
                timeout=timeout,
            )
        except (ValueError, TypeError, OSError, RuntimeError, adapter_network.Failed, *adapter_network.TRANSIENT) as exc:
            raise Refused(fault("network", "payload.url", str(exc), url,
                                "Provide a valid, reachable public http(s) URL."))
        step = agent(
            "account",
            "Record distilled brand voice and offer notes into ACCOUNT.md memory.",
            args={"action": "memory_patch", "account": account_id, "scope": "account", "mode": "append"},
            fill=["content", "reason"],
        )
        return answer(
            f"account scout brand_crawl: crawled {len(crawled.get('pages_crawled') or ())} page(s) on {crawled.get('domain') or url}",
            step,
            account=account_id,
            brand=crawled,
        )

    if sub == "ingest_url":
        force = bool(payload.get("force", False))
        raw_max_images = payload.get("max_images")
        if raw_max_images is None:
            max_images = 8
        elif isinstance(raw_max_images, bool) or not isinstance(raw_max_images, int) or raw_max_images < 0:
            raise Refused(fault(
                "shape",
                "payload.max_images",
                "`max_images` must be a non-negative integer",
                raw_max_images,
                "Pass an integer >= 0 for `payload.max_images`.",
            ))
        else:
            max_images = min(20, raw_max_images)

        source_doc = payload.get("source_doc")
        if source_doc is not None:
            if not isinstance(source_doc, dict):
                raise Refused(fault(
                    "shape",
                    "payload.source_doc",
                    "`source_doc` must be a JSON object",
                    type(source_doc).__name__,
                    "Pass an extracted document dict in `payload.source_doc`.",
                ))
            extracted = dict(source_doc)
            if not extracted.get("url") and isinstance(payload.get("url"), str) and payload["url"].strip():
                extracted["url"] = payload["url"].strip()
            doc_url = str(extracted.get("url") or "").strip()
            if doc_url:
                extracted.setdefault("url_norm", research_extract.normalize_source_url(doc_url))
                extracted.setdefault("source_kind", research_extract.detect_source_kind(doc_url))
            raw_imgs = extracted.get("images")
            if isinstance(raw_imgs, list) and raw_imgs and any(isinstance(im, dict) and "score" not in im for im in raw_imgs):
                ctx = " ".join(
                    str(p)
                    for p in (
                        extracted.get("title") or "",
                        extracted.get("description") or "",
                        *(extracted.get("headings") or ())[:8],
                    )
                    if p
                )
                extracted["images"] = research_extract.rank_extracted_images(
                    raw_imgs,
                    context_text=ctx,
                    max_images=max_images,
                )
        else:
            url = payload.get("url")
            if not isinstance(url, str) or not url.strip():
                raise Refused(fault(
                    "shape",
                    "payload.url",
                    "`ingest_url` requires a non-empty `url` or offline `source_doc`",
                    url,
                    "Pass `payload: {'url': 'https://example.com/article'}` or offline `payload: {'source_doc': {...}}`.",
                ))
            html_override = payload.get("html")
            if html_override is not None and not isinstance(html_override, str):
                raise Refused(fault(
                    "shape",
                    "payload.html",
                    "`html` must be a string",
                    type(html_override).__name__,
                    "Pass raw HTML, Markdown, or XML text in `payload.html`.",
                ))
            content_type = str(payload.get("content_type") or "")
            try:
                extracted = research_extract.extract_source(
                    url.strip(),
                    html_override=html_override,
                    content_type=content_type,
                    max_images=max_images,
                    resolve_dns=html_override is None,
                )
            except (ValueError, TypeError) as exc:
                msg = str(exc)
                low = msg.lower()
                err_cls = (
                    "security"
                    if any(tok in low for tok in ("forbidden", "private", "non-public", "loopback", "internal"))
                    else "shape"
                )
                raise Refused(fault(
                    err_cls,
                    "payload.url",
                    msg,
                    url,
                    "Provide a valid public http(s) URL (no private, loopback, or metadata hosts).",
                ))
            except (OSError, RuntimeError, adapter_network.HttpError, adapter_network.Failed, *adapter_network.TRANSIENT) as exc:
                raise Refused(fault(
                    "network",
                    "payload.url",
                    str(exc),
                    url,
                    "Provide a reachable public http(s) URL or pass offline `payload.source_doc`.",
                ))

        report = research.ingest_source_report(top, account_id, extracted, force=force)
        step = agent(
            "account",
            "Fan out this source report into non-overlapping multi-channel campaign ideas.",
            args={
                "action": "ideas",
                "account": account_id,
                "sub_action": "campaign_plan",
                "payload": {"source_url": report["url_norm"] or report["url"]},
            },
        )
        if report["already_used"]:
            did = (
                f"account scout ingest_url: `{report['url_norm']}` already ingested "
                f"({len(report['facts'])} facts, {len(report['images'])} images)"
            )
        else:
            did = (
                f"account scout ingest_url: ingested `{report['url_norm']}` "
                f"({len(report['facts'])} facts, {len(report['images'])} images, mode={report['recommended_visual_mode']})"
            )
        return answer(
            did,
            step,
            warnings=list(report.get("warnings") or ()),
            files=[report["db"]] if report.get("db") else [],
            account=account_id,
            source_report=report,
        )

    raise Refused(fault(
        "shape",
        "sub_action",
        "unknown scout sub_action",
        sub,
        f"Use one of: {', '.join(_SCOUT_SUB_ACTIONS)}.",
        allowed=list(_SCOUT_SUB_ACTIONS),
    ))


def _run_ideas(top: Workspace, account_id: str, args: dict) -> dict:
    sub = args.get("sub_action") or "list"
    payload = args.get("payload") or {}

    if sub == "create":
        ideas_in = payload["ideas"] if "ideas" in payload and payload["ideas"] is not None else []
        min_score = payload.get("min_score")
        if min_score is not None:
            if isinstance(min_score, bool) or not isinstance(min_score, int):
                raise Refused(fault(
                    "shape",
                    "payload.min_score",
                    "`min_score` must be an integer",
                    min_score,
                    "Pass an integer threshold in `payload.min_score` or omit it to use the default.",
                ))
        res = research.create_ideas(top, account_id, ideas_in, min_score=min_score)
        db_rel = top.rel(research.research_db_path(top, account_id))
        step = agent(
            "account",
            "Review and rate ideas in the Idea Bank (approve, reject, or twist).",
            args={"action": "ideas", "account": account_id, "sub_action": "list"},
        )
        return answer(
            f"account ideas create: saved {res['count']} idea(s)",
            step,
            warnings=list(res.get("warnings") or ()),
            files=[db_rel],
            account=account_id,
            ideas=res["created"],
            count=res["count"],
        )

    if sub == "list":
        status = payload.get("status") if payload.get("status") is not None else args.get("status")
        goal = payload.get("goal")
        limit = _parse_limit(payload, args, default=20)
        rows = research.list_ideas(top, account_id, status=status, goal=goal, limit=limit)
        if any(row.get("status") == "approved" for row in rows):
            step = agent(
                "plan",
                "Fetch a format guide with approved Idea Bank concepts injected.",
                args={"action": "guide", "account": account_id, "topic": "format"},
                fill=["format"],
            )
        elif rows:
            step = agent(
                "account",
                "Rate an idea (approve, reject, or twist).",
                args={"action": "ideas", "account": account_id, "sub_action": "rate"},
                fill=["payload"],
            )
        else:
            step = agent(
                "account",
                "No ideas yet; create scored ideas from scout research.",
                args={"action": "ideas", "account": account_id, "sub_action": "create"},
                fill=["payload"],
            )
        return answer(
            f"account ideas list: {len(rows)} idea(s)",
            step,
            account=account_id,
            ideas=rows,
            count=len(rows),
        )

    if sub == "rate":
        res = research.rate_idea(
            top,
            account_id,
            idea_id=str(payload.get("idea_id") or ""),
            decision=str(payload.get("decision") or ""),
            reason=str(payload.get("reason") or args.get("reason") or ""),
            twist=str(payload.get("twist") or ""),
        )
        proposal = res.get("taste_rule_proposal")
        if proposal:
            step = agent(
                "account",
                "Taste > Virality rule triggered (3+ matching feedback reasons). Patch ACCOUNT.md memory.",
                args={"action": "memory_patch", "account": account_id, "scope": "account", "mode": "append"},
                fill=["content", "reason"],
            )
        elif res["status"] == "approved":
            step = agent(
                "plan",
                "Idea approved. Fetch the format guide to plan this concept.",
                args={"action": "guide", "account": account_id, "topic": "format"},
                fill=["format"],
            )
        else:
            step = agent(
                "account",
                "Inspect remaining ideas in the Idea Bank.",
                args={"action": "ideas", "account": account_id, "sub_action": "list"},
            )
        db_rel = top.rel(research.research_db_path(top, account_id))
        return answer(
            f"account ideas rate: `{res['idea_id']}` -> {res['status']} ({res['decision']})",
            step,
            files=[db_rel],
            account=account_id,
            rating=res,
            taste_rule_proposal=proposal,
        )

    if sub == "campaign_plan":
        res = research.build_campaign_plan(
            top,
            account_id,
            source_url=str(payload.get("source_url") or payload.get("url") or ""),
            title=str(payload.get("title") or ""),
            facts=payload.get("facts"),
            channels=payload.get("channels"),
            count=payload.get("count"),
            goal=str(payload.get("goal") or "reach"),
            reach=str(payload.get("reach") or "broad"),
        )
        step = agent(
            "account",
            "Review and rate the generated campaign ideas (approve slots to surface them in planning guides).",
            args={"action": "ideas", "account": account_id, "sub_action": "list"},
        )
        return answer(
            f"account ideas campaign_plan: created {res['ideas_created']} campaign idea(s) "
            f"({res['campaign_id']}, max_overlap={res['max_overlap']:.2f})",
            step,
            warnings=list(res.get("warnings") or ()),
            files=[res["db"]] if res.get("db") else [],
            account=account_id,
            campaign=res,
            ideas=res["ideas"],
            count=res["ideas_created"],
        )

    raise Refused(fault(
        "shape",
        "sub_action",
        "unknown ideas sub_action",
        sub,
        f"Use one of: {', '.join(_IDEAS_SUB_ACTIONS)}.",
        allowed=list(_IDEAS_SUB_ACTIONS),
    ))


def _run_perf(top: Workspace, account_id: str, args: dict) -> dict:
    sub = args.get("sub_action") or "diagnose"
    payload = args.get("payload") or {}

    if sub == "record":
        if "posts" in payload and payload["posts"] is not None:
            rows_in = payload["posts"]
        elif "rows" in payload and payload["rows"] is not None:
            rows_in = payload["rows"]
        else:
            rows_in = []
        res = perf.record_posts(top, account_id, rows_in)
        step = agent(
            "account",
            "Run duration-banded diagnostics and hook attribution on recorded posts.",
            args={"action": "perf", "account": account_id, "sub_action": "diagnose"},
        )
        return answer(
            f"account perf record: recorded {res['recorded']} post(s)",
            step,
            files=[res["db_path"]] if res.get("db_path") else [],
            account=account_id,
            perf=res,
        )

    if sub == "import_csv":
        source = str(payload.get("source") or "auto")
        default_channel = str(payload.get("default_channel") or "")
        if payload.get("csv_text") is not None:
            if not isinstance(payload["csv_text"], str):
                raise Refused(fault("shape", "payload.csv_text", "`csv_text` must be a string",
                                    type(payload["csv_text"]).__name__, "Pass raw CSV text as a string."))
            try:
                rows = csv_import.parse_csv_text(payload["csv_text"], source=source, default_channel=default_channel)
            except ValueError as exc:
                raise Refused(fault("shape", "payload.source", str(exc), source,
                                    "Use `auto` or a supported CSV export source."))
        elif payload.get("csv_file") is not None:
            raw_file = payload["csv_file"]
            if not isinstance(raw_file, str) or not raw_file.strip():
                raise Refused(fault("shape", "payload.csv_file", "`csv_file` must be a non-empty file path", raw_file,
                                    "Pass a relative path inside this account folder or pass CSV text in `payload.csv_text`."))
            cleaned_file = raw_file.strip()
            if Path(cleaned_file).is_absolute():
                raise Refused(fault(
                    "security",
                    "payload.csv_file",
                    "Absolute paths are not allowed for `csv_file`.",
                    raw_file,
                    "Pass a relative path inside this account folder or pass CSV text in `payload.csv_text`.",
                ))
            acc_ws = top.for_account(account_id)
            try:
                csv_path = acc_ws.path(cleaned_file)
                resolved_csv = csv_path.resolve()
                resolved_csv.relative_to(acc_ws.root.resolve())
            except (OSError, ValueError):
                raise Refused(fault(
                    "file",
                    "payload.csv_file",
                    "relative `csv_file` must stay inside this account folder",
                    raw_file,
                    "Pass a relative path inside this account folder without `..` or escaping symlinks.",
                ))
            if not resolved_csv.is_file():
                raise Refused(fault("file", "payload.csv_file", "CSV file does not exist", raw_file,
                                    "Check the path and pass an existing CSV file inside this account folder."))
            try:
                rows = csv_import.parse_csv_file(resolved_csv, source=source, default_channel=default_channel)
            except (OSError, ValueError) as exc:
                raise Refused(fault("file", "payload.csv_file", str(exc), raw_file,
                                    "Provide a readable UTF-8 CSV file with a supported header schema."))
        else:
            raise Refused(fault("shape", "payload", "`import_csv` requires `csv_text` or `csv_file`", payload,
                                "Pass CSV content in `payload.csv_text` or a path in `payload.csv_file`."))

        res = perf.record_posts(top, account_id, rows)
        step = agent(
            "account",
            "Run duration-banded diagnostics and hook attribution on imported posts.",
            args={"action": "perf", "account": account_id, "sub_action": "diagnose"},
        )
        return answer(
            f"account perf import_csv: imported {res['recorded']} post(s)",
            step,
            files=[res["db_path"]] if res.get("db_path") else [],
            account=account_id,
            perf=res,
        )

    if sub == "fetch":
        source = str(payload.get("source") or "").strip()
        fetch_kwargs = {k: v for k, v in payload.items() if k != "source"}
        try:
            rows = perf_connectors.fetch_perf_source(source, **fetch_kwargs)
        except perf_connectors.ConnectorConfigError as exc:
            raise Refused(fault("missing", "credentials", str(exc), source,
                                "Set the required read-only analytics token in the environment or `.env`."))
        except perf_connectors.ConnectorHttpError as exc:
            raise Refused(fault("internal", "connector", str(exc), source,
                                "Check analytics API permissions or retry later."))
        except (ValueError, TypeError) as exc:
            raise Refused(fault("shape", "payload", str(exc), source,
                                "Check `payload.source` and connector keyword parameters."))
        res = perf.record_posts(top, account_id, rows)
        step = agent(
            "account",
            "Run duration-banded diagnostics on fetched performance metrics.",
            args={"action": "perf", "account": account_id, "sub_action": "diagnose"},
        )
        return answer(
            f"account perf fetch: fetched and recorded {res['recorded']} post(s) from `{source}`",
            step,
            files=[res["db_path"]] if res.get("db_path") else [],
            account=account_id,
            perf=res,
        )

    if sub == "diagnose":
        limit = _parse_limit(payload, args, default=20)
        diag = perf.diagnose_account(top, account_id, unit_econ=payload.get("unit_econ"), limit=limit)
        if diag.get("reflection_proposals"):
            step = agent(
                "account",
                "Measured attribution surfaced repeatable winners/drags. Patch ACCOUNT.md memory with the rule.",
                args={"action": "memory_patch", "account": account_id, "scope": "account", "mode": "append"},
                fill=["content", "reason"],
            )
        elif diag.get("recut_proposals"):
            step = agent(
                "plan",
                "1-variable 0-3s hook re-cut recommended. Read the hooks guide before drafting the re-cut.",
                args={"action": "guide", "account": account_id, "topic": "hooks"},
            )
        else:
            step = agent(
                "plan",
                "Use measured hook performance when planning the next output.",
                args={"action": "guide", "account": account_id, "topic": "format"},
                fill=["format"],
            )
        files_out = [diag["db_path"]] if diag.get("posts_total", 0) > 0 and diag.get("db_path") else []
        extra_perf = {}
        if "period_comparison" in diag:
            extra_perf["period_comparison"] = diag["period_comparison"]
        return answer(
            f"account perf diagnose: analyzed {diag['posts_analyzed']}/{diag['posts_total']} post(s)",
            step,
            files=files_out,
            account=account_id,
            perf=diag,
            **extra_perf,
        )

    if sub == "leaderboard":
        lb = perf.hook_leaderboard(top, account_id)
        step = agent(
            "plan",
            "Use the top-performing hook mechanisms when drafting the next script.",
            args={"action": "guide", "account": account_id, "topic": "hooks"},
        )
        return answer(
            f"account perf leaderboard: {len(lb)} hook/style bucket(s)",
            step,
            account=account_id,
            leaderboard=lb,
        )

    raise Refused(fault(
        "shape",
        "sub_action",
        "unknown perf sub_action",
        sub,
        f"Use one of: {', '.join(_PERF_SUB_ACTIONS)}.",
        allowed=list(_PERF_SUB_ACTIONS),
    ))


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top
    if action == "list":
        listed = accounts.list_all(top)
        step = agent("account", "No account exists yet: create one.", args={"action": "create"}, fill=["name"]) if not listed \
            else agent("context", "Inspect an account's memory, boards, and catalog.", args={"account": listed[0]["id"]})
        return answer(f"account list: {len(listed)} account(s)", step, accounts=listed)

    if action == "create":
        if not args.get("name"):
            raise Refused(fault("shape", "name", "`account` create requires `name`", None, "Provide the channel or brand name in `name`."))
        rec, path = accounts.create(
            top,
            name=args["name"],
            language=args.get("language", "en"),
            dialect=args.get("dialect"),
            presenter_mode=args.get("presenter_mode", "faceless_narrator"),
            voice=args.get("voice"),
            audience=args.get("audience"),
            brand_id=args.get("brand_id"),
            auto_approve_under=args.get("auto_approve_under", 0.0),
            budget_ceiling=args.get("budget_ceiling"),
        )
        step = agent(
            "style",
            "Fork a global style pack into this account (or first run `account` `action: scout` "
            "with `sub_action: brand_crawl` / `estimate` to research the brand site and viral topics).",
            args={"action": "fork", "account": rec["id"]},
            fill=["pack"],
        )
        return answer(f"account create: created `{rec['name']}` ({rec['id']})", step,
                      files=[top.rel(path)], account=rec["id"], account_record=rec)

    if action == "update":
        _, account_id = scope.resolve(top, args, require_account=True)
        mutable = {k: args[k] for k in ("name", "language", "dialect", "presenter_mode", "voice", "audience",
                                        "brand_id", "default_board", "auto_approve_under", "budget_ceiling") if k in args}
        rec, path = accounts.update(top, account_id, **mutable)
        step = agent("context", "Review the updated account context.", args={"account": account_id})
        return answer(f"account update: updated `{rec['name']}` ({account_id})", step,
                      files=[top.rel(path)], account=account_id, account_record=rec)

    if action in ("memory_patch", "memory_undo"):
        mem_scope = args.get("scope", "account")
        account_id = None
        if mem_scope == "account":
            _, account_id = scope.resolve(top, args, require_account=True)
        mode = "undo" if action == "memory_undo" else args.get("mode", "append")
        res = memory.update_memory(
            top,
            scope=mem_scope,
            account_id=account_id,
            mode=mode,
            content=args.get("content", ""),
            old_text=args.get("old_text"),
            reason=args.get("reason", ""),
        )
        step = agent("context", "Memory updated. Inspect current context or continue planning.",
                     args={"account": account_id} if account_id else {})
        did = f"account {action}: updated {mem_scope} memory ({res['chars']}/{res['limit']} chars)"
        return answer(did, step, files=[res["file"]] if res.get("file") else [],
                      **({"account": account_id} if account_id else {}), memory=res)

    if action == "recall":
        _, account_id = scope.resolve(top, args, require_account=True)
        hits = memory.recall(
            top,
            account_id,
            query=args.get("query", ""),
            output_format=args.get("output_format"),
            status=args.get("status"),
            kind=args.get("kind"),
            limit=args.get("limit", 5),
        )
        step = agent("plan", "Use recalled verdicts and run history when planning the next output.",
                     args={"action": "guide", "account": account_id, "topic": "format"}, fill=["format"])
        return answer(f"account recall: found {len(hits)} episode(s)", step, account=account_id, episodes=hits)

    if action == "scout":
        _, account_id = scope.resolve(top, args, require_account=True)
        return _run_scout(top, account_id, args)

    if action == "ideas":
        _, account_id = scope.resolve(top, args, require_account=True)
        return _run_ideas(top, account_id, args)

    if action == "perf":
        _, account_id = scope.resolve(top, args, require_account=True)
        return _run_perf(top, account_id, args)

    raise Refused(fault("shape", "action", "unknown account action", action,
                        "Use one of: create, update, list, memory_patch, memory_undo, recall, scout, ideas, perf."))
