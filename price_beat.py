"""Thin adapter from the ATS MCP server to DiscoveryOS Price Beat and PA's coupon service.

DiscoveryOS approves the offer. This module does not decide beat, match, or affirm,
and it does not apply SKU limits, basket caps, competitor policy, or a local
price comparison. It relays price, bestPrice, and discountedPrice, and a discount
amount only when the backend body includes one. It then asks the existing coupon
service for the preloaded code. It does not calculate that amount.

Public samples, which do not state currency or units:
- GET {origin}/price-beat?retailer=&url= -> {"price", "bestPrice", "discountedPrice"}
  https://docs.particularaudience.com/Price%20Beat/API/price-beat
- GET {origin}/b2b/coupon?d=&client=&c= -> {"code": 0, "payload": "<code>", "type": 1}
  https://docs.particularaudience.com/Price%20Beat/API/coupon

A returned code is submitted, not applied. Only the retailer checkout, including
ACP or UCP discounts.applied, confirms the discount. Co-funding is retrospective
and is not calculated here. Search credentials are never sent.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping, Optional, Protocol
from urllib.parse import urlsplit, urlunsplit

import requests
from pydantic import BaseModel, Field

logger = logging.getLogger("mcp_search_server.price_beat")

DEMO_SELF_URL = "https://example.com/products/self-discount"
DEMO_BEAT_URL = "https://example.com/products/beat-sku"
DEMO_CAPPED_URL = "https://example.com/products/capped-sku"
DEMO_NO_OFFER_URL = "https://example.com/products/no-offer-sku"
SIMULATION_NOTICE = (
    "SIMULATION: canned Price Beat result. No Particular Audience API was called."
)
ILLUSTRATIVE_CURRENCY_NOTE = (
    "Illustrative demo currency. The amounts are the same example in the requested currency, "
    "not a live price and not a converted rate."
)
DEMO_COUPON_VALIDITY = "30 minutes"
DEMO_COUPON_VALIDITY_NOTE = (
    "Illustrative demo value. Not a live expiry. The code is a simulation and is non-redeemable."
)
NOT_APPLIED_NOTE = (
    "A returned code is submitted, not applied. Only the retailer checkout "
    "confirms the discount, including ACP or UCP discounts.applied. "
    "The agent must not redeem the code. The retailer is merchant of record."
)
_TRUTHY = {"1", "true", "yes", "on"}
_SUBMIT_VIA = ["acp.discounts.codes", "ucp.discounts.codes", "retailer_checkout"]
_DISCOUNT_KEYS = ("discount", "discountAmount", "discount_amount", "d")
_UNCONFIRMED_UNITS = "unconfirmed_api_units"


class CheckoutBinding(BaseModel):
    """Offer identity carried with a submitted code. Not proof the discount was applied."""

    product_url: str
    sku: Optional[str] = None
    retailer: str
    amount: Optional[str] = None
    currency: Optional[str] = None
    expires_at: Optional[str] = None
    scope: Optional[str] = None


class PriceBeatCheck(BaseModel):
    """Relay of DiscoveryOS's approved offer, or an explicit no-offer result."""

    offer_state: str
    product_url: str
    sku: Optional[str] = None
    requested_sku: Optional[str] = None
    retailer: str
    price: Optional[str] = None
    bestPrice: Optional[str] = None
    discountedPrice: Optional[str] = None
    discount_amount: Optional[str] = None
    amount_units: Optional[str] = None
    currency: Optional[str] = None
    currency_note: Optional[str] = None
    scope: Optional[str] = None
    expires_at: Optional[str] = None
    coupon_eligible: bool = False
    reason: Optional[str] = None
    rationale: str
    checked_at: str
    simulation: bool = False
    notice: Optional[str] = None
    submission_state: str = "not_submitted"
    application_state: str = "not_applied"
    agent_redeems: bool = False
    merchant_of_record: str = "retailer"
    submission_note: str = NOT_APPLIED_NOTE


class PriceBeatCoupon(BaseModel):
    """A preloaded code from the PA coupon service, or a refusal. Never an invented code."""

    issued: bool
    code: Optional[int] = None
    payload: Optional[str] = None
    type: Optional[int] = None
    amount: Optional[str] = None
    amount_units: Optional[str] = None
    currency: Optional[str] = None
    expires_at: Optional[str] = None
    validity_window: Optional[str] = None
    validity_note: Optional[str] = None
    code_redeemable: bool = False
    binding: CheckoutBinding
    offer_state: str = "no_offer"
    submission_state: str = "not_submitted"
    application_state: str = "not_applied"
    simulation: bool = False
    rationale: str
    submit_via: list[str] = Field(default_factory=lambda: list(_SUBMIT_VIA))
    agent_redeems: bool = False
    merchant_of_record: str = "retailer"


class PriceBeatAuth(Protocol):
    def headers(self) -> dict[str, str]:
        """Headers for one Price Beat request. Must not include search credentials."""


@dataclass(frozen=True)
class NoAuth:
    """Public docs show the query string only. No credential headers."""

    def headers(self) -> dict[str, str]:
        return {}


@dataclass(frozen=True)
class HeaderAuth:
    client_id: str
    client_secret: str

    def headers(self) -> dict[str, str]:
        return {
            "x-client-id": self.client_id,
            "x-client-secret": self.client_secret,
        }


@dataclass(frozen=True)
class BearerAuth:
    """Operator-supplied token. This server does not mint an api:pbg JWT."""

    token: str

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass(frozen=True)
class PriceBeatSettings:
    demo: bool
    enabled: bool
    endpoint: Optional[str]
    retailer: Optional[str]
    auth_mode: str
    client_id: Optional[str]
    client_secret: Optional[str]
    bearer_token: Optional[str]
    coupons: bool
    auth: PriceBeatAuth

    def live_block_reason(self) -> Optional[str]:
        if not self.enabled:
            return "ENABLE_PRICE_BEAT is off"
        missing: list[str] = []
        if not self.endpoint:
            missing.append("PRICE_BEAT_API_ENDPOINT")
        if not self.retailer:
            missing.append("PRICE_BEAT_RETAILER")
        if self.auth_mode == "headers" and not (self.client_id and self.client_secret):
            missing.append("PRICE_BEAT_CLIENT_ID and PRICE_BEAT_CLIENT_SECRET")
        if self.auth_mode == "bearer" and not self.bearer_token:
            missing.append("PRICE_BEAT_BEARER_TOKEN")
        if self.auth_mode not in {"none", "headers", "bearer"}:
            return f"PRICE_BEAT_AUTH={self.auth_mode!r} is not none, headers, or bearer"
        if missing:
            return "missing " + ", ".join(missing)
        return None

    def check_enabled(self) -> bool:
        if self.demo:
            return True
        return self.live_block_reason() is None

    def coupons_enabled(self) -> bool:
        """Off unless PRICE_BEAT_ENABLE_COUPONS is set. The documented coupon GET has no auth header."""

        return self.coupons and self.check_enabled()


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in _TRUTHY


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def load_settings(env: Optional[Mapping[str, str]] = None) -> PriceBeatSettings:
    """Read Price Beat settings. ATS search credentials are ignored."""

    source: Mapping[str, str] = env if env is not None else os.environ

    def get(name: str) -> Optional[str]:
        return _clean(source.get(name))

    auth_mode = (get("PRICE_BEAT_AUTH") or "none").lower()
    client_id = get("PRICE_BEAT_CLIENT_ID")
    client_secret = get("PRICE_BEAT_CLIENT_SECRET")
    bearer = get("PRICE_BEAT_BEARER_TOKEN")
    if auth_mode == "headers" and client_id and client_secret:
        auth: PriceBeatAuth = HeaderAuth(client_id, client_secret)
    elif auth_mode == "bearer" and bearer:
        auth = BearerAuth(bearer)
    else:
        auth = NoAuth()

    return PriceBeatSettings(
        demo=_truthy(source.get("ATS_MCP_DEMO")),
        enabled=_truthy(source.get("ENABLE_PRICE_BEAT")),
        endpoint=get("PRICE_BEAT_API_ENDPOINT"),
        retailer=get("PRICE_BEAT_RETAILER"),
        auth_mode=auth_mode,
        client_id=client_id,
        client_secret=client_secret,
        bearer_token=bearer,
        coupons=_truthy(source.get("PRICE_BEAT_ENABLE_COUPONS")),
        auth=auth,
    )


def parse_amount(value: Any) -> tuple[Optional[Decimal], Optional[str]]:
    """Return (amount, error). Missing input is (None, None). Negatives are errors."""

    if value is None:
        return None, None
    if isinstance(value, bool):
        return None, "not a number"
    if isinstance(value, str) and not value.strip():
        return None, "empty"
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None, "not a number"
    if not number.is_finite():
        return None, "not finite"
    if number < 0:
        return None, "negative"
    return number, None


def format_amount(value: Decimal) -> str:
    if value == value.to_integral():
        return str(value.to_integral())
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def api_origin(endpoint: str) -> str:
    parts = urlsplit(endpoint.strip())
    path = parts.path.rstrip("/")
    for suffix in ("/price-beat", "/b2b/coupon"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    return urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))


def build_price_beat_request(
    settings: PriceBeatSettings, product_url: str
) -> tuple[str, dict[str, str], dict[str, str]]:
    origin = api_origin(settings.endpoint or "")
    headers = {"Accept": "application/json"}
    headers.update(settings.auth.headers())
    params = {"retailer": settings.retailer or "", "url": product_url}
    return f"{origin}/price-beat", params, headers


def build_coupon_request(
    settings: PriceBeatSettings,
    discount: Decimal,
    customer_id: str,
) -> tuple[str, dict[str, str], dict[str, str]]:
    origin = api_origin(settings.endpoint or "")
    headers = {"Accept": "application/json"}
    headers.update(settings.auth.headers())
    params = {
        "d": format_amount(discount),
        "client": settings.retailer or "",
        "c": customer_id,
    }
    return f"{origin}/b2b/coupon", params, headers


def _first_text(body: Mapping[str, Any], names: tuple[str, ...]) -> Optional[str]:
    for name in names:
        value = body.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _parse_time(value: str) -> Optional[datetime]:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _checked_at(now: Optional[datetime] = None) -> str:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _relayed_discount(source: Mapping[str, Any], body: Mapping[str, Any]) -> tuple[Optional[Decimal], Optional[str], bool]:
    """Return (amount, error, present). Absent means the backend sent no discount field."""

    for container in (source, body):
        for key in _DISCOUNT_KEYS:
            if key in container:
                amount, error = parse_amount(container.get(key))
                return amount, error, True
    return None, None, False


def _price_source(body: Mapping[str, Any]) -> Mapping[str, Any]:
    if any(key in body for key in ("price", "bestPrice", "discountedPrice")):
        return body
    payload = body.get("payload")
    if isinstance(payload, dict):
        return payload
    return body


def _backend_sku(source: Mapping[str, Any], body: Mapping[str, Any]) -> Optional[str]:
    return _first_text(source, ("sku", "productSku", "refId")) or _first_text(
        body, ("sku", "productSku", "refId")
    )


def _expiry(source: Mapping[str, Any], body: Mapping[str, Any]) -> tuple[Optional[str], Optional[str]]:
    raw = _first_text(source, ("expiresAt", "expires_at", "expiry", "validUntil", "valid_until")) or _first_text(
        body, ("expiresAt", "expires_at", "expiry", "validUntil", "valid_until")
    )
    if raw is None:
        return None, None
    if _parse_time(raw) is None:
        return None, f"expiry value {raw!r} is not a timestamp"
    return raw, None


def interpret_price_beat(
    *,
    http_status: int,
    body: Any,
    product_url: str,
    retailer: str,
    sku: Optional[str] = None,
    now: Optional[datetime] = None,
    transport_error: Optional[str] = None,
) -> PriceBeatCheck:
    """Relay price, bestPrice, and discountedPrice, or no_offer when the body is unusable.

    Validation only: the response must be an object with numeric price and discountedPrice,
    amounts must not be negative, a present expiry must be a timestamp, and a caller sku
    must not contradict a backend sku. Prices are not compared. A discount amount is copied
    only from a discount field on the body.
    """

    checked = _checked_at(now)
    url = product_url.strip()
    requested = sku.strip() if isinstance(sku, str) and sku.strip() else None

    def no_offer(
        rationale: str,
        *,
        list_price: Optional[Decimal] = None,
        offer_price: Optional[Decimal] = None,
        competitor: Optional[Decimal] = None,
        currency: Optional[str] = None,
        expires_at: Optional[str] = None,
        backend_sku: Optional[str] = None,
    ) -> PriceBeatCheck:
        return PriceBeatCheck(
            offer_state="no_offer",
            product_url=url,
            sku=backend_sku,
            requested_sku=requested,
            retailer=retailer,
            price=format_amount(list_price) if list_price is not None else None,
            discountedPrice=format_amount(offer_price) if offer_price is not None else None,
            discount_amount=None,
            amount_units=None,
            currency=currency,
            bestPrice=format_amount(competitor) if competitor is not None else None,
            scope=None,
            expires_at=expires_at,
            coupon_eligible=False,
            reason=rationale,
            rationale=rationale,
            checked_at=checked,
            submission_state="not_submitted",
            application_state="not_applied",
        )

    if transport_error:
        return no_offer(f"Price Beat request failed: {transport_error}")
    if http_status != 200:
        return no_offer(f"Price Beat HTTP {http_status}")
    if not isinstance(body, dict):
        return no_offer("Price Beat response was not a JSON object")

    source = _price_source(body)
    list_price, list_err = parse_amount(source.get("price"))
    if "bestPrice" in source:
        competitor, competitor_err = parse_amount(source.get("bestPrice"))
    else:
        competitor, competitor_err = None, None
    if "discountedPrice" in source:
        offer_price, offer_err = parse_amount(source.get("discountedPrice"))
    else:
        offer_price, offer_err = None, None

    currency = _first_text(source, ("currency", "currencyCode", "currency_code")) or _first_text(
        body, ("currency", "currencyCode", "currency_code")
    )
    relayed_reason = _first_text(source, ("reason",)) or _first_text(body, ("reason",))
    relayed_discount, discount_err, discount_present = _relayed_discount(source, body)
    expires_at, expiry_err = _expiry(source, body)
    backend_sku = _backend_sku(source, body)

    if list_err or competitor_err or offer_err or discount_err:
        detail = list_err or competitor_err or offer_err or discount_err
        return no_offer(f"Price Beat amount is invalid ({detail}). No coupon can be assigned.")
    if discount_present and relayed_discount is None:
        return no_offer("Price Beat discount field is missing a number. No coupon can be assigned.")
    if expiry_err:
        return no_offer(expiry_err + ". No coupon can be assigned.")
    if requested and backend_sku and requested != backend_sku:
        return no_offer(
            f"Caller sku {requested!r} conflicts with backend sku {backend_sku!r}. The caller sku is not used.",
            list_price=list_price,
            competitor=competitor,
            currency=currency,
            expires_at=expires_at,
            backend_sku=backend_sku,
        )
    if list_price is None or offer_price is None:
        return no_offer(
            "Price Beat response has no price or no discountedPrice.",
            list_price=list_price,
            offer_price=offer_price,
            competitor=competitor,
            currency=currency,
            expires_at=expires_at,
            backend_sku=backend_sku,
        )

    relayed_text = (
        "Relayed price, bestPrice, and discountedPrice from DiscoveryOS. "
        "This server did not compare those prices and did not calculate a discount."
    )
    return PriceBeatCheck(
        offer_state="approved",
        product_url=url,
        sku=backend_sku,
        requested_sku=requested,
        retailer=retailer,
        price=format_amount(list_price),
        discountedPrice=format_amount(offer_price),
        discount_amount=format_amount(relayed_discount) if relayed_discount is not None else None,
        amount_units=_UNCONFIRMED_UNITS if relayed_discount is not None else None,
        currency=currency,
        bestPrice=format_amount(competitor) if competitor is not None else None,
        scope="product_url",
        expires_at=expires_at,
        coupon_eligible=True,
        reason=relayed_reason or relayed_text,
        rationale=relayed_text if relayed_reason is None else relayed_text + " " + relayed_reason,
        checked_at=checked,
        submission_note=NOT_APPLIED_NOTE,
    )


# Illustrative demo catalogue. Amounts are the same in every currency. Not the public sample.
_LOCALE_CURRENCY = {
    "en-us": "USD",
    "en-gb": "GBP",
    "en-au": "AUD",
    "en-nz": "NZD",
    "en-ca": "CAD",
    "fr-ca": "CAD",
    "de-de": "EUR",
    "fr-fr": "EUR",
    "es-es": "EUR",
    "it-it": "EUR",
    "nl-nl": "EUR",
    "ja-jp": "JPY",
    "zh-cn": "CNY",
    "ko-kr": "KRW",
    "sv-se": "SEK",
}
_REGION_CURRENCY = {
    "US": "USD",
    "GB": "GBP",
    "AU": "AUD",
    "NZ": "NZD",
    "CA": "CAD",
    "DE": "EUR",
    "FR": "EUR",
    "ES": "EUR",
    "IT": "EUR",
    "NL": "EUR",
    "IE": "EUR",
    "JP": "JPY",
    "CN": "CNY",
    "KR": "KRW",
    "SE": "SEK",
}
_DEMO_COUPON_CODES = {
    "DEMO-SELF": "DEMO-PB-SLF1",
    "DEMO-BEAT": "DEMO-PB-BEA1",
    "DEMO-CAPPED": "DEMO-PB-CAP1",
}


@dataclass(frozen=True)
class _DemoProduct:
    id: str
    sku: str
    title: str
    url: str
    price: str
    body: dict[str, Any]
    reason: str


_DEMO_PRODUCTS: tuple[_DemoProduct, ...] = (
    _DemoProduct(
        id="DEMO-SELF",
        sku="DEMO-SELF",
        title="Oak Lane walking shoe",
        url=DEMO_SELF_URL,
        price="100.00",
        body={"sku": "DEMO-SELF", "price": "100.00", "discountedPrice": "95.00", "discount": "5"},
        reason=(
            "Illustrative self-discount. The demo backend reported an approved offer "
            "and did not include a competitor price."
        ),
    ),
    _DemoProduct(
        id="DEMO-BEAT",
        sku="DEMO-BEAT",
        title="Harbour merino knit",
        url=DEMO_BEAT_URL,
        price="119.00",
        body={
            "sku": "DEMO-BEAT",
            "price": "119.00",
            "bestPrice": "112.00",
            "discountedPrice": "111.90",
            "discount": "7.1",
        },
        reason=(
            "Illustrative approved offer. The demo backend reported discountedPrice below price. "
            "bestPrice is metadata only."
        ),
    ),
    _DemoProduct(
        id="DEMO-CAPPED",
        sku="DEMO-CAPPED",
        title="City commuter pack",
        url=DEMO_CAPPED_URL,
        price="100.00",
        body={
            "sku": "DEMO-CAPPED",
            "price": "100.00",
            "bestPrice": "80.00",
            "discountedPrice": "90.00",
            "discount": "10",
        },
        reason=(
            "Illustrative capped offer. The demo backend reported an approved discount "
            "that does not undercut bestPrice."
        ),
    ),
    _DemoProduct(
        id="DEMO-NO-OFFER",
        sku="DEMO-NO-OFFER",
        title="Washed linen shirt",
        url=DEMO_NO_OFFER_URL,
        price="89.00",
        body={"sku": "DEMO-NO-OFFER", "price": "89.00"},
        reason="Illustrative no-offer. The demo backend did not approve a discount. Do not invent one.",
    ),
)
_DEMO_BY_KEY: dict[str, _DemoProduct] = {}
for _product in _DEMO_PRODUCTS:
    _DEMO_BY_KEY[_product.url] = _product
    _DEMO_BY_KEY[_product.id] = _product
    _DEMO_BY_KEY[_product.sku] = _product


def resolve_demo_currency(currency: Optional[str] = None, locale: Optional[str] = None) -> tuple[str, str]:
    """ISO currency for the illustrative catalogue. Same numbers in every currency. Default USD."""

    note = ILLUSTRATIVE_CURRENCY_NOTE
    if currency is not None and str(currency).strip():
        code = str(currency).strip().upper()
        if len(code) == 3 and code.isalpha():
            return code, note
        note = f"Currency {currency!r} is not an ISO 4217 code. Using USD. " + note
        return "USD", note
    if locale is not None and str(locale).strip():
        loc = str(locale).strip().replace("_", "-").lower()
        mapped = _LOCALE_CURRENCY.get(loc)
        if mapped is None and "-" in loc:
            mapped = _REGION_CURRENCY.get(loc.split("-")[-1].upper())
        if mapped:
            return mapped, note
    return "USD", note


def demo_search_products(
    currency: Optional[str] = None,
    locale: Optional[str] = None,
) -> tuple[list[dict[str, Any]], str, str]:
    """Illustrative products. Each id chains into check_price_beat."""

    code, note = resolve_demo_currency(currency, locale)
    products = [
        {
            "demo": True,
            "illustrative": True,
            "id": item.id,
            "sku": item.sku,
            "title": item.title,
            "url": item.url,
            "price": item.price,
            "currency": code,
            "currency_note": note,
        }
        for item in _DEMO_PRODUCTS
    ]
    return products, code, note


def _demo_product(key: str) -> Optional[_DemoProduct]:
    return _DEMO_BY_KEY.get(key.strip())


def demo_price_beat(
    product_url: str,
    sku: Optional[str] = None,
    *,
    currency: Optional[str] = None,
    locale: Optional[str] = None,
    now: Optional[datetime] = None,
) -> PriceBeatCheck:
    """Canned offer or no-offer. Does not call the network."""

    code, currency_note = resolve_demo_currency(currency, locale)
    raw = product_url.strip()
    item = _demo_product(raw)
    if item is None:
        result = interpret_price_beat(
            http_status=200,
            body={"status": "no_offer"},
            product_url=raw,
            retailer="demo",
            sku=sku,
            now=now,
        )
        result.reason = (
            "No illustrative demo product matches this id. No offer. Do not invent a discount."
        )
        result.rationale = SIMULATION_NOTICE + " " + result.reason
    else:
        body = dict(item.body)
        body["currency"] = code
        body["reason"] = item.reason
        result = interpret_price_beat(
            http_status=200,
            body=body,
            product_url=item.url,
            retailer="demo",
            sku=sku,
            now=now,
        )
        result.reason = item.reason
        result.rationale = SIMULATION_NOTICE + " " + item.reason
    result.simulation = True
    result.currency = code
    result.currency_note = currency_note
    result.notice = SIMULATION_NOTICE + " " + currency_note
    return result


def _call_json(
    http_get: Callable[..., Any],
    url: str,
    params: dict[str, str],
    headers: dict[str, str],
) -> tuple[int, Any, Optional[str]]:
    try:
        response = http_get(url, params=params, headers=headers, timeout=15)
    except Exception as exc:
        logger.warning("Price Beat request failed: %s", type(exc).__name__)
        return 0, None, f"{type(exc).__name__}: {exc}"
    status = int(getattr(response, "status_code", 0) or 0)
    text = getattr(response, "text", "") or ""
    if not text:
        return status, None, None
    try:
        return status, json.loads(text), None
    except json.JSONDecodeError:
        return status, None, "response was not JSON"


def live_price_beat(
    settings: PriceBeatSettings,
    product_url: str,
    sku: Optional[str] = None,
    *,
    http_get: Callable[..., Any] = requests.get,
    now: Optional[datetime] = None,
) -> PriceBeatCheck:
    blocked = settings.live_block_reason()
    if blocked:
        return interpret_price_beat(
            http_status=0,
            body=None,
            product_url=product_url,
            retailer=settings.retailer or "",
            sku=sku,
            now=now,
            transport_error=blocked,
        )
    url, params, headers = build_price_beat_request(settings, product_url.strip())
    status, body, error = _call_json(http_get, url, params, headers)
    if error and status == 0:
        return interpret_price_beat(
            http_status=0,
            body=None,
            product_url=product_url,
            retailer=settings.retailer or "",
            sku=sku,
            now=now,
            transport_error=error,
        )
    if error == "response was not JSON":
        return interpret_price_beat(
            http_status=status,
            body=None,
            product_url=product_url,
            retailer=settings.retailer or "",
            sku=sku,
            now=now,
        )
    return interpret_price_beat(
        http_status=status,
        body=body,
        product_url=product_url,
        retailer=settings.retailer or "",
        sku=sku,
        now=now,
    )


class OfferRelay:
    """Last approved offer per URL in this process. Not a coupon idempotency cache.

    A later no-offer clears it. Repeat coupon calls are not collapsed here: whether
    the coupon service returns the same code for the same request is unconfirmed.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, PriceBeatCheck] = {}

    def remember(self, result: PriceBeatCheck) -> None:
        keys = [result.product_url.strip()]
        if result.sku:
            keys.append(result.sku)
        with self._lock:
            if result.offer_state == "approved" and result.coupon_eligible:
                for key in keys:
                    self._items[key] = result
            else:
                for key in keys:
                    self._items.pop(key, None)

    def approved(self, product_url: str) -> Optional[PriceBeatCheck]:
        with self._lock:
            return self._items.get(product_url.strip())


def _coupon_refusal(
    url: str,
    retailer: str,
    rationale: str,
    *,
    sku: Optional[str] = None,
    simulation: bool = False,
) -> PriceBeatCoupon:
    return PriceBeatCoupon(
        issued=False,
        code=None,
        payload=None,
        amount=None,
        amount_units=None,
        currency=None,
        expires_at=None,
        binding=CheckoutBinding(product_url=url, sku=sku, retailer=retailer, scope=None),
        offer_state="no_offer",
        submission_state="not_submitted",
        application_state="not_applied",
        simulation=simulation,
        rationale=rationale,
    )


def interpret_coupon(*, http_status: int, body: Any, offer: PriceBeatCheck, transport_error: Optional[str] = None) -> PriceBeatCoupon:
    """Accept only status code 0 and a non-empty payload string. Never invent a code."""

    binding = CheckoutBinding(
        product_url=offer.product_url,
        sku=offer.sku,
        retailer=offer.retailer,
        amount=offer.discount_amount,
        currency=offer.currency,
        expires_at=offer.expires_at,
        scope=offer.scope,
    )

    def refuse(rationale: str) -> PriceBeatCoupon:
        return PriceBeatCoupon(
            issued=False,
            code=None,
            payload=None,
            amount=None,
            amount_units=None,
            currency=offer.currency,
            expires_at=None,
            binding=CheckoutBinding(
                product_url=offer.product_url,
                sku=offer.sku,
                retailer=offer.retailer,
                amount=None,
                currency=offer.currency,
                scope=offer.scope,
            ),
            offer_state="approved",
            submission_state="not_submitted",
            application_state="not_applied",
            rationale=rationale,
        )

    if transport_error:
        return refuse(f"Coupon request failed: {transport_error}")
    if http_status != 200:
        return refuse(f"Coupon HTTP {http_status}. No code was assigned.")
    if not isinstance(body, dict):
        return refuse("Coupon response was not a JSON object. No code was assigned.")
    status_code = body.get("code")
    if status_code not in (0, "0"):
        return refuse(
            "Coupon response status is not 0. payload was ignored so a failed assignment cannot be returned as a code."
        )
    payload = body.get("payload")
    if not isinstance(payload, str) or not payload.strip():
        return refuse("Coupon response did not include a preloaded code in payload.")
    expires_at = _first_text(body, ("expiresAt", "expires_at", "expiry", "validUntil", "valid_until")) or offer.expires_at
    if expires_at and _parse_time(expires_at) is None:
        return refuse(f"Coupon expiry value {expires_at!r} is not a timestamp. No code was returned.")
    api_type = body.get("type")
    if isinstance(api_type, bool) or not isinstance(api_type, int):
        api_type = None
    binding.expires_at = expires_at
    return PriceBeatCoupon(
        issued=True,
        code=0,
        payload=payload.strip(),
        type=api_type,
        amount=offer.discount_amount,
        amount_units=_UNCONFIRMED_UNITS,
        currency=offer.currency,
        expires_at=expires_at,
        binding=binding,
        offer_state="approved",
        submission_state="submitted",
        application_state="not_applied",
        code_redeemable=True,
        rationale=(
            "Retrieved a preloaded code from the PA coupon service. "
            "The documented response field payload is that code. "
            "Particular Audience provisions it into the retailer promo engine. "
            + NOT_APPLIED_NOTE
        ),
        submit_via=list(_SUBMIT_VIA),
    )


def _demo_coupon(
    relay: OfferRelay,
    product_url: str,
    customer_id: str,
    sku: Optional[str],
) -> PriceBeatCoupon:
    """Fake DEMO-PB-XXXX code. Simulation only. Does not call the coupon service."""

    raw = product_url.strip()
    item = _demo_product(raw)
    url = item.url if item is not None else raw
    offer = relay.approved(url) or relay.approved(raw)
    if offer is None and sku:
        offer = relay.approved(sku.strip())
    if offer is None or offer.offer_state != "approved" or not offer.coupon_eligible:
        return _coupon_refusal(
            url,
            "demo",
            SIMULATION_NOTICE
            + " No approved offer for this product. Do not invent a discount or a code.",
            sku=sku,
            simulation=True,
        )
    requested = sku.strip() if isinstance(sku, str) and sku.strip() else None
    if requested and offer.sku and requested != offer.sku:
        return _coupon_refusal(
            url,
            "demo",
            SIMULATION_NOTICE + " sku does not match the approved offer. Do not invent a discount or a code.",
            sku=sku,
            simulation=True,
        )
    code = _DEMO_COUPON_CODES.get(offer.sku or "")
    if not code:
        return _coupon_refusal(
            url,
            "demo",
            SIMULATION_NOTICE + " This demo product has no offer. Do not invent a discount or a code.",
            sku=offer.sku,
            simulation=True,
        )
    if not customer_id or not str(customer_id).strip():
        return _coupon_refusal(
            url,
            "demo",
            SIMULATION_NOTICE + " customer_id is required. No code was returned. Do not invent a discount.",
            sku=offer.sku,
            simulation=True,
        )
    expires = (datetime.now(timezone.utc) + timedelta(minutes=30)).replace(microsecond=0).isoformat()
    return PriceBeatCoupon(
        issued=True,
        code=0,
        payload=code,
        type=1,
        amount=offer.discount_amount,
        amount_units=_UNCONFIRMED_UNITS,
        currency=offer.currency,
        expires_at=expires,
        validity_window=DEMO_COUPON_VALIDITY,
        validity_note=DEMO_COUPON_VALIDITY_NOTE,
        code_redeemable=False,
        binding=CheckoutBinding(
            product_url=offer.product_url,
            sku=offer.sku,
            retailer="demo",
            amount=offer.discount_amount,
            currency=offer.currency,
            expires_at=expires,
            scope=offer.scope,
        ),
        offer_state="approved",
        submission_state="not_submitted",
        application_state="not_applied",
        simulation=True,
        rationale=(
            SIMULATION_NOTICE
            + f" Fake code {code} is a simulation and is non-redeemable. "
            + "The 30-minute validity is an illustrative demo value, not a live expiry. "
            + "Do not present it as a real discount code. "
            + NOT_APPLIED_NOTE
        ),
    )


def issue_coupon(
    settings: PriceBeatSettings,
    relay: OfferRelay,
    product_url: str,
    customer_id: str,
    sku: Optional[str] = None,
    *,
    http_get: Callable[..., Any] = requests.get,
) -> PriceBeatCoupon:
    url = product_url.strip()
    retailer = "demo" if settings.demo else (settings.retailer or "")
    if settings.demo:
        return _demo_coupon(relay, url, customer_id, sku)
    if not settings.coupons_enabled():
        return _coupon_refusal(
            url,
            retailer,
            "Coupon retrieval is off, or live retrieval has no authenticated Price Beat context.",
        )
    if not customer_id or not str(customer_id).strip():
        return _coupon_refusal(url, retailer, "customer_id is required by the coupon API query parameter c.")
    offer = relay.approved(url)
    if offer is None:
        return _coupon_refusal(
            url,
            retailer,
            "There is no approved offer for this URL. An explicit no-offer result does not retrieve a coupon.",
        )
    requested = sku.strip() if isinstance(sku, str) and sku.strip() else None
    if requested and offer.sku and requested != offer.sku:
        return _coupon_refusal(url, retailer, "sku does not match the backend sku on the approved offer.")
    if offer.discount_amount is None:
        return _coupon_refusal(
            url,
            retailer,
            "The Price Beat response did not include a discount amount. This server does not calculate one, so no coupon request was sent.",
        )
    discount, discount_err = parse_amount(offer.discount_amount)
    if discount_err or discount is None:
        return _coupon_refusal(url, retailer, "The relayed discount amount is not a number. No coupon request was sent.")
    endpoint, params, headers = build_coupon_request(settings, discount, str(customer_id).strip())
    status, body, error = _call_json(http_get, endpoint, params, headers)
    if error and status == 0:
        return interpret_coupon(http_status=0, body=None, offer=offer, transport_error=error)
    if error == "response was not JSON":
        return interpret_coupon(http_status=status, body=None, offer=offer, transport_error="response was not JSON")
    return interpret_coupon(http_status=status, body=body, offer=offer)


def run_check(
    settings: PriceBeatSettings,
    relay: OfferRelay,
    product_url: str,
    sku: Optional[str] = None,
    *,
    currency: Optional[str] = None,
    locale: Optional[str] = None,
    http_get: Callable[..., Any] = requests.get,
) -> PriceBeatCheck:
    if settings.demo:
        result = demo_price_beat(
            product_url,
            sku,
            currency=currency,
            locale=locale,
        )
    else:
        result = live_price_beat(
            settings,
            product_url,
            sku,
            http_get=http_get,
        )
    relay.remember(result)
    return result


def register_price_beat_tools(mcp: Any, settings: Optional[PriceBeatSettings] = None) -> list[str]:
    """Register the check when demo mode or live config allows it.

    Live coupon retrieval stays off unless PRICE_BEAT_ENABLE_COUPONS is on.
    Demo mode registers the coupon tool so the illustrative chain can return a fake code.
    The documented coupon request has no auth header. Search tools are not touched.
    """

    try:
        resolved = settings if settings is not None else load_settings()
        names: list[str] = []
        if not resolved.check_enabled():
            if resolved.enabled:
                logger.warning(
                    "Price Beat tools were not registered (%s). Search tools are unchanged.",
                    resolved.live_block_reason(),
                )
            else:
                logger.info("Price Beat tools are not registered (ENABLE_PRICE_BEAT is off).")
            if resolved.coupons:
                logger.warning("PRICE_BEAT_ENABLE_COUPONS is on, but check_price_beat is not registered.")
            return names

        relay = OfferRelay()
        if resolved.demo:
            logger.info("Price Beat demo check registered (simulation, no network).")
        else:
            logger.info("Price Beat check registered (auth=%s).", resolved.auth_mode)

        @mcp.tool("check_price_beat")
        async def check_price_beat(
            product_url: str,
            sku: Optional[str] = None,
            currency: Optional[str] = None,
            locale: Optional[str] = None,
        ) -> PriceBeatCheck:
            """Call this after search, once the user has a product.

            Pass product_url from the search result. In demo mode the product id or SKU also works. Optional sku must match the backend sku when the backend sends one. Optional currency (ISO 4217) and locale apply only in demo mode and label the same illustrative example; live mode ignores them and returns the backend body unchanged. This tool does not compare prices and does not calculate a discount.

            Tell the user offer_state. approved means quote price, discountedPrice, bestPrice, currency, and reason. discount_amount is present only when the backend sent one. no_offer means the response was missing, malformed, or the sku did not match: say so and do not invent a price or a code.

            Next, only when offer_state is approved and the user wants a code: issue_price_beat_coupon. Checkout then submits that code via ACP or UCP discounts.codes or the retailer site. This tool does not apply the discount.
            """

            return run_check(
                resolved,
                relay,
                product_url,
                sku,
                currency=currency,
                locale=locale,
            )

        names.append("check_price_beat")

        if resolved.demo or resolved.coupons_enabled():

            @mcp.tool("issue_price_beat_coupon")
            async def issue_price_beat_coupon(
                product_url: str,
                customer_id: str,
                sku: Optional[str] = None,
                currency: Optional[str] = None,
                locale: Optional[str] = None,
            ) -> PriceBeatCoupon:
                """Call this only after check_price_beat returned offer_state approved for the same product, and only when the user wants a code.

                Pass product_url and customer_id (the coupon API query parameter c). Optional sku must match the approved offer. Optional currency and locale are accepted and ignored: the code uses the currency already on the approved offer.

                In demo mode this tool is available without PRICE_BEAT_ENABLE_COUPONS. It returns a fake code in the form DEMO-PB-XXXX, marked simulation and non-redeemable, with a 30-minute validity labelled as an illustrative demo value. It does not call the coupon service. Live mode stays off unless PRICE_BEAT_ENABLE_COUPONS is set, and returns the backend payload string only when code is 0.

                If issued is false, offer_state is no_offer, or the call errors, tell the user there is no code and do not invent one. Next, checkout submits a returned code via ACP or UCP discounts.codes or the retailer coupon field. This tool does not apply or redeem the code.
                """

                del currency, locale
                return issue_coupon(resolved, relay, product_url, customer_id, sku)

            names.append("issue_price_beat_coupon")
            if resolved.demo:
                logger.info(
                    "Demo issue_price_beat_coupon is registered. "
                    "It returns a non-redeemable DEMO-PB-XXXX code and does not call the coupon service."
                )
            else:
                logger.warning(
                    "issue_price_beat_coupon is enabled. It retrieves a preloaded code. "
                    "The code is submitted, not applied, and the agent must not redeem it."
                )
        return names
    except Exception:
        logger.exception("Price Beat registration failed. Search tools are unchanged.")
        return []
