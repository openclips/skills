"""Step `account`: Account CRUD, OpenClips bounded Memory updates/undo, FTS5 episodic recall,
Account-scoped scout research, Idea Bank, and post-publish performance diagnostics."""
from __future__ import annotations

import contextlib
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from adapters import env as adapter_env, library as adapter_library, network as adapter_network, providers as adapter_providers, video_lab as adapter_video_lab
from adapters.perf import connectors as perf_connectors, csv_import
from adapters.research import brand_colours, brand_crawl, brand_look, extract as research_extract, sources as research_sources
from core import accounts, brand, catalog, data, files, jobs, memory, perf, prompt, research, scope, shape, style as looks, workspace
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
    "deconstruct",
    "review",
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


def _fetched(ws: Workspace, gate: dict, est: dict, query_spec: dict, max_usd: float) -> dict:
    """Fetch from a research source, and say for the budget of the Account what it cost (`jobs.hold_beside`)."""
    try:
        out = research_sources.fetch_source(est["source"], query_spec, max_usd=max_usd)
    except Exception as no:
        cost, ordered = getattr(no, "cost_usd", None), getattr(no, "ordered", False)
        refused = isinstance(no, (ValueError, TypeError)) or isinstance(no, adapter_network.HttpError) and 400 <= no.status < 500
        if not ordered and (refused or adapter_env.missing(est["env_keys"]) or adapter_providers.is_pre_send_network_error(no)):
            cost = 0.0   # nothing was started
        one = jobs.settle_beside(ws, gate.get("held"), cost)
        if cost is None and one:
            no.args = (f"{no}. {jobs.unsure_beside(one)}",)
        raise
    cost = out.get("cost_usd")
    jobs.settle_beside(ws, gate.get("held"), float(est["total_usd"] if cost is None else cost))
    return out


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
            fetched = _fetched(top.for_account(account_id), gate, est, query_spec, effective_max_usd)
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

        with ThreadPoolExecutor(1) as beside:     # the words of the site, while a browser looks at its page
            words = beside.map(lambda one: brand_crawl.crawl_brand_site(one, max_subpages=max_subpages, timeout=timeout), [url.strip()])
            try:
                seen, why, shut = brand.propose(top, account_id, url.strip()), "", False
            except (brand_look.Unread, ValueError, OSError) as no:
                seen, why, shut = None, str(no), isinstance(no, brand_look.Shut)
            try:
                crawled = next(words)
            except (ValueError, TypeError, OSError, RuntimeError, adapter_network.Failed, *adapter_network.TRANSIENT) as exc:
                if seen is None and not shut:
                    raise Refused(fault("network", "payload.url", f"{str(exc).split(': <')[0][:300]}. In a browser: {why}", url,
                                        "Provide a valid, reachable public http(s) URL."))
                crawled = {}
        if seen and len(crawled.get("body_excerpt") or "") < 200:     # a page that writes itself in the browser
            crawled = {**brand_crawl.crawl_brand_site(url.strip(), max_subpages=0, timeout=timeout, fetcher=lambda _: seen["page"]), "pages_crawled": crawled.get("pages_crawled") or [url.strip()]}
        did = f"account scout brand_crawl: crawled {len(crawled.get('pages_crawled') or ())} page(s) on {crawled.get('domain') or url}" if crawled else f"account scout brand_crawl: {url.strip()} lets no program read it"
        confirm = {"action": "update", "account": account_id, "payload": {"brand": {}}}
        if seen is None:
            step = person("I could not see your brand on your website, so please send me your logo as a file and name your main colour.", tool="account", args=confirm,
                          fill=["payload.brand.logo", "payload.brand.accent", "payload.brand.said"])
            warnings = [f"No browser read the page ({why})" + (", so `palette_hex` and `logo_urls` are guesses from its code. Show none of them as the brand." if crawled else ".")
                        + " Copy the logo into the Account folder, such as `inbox/logo.svg`, and write the colour that they name as #rrggbb, read from the logo when it is there."]
            return answer(f"{did}{', and read its text alone' if crawled else ''}", step, account=account_id, brand={**crawled, "look": None}, warnings=warnings)
        look = seen["look"]
        logo, main = look["logo"], look["accent"]
        two = main.get("or")
        if not main["is"]:
            ask = "Is this your brand, and what is its main colour? I found none on your website"
        elif two:
            ask = f"Is this your brand, and is its main colour your {brand_colours.word(main['is'])} ({main['is']}) or your {brand_colours.word(two['is'])} ({two['is']})? One word is enough"
        elif main.get("unseen"):       # its owner may have never seen it: a yes to the picture alone would let it slip through
            ask = f"Is this your brand, and is {brand_colours.word(main['is'])} ({main['is']}) its main colour? Your page shows no strong colour, and I found this one only in {main['unseen']}"
        else:
            ask = "Is this your brand? A yes is enough, or one thing that is wrong"
        if not logo or logo.get("small"):
            ask += ". Please send me your logo as a file too: " + ("there it is only a small picture" if logo else "I found none")
        doubt = [name for name, one in (("the logo", logo), ("the main colour", main["is"] and main), ("the type", look["font"])) if one and one["sure"] == brand_colours.LOW]
        step = person((f"Say first that their address leads to {look['led_to']}, a site with another name. " if look.get("led_to") else "") + f"Show the picture {seen['files'][0]} and ask: {ask}." + (f" Say that you are not sure of {' and '.join(doubt)}." if doubt else ""), tool="account", args=confirm,
                      fill=[*(["payload.brand.logo"] if not logo or logo.get("small") else []), *(["payload.brand.accent"] if two or not main["is"] else []), "payload.brand.said"])
        return answer(f"{did}, and saw its logo, colours and type", step, files=seen["files"], account=account_id,
                      brand={**{key: value for key, value in crawled.items() if key not in ("palette_hex", "logo_urls")}, "look": look})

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
            if (
                html_override is None
                and not (extracted.get("facts") or ())
                and not (extracted.get("images") or ())
                and not str(extracted.get("summary") or extracted.get("body") or extracted.get("text") or "").strip()
            ):
                warn_detail = "; ".join(str(w) for w in (extracted.get("warnings") or ()) if w)
                raise Refused(fault(
                    "network",
                    "payload.url",
                    f"URL extraction returned zero facts and zero usable text ({warn_detail or 'empty or blocked page'})",
                    url,
                    "For remote video URLs, use `account` (`action: scout`, `sub_action: deconstruct`) with `yt-dlp` or pass the transcript/text in `payload.source_doc`.",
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

    if sub in ("deconstruct", "review"):
        return _run_video_lab(top, account_id, sub, payload, args)

    raise Refused(fault(
        "shape",
        "sub_action",
        "unknown scout sub_action",
        sub,
        f"Use one of: {', '.join(_SCOUT_SUB_ACTIONS)}.",
        allowed=list(_SCOUT_SUB_ACTIONS),
    ))


_VIDEO_LAB_APPROVE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["estimate", "said"],
    "properties": {
        "estimate": {"type": "string", "minLength": 1},
        "said": {"type": "string", "minLength": 1},
        "ceiling_usd": {"type": "number", "minimum": 0},
    },
}


def _video_lab_model_spec() -> dict:
    """Resolve the declarative multimodal analysis model & rates from `config/models.yaml`."""
    reg_tasks = data.registry().get("tasks") or {}
    task_rec = reg_tasks.get("style.learn") or {}
    model_name = str(task_rec.get("default") or "")
    model_rec = data.model(model_name) or {}
    provider = str(model_rec.get("provider") or "")
    rates = model_rec.get("usd_per_mtok") if isinstance(model_rec.get("usd_per_mtok"), dict) else {}
    takes = model_rec.get("takes") if isinstance(model_rec.get("takes"), dict) else {}
    return {
        "model": str(model_rec.get("api_id") or model_name),
        "provider": provider,
        "rate_in": float(rates.get("in") or 4.0),
        "rate_out": float(rates.get("out") or 20.0),
        "vid_tps": float((takes.get("videos") or {}).get("tokens_per_second") or 300.0),
    }


def _local_file(top: Workspace, account_id: str, raw: str) -> Path:
    """A local file that a call names: by a path inside the Account or the Workspace, as `render` and
    every other answer gives it, else as a path of this computer."""
    for ws in (top.for_account(account_id), top):
        try:
            inside = ws.path(raw)
        except ValueError:   # an absolute path, or one that leaves the Workspace
            break
        if inside.is_file():
            return inside
    return Path(raw).expanduser().resolve()


def _run_video_lab(top: Workspace, account_id: str, sub: str, payload: dict, args: dict) -> dict:
    with contextlib.ExitStack() as held:   # what is held until the read is over: the lease on its Estimate
        return _video_lab(top, account_id, sub, payload, args, held)


def _video_lab(top: Workspace, account_id: str, sub: str, payload: dict, args: dict, until_the_end: contextlib.ExitStack) -> dict:
    """Execute `account scout deconstruct` or `account scout review` with Money Gate & board integration."""
    source_raw = payload.get("source") or payload.get("video") or payload.get("url") or payload.get("path")
    if not isinstance(source_raw, str) or not source_raw.strip():
        raise Refused(fault(
            "shape",
            "payload.source",
            f"`{sub}` requires a non-empty `source` (local MP4 path or public video URL)",
            source_raw,
            f"Pass `payload: {{'source': '/path/to/video.mp4'}}` or a public video URL.",
        ))
    source_str = source_raw.strip()
    local_source = None if adapter_video_lab.is_url(source_str) else _local_file(top, account_id, source_str)
    if local_source is not None:
        if not local_source.is_file():
            raise Refused(fault(
                "missing",
                "payload.source",
                "video file not found",
                source_str,
                "Provide an existing local MP4 path or a public video URL.",
            ))
        source_str = str(local_source)   # every later step reads the file that was found

    ref_raw = payload.get("reference") or payload.get("reference_video")
    ref_str = str(ref_raw).strip() if isinstance(ref_raw, str) and ref_raw.strip() else None
    local_ref = None
    if ref_str and not adapter_video_lab.is_url(ref_str):
        cand_ref = _local_file(top, account_id, ref_str)
        if not cand_ref.is_file():
            raise Refused(fault(
                "missing",
                "payload.reference",
                "reference file not found",
                ref_str,
                "Provide an existing local MP4/blueprint JSON path or a public video URL.",
            ))
        local_ref = cand_ref if cand_ref.suffix.lower() != ".json" else None
        ref_str = str(cand_ref)

    telemetry_only = bool(payload.get("telemetry_only", False))
    cue_region = payload.get("cue_region")
    if "cue_region" in payload:
        if not (sub == "deconstruct" and payload.get("telemetry_only") is True and _inside_the_picture(cue_region)):
            raise Refused(fault("shape", "payload.cue_region", "A cue region is a rectangle inside the video.",
                                cue_region, "Use offline deconstruct with telemetry_only true and [left, top, "
                                "width, height] as fractions, for example [0.05, 0.29, 0.90, 0.03]."))
    move = payload.get("move")
    if "move" in payload and not (
            sub == "deconstruct" and payload.get("telemetry_only") is True and isinstance(move, dict) and set(move) == {"box", "from_s", "to_s"}
            and _inside_the_picture(move["box"]) and all(type(move[key]) in (int, float) for key in ("from_s", "to_s"))
            and 0 <= move["from_s"] < move["to_s"] <= move["from_s"] + 10):
        raise Refused(fault("shape", "payload.move", "one move of one thing: a box that holds all of it and nothing else that moves, and up to 10 s",
                            move, "Use offline deconstruct with telemetry_only true and for example "
                            "{\"box\": [0, 0.2, 1, 0.3], \"from_s\": 3.9, \"to_s\": 5.4}. A turn's `box` can be passed on as it is."))
    board_id = str(payload.get("board") or "").strip()
    scoped_ws = top.for_account(account_id)
    measured_ref = None
    if telemetry_only and board_id:
        files.board(scoped_ws, board_id)
        measured_ref = catalog.measured_reference(scoped_ws, board_id)
        if sub == "review" and measured_ref is None and not ref_str and not payload.get("reference_blueprint"):
            raise Refused(fault("reference", "payload.board", "this Board has no measured Reference", board_id,
                                "Run offline deconstruct on the Board or pass a reference_blueprint."))
    deep_audio = bool(payload.get("deep_audio", False))
    requested_transcribe = bool(payload.get("transcribe", not telemetry_only))
    transcribe = False if telemetry_only else requested_transcribe
    auto_warns: list[str] = []
    if telemetry_only and payload.get("transcribe") is True:
        auto_warns.append(
            "Free `telemetry_only: true` runs strictly offline with zero external ASR calls; `transcribe` was forced to `false`."
        )

    # Pre-approval binary readiness: never quote paid analysis for a URL when `yt-dlp` is absent.
    if (adapter_video_lab.is_url(source_str) or (ref_str and adapter_video_lab.is_url(ref_str))) and not adapter_video_lab.yt_dlp_available():
        raise Refused(fault(
            "machine",
            "payload.source",
            "`yt-dlp` is not installed, so remote video URLs cannot be downloaded",
            source_str,
            "Install `yt-dlp` (`brew install yt-dlp` or `pip install yt-dlp`) or pass a local MP4 path instead.",
        ))

    spec = _video_lab_model_spec()
    model_override = str(payload.get("model") or "").strip()
    active_model = model_override or spec["model"] or adapter_video_lab.DEFAULT_ANALYSIS_MODEL

    est = adapter_video_lab.estimate_video_lab_cost(
        sub,
        local_source,
        reference_path=local_ref,
        source_key=source_str,
        reference_key=ref_str or "",
        deep_audio=deep_audio,
        transcribe=transcribe,
        telemetry_only=telemetry_only,
        model=active_model,
        rate_in=spec["rate_in"],
        rate_out=spec["rate_out"],
        vid_tps=spec["vid_tps"],
        provider=spec["provider"] or "multimodal",
    )

    approve = args.get("approve")
    if approve is not None:
        if (bad := shape.faults(approve, _VIDEO_LAB_APPROVE_SCHEMA, what="approve")):
            raise Refused(*bad)

    cost_usd = float(est.get("to_pay_usd") or 0.0)
    receipt_dir = top.path("accounts", account_id, "video_lab", "receipts")
    receipt_file = receipt_dir / f"{est['digest']}.json"

    if cost_usd > 0.0:
        # Pre-approval credential check: never ask for paid approval when the required analysis provider key is missing.
        missing_provider_errs: list[dict] = []
        seen_provs: set[str] = set()
        for row in (est.get("rows") or ()):
            if not isinstance(row, dict) or float(row.get("usd") or 0.0) <= 0.0:
                continue
            prov_name = str(row.get("provider") or "").strip()
            if not prov_name or prov_name in seen_provs:
                continue
            seen_provs.add(prov_name)
            miss_keys = data.provider_missing_keys(prov_name)
            if miss_keys:
                miss_txt = ", ".join(miss_keys)
                missing_provider_errs.append(fault(
                    "machine",
                    "payload",
                    f"paid `account scout {sub}` requires `{prov_name}` credentials ({miss_txt}) which are not configured",
                    miss_txt,
                    "Re-run with `payload.telemetry_only: true` for $0.00 local telemetry and contact sheets. "
                    "Review the frames and audio locally. No extra key is needed.",
                ))
        if missing_provider_errs:
            raise Refused(*missing_provider_errs)

        eff_approve, auto_w = scope.auto_approve(top, account_id, est, approve, again=receipt_file.is_file())
        auto_warns.extend(auto_w)
        if eff_approve is None:
            leave_names = ", ".join(item["file"] for item in (est.get("leaves") or ())) or source_str
            step = person(
                f"Approve `account scout {sub}` ({jobs.dollars(cost_usd)}; digest `{est['digest']}`; sends {leave_names}), "
                "or re-run with `payload.telemetry_only: true` for a free ($0.00) Layer-1 measurement + contact sheets.",
                tool="account",
                args={"action": "scout", "account": account_id, "sub_action": sub, "payload": payload},
                fill=["approve"],
            )
            return answer(
                f"account scout {sub}: nothing spent; approval needed ({jobs.dollars(cost_usd)}, digest `{est['digest']}`)",
                step,
                warnings=auto_warns,
                account=account_id,
                estimate=est,
            )
        if eff_approve.get("estimate") != est["digest"]:
            raise Refused(fault(
                "approval",
                "approve.estimate",
                "approval must name the current estimate digest",
                eff_approve.get("estimate"),
                f"Ask the person to approve digest `{est['digest']}` ({jobs.dollars(cost_usd)}).",
            ))
        if "how" not in eff_approve:
            jobs.check_approval_said(eff_approve.get("said"), est)
        raw_ceil = eff_approve.get("ceiling_usd")
        if raw_ceil is not None:
            if isinstance(raw_ceil, bool) or not isinstance(raw_ceil, (int, float)) or not math.isfinite(float(raw_ceil)):
                raise Refused(fault(
                    "approval",
                    "approve.ceiling_usd",
                    "the ceiling of a yes must be a finite dollar amount",
                    str(raw_ceil),
                    f"Leave `ceiling_usd` out or set it to {cost_usd} or more.",
                ))
            if float(raw_ceil) < cost_usd - 1e-9:
                raise Refused(fault(
                    "approval",
                    "approve.ceiling_usd",
                    "the ceiling of a yes must cover the current estimate",
                    float(raw_ceil),
                    f"Raise `approve.ceiling_usd` to at least {jobs.dollars(cost_usd)} or re-run with `telemetry_only: true`.",
                ))

        # One yes is one read: a second call for the same one waits for the first, and then gets its report.
        lease = scoped_ws.host.lease(f"accounts/{account_id}/video_lab/{est['digest']}", jobs.RUN_S)
        if lease is None:
            raise Refused(fault("busy", "approve.estimate", "one approved read runs once", est["digest"], "It is being made by another call. Make the same call again in a minute: it gives you the report and pays nothing."))
        until_the_end.callback(lease.release)

        # Idempotent replay: never double-call or double-bill the exact same approved digest.
        if receipt_file.is_file():
            try:
                saved = json.loads(receipt_file.read_text(encoding="utf-8"))
                saved_json = top.path(saved["report_file"]) if saved.get("report_file") else None
                saved_md = top.path(saved["md_file"]) if saved.get("md_file") else None
                if saved_json and saved_json.is_file() and saved_md and saved_md.is_file():
                    cached_report = json.loads(saved_json.read_text(encoding="utf-8"))
                    cached_md = saved_md.read_text(encoding="utf-8")
                    auto_warns.append(
                        f"Reused prior approved result for digest `{est['digest']}` (idempotent replay; $0.00 additional spend)."
                    )
                    replay_step = person(
                        f"Review the saved report (`{saved['md_file']}`); nothing new was sent or spent.",
                    )
                    return answer(
                        f"account scout {sub}: already completed for digest `{est['digest']}` (idempotent replay; $0.00 extra spent)",
                        replay_step,
                        warnings=auto_warns,
                        files=list(saved.get("files") or ()),
                        account=account_id,
                        video_lab=cached_report,
                        markdown=cached_md,
                        estimate=est,
                        idempotent_replay=True,
                    )
            except (OSError, ValueError, KeyError):
                pass

    acc_doc = accounts.get(top, account_id) if account_id else {}
    brand_name = str(payload.get("brand") or (acc_doc.get("name") if isinstance(acc_doc, dict) else "") or "")
    language = str(payload.get("language") or (acc_doc.get("language") if isinstance(acc_doc, dict) else "") or "")
    dialect = str(payload.get("dialect") or prompt.dialect_for(acc_doc if isinstance(acc_doc, dict) else None, language) or "")
    platform = str(payload.get("platform") or "")
    output_language = str(payload.get("output_language") or "en")

    stem_slug = re.sub(r"[^a-z0-9_-]+", "-", (local_source.stem if local_source else source_str[-24:]).lower()).strip("-") or "video"
    out_dir = top.path("accounts", account_id, "video_lab", f"{sub}-{stem_slug[:36]}")
    out_dir.mkdir(parents=True, exist_ok=True)

    held = jobs.hold_beside(scoped_ws, f"scout {sub}", cost_usd, est["digest"])
    try:
        if sub == "deconstruct":
            report = adapter_video_lab.deconstruct_video(
                source_str,
                brand_name=brand_name,
                brand_context=str(payload.get("brand_context") or ""),
                target_platform=platform,
                language=language,
                output_language=output_language,
                deep_audio=deep_audio,
                transcribe=transcribe,
                telemetry_only=telemetry_only,
                model=active_model,
                work_dir=out_dir / "work",
                **({"cue_region": cue_region} if cue_region is not None else {}),
                **({"move": move} if move is not None else {}),
            )
            md_text = adapter_video_lab.render_deconstruct_markdown(report)
        else:
            bp_in = payload.get("reference_blueprint") if isinstance(payload.get("reference_blueprint"), dict) else None
            report = adapter_video_lab.review_video(
                source_str,
                reference_path=ref_str,
                reference_blueprint=bp_in or (measured_ref if not ref_str else None),
                brief=str(payload.get("brief") or ""),
                creator_name=str(payload.get("creator") or ""),
                style_slug=str(payload.get("style") or ""),
                brand_name=brand_name,
                brand_guardrails=str(payload.get("brand_guardrails") or ""),
                target_platform=platform,
                language=language,
                dialect=dialect,
                output_language=output_language,
                deep_audio=deep_audio,
                transcribe=transcribe,
                telemetry_only=telemetry_only,
                model=active_model,
                work_dir=out_dir / "work",
            )
            md_text = adapter_video_lab.render_review_markdown(report)
    except Exception as exc:
        # What was paid before it ended, such as the transcript, and what was sent and never answered. A film that fails on this computer cost nothing.
        unsure = jobs.unsure_beside(jobs.settle_beside(scoped_ws, held, getattr(exc, "spent_usd", 0.0), getattr(exc, "unsure_usd", 0.0)))
        if not isinstance(exc, (adapter_providers.Refused, FileNotFoundError, ValueError, RuntimeError, OSError, adapter_network.HttpError, adapter_network.Failed)) \
                or isinstance(exc, Refused):
            raise
        fix_msg = (
            "Verify the video path or public URL (remote URLs require network access and `yt-dlp`), "
            "or pass a local MP4 path instead."
            if telemetry_only else
            "Verify the video path/URL and required credentials (or pass `telemetry_only: true` for free offline Layer-1 telemetry + contact sheets)."
        ) + (f" {unsure}" if unsure else "")
        raise Refused(fault(
            "runtime",
            "payload.source",
            str(exc),
            source_str,
            fix_msg,
        ))

    # Only subject-free measurements cross into an offline Board. The lease
    # protects the series update, without locking the Board while decoding.
    measured_path = None
    if telemetry_only and board_id and sub == "deconstruct" and isinstance(report.get("reference_blueprint"), dict):
        with scoped_ws.lease(f"boards/{board_id}"):
            board_bp = scoped_ws.path("boards", board_id, catalog.RECIPE_BLUEPRINT_JSON)
            previous = catalog.measured_reference(scoped_ws, board_id)
            if board_bp.exists() and previous is None:
                auto_warns.append("Kept the existing Board blueprint. Use a fresh Board to save this measurement.")
            else:
                study = catalog.add_reference_measurement(previous, report["reference_blueprint"])
                measured_path = top.rel(scoped_ws.write_json(board_bp, study))
                report["manner_patch"] = study["manner_patch"]
                # Give a video learner the exact optional patch keys without
                # inflating the tool list seen by every MCP client.
                report["style_fields"] = {
                    "style_parts": ["drawn", "colours", "finish", "avoid"],
                    "look_patch": list(catalog.LOOK_PATCH_KEYS),
                    "flat_hex_keys": ["ink", "paper", "accent"],
                    "delivery_size": "plan.sizes",
                }
                # Clients often read the guide before learning the Style. Give them
                # the configured Format here, outside the reusable measurements.
                if fmt := (data.registry().get("short_video_routes") or {}).get("format"):
                    report["format_guide"] = {
                        "tool": "plan",
                        "args": {"action": "guide", "account": account_id, "board": board_id,
                                 "topic": "format", "format": fmt},
                    }
                report["reference_count"] = len(study["measurements"])

    json_file = out_dir / f"{sub}.json"
    md_file = out_dir / f"{sub}.md"
    json_file.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_file.write_text(md_text, encoding="utf-8")
    written_files = [top.rel(json_file), top.rel(md_file)]
    seen = report.get("telemetry") or {}
    beside = report.get("reference_parity") or {}
    for cs_path_raw in (*(seen.get("contact_sheets") or ()), *filter(None, (seen.get("turns_strip"), beside.get("sheet"), beside.get("movement_sheet")))):
        try:
            cs_p = Path(cs_path_raw).resolve()
            if cs_p.is_file():
                written_files.append(top.rel(cs_p))
        except (OSError, ValueError):
            pass

    # Persist durable receipt & spend ledger for paid Video Lab runs so replays are idempotent and `context.money` accounts for them.
    actual_cost = round(float(report.get("cost_usd") or 0.0), 6)
    if cost_usd > 0.0:
        unsure_usd = float(report.get("cost_unsure_usd") or 0.0)
        one = jobs.settle_beside(scoped_ws, held, actual_cost - unsure_usd if actual_cost > 0 else cost_usd, unsure_usd)
        if unsure_usd and one:
            auto_warns.append(jobs.unsure_beside(one))
        receipt_dir.mkdir(parents=True, exist_ok=True)
        receipt_doc = {
            "digest": est["digest"],
            "sub_action": sub,
            "source": source_str,
            "cost_usd": actual_cost if actual_cost > 0 else cost_usd,
            "estimated_usd": cost_usd,
            "report_file": top.rel(json_file),
            "md_file": top.rel(md_file),
            "files": written_files,
            "at": workspace.now(),
        }
        receipt_file.write_text(json.dumps(receipt_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        ledger_path = top.path("accounts", account_id, "video_lab", "ledger.json")
        try:
            ledger_rows = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.is_file() else []
            if not isinstance(ledger_rows, list):
                ledger_rows = []
        except (OSError, ValueError):
            ledger_rows = []
        ledger_rows.append({
            "digest": est["digest"],
            "held": held["id"] if held else None,
            "sub_action": sub,
            "usd": actual_cost if actual_cost > 0 else cost_usd,
            "at": receipt_doc["at"],
        })
        ledger_path.write_text(json.dumps(ledger_rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # A local clip for side-by-side comparison belongs only to the model-backed workflow.
    if sub == "deconstruct" and isinstance(report.get("reference_blueprint"), dict):
        bp_local = out_dir / "reference_blueprint.json"
        bp_local.write_text(json.dumps(report["reference_blueprint"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written_files.append(top.rel(bp_local))
        if measured_path:
            written_files.append(measured_path)
        if board_id and not telemetry_only:
            board_dir = scoped_ws.path("boards", board_id)
            if board_dir.is_dir():
                board_bp_doc = json.loads(json.dumps(report["reference_blueprint"]))
                src_video_raw = str((report.get("telemetry") or {}).get("file") or "").strip()
                if src_video_raw:
                    src_p = Path(src_video_raw)
                    if src_p.is_file():
                        dest_ref = board_dir / "videos" / "primary_reference.mp4"
                        staged = adapter_video_lab.stage_board_reference_video(src_p, dest_ref)
                        if staged is not None:
                            prim = board_bp_doc.setdefault("primary_reference", {})
                            if isinstance(prim, dict):
                                prim["local_video"] = "videos/primary_reference.mp4"
                            written_files.append(top.rel(staged))
                board_bp = board_dir / "reference_blueprint.json"
                board_bp.write_text(json.dumps(board_bp_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                written_files.append(top.rel(board_bp))

    if sub == "deconstruct":
        if telemetry_only:
            sheets = (report.get("telemetry") or {}).get("contact_sheets") or []
            sheet_note = f" Open the {len(sheets)} contact sheet(s) visually to inspect framing, props, and transitions." if sheets else ""
            if found := (report.get("telemetry") or {}).get("turns"):
                sheet_note += f" `turns` lists {len(found)} moments in which something changes, also inside a shot, and `turns.png` shows each before and after."
            if (report.get("telemetry") or {}).get("movement"):
                sheet_note += " `movement` holds the curve of each stretch: give its `keys` to `OpenClipsMoves.through` in your scene, and it speeds up and slows down as the example does."
            board_note = f" Inspect the suggested Manner with `style show` on Board {board_id}." if measured_path else ""
            step = person(
                f"Local telemetry saved to `{top.rel(md_file)}` ($0.00, Checked/Not-Checked listed).{sheet_note}{board_note} "
                "Confirm what to keep or swap before planning a remix."
            )
            if measured_path:
                learn_args: dict = {"action": "learn", "account": account_id, "board": board_id}
                keep_manner = ""
                if report.get("manner_patch"):
                    learn_args["manner_patch"] = report["manner_patch"]
                    keep_manner = "Keep manner_patch. "
                step = agent(
                    "style",
                    "Inspect the contact sheets and `turns.png`. Describe only the transferable qualities in style_parts "
                    "(drawn, colours, finish, avoid as descriptive words without hex codes, sizes or timing, "
                    + f"at most {', '.join(f'{most} words in {part.lower()}' for part, most in looks.guide()['limits'].items())}). "
                    + keep_manner
                    + "Pass look_patch with flat #rrggbb keys ink, paper and accent (guided by "
                    "visual_look.dominant_hexes) so local Kit graphics inherit this palette instead of "
                    "default starter colours. The Reference aspect is already saved. Choose plan.sizes later. "
                    "Leave out files, creator identities and copied text."
                    + (" For the next guide, use video_lab.format_guide exactly. The format is a Catalog ID."
                       if report.get("format_guide") else ""),
                    args=learn_args, fill=["style_parts"],
                )
            did = f"account scout deconstruct: local telemetry on `{stem_slug}` ($0.00)"
        else:
            step = agent(
                "account",
                "Promote verified viral drivers from this deconstruction into scored Idea Bank entries or plan a remix video.",
                args={"action": "ideas", "account": account_id, "sub_action": "create"},
                fill=["payload"],
            )
            beats_n = len(((report.get("analysis") or {}).get("beat_map")) or ())
            did = f"account scout deconstruct: analyzed `{stem_slug}` ({beats_n} beats, {jobs.dollars(float(report.get('cost_usd') or 0.0))})"
    else:
        rev_obj = report.get("review") or {}
        if telemetry_only:
            verdict = report.get("verdict") or "MEASURED_ONLY"
            sheets = (report.get("telemetry") or {}).get("contact_sheets") or []
            sheet_note = (
                f" Open the generated contact sheet(s) ({', '.join(top.rel(Path(p)) for p in sheets[:3] if Path(p).is_file())}) "
                "with your vision to inspect continuity, props, lighting, hands, and text."
                if sheets
                else " Inspect frames directly before calling this clip clean."
            )
            step = person(
                f"Local measurement only (`MEASURED_ONLY`, `{top.rel(md_file)}`).{sheet_note} "
                "Report both Checked and Not Checked items to the creator."
            )
            did = f"account scout review: `{verdict}` on `{stem_slug}` ($0.00)"
        else:
            verdict = rev_obj.get("verdict") or "DONE"
            score = rev_obj.get("overall_score")
            score_bit = f" {float(score):.1f}/10" if isinstance(score, (int, float)) else ""
            step = person(
                f"Share the Creator Fix Sheet (`{top.rel(md_file)}`) with the video creator or apply the listed P0/P1 edits.",
            )
            did = f"account scout review: `{verdict}`{score_bit} on `{stem_slug}` ({jobs.dollars(float(report.get('cost_usd') or 0.0))})"

    return answer(
        did,
        step,
        warnings=auto_warns,
        files=written_files,
        account=account_id,
        video_lab=report,
        markdown=md_text,
        estimate=est,
    )


def _inside_the_picture(box: object) -> bool:
    """Whether this is `[left, top, width, height]` of a rectangle in the picture, as shares of it."""
    return (isinstance(box, list) and len(box) == 4 and all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
            and box[2] > 0 and box[3] > 0 and box[0] + box[2] <= 1 and box[1] + box[3] <= 1)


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


def _wallet(top: Workspace) -> dict:
    """`account` (`action: wallet`): which workspace the configured key is used with and what it
    can spend there, read live with two free requests. It is its own action so that `context`
    never opens the network. A read that fails is an answer (`wallet.checked: false` with `why`
    and `fix`), never a fault: nothing here can spend or change anything."""
    try:
        wallet = adapter_library.wallet()
    except Exception as exc:   # the adapter answers with `checked: false` itself; this is the last guard
        wallet = {**adapter_library.wallet_hint(), "why": f"{type(exc).__name__}: {str(exc)[:200]}"}
    warnings = [wallet[key] for key in ("fix", "workspace_fix") if wallet.get(key)]
    if wallet.get("checked"):
        spendable = wallet.get("api_spendable")
        did = (f"account wallet: workspace {wallet.get('workspace_id')} holds {wallet.get('token_balance'):g} credits, "
               f"and the key can spend {spendable:g} of them" if spendable is not None and wallet.get("token_balance") is not None
               else f"account wallet: workspace {wallet.get('workspace_id')} was read")
        ready = {"ready": True, "can_pay": bool(wallet.get("key_can_pay"))}
    else:
        did = f"account wallet: not read ({str(wallet.get('why') or 'no key is configured')[:160]})"
        ready = {"ready": False}
    step = agent("context", "Go on from the state of the workspace. A paid call always returns a free Estimate first.")
    return answer(did, step, warnings=warnings, wallet=wallet, ai_generation=ready)


def _brand(top: Workspace, account_id: str, said: object) -> dict:
    """The person's yes to their brand, or the one thing that they correct."""
    done = brand.confirm(top, account_id, said)
    step = agent("account", f"Show the person {done['files'][0]}: so the brand looks from now on. Then keep the voice and the offers of the brand in the Memory of the Account. Its logo, colours and type need no note: every new Board and film has them.",
                 args={"action": "memory_patch", "account": account_id, "scope": "account", "mode": "append"}, fill=["content", "reason"])
    kept = done["keep_their_own"]
    warnings = [f"These Boards were set up before, or a film was made on them, so they keep their own look: {', '.join(kept)}. A new Board has the brand."] if kept else []
    if (done["brand"].get("logo") or {}).get("letters_set_here"):
        warnings.append(f"The letters of this logo are text in its file, so this computer set them in a font of its own. Ask the person whether they look right in {done['files'][0]}. If not, ask for the logo as a PNG.")
    return answer("account update: the brand is confirmed, and every new Board and film has it", step, warnings=warnings, files=done["files"], account=account_id,
                  brand=done["brand"], boards_with_it=done["wear_it"])


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    if action == "wallet":
        return _wallet(ws.top)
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
            "For a Reference video, call style new instead and follow reference_video below. "
            "Otherwise fork a finished film that they make their own (`films` in `context`) or a Style Pack, or use account scout brand_crawl.",
            args={"action": "fork", "account": rec["id"]},
            fill=["pack"],
        )
        return answer(f"account create: created `{rec['name']}` ({rec['id']})", step,
                      files=[top.rel(path)], account=rec["id"], account_record=rec,
                      reference_video={
                          "first": {"tool": "style", "action": "new", "account": rec["id"], "name": "Reference study"},
                          "then": "Use the new Board's reference_video arguments for each input clip. "
                                  "The review action is for completed drafts.",
                      })

    if action == "update":
        _, account_id = scope.resolve(top, args, require_account=True)
        mutable = {k: args[k] for k in ("name", "language", "dialect", "presenter_mode", "voice", "audience",
                                        "brand_id", "default_board", "auto_approve_under", "budget_ceiling") if k in args}
        if "save_to_library" in (args.get("payload") or {}):   # whether finished films go to the Library by themselves
            mutable["save_to_library"] = args["payload"]["save_to_library"]
        rec, path = accounts.update(top, account_id, **mutable)
        if "brand" in (args.get("payload") or {}):
            return _brand(top, account_id, args["payload"]["brand"])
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
