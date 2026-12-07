import asyncio
import unittest
from unittest.mock import Mock, patch

import httpx

from app_modules.api.controller import (
    CheckRequest,
    RealtimeBulkRequest,
    _realtime_bulk_uid_worker_count,
    check_input,
    clear_realtime_bulk_cache,
    realtime_check_bulk,
)
from app_modules.checkers.probes import mode1_graph_public
from app_modules.resolvers import fb_uid_lite_latest as lite


def _httpx_response(status_code: int, payload: dict) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json=payload,
        request=httpx.Request("GET", "https://graph.facebook.com/4/picture?type=normal&redirect=false"),
    )


class RealtimeBulkOptimizationTests(unittest.TestCase):
    def setUp(self):
        clear_realtime_bulk_cache()
        mode1_graph_public.reset_mode1_http_client()
        mode1_graph_public.reset_mode1_rate_limit_state()
        lite._cache.clear()

    def tearDown(self):
        clear_realtime_bulk_cache()
        mode1_graph_public.reset_mode1_http_client()
        mode1_graph_public.reset_mode1_rate_limit_state()
        lite._cache.clear()

    def test_mode1_reuses_persistent_httpx_client_and_preserves_live_die_unknown(self):
        client = Mock()
        client.is_closed = False
        client.get.side_effect = [
            _httpx_response(200, {"data": {"height": 100, "width": 100, "is_silhouette": False, "url": "https://fbcdn/a.jpg"}}),
            _httpx_response(404, {}),
            _httpx_response(429, {}),
            httpx.ConnectError("network down"),
        ]

        with patch("app_modules.checkers.probes.mode1_graph_public._get_graph_client", return_value=client):
            live = mode1_graph_public.probe_mode1_graph_public("4")
            die = mode1_graph_public.probe_mode1_graph_public("100000000000002")
            rate = mode1_graph_public.probe_mode1_graph_public("100000000000003")
            err = mode1_graph_public.probe_mode1_graph_public("100000000000004")

        self.assertEqual(live.status, "LIVE")
        self.assertEqual(die.status, "DIE")
        self.assertEqual(rate.status, "UNKNOWN")
        self.assertEqual(err.status, "UNKNOWN")
        self.assertEqual(client.get.call_count, 4)

    def test_realtime_bulk_dedupes_in_batch_and_caches_conclusive_results_only(self):
        calls: list[str] = []

        def fake_get(url: str, **_kwargs):
            uid = url.split("/")[3]
            calls.append(uid)
            if uid == "4":
                return _httpx_response(200, {"data": {"height": 100, "width": 100, "url": "https://fbcdn/a.jpg"}})
            if uid == "100000000000099":
                return _httpx_response(400, {"error": {"message": "Unsupported get request"}})
            return _httpx_response(429, {})

        client = Mock()
        client.is_closed = False
        client.get.side_effect = fake_get

        with patch("app_modules.checkers.probes.mode1_graph_public._get_graph_client", return_value=client):
            first = realtime_check_bulk(
                RealtimeBulkRequest(
                    jobs=[
                        {"id": "j1", "type": "uid", "input": "4", "mode": "1", "includeName": False},
                        {"id": "j2", "type": "uid", "input": "4", "mode": "1", "includeName": False},
                        {"id": "j3", "type": "uid", "input": "100000000000099", "mode": "1", "includeName": False},
                        {"id": "j4", "type": "uid", "input": "100000000000055", "mode": "1", "includeName": False},
                    ]
                )
            )
            self.assertEqual([r["status"] for r in first["results"]], ["LIVE", "LIVE", "DIE", "UNKNOWN"])
            self.assertEqual([r["id"] for r in first["results"]], ["j1", "j2", "j3", "j4"])
            # Duplicate "4" in the same batch only hit Facebook once.
            self.assertEqual(sorted(calls), ["100000000000055", "100000000000099", "4"])

            calls.clear()
            second = realtime_check_bulk(
                RealtimeBulkRequest(
                    jobs=[
                        {"id": "k1", "type": "uid", "input": "4", "mode": "1", "includeName": False},
                        {"id": "k2", "type": "uid", "input": "100000000000099", "mode": "1", "includeName": False},
                        {"id": "k3", "type": "uid", "input": "100000000000055", "mode": "1", "includeName": False},
                    ]
                )
            )
            self.assertEqual([r["status"] for r in second["results"]], ["LIVE", "DIE", "UNKNOWN"])
            self.assertTrue(second["results"][0].get("cached"))
            self.assertTrue(second["results"][1].get("cached"))
            # Conclusive LIVE/DIE reused from short TTL cache; UNKNOWN was NOT cached and retried.
            self.assertEqual(calls, ["100000000000055"])

            # Manual /check must bypass bulk cache so operator always gets fresh truth.
            calls.clear()
            manual = check_input(CheckRequest(input="4", mode="1", includeName=False))
            self.assertEqual(manual["status"], "LIVE")
            self.assertEqual(calls, ["4"])

    def test_lite_canonical_cache_key_reuses_variants_and_keeps_caller_input(self):
        variant_one = "https://www.facebook.com/Zuck/"
        variant_two = "https://m.facebook.com/zuck"
        lite.cache_set(
            lite._canonical_cache_key(variant_one),
            {"success": True, "uid": "4", "strategy": "about", "score": 100, "input": variant_one},
        )

        async def _check():
            return await lite.resolve(Mock(), Mock(), variant_two)

        res = asyncio.run(_check())
        self.assertTrue(res["cached"])
        self.assertEqual(res["uid"], "4")
        self.assertEqual(res["input"], variant_two)

    @patch.dict("os.environ", {"REALTIME_BULK_UID_MAX_WORKERS": "bad"})
    def test_uid_worker_count_defaults_to_safe_six_and_caps_at_24(self):
        self.assertEqual(_realtime_bulk_uid_worker_count(50), 6)
        with patch.dict("os.environ", {"REALTIME_BULK_UID_MAX_WORKERS": "999"}):
            self.assertEqual(_realtime_bulk_uid_worker_count(50), 24)

    @patch.dict("os.environ", {"REALTIME_HTTP_POOL": "0"})
    def test_realtime_http_pool_toggle_disables_httpx_client_cleanly(self):
        fake_response = Mock(status_code=404)
        fake_response.json.return_value = {}
        with patch.object(mode1_graph_public.requests, "get", return_value=fake_response) as req_get, patch(
            "app_modules.checkers.probes.mode1_graph_public._get_graph_client"
        ) as pool_client:
            # Ensure _DEFAULT_REQUESTS_GET matches even with patch.object by checking pool disabled branch
            res = mode1_graph_public.probe_mode1_graph_public("100000000000002")
        self.assertEqual(res.status, "DIE")
        req_get.assert_called_once()
        pool_client.assert_not_called()

    def test_realtime_http_pool_0_uses_requests_even_without_patch_override(self):
        self.assertTrue(mode1_graph_public._http_pool_enabled())
        with patch.dict("os.environ", {"REALTIME_HTTP_POOL": "0"}):
            self.assertFalse(mode1_graph_public._http_pool_enabled())
        with patch.dict("os.environ", {"REALTIME_HTTP_POOL": "false"}):
            self.assertFalse(mode1_graph_public._http_pool_enabled())

    def test_rate_limit_429_returns_unknown_sets_cooldown_and_resets_on_success(self):
        client = Mock()
        client.is_closed = False
        client.get.side_effect = [
            _httpx_response(429, {}),
            _httpx_response(200, {"data": {"height": 100, "width": 100, "url": "https://fbcdn/a.jpg"}}),
        ]
        with patch("app_modules.checkers.probes.mode1_graph_public._get_graph_client", return_value=client):
            r1 = mode1_graph_public.probe_mode1_graph_public("4")
            self.assertEqual(r1.status, "UNKNOWN")
            self.assertEqual(r1.reason, "graph_http_429")
            self.assertEqual(mode1_graph_public._RATE_LIMIT_STREAK, 1)
            r2 = mode1_graph_public.probe_mode1_graph_public("4")
            self.assertEqual(r2.status, "LIVE")
            self.assertEqual(mode1_graph_public._RATE_LIMIT_STREAK, 0)


if __name__ == "__main__":
    unittest.main()
