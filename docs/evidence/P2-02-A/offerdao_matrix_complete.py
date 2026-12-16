"""Complete nine-cell OfferDao matrix with official pagination and compact audit.

Temporary raw pages are stored outside the repository. Only public counts, short
titles/IDs, field coverage, and source links are copied to evidence later.
"""
import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(sys.argv[1])
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offerdao_paginate as pg
import offerdao_retest as base

OUT = ROOT / "offerdao"
TERMS = {"java_backend": "Java 后端", "ai_agent": "AI Agent", "python_backend": "Python 后端"}
CITIES = {"成都": "成都", "重庆": "重庆", "全国": None}
results = []
rows_by_key = {}
for term_key, term in TERMS.items():
    for city_label, city in CITIES.items():
        filters = {"q": term, "employment_type": "实习"}
        if city:
            filters["location"] = city
        label = f"matrix-{term_key}-{city_label}"
        c = pg.collect(label, filters)
        result, rows = pg.audit(c)
        # audit counts field coverage and page audit; add role-relevance counts and sample job metadata.
        related = [r for r in rows if base.is_related(term_key, r["role"])]
        result.update({"term": term, "city": city_label, "term_key": term_key, "title_related_count": len(related),
                       "title_related_ids": [r["posting_id"] for r in related],
                       "top_role_samples": [{"posting_id": r["posting_id"], "organization": r["organization"], "role": r["role"], "employment_type": r["employment_type"], "location": r["location"], "published_at": r["published_at"], "description_length": r["description_length"], "requirements_length": r["requirements_length"], "has_source_url": r["has_source_url"], "has_contact_link": r["has_contact_link"], "valid_period": r["valid_period"]} for r in rows[:10]],
                       "all_titles_short": [r["role"] for r in rows]})
        results.append(result)
        rows_by_key[label] = rows
        print(f"FINAL {term} / {city_label}: status={c['status']} complete={c['complete']} total={c['reported_total']} returned={len(rows)} unique={result['unique_posting_ids']} title_related={len(related)} pages={c['request_count']} subpositions_intern={result['counts']['subpositions_with_intern']}", flush=True)
        time.sleep(1.08)
summary = {"collected_at_local": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "endpoint": base.BASE + "/api/v1/postings/search", "query_method": "q=role phrase AND match across job fields; employment_type=实习; location=city or omitted; full pagination using server-reported limit and offset", "queries": results}
(OUT / "retest-matrix-complete.json").write_text(json.dumps(base.redact(summary), ensure_ascii=False, indent=2), encoding="utf-8")
(OUT / "retest-matrix-rows.json").write_text(json.dumps(base.redact(rows_by_key), ensure_ascii=False, indent=2), encoding="utf-8")
print("DONE", flush=True)
