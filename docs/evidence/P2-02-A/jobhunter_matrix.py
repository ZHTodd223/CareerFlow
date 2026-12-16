"""P2-02-A JobHunter probe: public official APIs, no browser, no stealth.

Run in the isolated research environment (requests is only a test client):
    python jobhunter_matrix.py <research-root>

Writes sanitized summaries to jobhunter/matrix-sanitized.json and raw responses
to jobhunter/raw/ (temporary, not intended for version control).
"""
import json
import re
import sys
import time
from pathlib import Path

from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

ROOT = Path(sys.argv[1])
OUT = ROOT / "jobhunter"
RAW = OUT / "raw"
RAW.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": "CareerFlow-research/0.1", "Accept": "application/json", "Content-Type": "application/json"}


def post_json(url, payload, timeout=30):
    request = Request(url, data=json.dumps(payload).encode("utf-8"), headers=HEADERS, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.headers.get("content-type", ""), response.read()
    except HTTPError as exc:
        return exc.code, exc.headers.get("content-type", ""), exc.read()

TERMS = ["Java", "Agent", "Python"]
SOURCES = {
    "kuaishou": {
        "url": "https://campus.kuaishou.cn/recruit/campus/e/api/v1/open/positions/simple",
        "build": lambda term: {"pageSize": 100, "pageIndex": 1, "name": term},
    },
    "tencent": {
        "url": "https://join.qq.com/api/v1/position/searchPosition",
        "build": lambda term: {"pageIndex": 1, "pageSize": 20, "keyword": term, "city": ""},
    },
    "meituan": {
        "url": "https://zhaopin.meituan.com/api/official/job/getJobList",
        "build": lambda term: {
            "page": {"pageNo": 1, "pageSize": 20}, "keywords": term,
            "jobType": [{"code": "3", "subCode": []}],
        },
    },
}
DEV_WORDS = ("开发", "研发", "工程师", "服务端", "后台", "后端", "架构", "算法", "测试")


def names(items):
    return [x.get("name") for x in items]


def clean_title(title):
    return str(title or "").strip()


def main():
    result = {"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "queries": []}
    for source, config in SOURCES.items():
        for term in TERMS:
            start = time.perf_counter()
            entry = {"source": source, "term": term, "url": config["url"]}
            try:
                status, content_type, body = post_json(config["url"], config["build"](term))
                entry["http_status"] = status
                entry["elapsed_seconds"] = round(time.perf_counter() - start, 3)
                entry["content_type"] = content_type
                if status != 200 or "json" not in content_type.lower():
                    entry["error"] = "HTTP error or non-JSON body"
                    result["queries"].append(entry)
                    continue
                data = json.loads(body.decode("utf-8"))
                (RAW / f"{source}-{term}.json").write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                if source == "kuaishou":
                    envelope = data.get("result") or {}
                    items = envelope.get("list") or []
                    entry["reported_total"] = envelope.get("total")
                    entry["returned"] = len(items)
                    entry["raw_nature_counts"] = {
                        nature: sum(1 for x in items if x.get("positionNatureCode") == nature)
                        for nature in sorted({x.get("positionNatureCode") for x in items})
                    }
                    entry["raw_type_field"] = "positionNatureCode"
                    records = [{
                        "title": clean_title(x.get("name")), "raw_nature": x.get("positionNatureCode"),
                        "cities": [v.get("name") for v in x.get("workLocationDicts") or []],
                        "recruit_project": x.get("recruitProjectCode"),
                        "release_time": x.get("releaseTime"),
                        "url": "https://campus.kuaishou.cn/recruit/campus/e/#/campus/job-info/" + str(x.get("code") or ""),
                    } for x in items]
                elif source == "tencent":
                    items = (data.get("data") or {}).get("positionList") or []
                    entry["reported_total"] = None
                    entry["returned"] = len(items)
                    entry["raw_label_counts"] = {
                        label: sum(1 for x in items if x.get("recruitLabelName") == label)
                        for label in sorted({x.get("recruitLabelName") for x in items})
                    }
                    entry["raw_type_field"] = "recruitLabelName"
                    records = [{
                        "title": clean_title(x.get("positionTitle")),
                        "raw_label": x.get("recruitLabelName"),
                        "raw_project": x.get("projectName"),
                        "cities": str(x.get("workCities") or "").split(),
                        "url": x.get("positionUrl") or "https://join.qq.com/post.html?query=/" + str(x.get("id") or ""),
                    } for x in items]
                else:
                    items = (data.get("data") or {}).get("list") or []
                    entry["reported_total"] = None
                    entry["returned"] = len(items)
                    entry["raw_jobtype_counts"] = {
                        value: sum(1 for x in items if x.get("jobType") == value)
                        for value in sorted({x.get("jobType") for x in items})
                    }
                    entry["raw_type_field"] = "jobType (numeric; no explicit intern flag)"
                    entry["raw_jd_available"] = {
                        "duty": sum(bool(x.get("jobDuty")) for x in items),
                        "requirement": sum(bool(x.get("jobRequirement")) for x in items),
                    }
                    records = [{
                        "title": clean_title(x.get("name")),
                        "raw_jobtype": x.get("jobType"),
                        "family": x.get("jobFamily"),
                        "cities": [c.get("name") for c in x.get("cityList") or []],
                        "has_duty": bool(x.get("jobDuty")), "has_requirement": bool(x.get("jobRequirement")),
                        "url": "https://zhaopin.meituan.com/job-list/" + str(x.get("jobUnionId") or ""),
                    } for x in items]
                # Sanitized per-source evidence: only public job facts; no JD bodies or recruiter fields.
                for r in records:
                    title_lower = r["title"].lower()
                    r["mentions_term"] = term.lower() in title_lower
                    r["title_has_intern_word"] = ("实习" in r["title"] or "intern" in title_lower)
                    r["title_has_dev_word"] = any(w in r["title"] for w in DEV_WORDS)
                    if source == "kuaishou":
                        r["structured_intern"] = r.get("raw_nature") == "intern"
                    elif source == "tencent":
                        r["structured_intern"] = "实习" in str(r.get("raw_label") or "")
                    else:
                        r["structured_intern"] = False
                entry["records"] = records
                entry["structured_intern_count"] = sum(1 for r in records if r["structured_intern"])
                entry["structured_intern_relevant_count"] = sum(
                    1 for r in records if r["structured_intern"] and r["mentions_term"] and r["title_has_dev_word"]
                )
                entry["structured_intern_cities"] = sorted({
                    city for r in records if r["structured_intern"] for city in r["cities"]
                })
                entry["target_city_structured_intern_counts"] = {
                    city: sum(1 for r in records if r["structured_intern"] and city in r["cities"])
                    for city in ("成都", "重庆")
                }
                entry["sample_titles"] = [r["title"] for r in records[:8]]
            except Exception as exc:
                entry["elapsed_seconds"] = round(time.perf_counter() - start, 3)
                entry["error"] = type(exc).__name__ + ": " + str(exc)[:160]
            print(json.dumps({k: v for k, v in entry.items() if k != "records"}, ensure_ascii=False), flush=True)
            result["queries"].append(entry)
            time.sleep(1.2)
    (OUT / "matrix-sanitized.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
