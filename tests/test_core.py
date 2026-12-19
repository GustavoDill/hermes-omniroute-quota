"""Offline tests: payload shapes copied from OmniRoute source (apiKeySelfServiceAccounts.ts,
internalUsageCommand.ts, apiKeySelfServiceLimits.ts). Run: python -m unittest discover tests"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import omniroute_quota_core as core  # noqa: E402

STATUS = {
    "apiKey": {"id": "k1", "name": "hermes"},
    "usage": {"cost": {"usedUsd": 1.5, "limitUsd": None}, "daily": {"costUsd": 0.1, "requests": 3},
              "weekly": {"costUsd": 1.0, "requests": 9}, "tokens": {"totalTokens": 1234}},
    "limits": [{"id": "l1", "metric": "usd", "window": "daily", "scope": {"type": "global", "value": None},
                "limit": 5, "used": 4.8, "remaining": 0.2, "utilization": 0.96, "exceeded": False,
                "resetAt": "2099-01-01T00:00:00Z"}],
    "accountQuotas": [
        {"provider": "claude", "connectionId": "c1", "label": "wo***@x.com", "shared": True, "plan": "Max",
         "quotas": {"session (5h)": {"usedPercentage": 93, "remainingPercentage": 7, "resetAt": "2099-01-01T00:00:00Z"},
                    "weekly (7d)": {"usedPercentage": 40, "remainingPercentage": 60, "resetAt": None}},
         "fetchedAt": "2026-12-19T00:00:00Z"},
        {"provider": "codex", "connectionId": "c2", "label": "Codex", "shared": True,
         "quotas": {"weekly": {"usedPercentage": 20, "remainingPercentage": 80, "resetAt": None}}},
        {"provider": "openrouter", "connectionId": "c3", "label": "OR", "shared": True,
         "available": False, "reason": "not_supported", "fetchedAt": None},
    ],
}

OM_USAGE = {"allowed": True, "personal": None, "providers": [
    {"connectionId": "c9", "provider": "github", "plan": "pro",
     "quotas": {"premium": {"used": 270, "total": 300, "resetAt": "2099-01-01T00:00:00Z", "unlimited": False},
                "chat": {"used": 0, "total": 0, "unlimited": True}}}]}


def fake_get(routes):
    def _get(base, path, token, timeout=core.TIMEOUT):
        for prefix, resp in routes.items():
            if path.startswith(prefix):
                return resp
        return 404, {}
    return _get


class T(unittest.TestCase):
    def setUp(self):
        core._route_cache.clear()
        self.p = [mock.patch.object(core, "key_candidates", return_value=[("sk-test", "TEST")]),
                  mock.patch.object(core, "candidates", return_value=[{"base_url": "http://x", "key_env": "TEST", "inline_key": False, "source": "t"}]),
                  mock.patch.object(core, "_config", return_value={"plugins": {"entries": {"omniroute-quota": {"settings": {"base_url": "http://x"}}}}}),
                  mock.patch.object(core, "_mgmt_key", return_value=None),
                  mock.patch.object(core, "settings", return_value={"base_url": "http://x", "warn_percent": 10, "auto_warn": True, "verify_tls": True, "timeout": 1, "key_env": None})]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_account_quotas(self):
        with mock.patch.object(core, "_get", fake_get({"/v1/me/status": (200, STATUS)})):
            s = core.fetch()
        self.assertEqual(s["source"], "me/status")
        self.assertEqual(s["providers"][0]["provider"], "claude")  # lowest first
        self.assertEqual(s["providers"][0]["windows"][0]["remaining_pct"], 7)
        self.assertEqual(s["providers"][-1]["reason"], "not_supported")
        low = core.low_windows(s)
        self.assertEqual([x["provider"] for x in low], ["api-key limit", "claude"])
        self.assertIn("claude (wo***@x.com) — session (5h): 7% left", core.warning_lines(s)[1])
        self.assertNotIn("sk-test", str(s))

    def test_om_usage_fallback(self):
        st = {k: v for k, v in STATUS.items() if k != "accountQuotas"}
        with mock.patch.object(core, "_get", fake_get({"/v1/me/status": (200, st),
                                                       "/api/usage/om-usage": (200, OM_USAGE)})):
            s = core.fetch()
        self.assertEqual(s["source"], "om-usage")
        w = s["providers"][0]["windows"]
        self.assertEqual(len(w), 1)  # unlimited window dropped
        self.assertEqual(w[0]["remaining_pct"], 10)

    def test_hidden_scope_reports_problem(self):
        st = {k: v for k, v in STATUS.items() if k != "accountQuotas"}
        with mock.patch.object(core, "_get", fake_get({"/v1/me/status": (200, st),
                                                       "/api/usage/om-usage": (403, {"allowed": False})})):
            s = core.fetch()
        self.assertIsNone(s["source"])
        self.assertTrue(any("self:account-quota" in p for p in s["problems"]))

    def test_unreachable(self):
        with mock.patch.object(core, "_get", return_value=(0, {"error": "URLError"})):
            s = core.fetch()
        self.assertTrue(any("unreachable" in p for p in s["problems"]))

    def test_garbage(self):
        with mock.patch.object(core, "_get", fake_get({"/v1/me/status": (200, {"accountQuotas": [1, None, {"quotas": "x"}]})})):
            s = core.fetch()
        self.assertEqual(len(s["providers"]), 1)


class Detect(unittest.TestCase):
    """candidates()/key_candidates() against the config shapes Hermes instances actually use."""

    def env(self, d):
        return mock.patch.multiple(core, _dotenv=mock.Mock(return_value=d),
                                   _secret=mock.Mock(side_effect=lambda n: d.get(n)))

    def test_named_provider_with_key_env(self):
        cfg = {"providers": {"omniroute-20128": {"name": "Omniroute:20128", "base_url": "http://omniroute:20128/v1",
                                                 "key_env": "HERMES_CUSTOM_OMNIROUTE_20128_X_API_KEY"}},
               "model": {"provider": "custom:omniroute:20128", "base_url": "http://omniroute:20128/v1"}}
        with self.env({"HERMES_CUSTOM_OMNIROUTE_20128_X_API_KEY": "k1"}):
            c = core.candidates(cfg)
            self.assertEqual(c[0]["base_url"], "http://omniroute:20128")
            self.assertEqual(core.key_candidates(cfg)[0], ("k1", "HERMES_CUSTOM_OMNIROUTE_20128_X_API_KEY"))

    def test_custom_provider_other_host_proxy_prefix_and_ref(self):
        cfg = {"custom_providers": [{"name": "OmniRoute", "base_url": "https://llm.example.com/omni/v1",
                                     "api_key": "${MY_ROUTER_KEY}"}]}
        with self.env({"MY_ROUTER_KEY": "k2"}):
            c = core.candidates(cfg)
            self.assertEqual(c[0]["base_url"], "https://llm.example.com/omni")
            self.assertEqual(core.key_candidates(cfg)[0], ("k2", "MY_ROUTER_KEY"))

    def test_inline_key_never_in_label(self):
        cfg = {"model": {"provider": "omniroute", "base_url": "http://10.0.0.5:20128/v1", "api_key": "sk-inline"}}
        with self.env({}):
            keys = core.key_candidates(cfg)
            self.assertEqual(keys[0][0], "sk-inline")
            self.assertNotIn("sk-inline", keys[0][1])
            self.assertNotIn("sk-inline", str(core.candidates(cfg)))

    def test_pinned_settings_win_and_unrelated_ignored(self):
        cfg = {"plugins": {"entries": {"omniroute-quota": {"settings": {"base_url": "http://router.lan:9000",
                                                                         "key_env": "PINNED"}}}},
               "providers": {"openrouter": {"base_url": "https://openrouter.ai/api/v1", "key_env": "OR_KEY"}}}
        with self.env({"PINNED": "kp", "OMNIROUTE_API_KEY": "ko", "OR_KEY": "x"}):
            c = core.candidates(cfg)
            self.assertEqual([x["base_url"] for x in c], ["http://router.lan:9000"])
            self.assertEqual([lbl for _, lbl in core.key_candidates(cfg)], ["PINNED", "OMNIROUTE_API_KEY"])

    def test_route_falls_through_dead_url_and_bad_key(self):
        cfg = {"providers": {"omni": {"base_url": "http://dead:20128/v1", "key_env": "A"}}}
        calls = []

        def g(base, path, token, timeout=None, verify=None):
            calls.append((base, token))
            if base == "http://dead:20128":
                return 0, {"error": "URLError"}
            if token == "good":
                return 200, {"apiKey": {"name": "n"}, "accountQuotas": []}
            return 401, {}
        with self.env({"A": "bad", "OMNIROUTE_API_KEY": "good"}), \
                mock.patch.object(core, "_config", return_value=cfg), mock.patch.object(core, "_get", g):
            base, key, label, probs = core._pick_route(core.settings())
        self.assertEqual((base, key, label, probs), ("http://omniroute:20128", "good", "OMNIROUTE_API_KEY", []))


if __name__ == "__main__":
    unittest.main()
