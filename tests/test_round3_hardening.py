import contextlib
import io
import time
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import main as app_main
from app_modules.checkers.probes import mode1_graph_public
from app_modules.core import config as core_config
from app_modules.core import render_registration, watchdog
from app_modules.features import profile_tick_fast
from app_modules.resolvers import facebook_cookies


class Round3HardeningTests(unittest.TestCase):
    def setUp(self):
        core_config.get_config.cache_clear()
        mode1_graph_public.reset_mode1_http_client()
        mode1_graph_public.reset_mode1_rate_limit_state()
        facebook_cookies.reload_cookie_accounts_cache()
        watchdog.reset_watchdog_state()
        render_registration.stop_render_registration()

    def tearDown(self):
        core_config.get_config.cache_clear()
        mode1_graph_public.reset_mode1_http_client()
        mode1_graph_public.reset_mode1_rate_limit_state()
        facebook_cookies.reload_cookie_accounts_cache()
        watchdog.reset_watchdog_state()
        watchdog.stop_watchdog()
        render_registration.stop_render_registration()

    @patch.dict("os.environ", {"MODE1_HTTP_POOL_MAX_USES": "100"})
    def test_mode1_http_pool_recycles_safely_without_closing_inflight_client(self):
        fake_clients: list[Mock] = []

        def build_client():
            c = Mock()
            c.is_closed = False
            fake_clients.append(c)
            return c

        with patch("app_modules.checkers.probes.mode1_graph_public._new_graph_httpx_client", side_effect=build_client):
            h1 = mode1_graph_public._acquire_graph_client()
            h1.uses = 100  # trigger threshold while h1 is STILL in-flight (active_refs=1)
            h2 = mode1_graph_public._acquire_graph_client()

            self.assertEqual(len(fake_clients), 2)
            self.assertIsNot(h1.client, h2.client)
            # Retired in-flight client MUST NOT close until its last active caller releases it.
            fake_clients[0].close.assert_not_called()

            mode1_graph_public._release_graph_client(h1)
            fake_clients[0].close.assert_called_once()
            mode1_graph_public._release_graph_client(h2)
            fake_clients[1].close.assert_not_called()

    @patch.dict(
        "os.environ",
        {
            "CLOUDFLARE_RENDER_REGISTER_URL": "https://worker.example/admin/render/register",
            "RENDER_REGISTRATION_SECRET": "sec",
            "RENDER_SERVICE_NAME": "svc-1",
        },
    )
    def test_registration_retries_transient_errors_then_succeeds(self):
        attempts = []

        def fake_once():
            attempts.append(1)
            if len(attempts) < 3:
                return {"ok": False, "reason": "registration_request_error:Timeout"}
            return {"ok": True, "reason": "ok"}

        with patch("app_modules.core.render_registration.register_render_service_once", side_effect=fake_once), patch.object(
            render_registration._REGISTRATION_STOP_EVENT, "wait", return_value=False
        ) as wait_mock:
            res = render_registration.register_render_service_with_retries(retry_delays=(5.0, 15.0, 45.0))

        self.assertTrue(res["ok"])
        self.assertEqual(len(attempts), 3)
        self.assertEqual([c.args[0] for c in wait_mock.call_args_list], [5.0, 15.0])

    @patch.dict(
        "os.environ",
        {
            "CLOUDFLARE_RENDER_REGISTER_URL": "",
            "RENDER_REGISTRATION_URL": "",
        },
    )
    def test_registration_skips_retries_on_non_retryable_config_error(self):
        with patch("app_modules.core.render_registration.register_render_service_once", return_value={"ok": False, "reason": "missing_register_url"}) as once_mock, patch.object(
            render_registration._REGISTRATION_STOP_EVENT, "wait"
        ) as wait_mock:
            res = render_registration.register_render_service_with_retries(retry_delays=(5.0, 15.0, 45.0))

        self.assertFalse(res["ok"])
        once_mock.assert_called_once()
        wait_mock.assert_not_called()

    @patch.dict("os.environ", {"WATCHDOG_ENABLED": "0"})
    def test_watchdog_is_disabled_by_default(self):
        self.assertFalse(watchdog.watchdog_enabled())
        self.assertFalse(watchdog.schedule_watchdog())

    @patch.dict(
        "os.environ",
        {
            "CLOUDFLARE_RENDER_REGISTER_URL": "https://worker.example/admin/render/register",
            "RENDER_REGISTRATION_SECRET": "sec",
            "LEAD_TELEGRAM_BOT_TOKEN": "123:abc",
            "LEAD_TELEGRAM_CHAT_ID": "999",
            "WATCHDOG_ALERT_COOLDOWN_SEC": "3600",
            "WATCHDOG_COOKIE_CHECK_INTERVAL_SEC": "21600",
            "WATCHDOG_COOKIE_COOLDOWN_SEC": "86400",
        },
    )
    def test_watchdog_alerts_on_stale_cron_cooldown_recovers_and_cookie_alert(self):
        stale_resp = Mock(status_code=200)
        stale_resp.json.return_value = {"uidCronEnabled": True, "uidLastRunAgeSec": 720}
        healthy_resp = Mock(status_code=200)
        healthy_resp.json.return_value = {"uidCronEnabled": True, "uidLastRunAgeSec": 30}
        tg_resp = Mock(status_code=200)
        tg_resp.json.return_value = {"ok": True}

        sent_texts: list[str] = []

        def fake_post(url, json=None, timeout=10):
            if "api.telegram.org" in url:
                sent_texts.append(json["text"])
            return tg_resp

        cookie_dead = {"ok": True, "total": 5, "usable": 5, "live": 0, "dead": 5}
        with patch("app_modules.core.watchdog.requests.get", side_effect=[stale_resp, stale_resp, healthy_resp]), patch(
            "app_modules.core.watchdog.requests.post", side_effect=fake_post
        ), patch("app_modules.core.watchdog.get_cookie_status", return_value=cookie_dead):
            r1 = watchdog.run_watchdog_once(now_monotonic=100.0)
            self.assertTrue(r1["cron"]["alerted"])
            self.assertTrue(r1["cookie"]["alerted"])
            # Within 1h cron cooldown + 6h cookie check interval -> no duplicate alerts.
            r2 = watchdog.run_watchdog_once(now_monotonic=200.0)
            self.assertFalse(r2["cron"]["alerted"])
            self.assertFalse(r2["cookie"]["checked"])
            # Cron recovers -> sends RECOVERED message cleanly.
            r3 = watchdog.run_watchdog_once(now_monotonic=300.0)
            self.assertTrue(r3["cron"]["recovered"])

        self.assertEqual(len(sent_texts), 3)
        self.assertIn("[WATCHDOG]", sent_texts[0])
        self.assertIn("[WATCHDOG]", sent_texts[1])
        self.assertIn("[WATCHDOG RECOVERED]", sent_texts[2])

    @patch.dict(
        "os.environ",
        {
            "CLOUDFLARE_RENDER_REGISTER_URL": "https://worker.example/admin/render/register",
            "RENDER_REGISTRATION_SECRET": "sec",
            "LEAD_TELEGRAM_BOT_TOKEN": "",
            "LEAD_TELEGRAM_CHAT_ID": "",
            "WATCHDOG_ALERT_COOLDOWN_SEC": "3600",
            "WATCHDOG_COOKIE_CHECK_INTERVAL_SEC": "21600",
            "WATCHDOG_MISSING_LASTRUN_THRESHOLD": "3",
        },
    )
    def test_watchdog_uses_worker_relay_when_no_lead_env_and_alerts_on_missing_lastrun_streak(self):
        core_config.get_config.cache_clear()
        missing_resp = Mock(status_code=200)
        missing_resp.json.return_value = {"ok": True, "uidCronEnabled": True, "uidLastRunAgeSec": None}
        healthy_resp = Mock(status_code=200)
        healthy_resp.json.return_value = {"ok": True, "uidCronEnabled": True, "uidLastRunAgeSec": 25}
        relay_resp = Mock(status_code=202)
        relay_resp.json.return_value = {"sent": True, "reason": "ok"}

        relay_calls: list[tuple[str, dict, dict]] = []

        def fake_post(url, headers=None, json=None, timeout=10):
            relay_calls.append((url, headers or {}, json or {}))
            return relay_resp

        cookie_live = {"ok": True, "total": 2, "usable": 2, "live": 2, "dead": 0}
        with patch(
            "app_modules.core.watchdog.requests.get",
            side_effect=[missing_resp, missing_resp, missing_resp, healthy_resp],
        ), patch("app_modules.core.watchdog.requests.post", side_effect=fake_post), patch(
            "app_modules.core.watchdog.get_cookie_status", return_value=cookie_live
        ):
            r1 = watchdog.run_watchdog_once(now_monotonic=100.0)
            r2 = watchdog.run_watchdog_once(now_monotonic=280.0)
            self.assertFalse(r1["cron"]["alerted"])
            self.assertFalse(r2["cron"]["alerted"])
            self.assertEqual(len(relay_calls), 0)

            r3 = watchdog.run_watchdog_once(now_monotonic=460.0)
            self.assertTrue(r3["cron"]["alerted"])

            r4 = watchdog.run_watchdog_once(now_monotonic=640.0)
            self.assertTrue(r4["cron"]["recovered"])

        self.assertEqual(len(relay_calls), 2)
        self.assertEqual(relay_calls[0][0], "https://worker.example/internal/watchdog-alert")
        self.assertEqual(relay_calls[0][1]["x-render-registration-secret"], "sec")
        self.assertEqual(relay_calls[0][2]["kind"], "cron_stale")
        self.assertFalse(relay_calls[0][2]["text"].startswith("[WATCHDOG"))
        self.assertLessEqual(len(relay_calls[0][2]["text"]), 500)
        self.assertEqual(relay_calls[1][2]["kind"], "cron_unreachable_recovered")
        self.assertFalse(relay_calls[1][2]["text"].startswith("[WATCHDOG"))

    @patch.dict(
        "os.environ",
        {
            "CLOUDFLARE_RENDER_REGISTER_URL": "https://worker.example/admin/render/register",
            "RENDER_REGISTRATION_SECRET": "super_secret_token_do_not_log",
            "LEAD_TELEGRAM_BOT_TOKEN": "",
            "LEAD_TELEGRAM_CHAT_ID": "",
        },
    )
    def test_watchdog_relay_strips_prefix_and_logs_summary_without_secrets(self):
        core_config.get_config.cache_clear()
        healthy_resp = Mock(status_code=200)
        healthy_resp.json.return_value = {"ok": True, "uidCronEnabled": True, "uidLastRunAgeSec": 18}
        relay_resp = Mock(status_code=202)
        relay_resp.json.return_value = {"sent": True, "reason": "ok"}
        cookie_low = {"ok": True, "total": 5, "usable": 5, "live": 0, "dead": 5}
        relay_calls: list[dict] = []

        def fake_post(url, headers=None, json=None, timeout=10):
            relay_calls.append(json or {})
            return relay_resp

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), patch(
            "app_modules.core.watchdog.requests.get", return_value=healthy_resp
        ), patch("app_modules.core.watchdog.requests.post", side_effect=fake_post), patch(
            "app_modules.core.watchdog.get_cookie_status", return_value=cookie_low
        ):
            result = watchdog.run_watchdog_once(now_monotonic=120.0)
            sent_dup_prefixed = watchdog._send_admin_telegram(
                "[WATCHDOG] [WATCHDOG RECOVERED] Cookie test text",
                kind="cookie_low",
            )

        out = buf.getvalue()
        self.assertTrue(result["cookie"]["alerted"])
        self.assertTrue(sent_dup_prefixed)
        self.assertIn("[watchdog] alert channel=relay kind=cookie_low status=202 sent=True reason=ok", out)
        self.assertIn("[watchdog] cron status=200 reachable=True age_sec=18 recovered=False | cookie live=0/5 alerted=True", out)
        self.assertNotIn("super_secret_token_do_not_log", out)
        self.assertEqual(relay_calls[1]["text"], "Cookie test text")

    def test_remote_cookie_cache_reloads_cleanly_under_lock(self):
        resp = Mock(status_code=200)
        resp.json.return_value = {"accounts": [{"c_user": "100000000000001", "xs": "abc"}]}
        env = {
            "UID_CHECKER_REMOTE_COOKIE_POOL_URL": "https://worker.example/admin/cookies/pool",
            "UID_CHECKER_REMOTE_COOKIE_POOL_SECRET": "sec",
        }
        with patch("app_modules.resolvers.facebook_cookies.requests.get", return_value=resp) as req_get:
            a1 = facebook_cookies.load_cookie_accounts(env=env)
            a2 = facebook_cookies.load_cookie_accounts(env=env)
            self.assertEqual(len(a1), 1)
            self.assertEqual(len(a2), 1)
            req_get.assert_called_once()
            facebook_cookies.reload_cookie_accounts_cache()
            a3 = facebook_cookies.load_cookie_accounts(env=env)
            self.assertEqual(len(a3), 1)
            self.assertEqual(req_get.call_count, 2)

    def test_lifespan_startup_and_shutdown_cleans_up_resources(self):
        with patch("main.schedule_render_registration") as reg_mock, patch(
            "main.schedule_watchdog"
        ) as wd_start_mock, patch("main.stop_watchdog") as wd_stop_mock, patch(
            "main.reset_mode1_http_client"
        ) as reset_http_mock:
            with TestClient(app_main.app) as client:
                r = client.get("/health")
                self.assertEqual(r.status_code, 200)
                self.assertTrue(r.json()["ok"])
        reg_mock.assert_called_once()
        wd_start_mock.assert_called_once()
        wd_stop_mock.assert_called_once()
        reset_http_mock.assert_called_once()
        # Executor remains lazily usable after shutdown
        self.assertIsNotNone(profile_tick_fast._get_uid_resolve_executor())
        profile_tick_fast.shutdown_profile_tick_fast_executor()


if __name__ == "__main__":
    unittest.main()
