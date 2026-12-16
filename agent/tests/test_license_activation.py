"""Tests for license activation (1.3.10): key normalisation, proxy-independent requests,
clear activation errors and tolerance to a license missing from the server DB."""

import _boot  # noqa: F401

import io
import json
import unittest
import urllib.error
import urllib.request
from unittest import mock

import licensing
import localization as loc

LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")
KEY = "eyJ1c2VyX2lkIjoiYWJjIn0.c2lnbmF0dXJl"


class _Resp:
    def __init__(self, data):
        self._data = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, detail):
    body = json.dumps({"detail": detail}).encode("utf-8")
    return urllib.error.HTTPError("https://api.pixie-ai.pro/license/activate", code, "err", {}, io.BytesIO(body))


def request():
    return urllib.request.Request("https://api.pixie-ai.pro/license/activate", data=b"{}")


class NormalizeKeyTest(unittest.TestCase):
    def test_whitespace_quotes_and_uri_prefix_are_removed(self):
        self.assertEqual(licensing.normalize_license_key("  " + KEY + "\r\n\t "), KEY)
        self.assertEqual(licensing.normalize_license_key(KEY[:10] + "\n " + KEY[10:]), KEY)
        self.assertEqual(licensing.normalize_license_key("pixie://license/" + KEY), KEY)
        self.assertEqual(licensing.normalize_license_key("PIXIE://LICENSE/" + KEY + "\u00a0"), KEY)
        self.assertEqual(licensing.normalize_license_key("\u201c" + KEY + "\u201d"), KEY)
        self.assertEqual(licensing.normalize_license_key(""), "")
        self.assertEqual(licensing.normalize_license_key(None), "")
        self.assertEqual(licensing.normalize_license_key("pixie://license/"), "")

    def test_current_license_key_is_read_clean(self):
        tmp = _boot.tmpdir("lic")
        (tmp / "config.json").write_text(
            json.dumps({"license_key": KEY[:12] + "\r\n" + KEY[12:]}), encoding="utf-8")
        with mock.patch.object(licensing, "BASE_DIR", tmp):
            self.assertEqual(licensing.current_license_key(), KEY)


class LicenseUrlopenTest(unittest.TestCase):
    """The license API must not depend on the Windows system proxy (a closed VPN/proxy client
    leaves a dead 127.0.0.1 proxy in the registry)."""

    def setUp(self):
        self._ips = list(licensing._resolved_ips)
        licensing._resolved_ips.clear()
        for patcher in (mock.patch.object(licensing, "_doh_resolve", return_value=[]),
                        mock.patch.object(licensing, "_FALLBACK_IPS", ("10.0.0.9",))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        licensing._resolved_ips[:] = self._ips

    def test_direct_connection_does_not_use_the_system_proxy(self):
        resp = object()
        req = request()
        with mock.patch.object(licensing, "_direct_open", return_value=resp) as direct, \
                mock.patch.object(licensing, "_system_open") as system:
            self.assertIs(licensing._license_urlopen(req, 5), resp)
        direct.assert_called_once_with(req, 5)
        system.assert_not_called()

    def test_falls_back_to_the_system_proxy_when_direct_fails(self):
        resp = object()
        req = request()
        with mock.patch.object(licensing, "_direct_open", side_effect=urllib.error.URLError("proxy dead")), \
                mock.patch.object(licensing, "_open_with_ip", side_effect=urllib.error.URLError("no route")), \
                mock.patch.object(licensing, "_system_open", return_value=resp) as system:
            self.assertIs(licensing._license_urlopen(req, 5), resp)
        system.assert_called_once_with(req, 5)

    def test_http_error_is_not_retried_through_the_proxy(self):
        with mock.patch.object(licensing, "_direct_open", side_effect=http_error(404, "Ключ не найден")), \
                mock.patch.object(licensing, "_system_open") as system:
            with self.assertRaises(urllib.error.HTTPError):
                licensing._license_urlopen(request(), 5)
        system.assert_not_called()

    def test_fallback_ip_is_remembered_for_the_next_requests(self):
        resp = object()
        req = request()
        with mock.patch.object(licensing, "_direct_open", side_effect=urllib.error.URLError("dns")), \
                mock.patch.object(licensing, "_open_with_ip", return_value=resp) as by_ip:
            self.assertIs(licensing._license_urlopen(req, 5), resp)
        by_ip.assert_called_once()
        self.assertEqual(by_ip.call_args.args[1:], (req, 5, "10.0.0.9"))
        self.assertEqual(licensing._resolved_ips, ["10.0.0.9"])

    def test_known_ip_is_tried_first_on_later_requests(self):
        licensing._resolved_ips[:] = ["10.0.0.9"]
        resp = object()
        with mock.patch.object(licensing, "_direct_open") as direct, \
                mock.patch.object(licensing, "_open_with_ip", return_value=resp) as by_ip:
            self.assertIs(licensing._license_urlopen(request(), 5), resp)
        direct.assert_not_called()
        self.assertEqual(by_ip.call_args.args[3], "10.0.0.9")


class ActivateOnlineTest(unittest.TestCase):
    def setUp(self):
        tmp = _boot.tmpdir("liclog")
        patcher = mock.patch.object(licensing, "LICENSE_LOG_PATH", tmp / "pixie_license.log")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log_path = tmp / "pixie_license.log"

    def _activate(self, fake):
        with mock.patch.object(licensing, "_license_urlopen", fake):
            return licensing._activate_online(" " + KEY[:8] + "\n" + KEY[8:] + " ", "m" * 64)

    def test_success_returns_a_normalised_bound_key(self):
        bound = "bmV3.zaGr"
        seen = []

        def fake(req, timeout):
            seen.append(req)
            return _Resp({"license_key": " " + bound[:4] + "\n" + bound[4:]})

        result, err = self._activate(fake)
        self.assertEqual((result, err), (bound, ""))
        self.assertEqual(json.loads(seen[0].data)["key"], KEY, "the key must be sent without breaks")

    def test_unknown_key_gets_a_clear_message(self):
        result, err = self._activate(mock.Mock(side_effect=http_error(404, "Ключ не найден")))
        self.assertIsNone(result)
        self.assertEqual(err, licensing.REASON_KEY_NOT_FOUND)

    def test_server_conflict_detail_is_passed_through(self):
        detail = "Лицензия уже активирована на другом устройстве. Для переноса напишите в поддержку."
        result, err = self._activate(mock.Mock(side_effect=http_error(409, detail)))
        self.assertIsNone(result)
        self.assertEqual(err, detail)

    def test_network_failure_keeps_the_internet_hint_and_logs_the_cause(self):
        err = urllib.error.URLError("proxy dead")
        result, reason = self._activate(mock.Mock(side_effect=err))
        self.assertIsNone(result)
        self.assertEqual(reason, licensing.REASON_NEED_INTERNET)
        log_text = self.log_path.read_text(encoding="utf-8")
        self.assertIn("URLError", log_text)
        self.assertNotIn(KEY[:12], log_text, "keys are never logged")

    def test_non_json_reply_is_a_server_error(self):
        result, reason = self._activate(lambda req, timeout: _Resp(b"<html>502 Bad Gateway</html>"))
        self.assertIsNone(result)
        self.assertEqual(reason, licensing.REASON_SERVER_ERROR)

    def test_empty_bound_key_is_reported(self):
        result, reason = self._activate(lambda req, timeout: _Resp({"license_key": ""}))
        self.assertIsNone(result)
        self.assertEqual(reason, "Сервер активации вернул пустой ответ")


class ApplyLicenseKeyTest(unittest.TestCase):
    def test_pasted_key_is_normalised_before_verification_and_saving(self):
        valid = licensing.LicenseCheckResult(valid=True, expiry="2030-01-01T00:00:00Z",
                                             features=15, reason="OK")
        pasted = "  " + KEY[:12] + "\r\n " + KEY[12:] + "\n"
        with mock.patch.object(licensing, "ensure_machine_id", return_value="mid"), \
                mock.patch.object(licensing, "verify_license", return_value=valid) as verify, \
                mock.patch.object(licensing, "_save_license_key") as save, \
                mock.patch.object(licensing, "_evaluate", return_value=valid):
            result = licensing.apply_license_key(pasted)
        self.assertTrue(result.valid)
        self.assertEqual(verify.call_args_list[0].args[0], KEY)
        self.assertEqual(verify.call_args_list[1].args[0], KEY)
        save.assert_called_once_with(KEY, None)


class UnknownKeyValidationTest(unittest.TestCase):
    """A validly signed key that the server's DB lost must not turn Pro off."""

    def setUp(self):
        tmp = _boot.tmpdir("liclog2")
        patcher = mock.patch.object(licensing, "LICENSE_LOG_PATH", tmp / "pixie_license.log")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_from_the_server_db_is_not_a_revocation(self):
        answer = {"valid": False, "reason": "Ключ не найден в базе"}
        with mock.patch.object(licensing, "_online_validate", return_value=answer):
            self.assertEqual(licensing._check_revocation_detail(KEY), (False, ""))

    def test_real_revocations_are_reported(self):
        for reason in ("Ключ отозван", "Лицензия перенесена на другое устройство", "Срок действия истёк"):
            answer = {"valid": False, "reason": reason}
            with mock.patch.object(licensing, "_online_validate", return_value=answer):
                self.assertEqual(licensing._check_revocation_detail(KEY), (True, reason))

    def test_network_error_stays_fail_open(self):
        with mock.patch.object(licensing, "_online_validate", return_value=None):
            self.assertIsNone(licensing._check_revocation_detail(KEY))

    def test_refreshed_key_from_a_valid_answer_is_stashed(self):
        answer = {"valid": True, "license_key": "bmV3.a2V5"}
        with mock.patch.object(licensing, "_online_validate", return_value=answer):
            self.assertEqual(licensing._check_revocation_detail("b2xk.a2V5"), (False, ""))
        self.assertEqual(licensing._PENDING_REFRESH.pop("b2xk.a2V5", ""), "bmV3.a2V5")


class ReasonLocalizationTest(unittest.TestCase):
    def test_new_reasons_exist_in_all_languages(self):
        for lang in LANGS:
            for key in ("reason_key_not_found", "reason_server_error"):
                text = loc._(key, lang)
                self.assertNotEqual(text, key, f"{lang}: {key} is missing")
                self.assertTrue(str(text).strip(), f"{lang}: {key} is empty")

    def test_translate_reason_maps_activation_messages(self):
        for lang in LANGS:
            self.assertEqual(loc.translate_reason(licensing.REASON_KEY_NOT_FOUND, lang),
                             loc._("reason_key_not_found", lang))
            self.assertEqual(loc.translate_reason(licensing.REASON_SERVER_ERROR, lang),
                             loc._("reason_server_error", lang))
            self.assertEqual(loc.translate_reason(licensing.REASON_NEED_INTERNET, lang),
                             loc._("reason_need_internet", lang))


if __name__ == "__main__":
    unittest.main()
