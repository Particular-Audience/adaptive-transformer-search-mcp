"""Price Beat offer relay and preloaded coupon retrieval.

Fixtures copied from the public docs are marked DOC_SAMPLE.
Other bodies are SYNTHETIC and are not claimed to be live responses.
"""

from __future__ import annotations

import json
import os
import unittest
from decimal import Decimal

from price_beat import (
    DEMO_BEAT_URL,
    DEMO_CAPPED_URL,
    DEMO_NO_OFFER_URL,
    DEMO_SELF_URL,
    demo_search_products,
    resolve_demo_currency,
    OfferRelay,
    build_coupon_request,
    build_price_beat_request,
    interpret_coupon,
    interpret_price_beat,
    issue_coupon,
    load_settings,
    register_price_beat_tools,
    run_check,
)

# Public price-beat sample: https://docs.particularaudience.com/Price%20Beat/API/price-beat
DOC_PRICE_BEAT = {"price": 1795, "bestPrice": 1616, "discountedPrice": 1615}
# Public coupon sample: https://docs.particularaudience.com/Price%20Beat/API/coupon
DOC_COUPON = {"code": 0, "payload": "COUPON_CODE", "type": 1}


def _live(**overrides: str):
    env = {
        "ENABLE_PRICE_BEAT": "1",
        "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example",
        "PRICE_BEAT_RETAILER": "retailer-a",
        "PRICE_BEAT_AUTH": "headers",
        "PRICE_BEAT_CLIENT_ID": "pb-id",
        "PRICE_BEAT_CLIENT_SECRET": "pb-secret",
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


def _offer(body, **kwargs):
    defaults = {"product_url": "https://shop.example/p/1", "retailer": "retailer-a"}
    defaults.update(kwargs)
    return interpret_price_beat(http_status=200, body=body, **defaults)


class OfferRelayTests(unittest.TestCase):
    def test_doc_sample_is_an_approved_offer_not_a_classifier_label(self) -> None:
        result = _offer(DOC_PRICE_BEAT, sku=None)
        self.assertEqual(result.offer_state, "approved")
        self.assertFalse(hasattr(result, "decision") and getattr(result, "decision", None))
        self.assertEqual(Decimal(result.price), Decimal("1795"))
        self.assertEqual(Decimal(result.discountedPrice), Decimal("1615"))
        self.assertEqual(Decimal(result.discount_amount), Decimal("180"))
        self.assertEqual(Decimal(result.bestPrice), Decimal("1616"))
        self.assertIsNone(result.currency)
        self.assertEqual(result.amount_units, "unconfirmed_api_units")
        self.assertEqual(result.scope, "product_url")
        self.assertTrue(result.coupon_eligible)
        self.assertEqual(result.application_state, "not_applied")
        self.assertEqual(result.submission_state, "not_submitted")
        self.assertFalse(result.agent_redeems)

    def test_capped_self_discount_and_missing_competitor_stay_approved(self) -> None:
        # SYNTHETIC. A cap that does not beat the competitor is still an offer.
        capped = _offer({"price": 100, "bestPrice": 80, "discountedPrice": 90})
        self.assertEqual(capped.offer_state, "approved")
        self.assertEqual(Decimal(capped.discount_amount), Decimal("10"))
        self.assertTrue(capped.coupon_eligible)

        # SYNTHETIC. Already cheaper than the competitor, with a further self-discount.
        self_discount = _offer({"price": 26, "bestPrice": "29.99", "discountedPrice": 24})
        self.assertEqual(self_discount.offer_state, "approved")
        self.assertEqual(Decimal(self_discount.discount_amount), Decimal("2"))

        # SYNTHETIC. No competitor price at all.
        no_competitor = _offer({"price": 50, "discountedPrice": 45, "currencyCode": "AUD"})
        self.assertEqual(no_competitor.offer_state, "approved")
        self.assertIsNone(no_competitor.bestPrice)
        self.assertEqual(no_competitor.currency, "AUD")
        self.assertTrue(no_competitor.coupon_eligible)

    def test_explicit_no_offer_and_invalid_amounts_assign_nothing(self) -> None:
        cases = [
            {"status": 422, "price": 100, "bestPrice": 80, "discountedPrice": 79},
            {"status": "error", "price": 100, "bestPrice": 80, "discountedPrice": 79},
            {"errors": ["not found"], "price": 10, "bestPrice": 9, "discountedPrice": 8},
            {"success": False, "price": 10, "bestPrice": 9, "discountedPrice": 8},
            {"code": 1, "payload": "DO-NOT-USE", "price": 10, "bestPrice": 9, "discountedPrice": 8},
            {"verified": False, "price": 89, "bestPrice": 80, "discountedPrice": 79},
            {"eligible": False, "price": 50, "bestPrice": 40, "discountedPrice": 39},
            {"price": 100, "bestPrice": 80},
            {"price": 100, "bestPrice": 90, "discountedPrice": 100},
            {"price": 100, "bestPrice": 80, "discountedPrice": 0},
            {"price": 100, "bestPrice": 80, "discountedPrice": -1},
        ]
        for body in cases:
            result = _offer(body)
            self.assertEqual(result.offer_state, "no_offer", body)
            self.assertIsNone(result.discount_amount, body)
            self.assertFalse(result.coupon_eligible, body)
            self.assertNotEqual(result.discount_amount, "101")
            self.assertNotIn("DO-NOT-USE", result.rationale)

        negative = _offer({"price": 100, "bestPrice": 80, "discountedPrice": -1})
        self.assertIsNone(negative.discountedPrice)
        self.assertIn("negative", negative.rationale)

    def test_non_200_is_no_offer(self) -> None:
        result = interpret_price_beat(
            http_status=503,
            body=DOC_PRICE_BEAT,
            product_url="https://shop.example/p/1",
            retailer="retailer-a",
        )
        self.assertEqual(result.offer_state, "no_offer")
        self.assertIsNone(result.discount_amount)

    def test_feed_mismatch_and_bad_expiry_are_no_offer(self) -> None:
        mismatch = _offer(DOC_PRICE_BEAT, current_price=1794)
        self.assertEqual(mismatch.offer_state, "no_offer")
        self.assertFalse(mismatch.coupon_eligible)
        expiry = _offer({**DOC_PRICE_BEAT, "expiresAt": "next tuesday"})
        self.assertEqual(expiry.offer_state, "no_offer")
        self.assertIn("expiry", expiry.rationale)
        valid = _offer({**DOC_PRICE_BEAT, "expiresAt": "2026-12-01T00:00:00Z"})
        self.assertEqual(valid.offer_state, "approved")
        self.assertEqual(valid.expires_at, "2026-12-01T00:00:00Z")

    def test_caller_sku_does_not_override_backend_sku(self) -> None:
        same = _offer({**DOC_PRICE_BEAT, "sku": "DRILL"}, sku="DRILL")
        self.assertEqual(same.offer_state, "approved")
        self.assertEqual(same.sku, "DRILL")
        conflict = _offer({**DOC_PRICE_BEAT, "sku": "DRILL"}, sku="OTHER")
        self.assertEqual(conflict.offer_state, "no_offer")
        self.assertEqual(conflict.sku, "DRILL")
        self.assertFalse(conflict.coupon_eligible)
        self.assertIn("conflicts", conflict.rationale)
        # SYNTHETIC. Backend omitted sku, so the caller value is not written as the approved sku.
        missing = _offer(DOC_PRICE_BEAT, sku="CALLER")
        self.assertEqual(missing.offer_state, "approved")
        self.assertIsNone(missing.sku)
        self.assertEqual(missing.requested_sku, "CALLER")

    def test_affirm_only_suppresses_capped_and_self_discounts(self) -> None:
        capped = _offer(
            {"price": 100, "bestPrice": 80, "discountedPrice": 90},
            mode="affirm_only",
        )
        self_discount = _offer(
            {"price": 50, "discountedPrice": 45},
            mode="affirm_only",
        )
        for result in (capped, self_discount):
            self.assertEqual(result.offer_state, "no_offer")
            self.assertIsNone(result.discount_amount)
            self.assertFalse(result.coupon_eligible)
            self.assertIn("affirm_only", result.rationale)


class CouponContractTests(unittest.TestCase):
    def _approved(self, body=None, **kwargs):
        return _offer(body or DOC_PRICE_BEAT, **kwargs)

    def test_doc_coupon_payload_is_the_code_and_is_not_applied(self) -> None:
        offer = self._approved()
        issued = interpret_coupon(http_status=200, body=DOC_COUPON, offer=offer)
        self.assertTrue(issued.issued)
        self.assertEqual(issued.payload, "COUPON_CODE")
        self.assertEqual(issued.code, 0)
        self.assertEqual(issued.type, 1)
        self.assertEqual(Decimal(issued.amount), Decimal("180"))
        self.assertEqual(issued.binding.product_url, offer.product_url)
        self.assertEqual(issued.binding.retailer, "retailer-a")
        self.assertEqual(issued.binding.amount, "180")
        self.assertEqual(issued.submission_state, "submitted")
        self.assertEqual(issued.application_state, "not_applied")
        self.assertFalse(issued.agent_redeems)
        self.assertIn("discounts.applied", issued.rationale)

    def test_failed_coupon_body_does_not_leak_a_code(self) -> None:
        refused = interpret_coupon(
            http_status=200,
            body={"code": 2, "payload": "SHOULD-NOT-LEAK", "type": 1},
            offer=self._approved(),
        )
        self.assertFalse(refused.issued)
        self.assertIsNone(refused.payload)
        self.assertIsNone(refused.code)
        self.assertIsNone(refused.amount)
        self.assertEqual(refused.submission_state, "not_submitted")
        self.assertEqual(refused.application_state, "not_applied")
        self.assertNotIn("SHOULD-NOT-LEAK", refused.rationale)

    def test_capped_offer_retrieves_a_coupon_and_no_offer_does_not(self) -> None:
        settings = _live(PRICE_BEAT_ENABLE_COUPONS="1")
        relay = OfferRelay()
        calls = []

        def http_get(url, params, headers, timeout):
            calls.append((url, dict(params), dict(headers), timeout))
            if url.endswith("/price-beat"):
                return _Resp(200, {"price": 100, "bestPrice": 80, "discountedPrice": 90, "sku": "CAP"})
            return _Resp(200, {"code": 0, "payload": "PRELOADED-CAP", "type": 1})

        no_offer = run_check(
            settings,
            relay,
            "https://shop.example/p/none",
            http_get=lambda url, params, headers, timeout: _Resp(200, {"verified": False, "price": 89}),
        )
        self.assertEqual(no_offer.offer_state, "no_offer")
        refused = issue_coupon(
            settings, relay, "https://shop.example/p/none", "customer-1", http_get=http_get
        )
        self.assertFalse(refused.issued)
        self.assertIsNone(refused.code)

        approved = run_check(settings, relay, "https://shop.example/p/capped", http_get=http_get)
        self.assertEqual(approved.offer_state, "approved")
        self.assertEqual(Decimal(approved.discount_amount), Decimal("10"))
        issued = issue_coupon(
            settings, relay, "https://shop.example/p/capped", "customer-1", http_get=http_get
        )
        self.assertTrue(issued.issued)
        self.assertEqual(issued.payload, "PRELOADED-CAP")
        self.assertEqual(issued.code, 0)
        self.assertEqual(issued.application_state, "not_applied")
        coupon_calls = [call for call in calls if call[0].endswith("/b2b/coupon")]
        self.assertEqual(len(coupon_calls), 1)
        self.assertEqual(coupon_calls[0][1]["d"], "10")
        self.assertEqual(coupon_calls[0][1]["client"], "retailer-a")
        self.assertEqual(coupon_calls[0][1]["c"], "customer-1")
        self.assertEqual(coupon_calls[0][2]["x-client-id"], "pb-id")
        self.assertNotIn("search-secret", json.dumps(coupon_calls[0][2]))

        # Repeat retrieval calls the service again. Local idempotency is not invented.
        issue_coupon(settings, relay, "https://shop.example/p/capped", "customer-1", http_get=http_get)
        self.assertEqual(len([call for call in calls if call[0].endswith("/b2b/coupon")]), 2)

    def test_conflicting_sku_does_not_call_the_coupon_service(self) -> None:
        settings = _live(PRICE_BEAT_ENABLE_COUPONS="1")
        relay = OfferRelay()
        run_check(
            settings,
            relay,
            "https://shop.example/p/drill",
            http_get=lambda url, params, headers, timeout: _Resp(200, {**DOC_PRICE_BEAT, "sku": "DRILL"}),
        )
        calls = []

        def http_get(url, params, headers, timeout):
            calls.append(url)
            return _Resp(200, DOC_COUPON)

        refused = issue_coupon(
            settings,
            relay,
            "https://shop.example/p/drill",
            "customer-1",
            sku="OTHER",
            http_get=http_get,
        )
        self.assertFalse(refused.issued)
        self.assertIsNone(refused.code)
        self.assertEqual(calls, [])

    def test_documented_coupon_query_uses_the_offer_discount(self) -> None:
        settings = _live()
        endpoint, params, headers = build_coupon_request(settings, Decimal("180"), "customer-9")
        self.assertTrue(endpoint.endswith("/b2b/coupon"))
        self.assertEqual(params, {"d": "180", "client": "retailer-a", "c": "customer-9"})
        self.assertEqual(headers["x-client-id"], "pb-id")
        self.assertNotIn("search-secret", json.dumps(headers))


class GatingTests(unittest.TestCase):
    def test_flag_off_registers_nothing(self) -> None:
        settings = load_settings(
            {
                "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example",
                "PRICE_BEAT_RETAILER": "retailer-a",
            }
        )
        mcp = _MCP()
        self.assertEqual(register_price_beat_tools(mcp, settings), [])
        self.assertNotIn("check_price_beat", mcp.tools)
        self.assertNotIn("issue_price_beat_coupon", mcp.tools)

    def test_coupon_flag_defaults_off_and_documented_get_needs_no_auth_header(self) -> None:
        plain = _live()
        self.assertFalse(plain.coupons)
        mcp = _MCP()
        self.assertEqual(register_price_beat_tools(mcp, plain), ["check_price_beat"])

        # The published coupon example is a GET with no Authorization header.
        unauthenticated = load_settings(
            {
                "ENABLE_PRICE_BEAT": "1",
                "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example",
                "PRICE_BEAT_RETAILER": "retailer-a",
                "PRICE_BEAT_ENABLE_COUPONS": "1",
            }
        )
        mcp = _MCP()
        names = register_price_beat_tools(mcp, unauthenticated)
        self.assertEqual(names, ["check_price_beat", "issue_price_beat_coupon"])
        _url, _params, headers = build_price_beat_request(unauthenticated, "https://shop.example/p/1")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("x-client-id", headers)

    def test_search_credentials_are_not_price_beat_credentials(self) -> None:
        previous = {key: os.environ.get(key) for key in ("CLIENT_ID", "CLIENT_SECRET", "CLIENT_SHORTCODE")}
        os.environ["CLIENT_SECRET"] = "search-secret"
        os.environ["CLIENT_SHORTCODE"] = "search-short"
        try:
            settings = load_settings(
                {
                    "ENABLE_PRICE_BEAT": "1",
                    "PRICE_BEAT_API_ENDPOINT": "https://pricebeat.example/price-beat",
                    "PRICE_BEAT_RETAILER": "retailer-a",
                }
            )
            url, params, headers = build_price_beat_request(settings, "https://shop.example/p/1")
            blob = json.dumps({"url": url, "params": params, "headers": headers})
            self.assertNotIn("search-secret", blob)
            self.assertNotIn("search-short", blob)
            self.assertEqual(params["retailer"], "retailer-a")
            self.assertEqual(headers, {"Accept": "application/json"})
            self.assertTrue(url.endswith("/price-beat"))
            self.assertNotIn("/price-beat/price-beat", url)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class DemoTests(unittest.TestCase):
    def test_demo_catalogue_does_not_call_the_network(self) -> None:
        def explode(*_args, **_kwargs):
            raise AssertionError("demo mode called the network")

        settings = load_settings({"ATS_MCP_DEMO": "1"})
        relay = OfferRelay()
        below = run_check(settings, relay, DEMO_BEAT_URL, http_get=explode)
        capped = run_check(settings, relay, DEMO_CAPPED_URL, http_get=explode)
        none = run_check(settings, relay, DEMO_NO_OFFER_URL, http_get=explode)
        self.assertEqual(below.offer_state, "approved")
        self.assertEqual(Decimal(below.discount_amount), Decimal("7.1"))
        self.assertEqual(capped.offer_state, "approved")
        self.assertEqual(Decimal(capped.discount_amount), Decimal("10"))
        self.assertEqual(none.offer_state, "no_offer")
        self.assertFalse(none.coupon_eligible)
        for result in (below, capped, none):
            self.assertTrue(result.simulation)
            self.assertIn("SIMULATION", result.notice or "")
            self.assertEqual(result.application_state, "not_applied")
        self.assertEqual(below.currency, "USD")
        self.assertIn("Illustrative", below.currency_note or "")
        self.assertIn("metadata only", below.reason or "")
        coupon = issue_coupon(settings, relay, DEMO_CAPPED_URL, "customer-1", http_get=explode)
        self.assertTrue(coupon.issued)
        self.assertEqual(coupon.code, 0)
        self.assertEqual(coupon.payload, "DEMO-PB-CAP1")
        self.assertTrue(coupon.simulation)
        self.assertFalse(coupon.code_redeemable)
        self.assertEqual(coupon.validity_window, "30 minutes")
        self.assertIn("demo value", (coupon.validity_note or "").lower())
        self.assertIn("non-redeemable", coupon.rationale)
        self.assertEqual(coupon.application_state, "not_applied")
        self.assertFalse(coupon.agent_redeems)
        refused = issue_coupon(settings, relay, DEMO_NO_OFFER_URL, "customer-1", http_get=explode)
        self.assertFalse(refused.issued)
        self.assertIsNone(refused.payload)
        self.assertIn("Do not invent", refused.rationale)

    def test_self_discount_currency_and_locale_stay_illustrative(self) -> None:
        settings = load_settings({"ATS_MCP_DEMO": "1"})
        relay = OfferRelay()
        offered = run_check(settings, relay, DEMO_SELF_URL)
        self.assertEqual(offered.offer_state, "approved")
        self.assertEqual(offered.price, "100")
        self.assertEqual(offered.discountedPrice, "95")
        self.assertEqual(offered.discount_amount, "5")
        self.assertIsNone(offered.bestPrice)
        self.assertEqual(offered.currency, "USD")
        self.assertIn("self-discount", offered.reason or "")
        by_id = run_check(settings, relay, "DEMO-SELF", currency="gbp")
        self.assertEqual(by_id.product_url, DEMO_SELF_URL)
        self.assertEqual(by_id.currency, "GBP")
        self.assertEqual(by_id.price, "100")
        self.assertEqual(by_id.discountedPrice, "95")
        self.assertIn("Illustrative", by_id.currency_note or "")
        by_locale = run_check(settings, relay, DEMO_SELF_URL, locale="en-AU")
        self.assertEqual(by_locale.currency, "AUD")
        self.assertEqual(by_locale.discountedPrice, "95")
        self.assertEqual(resolve_demo_currency("usd1"), ("USD", resolve_demo_currency("usd1")[1]))
        self.assertIn("not an ISO 4217", resolve_demo_currency("usd1")[1])
        self.assertEqual(resolve_demo_currency(locale="fr_FR")[0], "EUR")
        products, code, note = demo_search_products()
        self.assertEqual(code, "USD")
        self.assertGreaterEqual(len(products), 4)
        ids = {item["id"] for item in products}
        self.assertEqual(ids, {"DEMO-SELF", "DEMO-BEAT", "DEMO-CAPPED", "DEMO-NO-OFFER"})
        for item in products:
            self.assertTrue(item["url"].startswith("https://example.com/"))
            self.assertEqual(item["currency"], "USD")
            self.assertEqual(item["sku"], item["id"])
            self.assertTrue(item["title"])
            self.assertIn("Illustrative", item["currency_note"])
        self.assertIn("Illustrative", note)
        coupon = issue_coupon(settings, relay, "DEMO-SELF", "customer-9")
        self.assertEqual(coupon.payload, "DEMO-PB-SLF1")
        self.assertFalse(coupon.code_redeemable)
        self.assertTrue(coupon.simulation)
        self.assertEqual(coupon.currency, "AUD")

    def test_demo_registers_the_check_and_the_coupon_tool(self) -> None:
        settings = load_settings({"ATS_MCP_DEMO": "1"})
        mcp = _MCP()
        self.assertEqual(
            register_price_beat_tools(mcp, settings),
            ["check_price_beat", "issue_price_beat_coupon"],
        )


if __name__ == "__main__":
    unittest.main()
