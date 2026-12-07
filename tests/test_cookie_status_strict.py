import time
import unittest
from unittest.mock import patch

from app_modules.features.cookie_status import classify_cookie_response, get_cookie_status
from app_modules.resolvers.facebook_cookies import CookieAccount


class CookieStatusStrictTests(unittest.TestCase):
    def setUp(self):
        self.account = CookieAccount(
            c_user="100000000000001",
            source="test",
            index=0,
            cookies={"c_user": "100000000000001", "xs": "test"},
        )

    def test_cookie_id_mentioned_alone_is_not_live(self):
        status, reason = classify_cookie_response(
            self.account,
            "https://www.facebook.com/",
            'generic shell 100000000000001',
        )
        self.assertEqual(status, "UNKNOWN")
        self.assertEqual(reason, "no_login_or_logged_in_marker")

    def test_matching_actor_id_is_live(self):
        status, reason = classify_cookie_response(
            self.account,
            "https://www.facebook.com/",
            '"actorID":"100000000000001"',
        )
        self.assertEqual(status, "LIVE")
        self.assertEqual(reason, "viewer_id_matches_cookie")

    def test_explicit_mbasic_logout_is_live(self):
        status, reason = classify_cookie_response(
            self.account,
            "https://mbasic.facebook.com/notifications.php",
            '<a id="mbasic_logout_button" href="/logout.php?h=test">Logout</a>',
        )
        self.assertEqual(status, "LIVE")
        self.assertEqual(reason, "explicit_logout_marker_found")

    def test_login_redirect_is_expired(self):
        status, reason = classify_cookie_response(
            self.account,
            "https://www.facebook.com/login/?next=x",
            '<form id="login_form">Log in to Facebook</form>',
        )
        self.assertEqual(status, "EXPIRED_OR_LOGIN")
        self.assertEqual(reason, "redirected_to_login")

    def test_get_cookie_status_runs_parallel_and_preserves_order(self):
        accounts = [
            CookieAccount(
                c_user=f"10000000000000{i}",
                source="test",
                index=i - 1,
                cookies={"c_user": f"10000000000000{i}", "xs": "test"},
            )
            for i in range(1, 6)
        ]

        def slow_probe(index, account):
            time.sleep(0.15)
            return {
                "index": index,
                "cUser": account.masked_id,
                "usable": True,
                "status": "LIVE",
                "reason": "ok",
                "httpCode": 200,
                "elapsedMs": 150,
            }

        started = time.perf_counter()
        with (
            patch("app_modules.features.cookie_status.load_cookie_accounts", return_value=accounts),
            patch("app_modules.features.cookie_status.probe_cookie_account", side_effect=slow_probe),
        ):
            result = get_cookie_status()
        elapsed = time.perf_counter() - started

        self.assertEqual(result["total"], 5)
        self.assertEqual([row["index"] for row in result["accounts"]], [1, 2, 3, 4, 5])
        self.assertLess(elapsed, 0.55)


if __name__ == "__main__":
    unittest.main()
