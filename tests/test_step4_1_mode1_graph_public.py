import unittest
from unittest.mock import Mock, patch

import requests

from app_modules.checkers.probes.mode1_graph_public import probe_mode1_graph_public


class Mode1GraphPublicTests(unittest.TestCase):
    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_graph_dimensions_are_live(self, get):
        get.return_value = _response(
            200,
            {
                "data": {
                    "height": 100,
                    "width": 100,
                    "is_silhouette": False,
                    "url": "https://scontent.xx.fbcdn.net/profile.jpg",
                }
            },
        )

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "LIVE")
        self.assertEqual(result.confidence, "strong")
        self.assertEqual(result.reason, "graph_profile_picture_dimensions")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_default_avatar_with_dimensions_is_live(self, get):
        get.return_value = _response(
            200,
            {
                "data": {
                    "height": 50,
                    "width": 50,
                    "is_silhouette": True,
                    "url": "https://static.xx.fbcdn.net/rsrc.php/v4/yh/r/default.gif",
                }
            },
        )

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "LIVE")
        self.assertEqual(result.confidence, "strong")
        self.assertEqual(result.reason, "graph_profile_picture_dimensions")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_silhouette_with_dimensions_is_live(self, get):
        get.return_value = _response(
            200,
            {
                "data": {
                    "height": 50,
                    "width": 50,
                    "is_silhouette": True,
                    "url": "https://scontent.xx.fbcdn.net/silhouette.jpg",
                }
            },
        )

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "LIVE")
        self.assertEqual(result.confidence, "strong")
        self.assertEqual(result.reason, "graph_profile_picture_dimensions")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_http_404_is_die(self, get):
        get.return_value = _response(404, {})

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "DIE")
        self.assertEqual(result.reason, "graph_http_404")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_transient_http_status_is_unknown(self, get):
        for http_code in (401, 403, 408, 425, 429, 500, 502, 503, 504):
            get.return_value = _response(http_code, {})

            result = probe_mode1_graph_public("61574756686411")

            self.assertEqual(result.status, "UNKNOWN")
            self.assertEqual(result.confidence, "weak")
            self.assertEqual(result.reason, f"graph_http_{http_code}")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_request_error_is_unknown(self, get):
        get.side_effect = requests.RequestException("Read timed out")

        result = probe_mode1_graph_public("61574756686411")

        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.confidence, "weak")
        self.assertTrue(result.reason.startswith("request_error:"))

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_missing_dimensions_is_die(self, get):
        get.return_value = _response(
            200,
            {
                "data": {
                    "is_silhouette": True,
                    "url": "https://static.xx.fbcdn.net/rsrc.php/v4/yh/r/default.gif",
                }
            },
        )

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "DIE")
        self.assertEqual(result.confidence, "strong")
        self.assertEqual(result.reason, "graph_missing_picture_dimensions")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_transient_graph_error_is_unknown(self, get):
        for error_payload in (
            {"code": 1, "message": "An unknown error occurred"},
            {"code": 2, "message": "Service temporarily unavailable"},
            {"code": 4, "message": "Application request limit reached"},
            {"code": 17, "message": "User request limit reached"},
            {"code": 341, "message": "Feed action request limit reached"},
            {"code": 999, "message": "Please reduce the amount of data"},
            {"code": 999, "message": "Rate limit exceeded"},
            {"code": 999, "message": "Too many requests"},
        ):
            get.return_value = _response(200, {"error": error_payload})

            result = probe_mode1_graph_public("61574756686411")

            self.assertEqual(result.status, "UNKNOWN")
            self.assertEqual(result.confidence, "weak")
            self.assertTrue(result.reason.startswith("graph_transient_error:"))

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_non_transient_words_containing_rate_remain_die(self, get):
        for msg in ("Could not generate object", "Cannot separate profile entity"):
            get.return_value = _response(200, {"error": {"code": 100, "message": msg}})

            result = probe_mode1_graph_public("61574756686411")

            self.assertEqual(result.status, "DIE")
            self.assertEqual(result.reason, "graph_error")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_unsupported_graph_error_takes_precedence_over_transient_code(self, get):
        get.return_value = _response(
            200,
            {"error": {"code": 1, "message": "Unsupported get request. Too many retries"}},
        )

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "DIE")
        self.assertEqual(result.reason, "graph_error_unsupported")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_unsupported_graph_error_remains_die(self, get):
        get.return_value = _response(
            200,
            {"error": {"code": 100, "message": "Unsupported get request. Object with ID '4' does not exist"}},
        )

        result = probe_mode1_graph_public("61574756686411")
        self.assertEqual(result.status, "DIE")
        self.assertEqual(result.reason, "graph_error_unsupported")

    @patch("app_modules.checkers.probes.mode1_graph_public.requests.get")
    def test_empty_or_missing_data_on_200_is_unknown(self, get):
        for payload in ({}, {"data": {}}, {"unexpected": True}):
            get.return_value = _response(200, payload)

            result = probe_mode1_graph_public("61574756686411")

            self.assertEqual(result.status, "UNKNOWN")
            self.assertEqual(result.confidence, "weak")
            self.assertEqual(result.reason, "graph_invalid_or_empty_data")


def _response(status_code, payload):
    response = Mock()
    response.status_code = status_code
    response.json.return_value = payload
    return response


if __name__ == "__main__":
    unittest.main()
