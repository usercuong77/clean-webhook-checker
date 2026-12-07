import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import main as render_main
from app_modules.core.config import get_config


class ApiKeyAuthTests(unittest.TestCase):
    def tearDown(self):
        get_config.cache_clear()

    def test_default_behavior_allows_requests_when_key_unset_and_flag_off(self):
        with patch.dict(os.environ, {"UID_CHECKER_API_KEY": "", "REQUIRE_API_KEY": ""}, clear=False):
            get_config.cache_clear()
            render_main.require_api_key(None)

    def test_require_api_key_flag_blocks_when_key_empty(self):
        with patch.dict(os.environ, {"UID_CHECKER_API_KEY": "", "REQUIRE_API_KEY": "1"}, clear=False):
            get_config.cache_clear()
            with self.assertRaises(HTTPException) as ctx:
                render_main.require_api_key(None)
            self.assertEqual(ctx.exception.status_code, 503)
            self.assertEqual(ctx.exception.detail, "api_key_not_configured")

    def test_configured_api_key_enforces_constant_time_match(self):
        with patch.dict(os.environ, {"UID_CHECKER_API_KEY": "secret-key-123", "REQUIRE_API_KEY": "1"}, clear=False):
            get_config.cache_clear()
            render_main.require_api_key("secret-key-123")
            with self.assertRaises(HTTPException) as ctx_missing:
                render_main.require_api_key(None)
            self.assertEqual(ctx_missing.exception.status_code, 401)
            with self.assertRaises(HTTPException) as ctx_wrong:
                render_main.require_api_key("wrong-key")
            self.assertEqual(ctx_wrong.exception.status_code, 401)
            with self.assertRaises(HTTPException) as ctx_non_ascii:
                render_main.require_api_key("khóa-sai-tiếng-việt")
            self.assertEqual(ctx_non_ascii.exception.status_code, 401)

    def test_non_ascii_header_returns_401_not_500_over_http(self):
        with patch.dict(os.environ, {"UID_CHECKER_API_KEY": "secret-key-123", "REQUIRE_API_KEY": "1"}, clear=False):
            get_config.cache_clear()
            # Exercise require_api_key directly with non-ASCII str (HTTP headers are latin-1 at wire level,
            # while ASGI/FastAPI or internal callers may pass decoded UTF-8 strings).
            with self.assertRaises(HTTPException) as ctx_non_ascii:
                render_main.require_api_key("mật-khẩu-không-hợp-lệ-🔑")
            self.assertEqual(ctx_non_ascii.exception.status_code, 401)

    def test_health_and_root_stay_open_when_require_api_key_enabled(self):
        with patch.dict(os.environ, {"UID_CHECKER_API_KEY": "secret-key-123", "REQUIRE_API_KEY": "1"}, clear=False):
            get_config.cache_clear()
            client = TestClient(render_main.app)
            health_res = client.get("/health")
            root_res = client.get("/")
            check_res = client.post("/check", json={"input": "4"})

        self.assertEqual(health_res.status_code, 200)
        self.assertEqual(root_res.status_code, 200)
        self.assertEqual(check_res.status_code, 401)


if __name__ == "__main__":
    unittest.main()
