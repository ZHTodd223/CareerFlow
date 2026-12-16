"""Complete OfferDao pagination and audit returned internship records.

This is a bounded technical research run against the official API. It reads the
user-provided key from an untracked temporary directory; no credential is saved
in outputs. Raw pages stay in the temporary directory, sanitized field/count
summaries can be copied to docs/evidence.
"""
import json
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(sys.argv[1])
OUT = ROOT / "offerdao"
PAGES = OUT / "retest-pages"
PAGES.mkdir(exist_ok=True)
KEY = (OUT / ".personal-key").read_text(encoding="utf-8").strip()
HEADERS = {"Authorization": "Bearer " + KEY, "Accept": "application/json", "User-Agent": "CareerFlow-research/0.1"}
SECRETS = [KEY, "Bearer " + KEY]


def redact(v):
    if isinstance(v, str):
        for secret in SECRETS:
            v = v.replace(secret, "<redacted>")
        return v
    if isinstance(v, list):
        return [redact(x) for x in v]
    if isinstance(v, dict):
        return {k: redact(x) for k, x in v.items() if k.lower() not in ("authorization", "api_key", "x-api-key")}
    return v


def emit(text):
    line = f"{time.strftime('%H:%M:%S')} {text}"
    print(line, flush=True)
    with (OUT / "pagination-run.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def get_page(params, name, attempts=2):
    for attempt in range(1, attempts + 1):
        url = "https://offerdao.ai/api/v1/postings/search?" + urlencode(params)
        started = time.perf_counter()
        try:
            with urlopen(Request(url, headers=HEADERS), timeout=35) as r:
                status, raw, hdrs = r.status, r.read(), dict(r.headers.items())
        except HTTPError as exc:
            status, raw, hdrs = exc.code, exc.read(), dict(exc.headers.items())
        except URLError as exc:
            emit(f"NETWORK_ERROR {name} attempt={attempt} {type(exc).__name__}")
            time.sleep(2.0)
            continue
        elapsed = round(time.perf_counter() - started, 3)
        data = json.loads(raw.decode("utf-8")) if raw else {}
        keep_headers = {k: v for k, v in hdrs.items() if k.lower() in ("x-api-version", "ratelimit", "ratelimit-policy", "retry-after", "date")}
        result = {"status": status, "elapsed_seconds": elapsed, "headers": keep_headers, "request_params": params, "data": data}
        (PAGES / (name + ".json")).write_text(json.dumps(redact(result), ensure_ascii=False, indent=2), encoding="utf-8")
        if status == 200:
            return result
        if status == 429 and attempt < attempts:
            retry = hdrs.get("Retry-After") or hdrs.get("retry-after")
            wait = min(float(retry) if retry else 5, 20)
            emit(f"RATE_LIMIT {name} wait={wait}")
            time.sleep(wait)
            continue
        emit(f"FAIL {name} status={status} error={(data.get('error') if isinstance(data, dict) else type(data).__name__)}")
        return result
    return {"status": None, "error": "network failure", "data": {}}


def collect(label, base_params, expected_total=None):
    """Use the service-reported limit, offset and total; never assume requested limit was accepted."""
    first = get_page({**base_params, "limit": 30, "offset": 0}, f"{label}-offset-000")
    if first.get("status") != 200:
        return {"label": label, "filters": base_params, "status": first.get("status"), "complete": False, "items": [], "page_audit": [{"offset": 0, "status": first.get("status")}], "request_count": 1}
    data = first["data"]
    limit = int(data["limit"])
    total = int(data["total"])
    items = list(data.get("items") or [])
    pages = [{"offset": 0, "requested_limit": 30, "returned_limit": limit, "returned": len(data.get("items") or []), "total": total, "elapsed_seconds": first["elapsed_seconds"], "remaining": first["headers"].get("X-RateLimit-Remaining"), "first_id": data["items"][0]["posting_id"] if data.get("items") else None, "last_id": data["items"][-1]["posting_id"] if data.get("items") else None}]
    offset = len(data.get("items") or [])
    guard = 0
    while offset < total and guard < 40:
        guard += 1
        time.sleep(1.08)
        response = get_page({**base_params, "limit": limit, "offset": offset}, f"{label}-offset-{offset:03}")
        if response.get("status") != 200:
            pages.append({"offset": offset, "status": response.get("status"), "error": response.get("data", {}).get("error") if isinstance(response.get("data"), dict) else None})
            return {"label": label, "filters": base_params, "status": "partial", "complete": False, "reported_total": total, "items": items, "page_audit": pages, "request_count": len(pages)}
        page = response["data"]
        got = page.get("items") or []
        if page.get("offset") != offset or not got:
            pages.append({"offset": offset, "returned": len(got), "reported_offset": page.get("offset"), "error": "unexpected offset or empty page before reported total"})
            return {"label": label, "filters": base_params, "status": "partial", "complete": False, "reported_total": total, "items": items, "page_audit": pages, "request_count": len(pages)}
        pages.append({"offset": offset, "returned": len(got), "returned_limit": page.get("limit"), "reported_offset": page.get("offset"), "total": page.get("total"), "elapsed_seconds": response["elapsed_seconds"], "remaining": response["headers"].get("X-RateLimit-Remaining"), "first_id": got[0]["posting_id"] if got else None, "last_id": got[-1]["posting_id"] if got else None})
        items.extend(got)
        offset += len(got)
    return {"label": label, "filters": base_params, "status": "ok", "complete": len(items) == total, "reported_total": total, "returned": len(items), "returned_limit": limit, "page_audit": pages, "items": items, "request_count": len(pages)}


def parse_positions(item):
    raw = item.get("positions")
    if raw is None:
        return [], False
    if isinstance(raw, list):
        return raw, False
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return [], True
        # The official API deliberately returns positions as a JSON string.
        return (parsed if isinstance(parsed, list) else []), not isinstance(parsed, list)
    return [], True


def text(v):
    return v.strip() if isinstance(v, str) else ""


def description_contains_salary(item):
    t = text(item.get("description")) + "\n" + text(item.get("requirements")) + "\n" + text(item.get("intro"))
    # Explicit salary/compensation mention; not a parsed salary field, just a cue for manual review.
    return bool(re.search(r"薪资|薪酬|月薪|日薪|时薪|工资|津贴|补助|补贴|元[/／]天|元[/／]月|K/月|k/月|元每小时|薪（|薪:", t))


def degree_words(item):
    t = text(item.get("description")) + "\n" + text(item.get("requirements"))
    labels = []
    for label, pattern in (("大专", r"大专|专科"), ("本科", r"本科|学士"), ("硕士", r"硕士|研究生"), ("博士", r"博士|PhD|Ph\.D")):
        if re.search(pattern, t, re.I):
            labels.append(label)
    return labels


def audit(collection):
    items = collection["items"]
    rows = []
    for x in items:
        p, malformed = parse_positions(x)
        role = text(x.get("role"))
        types = [t for t in (x.get("employment_type") or []) if isinstance(t, str)]
        rows.append({
            "posting_id": x.get("posting_id"), "organization": x.get("organization"), "role": role, "team": x.get("team"),
            "employment_type": types, "explicit_intern": "实习" in types,
            "location": x.get("location"), "published_at": x.get("published_at"), "published_ts": x.get("published_ts"), "valid_period": x.get("valid_period"),
            "role_tags": x.get("role_tags") or [], "intro": text(x.get("intro")), "description": text(x.get("description")), "requirements": text(x.get("requirements")),
            "description_length": len(text(x.get("description"))), "requirements_length": len(text(x.get("requirements"))),
            "has_intro": bool(text(x.get("intro"))), "has_description": bool(text(x.get("description"))), "has_requirements": bool(text(x.get("requirements"))),
            "has_source_url": bool(text(x.get("source_url"))), "has_contact_link": bool(text(x.get("contact_link"))),
            "has_any_contact_method": any(bool(text(x.get(k))) for k in ("contact_email", "contact_wechat", "contact_xiaohongshu", "contact_link")),
            "has_referral_code": bool(text(x.get("referral_code"))),
            "has_salary_field": any(k in x for k in ("salary", "salary_min", "salary_max", "base_salary")),
            "salary_word_in_text": description_contains_salary(x), "degree_words_in_text": degree_words(x),
            "review_status": x.get("review_status"),
            "positions_is_json_string": isinstance(x.get("positions"), str),
            "positions_malformed": malformed,
            "positions_count": len(p),
            "sub_positions": [{"role": text(q.get("role")), "employment_type": q.get("employment_type") or [], "description_length": len(text(q.get("description"))), "requirements_length": len(text(q.get("requirements")))} for q in p if isinstance(q, dict)],
            "sub_positions_with_intern": sum("实习" in (q.get("employment_type") or []) for q in p if isinstance(q, dict)),
            "sub_positions_with_name_java": sum(bool(re.search(r"\bjava\b", text(q.get("role")), re.I)) for q in p if isinstance(q, dict)),
            "sub_positions_with_intern_and_java": sum("实习" in (q.get("employment_type") or []) and bool(re.search(r"\bjava\b", text(q.get("role")), re.I)) for q in p if isinstance(q, dict)),
            "sub_positions_with_python": sum("python" in text(q.get("role")).lower() for q in p if isinstance(q, dict)),
            "sub_positions_with_agent": sum(bool(re.search(r"agent|智能体", text(q.get("role")), re.I)) for q in p if isinstance(q, dict)),
            "has_contact_email": bool(text(x.get("contact_email"))),
            "has_contact_wechat": bool(text(x.get("contact_wechat"))),
            "has_contact_xiaohongshu": bool(text(x.get("contact_xiaohongshu"))),
        })
    ids = [r["posting_id"] for r in rows]
    dup_ids = sorted(k for k, n in Counter(ids).items() if n > 1)
    org_role_pub = Counter((r["organization"], r["role"], r["published_at"], r["location"]) for r in rows)
    result = {"label": collection["label"], "filters": collection["filters"], "status": collection["status"], "complete": collection["complete"], "reported_total": collection["reported_total"], "returned": len(rows), "unique_posting_ids": len(set(ids)), "duplicate_ids": dup_ids, "duplicate_org_role_date_location_groups": sum(1 for n in org_role_pub.values() if n > 1), "request_count": collection["request_count"], "page_audit": collection["page_audit"]}
    result["counts"] = {
        "returned_records": len(rows), "top_level_explicit_intern": sum(r["explicit_intern"] for r in rows),
        "multi_role_cards": sum(r["positions_count"] > 0 for r in rows),
        "expanded_subpositions": sum(r["positions_count"] for r in rows),
        "subpositions_with_intern": sum(r["sub_positions_with_intern"] for r in rows),
        "top_level_other_types": dict(Counter(t for r in rows for t in r["employment_type"] if t != "实习")),
        "top_level_only_intern": sum(r["employment_type"] == ["实习"] for r in rows),
        "top_level_mixed": sum(len(r["employment_type"]) > 1 for r in rows),
        "has_intro": sum(r["has_intro"] for r in rows), "has_description": sum(r["has_description"] for r in rows), "has_requirements": sum(r["has_requirements"] for r in rows),
        "has_source_url": sum(r["has_source_url"] for r in rows), "has_contact_link": sum(r["has_contact_link"] for r in rows), "has_any_contact_method": sum(r["has_any_contact_method"] for r in rows),
        "has_contact_email": sum(r["has_contact_email"] for r in rows), "has_contact_wechat": sum(r["has_contact_wechat"] for r in rows), "has_contact_xiaohongshu": sum(r["has_contact_xiaohongshu"] for r in rows),
        "has_referral_code": sum(r["has_referral_code"] for r in rows), "has_salary_field": sum(r["has_salary_field"] for r in rows), "salary_word_in_text": sum(r["salary_word_in_text"] for r in rows),
        "empty_location": sum(not text(r["location"]) for r in rows), "review_status": dict(Counter(str(r["review_status"]) for r in rows)),
        "valid_period": dict(Counter(str(r["valid_period"]) for r in rows)),
        "published_at_missing": sum(not r["published_at"] for r in rows), "published_at_present": sum(bool(r["published_at"]) for r in rows),
        "positions_malformed": sum(r["positions_malformed"] for r in rows),
        "description_min_max": [min((r["description_length"] for r in rows), default=None), max((r["description_length"] for r in rows), default=None)],
        "requirements_min_max": [min((r["requirements_length"] for r in rows), default=None), max((r["requirements_length"] for r in rows), default=None)],
        "empty_requirements": sum(not r["has_requirements"] for r in rows),
        "salary_word_sample_ids": [r["posting_id"] for r in rows if r["salary_word_in_text"]][:10],
        "degree_cue_counts": dict(Counter(label for r in rows for label in r["degree_words_in_text"])),
    }
    if rows:
        dates = sorted(r["published_at"] for r in rows if r["published_at"])
        result["published_at_min_max"] = [dates[0], dates[-1]] if dates else [None, None]
        today = date(2026, 12, 16)
        parsed = []
        for s in dates:
            try:
                parsed.append((date.fromisoformat(s[:10]), s))
            except ValueError:
                pass
        result["published_age_days"] = {str(days): sum((today - d).days > days for d, _ in parsed) for days in (7, 30, 90, 180, 365)}
        result["oldest_samples"] = sorted([{"posting_id": r["posting_id"], "role": r["role"], "organization": r["organization"], "employment_type": r["employment_type"], "published_at": r["published_at"], "valid_period": r["valid_period"], "has_contact_link": r["has_contact_link"], "has_source_url": r["has_source_url"]} for r in rows if r["published_at"]], key=lambda r: r["published_at"])[:5]
        result["newest_samples"] = sorted([{"posting_id": r["posting_id"], "role": r["role"], "organization": r["organization"], "employment_type": r["employment_type"], "published_at": r["published_at"], "valid_period": r["valid_period"], "has_contact_link": r["has_contact_link"], "has_source_url": r["has_source_url"]} for r in rows if r["published_at"]], key=lambda r: r["published_at"], reverse=True)[:5]
        # Keep only public problem-card metadata and short role names; no full JD bodies in the committed-friendly summary.
        result["representative_multirole_cards"] = [
            {"posting_id": r["posting_id"], "role": r["role"], "organization": r["organization"], "employment_type": r["employment_type"], "published_at": r["published_at"], "location": r["location"], "positions_count": r["positions_count"], "sub_role_and_types": [(p["role"], p["employment_type"]) for p in r["sub_positions"][:8]]}
            for r in rows if r["positions_count"] > 0
        ][:12]
    return result, rows


def main():
    # Start a fresh audit log for each corrected run; keep previous pages in temp backups.
    (OUT / "pagination-run.log").write_text("", encoding="utf-8")
    collections = []
    # All active intern cards: one complete inventory also lets us cross-check per-key totals.
    for label, params in [
        ("all-interns", {"employment_type": "实习"}),
        ("agent-interns-role", {"employment_type": "实习", "role": "Agent"}),
        ("backend-interns-role", {"employment_type": "实习", "role": "后端"}),
        ("python-role-no-type", {"role": "Python"}),
        ("java-role-no-type", {"role": "Java"}),
    ]:
        collection = collect(label, params)
        collections.append(collection)
        emit(f"COLLECTION {label} status={collection.get('status')} complete={collection.get('complete')} total={collection.get('reported_total')} returned={len(collection['items'])} pages={collection['request_count']}")
        time.sleep(1.05)
    summary = []
    sanitized_rows = {}
    for c in collections:
        result, rows = audit(c)
        summary.append(result)
        sanitized_rows[c["label"]] = rows
        emit(f"AUDIT {c['label']} " + json.dumps({k: v for k, v in result.items() if k in ("returned", "unique_posting_ids", "duplicate_ids", "duplicate_org_role_date_location_groups")}, ensure_ascii=False))
    result = {"test_date_local": "2026-12-16", "endpoint": "https://offerdao.ai/api/v1/postings/search", "collection_method": "official REST search; limit from server; offset incremented by actual page length; all pages stored temporarily; no contact endpoint called", "collections": summary}
    (OUT / "retest-pagination.json").write_text(json.dumps(redact(result), ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "retest-rows.json").write_text(json.dumps(redact(sanitized_rows), ensure_ascii=False, indent=2), encoding="utf-8")
    emit("PAGINATION_COMPLETE")


if __name__ == "__main__":
    main()
