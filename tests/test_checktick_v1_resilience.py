import unittest
from unittest.mock import patch

from app_modules.api.controller import CheckRequest, check_tick_input
from app_modules.checkers.live_die import LiveDieResult
from app_modules.features.profile_tick import (
    FetchResult,
    ProfileTickResult,
    extract_profile_verified_negative,
    resolve_profile_tick_from_input,
)
from app_modules.resolvers.facebook_cookies import CookieAccount


UID = "100003717317472"
PROFILE_HEADER = f'ProfileCometHeader "profile_owner_id":"{UID}"'


class CheckTickV1ResilienceTests(unittest.TestCase):
    def test_extract_profile_verified_negative_accepts_owner_scoped_marker(self) -> None:
        html = f'{PROFILE_HEADER} "show_verified_badge_on_profile":false'
        self.assertTrue(extract_profile_verified_negative(html, "Example User", UID))

    def test_extract_profile_verified_negative_rejects_comment_or_other_uid(self) -> None:
        comment_html = f'{PROFILE_HEADER} CometUFIComment comment_author "is_verified":false'
        other_uid_html = f'{PROFILE_HEADER} ProfileCometHeader "id":"999999999999999" "is_verified":false'
        self.assertFalse(extract_profile_verified_negative(comment_html, "Example User", UID))
        self.assertFalse(extract_profile_verified_negative(other_uid_html, "Example User", UID))

    @patch("app_modules.api.controller.resolve_profile_tick_from_input")
    def test_check_tick_v1_verified_sets_verification_fields(self, mock_resolve) -> None:
        mock_resolve.return_value = ProfileTickResult(
            name="Example User",
            display_name="Example User",
            verified_label="Tài khoản đã xác minh",
            uid=UID,
            username="example.user",
            canonical_url=f"https://www.facebook.com/profile.php?id={UID}",
            source="profile_tick_no_cookie",
            reason="no_cookie_name_and_verified_found",
            http_code=200,
            used_cookie=False,
        )
        res = check_tick_input(CheckRequest(input=UID, mode="1", includeName=True))
        self.assertEqual(res["status"], "LIVE")
        self.assertTrue(res["verified"])
        self.assertEqual(res["verificationState"], "VERIFIED")
        self.assertTrue(res["verificationKnown"])
        self.assertEqual(res["profileState"], "VISIBLE")

    @patch("app_modules.features.profile_tick.load_cookie_accounts")
    @patch("app_modules.features.profile_tick._fetch_limited_text")
    def test_check_tick_v1_cookie_negative_marker_marks_not_verified_known(self, mock_fetch, mock_accounts) -> None:
        mock_accounts.return_value = [
            CookieAccount(
                c_user="615500000000001",
                source="env",
                index=0,
                cookies={"c_user": "615500000000001", "xs": "abc"},
            )
        ]
        def fake_fetch(_url, headers, _timeout, _max_bytes):
            if "Cookie" in headers:
                return FetchResult(
                    200,
                    f'<html><title>Plain User</title>{PROFILE_HEADER} "show_verified_badge_on_profile":false</html>',
                    f"https://www.facebook.com/profile.php?id={UID}",
                    "ok",
                )
            return FetchResult(
                200,
                "Log in to Facebook",
                f"https://www.facebook.com/login/?next=https://www.facebook.com/profile.php?id={UID}",
                "ok",
            )

        mock_fetch.side_effect = fake_fetch
        res = check_tick_input(CheckRequest(input=f"https://www.facebook.com/profile.php?id={UID}", mode="1", includeName=True, forceCookie=True))
        self.assertEqual(res["status"], "LIVE")
        self.assertFalse(res["verified"])
        self.assertEqual(res["verificationState"], "NOT_VERIFIED")
        self.assertTrue(res["verificationKnown"])
        self.assertEqual(res["profileState"], "VISIBLE")

    @patch("app_modules.api.controller.check_live_die")
    @patch("app_modules.api.controller.resolve_profile_tick_from_input")
    def test_check_tick_v1_does_not_upgrade_live_when_name_empty_and_not_verified(self, mock_resolve, mock_live_die) -> None:
        mock_resolve.return_value = ProfileTickResult(
            name="",
            display_name="",
            verified_label="",
            uid=UID,
            username="",
            canonical_url=f"https://www.facebook.com/profile.php?id={UID}",
            source="profile_tick_cookie",
            reason="no_cookie_and_cookie_name_not_found",
            http_code=200,
            probes=[{"reason": "cookie_fallback_auth_wall"}],
            used_cookie=True,
            verified_negative=False,
        )
        mock_live_die.return_value = LiveDieResult(
            status="LIVE",
            confidence="strong",
            source="mode1_graph_public",
            reason="graph_profile_picture_dimensions",
            http_code=200,
            probes=[],
        )
        res = check_tick_input(CheckRequest(input=UID, mode="1", includeName=True))
        self.assertEqual(res["status"], "UNKNOWN")
        self.assertFalse(res["verified"])
        self.assertEqual(res["verificationState"], "UNKNOWN")
        self.assertFalse(res["verificationKnown"])
        self.assertEqual(res["profileState"], "AUTH_WALL")

    @patch("app_modules.api.controller.check_live_die")
    @patch("app_modules.api.controller.resolve_profile_tick_from_input")
    def test_check_tick_v1_allows_die_when_uid_probe_returns_die(self, mock_resolve, mock_live_die) -> None:
        mock_resolve.return_value = ProfileTickResult(
            name="",
            display_name="",
            verified_label="",
            uid=UID,
            username="",
            canonical_url=f"https://www.facebook.com/profile.php?id={UID}",
            source="profile_tick_cookie",
            reason="cookie_name_and_verified_not_found",
            http_code=200,
            used_cookie=True,
            verified_negative=False,
        )
        mock_live_die.return_value = LiveDieResult(
            status="DIE",
            confidence="strong",
            source="mode1_graph_public",
            reason="graph_user_not_found",
            http_code=404,
            probes=[],
        )
        res = check_tick_input(CheckRequest(input=UID, mode="1", includeName=True))
        self.assertEqual(res["status"], "DIE")
        self.assertFalse(res["verificationKnown"])
        self.assertEqual(res["verificationState"], "UNKNOWN")
        self.assertEqual(res["profileState"], "UNAVAILABLE")

    @patch("app_modules.api.controller.resolve_profile_tick_from_input")
    def test_check_tick_v1_name_only_without_negative_marker_stays_verification_unknown(self, mock_resolve) -> None:
        mock_resolve.return_value = ProfileTickResult(
            name="Example User",
            display_name="Example User",
            verified_label="",
            uid=UID,
            username="example.user",
            canonical_url=f"https://www.facebook.com/profile.php?id={UID}",
            source="profile_tick_no_cookie",
            reason="no_cookie_name_found",
            http_code=200,
            used_cookie=False,
            verified_negative=False,
        )
        res = check_tick_input(CheckRequest(input=UID, mode="1", includeName=True))
        self.assertEqual(res["status"], "LIVE")
        self.assertFalse(res["verified"])
        self.assertEqual(res["verificationState"], "UNKNOWN")
        self.assertFalse(res["verificationKnown"])
        self.assertEqual(res["profileState"], "VISIBLE")


if __name__ == "__main__":
    unittest.main()
