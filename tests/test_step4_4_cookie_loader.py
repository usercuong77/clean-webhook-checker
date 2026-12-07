import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app_modules.resolvers.facebook_cookies import (
    CookieAccount,
    DEFAULT_LOCAL_COOKIE_FILE,
    REMOTE_COOKIE_POOL_SECRET_KEYS,
    cookie_header,
    load_cookie_accounts,
    masked_accounts,
)
from app_modules.resolvers import fb_uid_lite_adapter, fb_uid_lite_latest


class Step44CookieLoaderTests(unittest.TestCase):
    def test_loads_cookie_accounts_from_txt_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cookie_file = Path(tmpdir) / "cookies.txt"
            cookie_file.write_text(
                json.dumps(
                    [
                        {
                            "c_user": "100000000000001",
                            "xs": "fake-xs-token",
                            "datr": "fake-datr",
                            "fr": "fake-fr",
                            "sb": "fake-sb",
                        }
                    ]
                ),
                encoding="utf-8",
            )

            accounts = load_cookie_accounts(path=cookie_file, env={})

        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].c_user, "100000000000001")
        self.assertTrue(accounts[0].is_usable)
        header = cookie_header(accounts[0])
        self.assertIn("100000000000001", header)
        self.assertIn("fake-xs-token", header)

    def test_loads_cookie_accounts_from_json_env(self):
        env = {
            "UID_CHECKER_FB_COOKIES_JSON": json.dumps(
                [{"c_user": "100000000000002", "xs": "fake-xs-token"}]
            )
        }

        accounts = load_cookie_accounts(env=env)

        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].source, "UID_CHECKER_FB_COOKIES_JSON")
        self.assertTrue(accounts[0].is_usable)

    def test_loads_raw_cookie_header_from_json_string_env(self):
        raw = (
            "datr=fake-datr;sb=fake-sb;c_user=100000000000006;"
            "xs=fake-xs-token;fr=fake-fr;presence=fake-presence;"
            "useragent=TW96aWxsYS81LjAgKFdpbmRvd3MgTlQgMTAuMDsgV2luNjQ7IHg2NCkg"
            "Q2hyb21lLzE0MC4wLjAuMCBTYWZhcmkvNTM3LjM2;"
        )
        env = {"UID_CHECKER_FB_COOKIES_JSON": json.dumps(raw)}

        account = load_cookie_accounts(env=env)[0]

        self.assertEqual(account.c_user, "100000000000006")
        self.assertTrue(account.is_usable)
        self.assertIn("fake-xs-token", cookie_header(account))
        self.assertNotIn("useragent=", cookie_header(account))
        self.assertIn("Chrome/140.0.0.0", account.browser_user_agent)

    def test_loads_raw_cookie_header_from_txt_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cookie_file = Path(tmpdir) / "cookies.txt"
            cookie_file.write_text(
                '"datr=fake-datr; sb=fake-sb; c_user=100000000000007; xs=fake-xs-token;"',
                encoding="utf-8",
            )

            account = load_cookie_accounts(path=cookie_file, env={})[0]

        self.assertEqual(account.c_user, "100000000000007")
        self.assertTrue(account.is_usable)

    def test_loads_browser_cookie_export_array(self):
        env = {
            "UID_CHECKER_FB_COOKIES_JSON": json.dumps(
                [
                    {"domain": ".facebook.com", "name": "datr", "value": "fake-datr"},
                    {"domain": ".facebook.com", "name": "sb", "value": "fake-sb"},
                    {"domain": ".facebook.com", "name": "c_user", "value": "100000000000008"},
                    {"domain": ".facebook.com", "name": "xs", "value": "fake-xs-token"},
                    {"domain": ".facebook.com", "name": "fr", "value": "fake-fr"},
                ]
            )
        }

        account = load_cookie_accounts(env=env)[0]

        self.assertEqual(account.c_user, "100000000000008")
        self.assertTrue(account.is_usable)
        self.assertIn("fake-fr", cookie_header(account))

    def test_loads_individual_cookie_fields_from_env(self):
        env = {
            "UID_CHECKER_FB_C_USER": "100000000000003",
            "UID_CHECKER_FB_XS": "fake-xs-token",
        }

        accounts = load_cookie_accounts(env=env)

        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].source, "individual_env")
        self.assertTrue(accounts[0].is_usable)

    def test_masked_accounts_do_not_expose_secret_cookie_values(self):
        env = {
            "UID_CHECKER_FB_COOKIES_JSON": json.dumps(
                [{"c_user": "100000000000004", "xs": "fake-xs-token", "fr": "fake-fr"}]
            )
        }

        masked = masked_accounts(load_cookie_accounts(env=env))

        self.assertEqual(masked[0]["cUser"], "1000***0004")
        self.assertNotIn("fake-xs-token", json.dumps(masked))
        self.assertNotIn("fake-fr", json.dumps(masked))

    def test_useragent_metadata_is_not_sent_as_cookie(self):
        env = {
            "UID_CHECKER_FB_COOKIES_JSON": json.dumps(
                [
                    {
                        "c_user": "100000000000005",
                        "xs": "fake-xs-token",
                        "useragent": (
                            "TW96aWxsYS81LjAgKFdpbmRvd3MgTlQgMTAuMDsgV2luNjQ7IHg2NCkg"
                            "Q2hyb21lLzEzNi4wLjAuMCBTYWZhcmkvNTM3LjM2"
                        ),
                    }
                ]
            )
        }

        account = load_cookie_accounts(env=env)[0]

        self.assertIn("Chrome/136.0.0.0", account.browser_user_agent)
        self.assertNotIn("useragent=", cookie_header(account))

    def test_default_local_cookie_file_points_to_service_root(self):
        self.assertEqual(DEFAULT_LOCAL_COOKIE_FILE.parent.name, "local_secrets")
        self.assertIn(DEFAULT_LOCAL_COOKIE_FILE.parent.parent.name, {"02-render-service", "clean-webhook-checker"})

    def test_lite_client_uses_bot_cookie_pool_only(self):
        account = CookieAccount(
            c_user="100000000000009",
            source="test",
            index=0,
            cookies={
                "c_user": "100000000000009",
                "xs": "fake-xs-token",
                "__user_agent": "Mozilla/5.0 Chrome/140.0.0.0 Safari/537.36",
            },
        )

        with unittest.mock.patch.object(fb_uid_lite_latest, "load_cookie_accounts", return_value=[account]):
            client = fb_uid_lite_latest.make_client(False)

        self.assertIn("100000000000009", client.headers.get("Cookie", ""))
        self.assertIn("Chrome/140.0.0.0", client.headers.get("User-Agent", ""))
        self.assertFalse(hasattr(fb_uid_lite_latest, "DEFAULT_COOKIE"))
        self.assertFalse(hasattr(fb_uid_lite_latest, "COOKIE"))

    def test_remote_cookie_pool_secret_keys_excludes_service_api_keys(self):
        self.assertNotIn("SMM_API_KEY", REMOTE_COOKIE_POOL_SECRET_KEYS)
        self.assertNotIn("VIPLIKE_SMM_API_KEY", REMOTE_COOKIE_POOL_SECRET_KEYS)
        self.assertNotIn("UID_CHECKER_API_KEY", REMOTE_COOKIE_POOL_SECRET_KEYS)
        self.assertIn("RENDER_REGISTRATION_SECRET", REMOTE_COOKIE_POOL_SECRET_KEYS)

    def test_lite_adapter_rotates_cookie_on_login_redirect(self):
        account1 = CookieAccount(
            c_user="100000000000011",
            source="test",
            index=0,
            cookies={"c_user": "100000000000011", "xs": "xs-1"},
        )
        account2 = CookieAccount(
            c_user="100000000000012",
            source="test",
            index=1,
            cookies={"c_user": "100000000000012", "xs": "xs-2"},
        )

        class DummyClient:
            def __init__(self, cookie_tag):
                self.cookie_tag = cookie_tag

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

        def fake_make_client(mobile=False, account=None):
            tag = account.c_user if account is not None else account1.c_user
            return DummyClient(f"{tag}:{'m' if mobile else 'd'}")

        async def fake_resolve(client, _client_mob, _value):
            if client.cookie_tag.startswith("100000000000011"):
                return {
                    "success": False,
                    "reason": "no_uid",
                    "tried": ["profile[200]:login_redirect", "about[200]:login_redirect"],
                }
            return {
                "success": True,
                "uid": "1000999888777",
                "strategy": "profile",
                "score": 100,
            }

        with (
            patch.object(fb_uid_lite_latest, "load_cookie_accounts", return_value=[account1, account2]),
            patch.object(fb_uid_lite_latest, "make_client", side_effect=fake_make_client),
            patch.object(fb_uid_lite_latest, "resolve", side_effect=fake_resolve),
        ):
            result = fb_uid_lite_adapter.resolve_uid_with_lite_sync("https://www.facebook.com/example.user")

        self.assertTrue(result.ok)
        self.assertEqual(result.uid, "1000999888777")
        self.assertEqual(result.source, "fb_uid_lite:profile")

    def test_lite_multithreaded_sync_cache_and_semaphore(self):
        class DummyClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

        async def fake_resolve(_c, _cm, value):
            async with fb_uid_lite_latest._semaphore():
                fb_uid_lite_latest.cache_set(value, {"uid": "1000123", "strategy": "profile", "score": 95})
                cached = fb_uid_lite_latest.cache_get(value)
                return cached or {"uid": ""}

        with (
            patch.object(fb_uid_lite_latest, "load_cookie_accounts", return_value=[]),
            patch.object(fb_uid_lite_latest, "make_client", return_value=DummyClient()),
            patch.object(fb_uid_lite_latest, "resolve", side_effect=fake_resolve),
        ):
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(
                    pool.map(
                        fb_uid_lite_adapter.resolve_uid_with_lite_sync,
                        [f"https://www.facebook.com/u{i}" for i in range(12)],
                    )
                )

        self.assertEqual(len(results), 12)
        self.assertTrue(all(item.uid == "1000123" for item in results))


if __name__ == "__main__":
    unittest.main()
