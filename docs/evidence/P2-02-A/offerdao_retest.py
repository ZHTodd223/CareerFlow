"""P2-02-A OfferDao personal-key retest, standard-library HTTP client only.

The credential is read from an untracked temporary file, never written to the
evidence output. Does not publish, apply, fetch contact details separately, or
renew the shared test key. Writes raw responses only to the temporary directory
and sanitized summaries for later review.
"""
import hashlib
import json
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(sys.argv[1])
OUT = ROOT / "offerdao"
RAW = OUT / "retest-raw"
RAW.mkdir(exist_ok=True)
KEY = (OUT / ".personal-key").read_text(encoding="utf-8").strip()
BASE = "https://offerdao.ai"
HEADERS = {"Authorization": "Bearer " + KEY, "Accept": "application/json", "User-Agent": "CareerFlow-research/0.1"}
TERMS = {"java_backend": "Java 后端", "ai_agent": "AI Agent", "python_backend": "Python 后端"}
CITIES = {"成都": "成都", "重庆": "重庆", "全国": None}
# Redact any accidental echo of the credential from persisted raw/summary data.
SECRETS = [KEY, "Bearer " + KEY]
LOG = []


def redact(value):
    if isinstance(value, str):
        for secret in SECRETS:
            value = value.replace(secret, "<redacted>")
        return value
    if isinstance(value, list):
        return [redact(x) for x in value]
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items() if k.lower() not in ("api_key", "authorization", "x-api-key")}
    return value


def emit(text):
    line = f"{time.strftime('%H:%M:%S')} {text}"
    print(line, flush=True)
    LOG.append(line)


def request(method, path, params=None, payload=None, timeout=30):
    url = BASE + path
    if params:
        url += "?" + urlencode(params, doseq=True)
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = dict(HEADERS)
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=body, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urlopen(req, timeout=timeout) as r:
            raw = r.read()
            status = r.status
            response_headers = dict(r.headers.items())
    except HTTPError as exc:
        raw = exc.read()
        status = exc.code
        response_headers = dict(exc.headers.items())
    except URLError as exc:
        return {"error": type(exc).__name__ + ": " + str(exc.reason)[:160], "elapsed_seconds": round(time.perf_counter() - started, 3)}
    elapsed = round(time.perf_counter() - started, 3)
    selected_headers = {k: v for k, v in response_headers.items() if k.lower() in ("ratelimit", "ratelimit-policy", "retry-after", "age", "x-api-version", "cache-control", "deprecation", "sunset", "date", "x-ratelimit-remaining", "x-ratelimit-reset")}
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        data = None
    return {"status": status, "elapsed_seconds": elapsed, "headers": selected_headers, "bytes": len(raw), "data": data, "text_excerpt": raw[:300].decode("utf-8", "replace") if data is None else None, "url": path}


def save(name, response):
    (RAW / (name + ".json")).write_text(json.dumps(redact(response), ensure_ascii=False, indent=2), encoding="utf-8")


def is_related(term_key, title):
    t = title.lower()
    if term_key == "java_backend":
        return bool(re.search(r"java|后端|后台|服务端", t) and re.search(r"开发|研发|工程师|架构", t)
                    and not re.search(r"产品|运营|销售|测试|设计|解决方案|市场|商务|客户|前端", t))
    if term_key == "python_backend":
        return bool(re.search(r"python|后端|后台|服务端", t) and re.search(r"开发|研发|工程师|架构", t)
                    and not re.search(r"产品|运营|销售|测试|设计|解决方案|市场|商务|客户|前端", t))
    if term_key == "ai_agent":
        return bool(re.search(r"agent|智能体", t) and re.search(r"开发|研发|工程师|算法|架构|全栈|后端", t)
                    and not re.search(r"产品|运营|测试|设计|解决方案|市场|商务|销售|客户|质量", t))
    return False


def positions_of(item):
    raw = item.get("positions")
    if raw in (None, "", []):
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return raw if isinstance(raw, list) else []


def item_summary(item):
    def text(x):
        return x.strip() if isinstance(x, str) else ""
    types = item.get("employment_type") or []
    subpositions = positions_of(item)
    types = [t for t in types if isinstance(t, str)]
    return {
        "posting_id": item.get("posting_id"), "organization": item.get("organization"), "role": item.get("role"),
        "employment_type": types, "explicit_intern": "实习" in types,
        "location": item.get("location"), "published_at": item.get("published_at"), "published_ts": item.get("published_ts"),
        "valid_period": item.get("valid_period"), "company_tag": item.get("company_tag"),
        "role_tags": item.get("role_tags") or [], "team": item.get("team"),
        "source_url": item.get("source_url"), "contact_link": item.get("contact_link"),
        "has_source_url": bool(text(item.get("source_url"))), "has_contact_link": bool(text(item.get("contact_link"))),
        "has_description": bool(text(item.get("description"))), "has_requirements": bool(text(item.get("requirements"))),
        "has_intro": bool(text(item.get("intro"))), "description_length": len(text(item.get("description"))),
        "requirements_length": len(text(item.get("requirements"))),
        "positions_count": len(subpositions), "positions_is_string": isinstance(item.get("positions"), str),
        "subposition_types": [p.get("employment_type") for p in subpositions if isinstance(p, dict)],
        "subposition_intern_exists": any("实习" in (p.get("employment_type") or []) for p in subpositions if isinstance(p, dict)),
        "has_referral_code": bool(text(item.get("referral_code"))),
        "has_contact_any": any(bool(text(item.get(k))) for k in ("contact_email", "contact_wechat", "contact_xiaohongshu", "contact_link")),
        "keys": sorted(item.keys()),
        "has_salary_field": any(k in item for k in ("salary", "salary_min", "salary_max", "base_salary")),
    }


def matrix():
    started_at = datetime.now(timezone.utc).isoformat()
    result = {"started_at_utc": started_at, "endpoint": "/api/v1/postings/search", "query_definition": "q=role terms, location=city or omitted, employment_type=实习, limit=100, offset=0, no published_within_days filter", "queries": []}
    for term_key, term in TERMS.items():
        for city_label, city in CITIES.items():
            params = {"q": term, "employment_type": "实习", "limit": 100, "offset": 0}
            if city:
                params["location"] = city
            response = request("GET", "/api/v1/postings/search", params)
            name = term_key + "-" + city_label
            save(name, response)
            if response.get("status") != 200 or not isinstance(response.get("data"), dict) or not isinstance(response["data"].get("items"), list):
                result["queries"].append({"term_key": term_key, "term": term, "city": city_label, "params": params, "response": {k: v for k, v in response.items() if k != "data"}, "error": "HTTP " + str(response.get("status"))})
                emit(f"FAILED {name} status={response.get('status')} error={response.get('data', {}).get('error') if isinstance(response.get('data'), dict) else response.get('error')}")
                time.sleep(0.6)
                continue
            data = response["data"]
            items = data.get("items") or []
            rows = [item_summary(x) for x in items]
            related = [r for r in rows if is_related(term_key, r["role"] or "")]
            result["queries"].append({
                "term_key": term_key, "term": term, "city": city_label, "params": params,
                "response": {k: v for k, v in response.items() if k != "data"},
                "total": data.get("total"), "limit": data.get("limit"), "offset": data.get("offset"), "returned": len(items),
                "truncated": isinstance(data.get("total"), int) and data["total"] > len(items),
                "counts": {"explicit_intern": sum(r["explicit_intern"] for r in rows), "title_related": len(related), "title_related_explicit_intern": sum(r["explicit_intern"] for r in related), "mixed_types": sum(len(r["employment_type"]) > 1 for r in rows), "with_positions": sum(r["positions_count"] > 0 for r in rows), "subposition_intern_exists": sum(r["subposition_intern_exists"] for r in rows), "non_intern_top": sum(not r["explicit_intern"] for r in rows)},
                "field_coverage": {k: sum(r[k] for r in rows) for k in ("has_source_url", "has_contact_link", "has_description", "has_requirements", "has_intro", "has_referral_code", "has_contact_any", "has_salary_field")},
                "top_level_type_counts": dict(Counter(t for r in rows for t in r["employment_type"])),
                "published_at_count": sum(bool(r["published_at"]) for r in rows),
                "valid_period_counts": dict(Counter(str(r["valid_period"]) for r in rows)),
                "description_length_range": [min((r["description_length"] for r in rows), default=None), max((r["description_length"] for r in rows), default=None)],
                "requirements_length_range": [min((r["requirements_length"] for r in rows), default=None), max((r["requirements_length"] for r in rows), default=None)],
                "published_at_range": [min((r["published_at"] for r in rows if r["published_at"]), default=None), max((r["published_at"] for r in rows if r["published_at"]), default=None)],
                "unique_posting_ids": len({r["posting_id"] for r in rows}),
                "rows": rows, "related_rows": related,
                "sample_titles": [r["role"] for r in rows[:12]],
            })
            emit(f"MATRIX {term} / {city_label}: status={response['status']} total={data.get('total')} returned={len(items)} explicit_intern={sum(r['explicit_intern'] for r in rows)} related_intern={sum(r['explicit_intern'] for r in related)} non_intern={sum(not r['explicit_intern'] for r in rows)} sec={response['elapsed_seconds']} rate={response['headers'].get('X-RateLimit-Remaining')}")
            time.sleep(0.65)
    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    (OUT / "retest-matrix.json").write_text(json.dumps(redact(result), ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def validate_single(item):
    """Fetch public detail using posting_id only; no contact endpoint."""
    pid = item.get("posting_id")
    if not pid:
        return None
    r = request("GET", "/api/v1/postings/" + str(pid))
    return r


def extra_checks(matrix_result):
    checks = {"queries": []}
    # Exact-job probes for schema, filters, counts, ordering and pagination behavior.
    probes = [
        ("keyword_only_java", {"q": "Java", "limit": 5, "offset": 0}),
        ("keyword_backend_intern", {"q": "后端", "employment_type": "实习", "limit": 5, "offset": 0}),
        ("location_成都_intern", {"location": "成都", "employment_type": "实习", "limit": 5, "offset": 0}),
        ("location_重庆_intern", {"location": "重庆", "employment_type": "实习", "limit": 5, "offset": 0}),
        ("published_30d", {"employment_type": "实习", "published_within_days": 30, "limit": 5, "offset": 0}),
        ("published_7d", {"employment_type": "实习", "published_within_days": 7, "limit": 5, "offset": 0}),
        ("type_实习", {"employment_type": "实习", "limit": 5, "offset": 0}),
        ("type_正式", {"employment_type": "正式", "limit": 5, "offset": 0}),
        ("invalid_type", {"employment_type": "intern", "limit": 5, "offset": 0}),
        ("offset_check", {"q": "Java", "employment_type": "实习", "limit": 2, "offset": 0}),
        ("offset_check_next", {"q": "Java", "employment_type": "实习", "limit": 2, "offset": 2}),
        ("offset_out_of_range", {"q": "Java", "employment_type": "实习", "limit": 2, "offset": 100000}),
        ("page_too_large", {"q": "Java", "employment_type": "实习", "limit": 101}),
        ("sort_fetched_desc", {"employment_type": "实习", "limit": 3, "offset": 0, "sort_by": "fetched", "order": "desc"}),
        ("sort_fetched_asc", {"employment_type": "实习", "limit": 3, "offset": 0, "sort_by": "fetched", "order": "asc"}),
        ("sort_published_desc", {"employment_type": "实习", "limit": 3, "offset": 0, "sort_by": "published", "order": "desc"}),
        ("sort_published_asc", {"employment_type": "实习", "limit": 3, "offset": 0, "sort_by": "published", "order": "asc"}),
    ]
    for name, params in probes:
        r = request("GET", "/api/v1/postings/search", params)
        save("probe-" + name, r)
        d = r.get("data") if isinstance(r.get("data"), dict) else {}
        items = d.get("items") or [] if isinstance(d.get("items"), list) else []
        item_summaries = [item_summary(x) for x in items]
        summary = {"name": name, "params": params, "status": r.get("status"), "elapsed_seconds": r.get("elapsed_seconds"), "headers": r.get("headers"), "error": d.get("error") if r.get("status") != 200 else None, "total": d.get("total"), "limit": d.get("limit"), "offset": d.get("offset"), "returned": len(items), "top_level_type_counts": dict(Counter(t for s in item_summaries for t in s["employment_type"])), "rows": [{k: s[k] for k in ("posting_id", "organization", "role", "employment_type", "location", "published_at", "published_ts", "valid_period", "explicit_intern", "positions_count", "subposition_intern_exists", "has_description", "has_requirements", "has_source_url", "has_contact_link")} for s in item_summaries]}
        checks["queries"].append(summary)
        emit(f"PROBE {name}: status={r.get('status')} total={d.get('total')} returned={len(items)} sec={r.get('elapsed_seconds')} error={summary['error']}")
        time.sleep(0.65)
    return checks


def main():
    result = matrix()
    (OUT / "retest-probes.json").write_text(json.dumps(redact(extra_checks(result)), ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "retest-run.log").write_text("\n".join(LOG) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
