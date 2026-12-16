"""Run a reproducible Job Radar query matrix using the installed official query layer.

Uses the active snapshot in JOBRADAR_HOME. Writes sanitized counts and a bounded
number of representative real results; does not dump full JD bodies to report.
"""
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from jobradar.core import queries as q
from jobradar.local import db

ROOT = Path(sys.argv[1])
OUT = ROOT / "radar"
OUT.mkdir(exist_ok=True)
TERMS = {"java_backend": "Java 后端", "ai_agent": "AI Agent", "python_backend": "Python 后端"}
CITIES = {"成都": "成都", "重庆": "重庆", "全国": None}
DEV = re.compile(r"开发|研发|工程师|工程|算法|后端|测试|架构|数据|全栈|软件", re.I)


def title_role_relevant(term_key, title):
    """Conservative title-only screen, not a claim about qualification or live status."""
    title = title.lower()
    if term_key in ("java_backend", "python_backend"):
        return bool(re.search(r"后端|后台|服务端", title)
                    and re.search(r"开发|研发|工程师|架构", title)
                    and not re.search(r"前端|测试|运营|产品|销售|数据|算法", title))
    if term_key == "ai_agent":
        return bool("agent" in title
                    and re.search(r"开发|研发|工程师|算法|架构|全栈", title)
                    and not re.search(r"产品|运营|测试|数据|质量|评测|解决方案|市场|商务|销售|客户", title))
    return False


def compact(row):
    return {
        "id": row["id"], "company": row["company"], "title": row["title"],
        "url": row["url"], "source_id": row["source_id"], "source_kind": row.get("source_kind"),
        "recruit_type": row["recruit_type"], "cities": row["cities"], "degree_min": row["degree_min"],
        "grad_year": row["grad_year"], "category": row["category"], "subcategory": row["subcategory"],
        "publish_at": row["publish_at"], "apply_end": row["apply_end"],
        "first_seen": row["first_seen"], "last_seen": row["last_seen"], "closed_at": row["closed_at"],
        "url_scope": row.get("url_scope"), "source_last_ok": row.get("source_last_ok"),
        "source_stale": row.get("source_stale"), "job_age_hours": row.get("job_age_hours"),
        "availability": row.get("availability"), "match": row.get("match"),
    }


def summarize_rows(rows):
    return {
        "returned": len(rows),
        "recruit_types": dict(Counter(r["recruit_type"] for r in rows)),
        "source_kinds": dict(Counter(r.get("source_kind") or "unknown" for r in rows)),
        "top_source_ids": dict(Counter(r["source_id"] for r in rows).most_common(12)),
        "with_city": sum(bool(r["cities"]) for r in rows),
        "with_degree_min": sum(bool(r["degree_min"]) for r in rows),
        "with_publish_at": sum(bool(r["publish_at"]) for r in rows),
        "with_apply_end": sum(bool(r["apply_end"]) for r in rows),
        "with_url": sum(bool(r["url"]) for r in rows),
        "with_description": sum(bool(r.get("description")) for r in rows),
        "with_requirements": sum(bool(r.get("requirements")) for r in rows),
        "source_stale": sum(bool(r.get("source_stale")) for r in rows),
        "job_stale": sum(bool(r.get("job_stale")) for r in rows),
        "not_seen_in_latest_success": sum(bool(r.get("not_seen_in_latest_success")) for r in rows),
        "last_seen_range": [min((r["last_seen"] for r in rows), default=None), max((r["last_seen"] for r in rows), default=None)],
        "publish_at_range": [min((r["publish_at"] for r in rows if r["publish_at"]), default=None), max((r["publish_at"] for r in rows if r["publish_at"]), default=None)],
    }


def main():
    result = {"collected_at_utc": datetime.now(timezone.utc).isoformat(), "data_as_of": None, "queries": []}
    with db("jobs") as conn, db("text") as text:
        result["data_as_of"] = q.data_as_of(conn)
        for term_key, term in TERMS.items():
            for city_label, city in CITIES.items():
                meta = {}
                start = time.perf_counter()
                rows = q.search_jobs(conn, city=city, recruit_type="intern", text=term, text_conn=text,
                                     include_closed=False, limit=5000, dedupe=False, meta=meta)
                elapsed = time.perf_counter() - start
                # meta.total counts all matching records; if fewer than limit, rows is complete.
                meta_dedupe = {}
                deduped = q.search_jobs(conn, city=city, recruit_type="intern", text=term, text_conn=text,
                                        include_closed=False, limit=5000, dedupe=True, meta=meta_dedupe)
                # Comparison: same keyword and city, all recruitment types (for campus/social separation).
                meta_all = {}
                all_types = q.search_jobs(conn, city=city, text=term, text_conn=text,
                                          include_closed=False, limit=5000, dedupe=False, meta=meta_all)
                full = []
                for row in rows:
                    detailed = q.get_job(conn, text, row["id"])
                    full.append(detailed if detailed is not None else row)
                entry = {
                    "term_key": term_key, "term": term, "city": city_label, "city_filter": city,
                    "filters": {"recruit_type": "intern", "text": term, "city": city, "include_closed": False},
                    "elapsed_seconds": round(elapsed, 3), "total": meta.get("total"),
                    "truncated": meta.get("truncated"), "count_unit": meta.get("count_unit"),
                    "deduped_total": meta_dedupe.get("total"), "deduped_returned": meta_dedupe.get("returned"),
                    "all_types_totals": dict(Counter(r["recruit_type"] for r in all_types)),
                    "all_types_total": meta_all.get("total"),
                    "hints": meta.get("hints", []), "summary": summarize_rows(full),
                    "dev_title_count": sum(bool(DEV.search(r["title"])) for r in full),
                    "titles": [r["title"] for r in full[:45]],
                    "samples": [compact(r) for r in full[:8]],
                }
                # Bounded manual-review shortlist: all matching rows are small for most cells;
                # for larger cells, inspect first 20 only and label this as a review sample.
                entry["reviewed_rows"] = len(full[:20])
                entry["reviewed_dev_title_count"] = sum(bool(DEV.search(r["title"])) for r in full[:20])
                entry["title_role_relevant_count"] = sum(title_role_relevant(term_key, r["title"]) for r in full)
                result["queries"].append(entry)
                print(json.dumps({k: entry[k] for k in ("term", "city", "total", "deduped_total", "all_types_totals", "elapsed_seconds", "dev_title_count")}, ensure_ascii=False), flush=True)
                (OUT / f"{term_key}-{city_label}.json").write_text(json.dumps({"summary": entry, "details": full}, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "matrix-sanitized.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
