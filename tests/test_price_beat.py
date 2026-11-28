"""Price Beat mapping, gating, and coupon assignment."""

from __future__ import annotations

import json
import os
import unittest
from decimal import Decimal

import price_beat
from price_beat import (
    DEMO_AFFIRM_URL,
    DEMO_BEAT_URL,
    DEMO_HOLD_URL,
    DecisionStore,
    build_coupon_request,
    build_price_beat_request,
    demo_price_beat,
    interpret_coupon,
    interpret_price_beat,
    issue_coupon,
    load_settings,
    register_price_beat_tools,
    run_check,
)


def _live(**overrides: str) -> price_beat.PriceBeatSettings:
    env = {
        "ENABLE_PRICE_BEAT": "1",
        "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example",
        "PRICE_BEAT_RETAILER": "retailer-a",
    }
    env.update(overrides)
    return load_settings(env)


class _Resp:
    def __init__(self, status: int, body):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)


class _MCP:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self, name: str):
        def decorate(fn):
            self.tools[name] = fn
            return fn

        return decorate


class MappingTests(unittest.TestCase):
    def test_documented_sample_is_a_beat(self) -> None:
        result = interpret_price_beat(
            http_status=200,
            body={"price": 1795, "bestPrice": 1616, "discountedPrice": 1615},
            product_url="https://shop.example/p/drill",
            retailer="retailer-a",
            sku="DRILL",
        )
        self.assertEqual(result.decision, "beat")
        self.assertEqual(Decimal(result.retailer_price), Decimal("1795"))
        self.assertEqual(Decimal(result.competitor_best_price), Decimal("1616"))
        self.assertEqual(Decimal(result.offered_price), Decimal("1615"))
        self.assertEqual(Decimal(result.discount_amount), Decimal("180"))
        self.assertEqual(result.sku, "DRILL")
        self.assertEqual(result.retailer, "retailer-a")
        self.assertEqual(result.product_url, "https://shop.example/p/drill")
        self.assertTrue(result.code_eligible)
        self.assertFalse(result.agent_redeems)
        self.assertEqual(result.merchant_of_record, "retailer")
        self.assertIn("acp.discounts.codes", result.submit_via)
        self.assertIn("ucp.discounts.codes", result.submit_via)
        self.assertIsNotNone(result.checked_at)

    def test_match_and_affirm(self) -> None:
        match = interpret_price_beat(
            http_status=200,
            body={"price": 100, "bestPrice": 90, "discountedPrice": 90, "currencyCode": "AUD"},
            product_url="https://shop.example/p/match",
            retailer="retailer-a",
        )
        self.assertEqual(match.decision, "match")
        self.assertEqual(Decimal(match.discount_amount), Decimal("10"))
        self.assertEqual(match.currency, "AUD")
        self.assertFalse(match.code_eligible)

        affirm = interpret_price_beat(
            http_status=200,
            body={"price": "26.00", "bestPrice": "29.99", "discountedPrice": "26.00"},
            product_url="https://shop.example/p/affirm",
            retailer="retailer-a",
        )
        self.assertEqual(affirm.decision, "affirm")
        self.assertEqual(Decimal(affirm.discount_amount), Decimal("0"))
        self.assertFalse(affirm.code_eligible)
        self.assertEqual(affirm.submit_via, [])

    def test_hold_on_mismatch_partial_zero_and_missing(self) -> None:
        mismatch = interpret_price_beat(
            http_status=200,
            body={"price": 1795, "bestPrice": 1616, "discountedPrice": 1615},
            product_url="https://shop.example/p/drill",
            retailer="retailer-a",
            current_price=1794,
        )
        self.assertEqual(mismatch.decision, "hold")
        self.assertIsNone(mismatch.offered_price)
        self.assertIsNone(mismatch.discount_amount)
        self.assertFalse(mismatch.code_eligible)

        partial = interpret_price_beat(
            http_status=200,
            body={"price": 100, "bestPrice": 80, "discountedPrice": 90},
            product_url="https://shop.example/p/partial",
            retailer="retailer-a",
        )
        self.assertEqual(partial.decision, "hold")
        self.assertIsNone(partial.offered_price)

        zero = interpret_price_beat(
            http_status=200,
            body={"price": 100, "bestPrice": 80, "discountedPrice": 0},
            product_url="https://shop.example/p/zero",
            retailer="retailer-a",
        )
        self.assertEqual(zero.decision, "hold")
        self.assertIsNone(zero.offered_price)
        self.assertIsNone(zero.discount_amount)

        missing = interpret_price_beat(
            http_status=200,
            body={"price": 100, "discountedPrice": 90},
            product_url="https://shop.example/p/missing",
            retailer="retailer-a",
        )
        self.assertEqual(missing.decision, "hold")
        self.assertIsNone(missing.discount_amount)

    def test_http_200_error_body_is_not_an_offer(self) -> None:
        bodies = [
            {"status": 422, "title": "ineligible", "price": 100, "bestPrice": 80, "discountedPrice": 79},
            {"status": "error", "message": "unverified", "price": 100, "bestPrice": 80, "discountedPrice": 79},
            {"errors": ["not found"], "price": 10, "bestPrice": 9, "discountedPrice": 8},
            {"success": False, "price": 10, "bestPrice": 9, "discountedPrice": 8},
            {"code": 1, "payload": "DO-NOT-USE", "price": 10, "bestPrice": 9, "discountedPrice": 8},
            {"verified": False, "price": 89, "bestPrice": 80, "discountedPrice": 79},
            {"eligible": False, "price": 50, "bestPrice": 40, "discountedPrice": 39},
        ]
        for body in bodies:
            result = interpret_price_beat(
                http_status=200,
                body=body,
                product_url="https://shop.example/p/err",
                retailer="retailer-a",
            )
            self.assertEqual(result.decision, "hold", body)
            self.assertNotEqual(result.decision, "affirm")
            self.assertIsNone(result.offered_price, body)
            self.assertIsNone(result.discount_amount, body)
            self.assertFalse(result.code_eligible, body)
            self.assertNotIn("DO-NOT-USE", result.rationale)

    def test_non_200_and_non_json_hold(self) -> None:
        http = interpret_price_beat(
            http_status=503,
            body={"price": 10, "bestPrice": 8, "discountedPrice": 7},
            product_url="https://shop.example/p/down",
            retailer="retailer-a",
        )
        self.assertEqual(http.decision, "hold")
        self.assertIsNone(http.offered_price)
        empty = interpret_price_beat(
            http_status=200,
            body=None,
            product_url="https://shop.example/p/down",
            retailer="retailer-a",
        )
        self.assertEqual(empty.decision, "hold")

    def test_expires_at_passes_through(self) -> None:
        result = interpret_price_beat(
            http_status=200,
            body={
                "price": 1795,
                "bestPrice": 1616,
                "discountedPrice": 1615,
                "expiresAt": "2026-12-01T00:00:00Z",
            },
            product_url="https://shop.example/p/drill",
            retailer="retailer-a",
        )
        self.assertEqual(result.expires_at, "2026-12-01T00:00:00Z")

    def test_affirm_only_never_returns_beat_or_match(self) -> None:
        beat = interpret_price_beat(
            http_status=200,
            body={"price": 1795, "bestPrice": 1616, "discountedPrice": 1615},
            product_url="https://shop.example/p/drill",
            retailer="retailer-a",
            mode="affirm_only",
        )
        matched = interpret_price_beat(
            http_status=200,
            body={"price": 100, "bestPrice": 90, "discountedPrice": 90},
            product_url="https://shop.example/p/match",
            retailer="retailer-a",
            mode="affirm_only",
        )
        affirm = interpret_price_beat(
            http_status=200,
            body={"price": 26, "bestPrice": 30, "discountedPrice": 26},
            product_url="https://shop.example/p/affirm",
            retailer="retailer-a",
            mode="affirm_only",
        )
        for result in (beat, matched):
            self.assertEqual(result.decision, "hold")
            self.assertNotIn(result.decision, {"beat", "match"})
            self.assertIsNone(result.offered_price)
            self.assertIsNone(result.discount_amount)
            self.assertFalse(result.code_eligible)
            self.assertIn("affirm_only", result.rationale)
        self.assertEqual(affirm.decision, "affirm")


class GatingTests(unittest.TestCase):
    def test_flag_off_does_not_register(self) -> None:
        settings = load_settings(
            {
                "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example",
                "PRICE_BEAT_RETAILER": "retailer-a",
            }
        )
        self.assertFalse(settings.enabled)
        self.assertFalse(settings.check_enabled())
        mcp = _MCP()
        names = register_price_beat_tools(mcp, settings)
        self.assertEqual(names, [])
        self.assertNotIn("check_price_beat", mcp.tools)
        self.assertNotIn("issue_price_beat_coupon", mcp.tools)

    def test_missing_creds_does_not_register_and_does_not_use_search_env(self) -> None:
        previous = {key: os.environ.get(key) for key in ("CLIENT_ID", "CLIENT_SECRET", "CLIENT_SHORTCODE")}
        os.environ["CLIENT_ID"] = "search-id"
        os.environ["CLIENT_SECRET"] = "search-secret"
        os.environ["CLIENT_SHORTCODE"] = "search-short"
        try:
            settings = load_settings({"ENABLE_PRICE_BEAT": "1", "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example"})
            self.assertIsNone(settings.retailer)
            self.assertIn("PRICE_BEAT_RETAILER", settings.live_block_reason() or "")
            mcp = _MCP()
            self.assertEqual(register_price_beat_tools(mcp, settings), [])
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_coupon_flag_defaults_off(self) -> None:
        settings = _live()
        self.assertFalse(settings.coupons)
        mcp = _MCP()
        names = register_price_beat_tools(mcp, settings)
        self.assertEqual(names, ["check_price_beat"])
        self.assertNotIn("issue_price_beat_coupon", mcp.tools)

    def test_headers_are_not_search_credentials(self) -> None:
        settings = _live(
            PRICE_BEAT_AUTH="headers",
            PRICE_BEAT_CLIENT_ID="pb-id",
            PRICE_BEAT_CLIENT_SECRET="pb-secret",
        )
        os.environ["CLIENT_SECRET"] = "search-secret"
        url, params, headers = build_price_beat_request(settings, "https://shop.example/p/1")
        blob = json.dumps({"url": url, "params": params, "headers": headers})
        self.assertNotIn("search-secret", blob)
        self.assertNotIn("CLIENT_SHORTCODE", blob)
        self.assertEqual(params["retailer"], "retailer-a")
        self.assertEqual(headers["x-client-id"], "pb-id")
        self.assertEqual(headers["x-client-secret"], "pb-secret")
        self.assertNotIn("Authorization", headers)
        self.assertTrue(url.endswith("/price-beat"))

    def test_public_auth_sends_no_credential_headers(self) -> None:
        settings = _live(PRICE_BEAT_CLIENT_ID="pb-id", PRICE_BEAT_CLIENT_SECRET="pb-secret")
        _url, _params, headers = build_price_beat_request(settings, "https://shop.example/p/1")
        self.assertEqual(headers, {"Accept": "application/json"})


class CouponTests(unittest.TestCase):
    def _beat(self) -> price_beat.PriceBeatCheck:
        return interpret_price_beat(
            http_status=200,
            body={
                "price": 1795,
                "bestPrice": 1616,
                "discountedPrice": 1615,
                "currency": "AUD",
                "sku": "DRILL",
            },
            product_url="https://shop.example/p/drill",
            retailer="retailer-a",
        )

    def test_success_payload_is_the_code_and_status_zero_is_not(self) -> None:
        beat = self._beat()
        issued = interpret_coupon(
            http_status=200,
            body={"code": 0, "payload": "PB-RETAILER-CODE", "type": 1},
            beat=beat,
        )
        self.assertTrue(issued.issued)
        self.assertEqual(issued.code, "PB-RETAILER-CODE")
        self.assertEqual(issued.api_status, 0)
        self.assertEqual(issued.api_type, 1)
        self.assertEqual(Decimal(issued.amount), Decimal("180"))
        self.assertEqual(issued.binding.product_url, beat.product_url)
        self.assertEqual(issued.binding.sku, "DRILL")
        self.assertEqual(issued.binding.retailer, "retailer-a")
        self.assertEqual(issued.binding.amount, issued.amount)
        self.assertFalse(issued.agent_redeems)
        self.assertEqual(issued.merchant_of_record, "retailer")
        self.assertIn("ucp.discounts.codes", issued.submit_via)

    def test_nonzero_status_does_not_leak_payload(self) -> None:
        refused = interpret_coupon(
            http_status=200,
            body={"code": 2, "payload": "SHOULD-NOT-LEAK", "type": 1},
            beat=self._beat(),
        )
        self.assertFalse(refused.issued)
        self.assertIsNone(refused.code)
        self.assertIsNone(refused.amount)
        self.assertNotIn("SHOULD-NOT-LEAK", refused.rationale)

    def test_assignment_requires_fresh_beat_and_calls_documented_query(self) -> None:
        settings = _live(PRICE_BEAT_ENABLE_COUPONS="1")
        store = DecisionStore()
        calls = []

        def http_get(url, params, headers, timeout):
            calls.append((url, params, headers, timeout))
            return _Resp(200, {"code": 0, "payload": "FROM-PA", "type": 1})

        early = issue_coupon(settings, store, "https://shop.example/p/drill", "customer-1", http_get=http_get)
        self.assertFalse(early.issued)
        self.assertIsNone(early.code)
        self.assertEqual(calls, [])

        beat = run_check(
            settings,
            store,
            "https://shop.example/p/drill",
            sku="DRILL",
            http_get=lambda url, params, headers, timeout: _Resp(
                200, {"price": 1795, "bestPrice": 1616, "discountedPrice": 1615, "sku": "DRILL", "currency": "AUD"}
            ),
        )
        self.assertEqual(beat.decision, "beat")
        issued = issue_coupon(
            settings,
            store,
            "https://shop.example/p/drill",
            "customer-1",
            http_get=http_get,
            now=beat and __import__("time").time(),
        )
        self.assertTrue(issued.issued)
        self.assertEqual(issued.code, "FROM-PA")
        self.assertEqual(len(calls), 1)
        url, params, headers, _timeout = calls[0]
        self.assertTrue(url.endswith("/b2b/coupon"))
        self.assertEqual(params["d"], "180")
        self.assertEqual(params["client"], "retailer-a")
        self.assertEqual(params["c"], "customer-1")
        self.assertNotIn("search-secret", json.dumps(headers))
        endpoint, built, _headers = build_coupon_request(settings, Decimal("180"), "customer-1")
        self.assertEqual(endpoint, url)
        self.assertEqual(built["client"], "retailer-a")

    def test_sku_mismatch_and_expired_beat_do_not_call(self) -> None:
        settings = _live(PRICE_BEAT_ENABLE_COUPONS="1")
        store = DecisionStore()
        run_check(
            settings,
            store,
            "https://shop.example/p/drill",
            sku="DRILL",
            http_get=lambda url, params, headers, timeout: _Resp(
                200, {"price": 1795, "bestPrice": 1616, "discountedPrice": 1615, "sku": "DRILL"}
            ),
        )
        calls = []

        def http_get(url, params, headers, timeout):
            calls.append(url)
            return _Resp(200, {"code": 0, "payload": "NO", "type": 1})

        mismatch = issue_coupon(settings, store, "https://shop.example/p/drill", "customer-1", sku="OTHER", http_get=http_get)
        self.assertFalse(mismatch.issued)
        self.assertIsNone(mismatch.code)
        stale = issue_coupon(
            settings,
            store,
            "https://shop.example/p/drill",
            "customer-1",
            http_get=http_get,
            now=10**12,
        )
        self.assertFalse(stale.issued)
        self.assertEqual(calls, [])


class DemoTests(unittest.TestCase):
    def test_three_canned_skus_do_not_use_the_network(self) -> None:
        def explode(*_args, **_kwargs):
            raise AssertionError("demo mode called the network")

        settings = load_settings({"ATS_MCP_DEMO": "1"})
        store = DecisionStore()
        beat = run_check(settings, store, DEMO_BEAT_URL, http_get=explode)
        affirm = run_check(settings, store, DEMO_AFFIRM_URL, http_get=explode)
        hold = run_check(settings, store, DEMO_HOLD_URL, http_get=explode)
        unknown = demo_price_beat("https://demo.example/products/unknown")
        self.assertEqual(beat.decision, "beat")
        self.assertEqual(affirm.decision, "affirm")
        self.assertEqual(hold.decision, "hold")
        self.assertEqual(unknown.decision, "hold")
        for result in (beat, affirm, hold, unknown):
            self.assertTrue(result.simulation)
            self.assertIn("SIMULATION", result.notice or result.rationale)
            self.assertFalse(result.agent_redeems)
        self.assertFalse(beat.code_eligible)
        self.assertEqual(Decimal(beat.discount_amount), Decimal("7.10"))
        self.assertEqual(beat.retailer, "demo")
        self.assertEqual(beat.sku, "DEMO-BEAT")
        self.assertIsNone(hold.offered_price)
        self.assertEqual(Decimal(hold.retailer_price), Decimal("89"))
        mismatch = demo_price_beat(DEMO_BEAT_URL, current_price=1)
        self.assertEqual(mismatch.decision, "hold")
        self.assertIsNone(mismatch.offered_price)
        self.assertIsNone(mismatch.discount_amount)
        coupon = issue_coupon(settings, store, DEMO_BEAT_URL, "customer-1", http_get=explode)
        self.assertFalse(coupon.issued)
        self.assertIsNone(coupon.code)
        self.assertTrue(coupon.simulation)

    def test_demo_registers_check_but_not_coupon_by_default(self) -> None:
        settings = load_settings({"ATS_MCP_DEMO": "1", "PRICE_BEAT_ENABLE_COUPONS": "0"})
        mcp = _MCP()
        names = register_price_beat_tools(mcp, settings)
        self.assertEqual(names, ["check_price_beat"])


if __name__ == "__main__":
    unittest.main()
