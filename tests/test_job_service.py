"""P2-02-D 离线服务测试：仅合成岗位与可控替身，不读取真实快照、Key 或网络。"""
import threading
import time
import unittest
from datetime import date, datetime, timezone

from career.jobs import (
    Job,
    JobFreshness,
    JobProvider,
    JobQuery,
    JobSearchResult,
    JobSearchStatus,
    JobService,
    JobServiceResult,
    JobStatus,
    RecruitType,
)


def job(source="job_radar", job_id="synthetic-one", **updates):
    fields = {
        "source": source,
        "source_job_id": job_id,
        "title": "合成岗位",
        "company": "合成公司",
        "cities": ["成都"],
        "recruit_types": [RecruitType.INTERN],
        "recruit_labels": ["intern" if source == "job_radar" else "实习"],
    }
    fields.update(updates)
    return Job(**fields)


class FakeProvider(JobProvider):
    def __init__(self, result=None, *, error=None, on_search=None):
        self.result = result
        self.error = error
        self.on_search = on_search
        self.calls = []

    def search(self, query):
        self.calls.append(query)
        if self.on_search is not None:
            self.on_search(query)
        if self.error is not None:
            raise self.error
        return self.result


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.query = JobQuery(keyword="合成关键词", recruit_types=["intern"], limit=20)
        self.radar_job = job("job_radar", "synthetic-radar-1", title="合成雷达岗位")
        self.offer_job = job("offerdao", "synthetic-card#0", title="合成 OfferDao 子岗位")
        self.radar_ok = JobSearchResult(source="job_radar", status="ok", jobs=[self.radar_job])
        self.offer_ok = JobSearchResult(source="offerdao", status="ok", jobs=[self.offer_job])

    def service(self, radar=None, offer=None):
        return JobService({"job_radar": radar or FakeProvider(self.radar_ok), "offerdao": offer or FakeProvider(self.offer_ok)})

    def test_dual_source_merges_only_ok_jobs_and_preserves_source_and_order(self):
        radar = FakeProvider(self.radar_ok)
        offer = FakeProvider(self.offer_ok)
        result = self.service(radar, offer).search(self.query)
        self.assertIsInstance(result, JobServiceResult)
        self.assertEqual(result.sources, ("job_radar", "offerdao"))
        self.assertEqual(radar.calls, [self.query])
        self.assertEqual(offer.calls, [self.query])
        self.assertEqual([j.identity for j in result.jobs],
                         ["job_radar:synthetic-radar-1", "offerdao:synthetic-card#0"])
        self.assertEqual(result.results["job_radar"], self.radar_ok)
        self.assertEqual(result.results["offerdao"], self.offer_ok)
        self.assertEqual(result.query, self.query)

    def test_same_title_company_cities_from_two_sources_are_not_merged(self):
        merged = self.radar_job.model_copy(update={
            "source": "offerdao", "source_job_id": "synthetic-radar-1", "title": self.radar_job.title,
        })
        offer = JobSearchResult(source="offerdao", status="ok", jobs=[merged, self.offer_job])
        result = self.service(offer=FakeProvider(offer)).search(self.query)
        self.assertEqual([j.source for j in result.jobs], ["job_radar", "offerdao", "offerdao"])
        self.assertEqual(len({j.identity for j in result.jobs}), 3)

    def test_single_source_choices_only_call_selected_providers(self):
        for source, result, unexpected in (
            ("job_radar", self.radar_ok, "offerdao"), ("offerdao", self.offer_ok, "job_radar"),
        ):
            with self.subTest(source=source):
                radar = FakeProvider(self.radar_ok)
                offer = FakeProvider(self.offer_ok)
                merged = self.service(radar, offer).search(self.query, sources=[source])
                self.assertEqual(merged.sources, (source,))
                self.assertEqual(set(merged.results), {source})
                self.assertEqual([j.source for j in merged.jobs], [source])
                self.assertEqual(len((offer if source == "job_radar" else radar).calls), 0)
                self.assertEqual(len((radar if source == "job_radar" else offer).calls), 1)
                self.assertEqual(result.status, JobSearchStatus.OK)

    def test_caller_order_and_duplicate_source_names_are_normalized(self):
        service = self.service()
        result = service.search(self.query, sources=["offerdao", "job_radar", "offerdao"])
        self.assertEqual(result.sources, ("offerdao", "job_radar"))
        self.assertEqual([j.source for j in result.jobs], ["offerdao", "job_radar"])

    def test_empty_selection_invalid_source_and_nonlist_are_rejected_without_calls(self):
        radar, offer = FakeProvider(self.radar_ok), FakeProvider(self.offer_ok)
        service = self.service(radar, offer)
        for bad in ([], ["synthetic_unknown"], "job_radar", 42):
            with self.subTest(sources=bad):
                with self.assertRaises(ValueError):
                    service.search(self.query, sources=bad)
        self.assertEqual(radar.calls, [])
        self.assertEqual(offer.calls, [])

    def test_unavailable_and_failed_sources_do_not_block_ok_source(self):
        for bad in (
            JobSearchResult(source="offerdao", status="unavailable", message="合成 Key 未配置"),
            JobSearchResult(source="offerdao", status="failed", message="合成限流或解析失败"),
        ):
            with self.subTest(status=bad.status):
                radar = FakeProvider(self.radar_ok)
                offer = FakeProvider(bad)
                result = self.service(radar, offer).search(self.query)
                self.assertEqual(result.jobs, [self.radar_job])
                self.assertEqual(result.results["offerdao"], bad)
                self.assertEqual(result.results["job_radar"], self.radar_ok)
                self.assertEqual(len(offer.calls), 1)

    def test_error_raised_by_one_provider_is_isolated(self):
        offer = FakeProvider(error=RuntimeError("synthetic provider boom"))
        result = self.service(offer=offer).search(self.query)
        self.assertEqual(result.jobs, [self.radar_job])
        failed = result.results["offerdao"]
        self.assertEqual(failed.status, JobSearchStatus.FAILED)
        self.assertEqual(failed.jobs, [])
        self.assertTrue(failed.message.strip())
        self.assertIn("RuntimeError", failed.message)
        self.assertNotIn("synthetic provider boom", failed.message)
        self.assertEqual(self.radar_ok.status, JobSearchStatus.OK)

    def test_error_raised_by_only_selected_source_becomes_failed_and_dual_other_success(self):
        radar = FakeProvider(error=RuntimeError("合成内部内容"))
        result = self.service(radar=radar).search(self.query, sources=["job_radar"])
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.results["job_radar"].status, JobSearchStatus.FAILED)
        self.assertEqual(result.results["job_radar"].message.strip() != "", True)
        self.assertNotIn("合成内部内容", result.results["job_radar"].message)

    def test_invalid_provider_return_or_mismatched_source_is_isolated(self):
        for bad_result in (
            None,
            SimpleResult(),
            JobSearchResult(source="job_radar", status="empty"),
            "not a result",
        ):
            with self.subTest(bad_result=bad_result):
                offer = FakeProvider(bad_result)
                result = self.service(offer=offer).search(self.query)
                self.assertEqual(result.jobs, [self.radar_job])
                self.assertEqual(result.results["offerdao"].status, JobSearchStatus.FAILED)
                self.assertTrue(result.results["offerdao"].message.strip())
                self.assertEqual(result.results["offerdao"].jobs, [])

    def test_both_empty_gives_no_jobs_but_keeps_both_empty_statuses(self):
        radar = FakeProvider(JobSearchResult(source="job_radar", status="empty"))
        offer = FakeProvider(JobSearchResult(source="offerdao", status="empty"))
        result = self.service(radar, offer).search(self.query)
        self.assertEqual(result.jobs, [])
        self.assertEqual(list(result.results), ["job_radar", "offerdao"])
        self.assertTrue(all(r.status == JobSearchStatus.EMPTY for r in result.results.values()))
        self.assertEqual(len(radar.calls), 1)
        self.assertEqual(len(offer.calls), 1)

    def test_one_empty_does_not_mask_other_ok(self):
        radar = FakeProvider(JobSearchResult(source="job_radar", status="empty"))
        result = self.service(radar=radar).search(self.query)
        self.assertEqual(result.jobs, [self.offer_job])
        self.assertEqual(result.results["job_radar"].status, JobSearchStatus.EMPTY)
        self.assertEqual(result.results["offerdao"].status, JobSearchStatus.OK)

    def test_each_source_gets_its_own_limit_not_split_total(self):
        self.query = JobQuery(keyword="合成关键词", recruit_types=["intern"], limit=3, offset=2)
        radar_jobs = [job("job_radar", f"synthetic-radar-{i}") for i in range(3)]
        offer_jobs = [job("offerdao", f"synthetic-offer-{i}") for i in range(3)]
        radar = FakeProvider(JobSearchResult(source="job_radar", status="ok", jobs=radar_jobs))
        offer = FakeProvider(JobSearchResult(source="offerdao", status="ok", jobs=offer_jobs))
        result = self.service(radar, offer).search(self.query)
        self.assertEqual(radar.calls[0].limit, 3)
        self.assertEqual(offer.calls[0].limit, 3)
        self.assertEqual(radar.calls[0].offset, 2)
        self.assertEqual(offer.calls[0].offset, 2)
        self.assertEqual(len(result.jobs), 6)
        self.assertEqual(result.results["job_radar"].jobs[0], radar_jobs[0])
        self.assertEqual(result.results["offerdao"].jobs[0], offer_jobs[0])
        # 来源内的 offset/limit 与返回的来源记录都属于 JobServiceResult 的来源结果。
        self.assertEqual(len(result.results["job_radar"].jobs), 3)
        self.assertEqual(len(result.results["offerdao"].jobs), 3)

    def test_two_sources_actually_overlap_in_worker_threads(self):
        barrier = threading.Barrier(2, timeout=5)
        calls = []
        call_lock = threading.Lock()

        def meet(query):
            with call_lock:
                calls.append(threading.current_thread().name)
            barrier.wait()

        radar = FakeProvider(self.radar_ok, on_search=meet)
        offer = FakeProvider(self.offer_ok, on_search=meet)
        started = time.perf_counter()
        result = self.service(radar, offer).search(self.query)
        self.assertLess(time.perf_counter() - started, 3)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(set(calls)), 2)
        self.assertEqual([j.source for j in result.jobs], ["job_radar", "offerdao"])

    def test_single_source_search_is_direct_without_worker_thread(self):
        caller = threading.current_thread()
        seen = []
        radar = FakeProvider(self.radar_ok, on_search=lambda query: seen.append(threading.current_thread()))
        self.service(radar=radar).search(self.query, sources=["job_radar"])
        self.assertEqual(seen, [caller])

    def test_default_providers_and_custom_subset_are_instances_without_inferred_results(self):
        radar = FakeProvider(self.radar_ok)
        offer = FakeProvider(self.offer_ok)
        service = JobService({"job_radar": radar})
        result = service.search(self.query)
        self.assertEqual(result.sources, ("job_radar",))
        self.assertEqual(len(radar.calls), 1)
        with self.assertRaises(ValueError):
            service.search(self.query, sources=["offerdao"])
        self.assertEqual(offer.calls, [])
        with self.assertRaises(ValueError):
            JobService({})
        with self.assertRaises(ValueError):
            JobService({"synthetic_other": radar})

    def test_failure_of_one_provider_result_preserves_other_errors_and_messages(self):
        radar = FakeProvider(JobSearchResult(source="job_radar", status="failed", message="合成雷达失败说明"))
        offer = FakeProvider(JobSearchResult(source="offerdao", status="unavailable", message="合成 OfferDao 未配置说明"))
        result = self.service(radar, offer).search(self.query)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.results["job_radar"].message, "合成雷达失败说明")
        self.assertEqual(result.results["offerdao"].message, "合成 OfferDao 未配置说明")
        self.assertEqual(len(radar.calls), 1)
        self.assertEqual(len(offer.calls), 1)


class SimpleResult:
    source = "offerdao"


if __name__ == "__main__":
    unittest.main()
