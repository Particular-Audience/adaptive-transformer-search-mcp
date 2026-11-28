"""Price Beat check and coupon assignment for the ATS MCP server.

Public contract:
- GET {origin}/price-beat?retailer=&url=
  https://docs.particularaudience.com/Price%20Beat/API/price-beat
- GET {origin}/b2b/coupon?d=&client=&c=
  https://docs.particularaudience.com/Price%20Beat/API/coupon

The public samples show no auth headers. Header credentials and a bearer
token are optional modes for the unconfirmed x-client-id / x-client-secret
and api:pbg JWT shapes. This module never reads ATS search credentials.

Particular Audience provisions coupon codes into the retailer's promo engine
(the retailer's coupon API, or a batch of pre-generated codes). The coupon
tool assigns one of those codes by calling the PA coupon API. It does not
invent a code, and it does not redeem one.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping, Optional, Protocol
from urllib.parse import urlsplit, urlunsplit

import requests
from pydantic import BaseModel, Field

logger = logging.getLogger("mcp_search_server.price_beat")

DEMO_BEAT_URL = "https://demo.example/products/beat-sku"
DEMO_AFFIRM_URL = "https://demo.example/products/affirm-sku"
DEMO_HOLD_URL = "https://demo.example/products/hold-sku"
SIMULATION_NOTICE = (
    "SIMULATION: canned Price Beat result. No Particular Audience API was called."
)
SUBMISSION_NOTE = (
    "The retailer is merchant of record. Submit an assigned code as discounts.codes "
    "on an ACP or UCP checkout, or in the retailer's own checkout. The retailer promo "
    "engine redeems the code. Do not redeem it in the agent."
)
_TRUTHY = {"1", "true", "yes", "on"}
_ERROR_WORDS = {
    "error",
    "errors",
    "failed",
    "fail",
    "failure",
    "ineligible",
    "unverified",
    "hold",
    "denied",
    "unavailable",
    "rejected",
}
_SUBMIT_VIA = ["acp.discounts.codes", "ucp.discounts.codes", "retailer_checkout"]


class CheckoutBinding(BaseModel):
    """Identity and amount a later discounts.codes submission needs."""

    product_url: str
    sku: Optional[str] = None
    retailer: str
    amount: Optional[str] = None
    currency: Optional[str] = None
    expires_at: Optional[str] = None


class PriceBeatCheck(BaseModel):
    decision: str
    product_url: str
    sku: Optional[str] = None
    retailer: str
    retailer_price: Optional[str] = None
    competitor_best_price: Optional[str] = None
    offered_price: Optional[str] = None
    discount_amount: Optional[str] = None
    currency: Optional[str] = None
    expires_at: Optional[str] = None
    rationale: str
    checked_at: str
    simulation: bool = False
    notice: Optional[str] = None
    code_eligible: bool = False
    agent_redeems: bool = False
    merchant_of_record: str = "retailer"
    submit_via: list[str] = Field(default_factory=list)
    submission_note: str = ""


class PriceBeatCoupon(BaseModel):
    """A code PA already provisioned in the retailer promo engine, or a refusal."""

    issued: bool
    code: Optional[str] = None
    amount: Optional[str] = None
    currency: Optional[str] = None
    expires_at: Optional[str] = None
    binding: CheckoutBinding
    beat_checked_at: Optional[str] = None
    simulation: bool = False
    rationale: str
    submit_via: list[str] = Field(default_factory=lambda: list(_SUBMIT_VIA))
    agent_redeems: bool = False
    merchant_of_record: str = "retailer"
    api_status: Optional[int] = None
    api_type: Optional[int] = None


class PriceBeatAuth(Protocol):
    def headers(self) -> dict[str, str]:
        """Headers for one Price Beat request. Must not include search credentials."""


@dataclass(frozen=True)
class NoAuth:
    """Public docs: retailer and url (or client, d, c) travel in the query string."""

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
    mode: str
    coupons: bool
    ttl_seconds: Optional[float]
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
        if self.mode not in {"standard", "affirm_only"}:
            return f"PRICE_BEAT_MODE={self.mode!r} is not standard or affirm_only"
        if self.ttl_seconds is None or self.ttl_seconds <= 0:
            return "PRICE_BEAT_DECISION_TTL_SECONDS must be a positive number"
        if missing:
            return "missing " + ", ".join(missing)
        return None

    def check_enabled(self) -> bool:
        if self.demo:
            return True
        return self.live_block_reason() is None


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in _TRUTHY


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def load_settings(env: Optional[Mapping[str, str]] = None) -> PriceBeatSettings:
    """Read Price Beat settings from env. Search credentials are ignored."""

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

    ttl_raw = get("PRICE_BEAT_DECISION_TTL_SECONDS") or "900"
    try:
        ttl: Optional[float] = float(ttl_raw)
    except ValueError:
        ttl = None

    return PriceBeatSettings(
        demo=_truthy(source.get("ATS_MCP_DEMO")),
        enabled=_truthy(source.get("ENABLE_PRICE_BEAT")),
        endpoint=get("PRICE_BEAT_API_ENDPOINT"),
        retailer=get("PRICE_BEAT_RETAILER"),
        auth_mode=auth_mode,
        client_id=client_id,
        client_secret=client_secret,
        bearer_token=bearer,
        mode=(get("PRICE_BEAT_MODE") or "standard").lower(),
        coupons=_truthy(source.get("PRICE_BEAT_ENABLE_COUPONS")),
        ttl_seconds=ttl,
        auth=auth,
    )


def to_decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        number = value
    else:
        try:
            number = Decimal(str(value).strip())
        except (InvalidOperation, ValueError, AttributeError):
            return None
    if not number.is_finite():
        return None
    return number


def format_amount(value: Decimal) -> str:
    if value == value.to_integral():
        return str(value.to_integral())
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def api_origin(endpoint: str) -> str:
    """Base URL with a trailing /price-beat or /b2b/coupon removed."""

    parts = urlsplit(endpoint.strip())
    path = parts.path.rstrip("/")
    for suffix in ("/price-beat", "/b2b/coupon"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    return urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))


def build_price_beat_request(settings: PriceBeatSettings, product_url: str) -> tuple[str, dict[str, str], dict[str, str]]:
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


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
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


def _hard_error(body: Mapping[str, Any]) -> Optional[str]:
    """HTTP-200 bodies that are still failures. Prices in these bodies are not offers."""

    if body.get("success") is False or body.get("ok") is False:
        return "response success flag is false"
    status = body.get("status")
    if status is False:
        return "response status is false"
    if isinstance(status, (int, float)) and not isinstance(status, bool) and int(status) >= 400:
        return f"response status {int(status)}"
    if isinstance(status, str) and status.strip():
        word = status.strip().lower()
        if word in _ERROR_WORDS or (word.isdigit() and int(word) >= 400):
            return f"response status {status.strip()}"
    if body.get("errors"):
        return "response errors field is set"
    if body.get("error"):
        return "response error field is set"
    if "code" in body and body.get("code") not in (None, 0, "0"):
        return f"response code {body.get('code')}"
    return None


def _policy_hold(body: Mapping[str, Any]) -> Optional[str]:
    if body.get("eligible") is False or body.get("ineligible") is True:
        return "product is not eligible"
    if body.get("verified") is False:
        return "competitor price is not verified"
    return None


def _price_source(body: Mapping[str, Any]) -> Mapping[str, Any]:
    if any(key in body for key in ("price", "bestPrice", "discountedPrice")):
        return body
    payload = body.get("payload")
    if isinstance(payload, dict):
        return payload
    return body


def _classify(price: Optional[Decimal], best: Optional[Decimal], offered: Optional[Decimal]) -> tuple[str, str]:
    if price is None or best is None or offered is None:
        return "hold", "price, bestPrice, or discountedPrice is missing"
    if offered == 0 and price > 0:
        return "hold", "refusing an offered price of 0"
    if offered > price:
        return "hold", "offered price is above the feed price"
    if best < price and offered < best:
        return "beat", "offered price is below the cheapest competitor and the feed price"
    if best < price and offered == best:
        return "match", "offered price matches the cheapest competitor"
    if best < price and offered == price:
        return "hold", "a cheaper competitor was found and no discount was offered"
    if best < price and best < offered < price:
        return "hold", "offered price does not meet the competitor price"
    if best >= price and offered == price:
        return "affirm", "feed price is already at or below the cheapest competitor"
    if best >= price and offered < price and offered < best:
        return "beat", "offered price is below both the feed price and the competitor price"
    return "hold", "price relationship is not a beat, match, or affirmation"


def _discount_for(decision: str, price: Optional[Decimal], offered: Optional[Decimal]) -> Optional[Decimal]:
    if decision == "affirm" and price is not None and offered == price:
        return Decimal(0)
    if decision in {"beat", "match"} and price is not None and offered is not None and offered < price:
        return price - offered
    return None


def _apply_mode(decision: str, rationale: str, mode: str) -> tuple[str, str, bool]:
    if mode == "affirm_only" and decision in {"beat", "match"}:
        return (
            "hold",
            "PRICE_BEAT_MODE=affirm_only suppressed a beat/match offer. " + rationale,
            True,
        )
    return decision, rationale, False


def interpret_price_beat(
    *,
    http_status: int,
    body: Any,
    product_url: str,
    retailer: str,
    current_price: Any = None,
    sku: Optional[str] = None,
    mode: str = "standard",
    now: Optional[datetime] = None,
    transport_error: Optional[str] = None,
) -> PriceBeatCheck:
    """Map a Price Beat HTTP result. Failures are hold, never affirm, and never a zero discount."""

    checked = _checked_at(now)
    url = product_url.strip()

    def hold(rationale: str, *, feed: Optional[Decimal] = None, competitor: Optional[Decimal] = None, currency: Optional[str] = None, expires_at: Optional[str] = None, sku_out: Optional[str] = None) -> PriceBeatCheck:
        return PriceBeatCheck(
            decision="hold",
            product_url=url,
            sku=sku_out if sku_out is not None else sku,
            retailer=retailer,
            retailer_price=format_amount(feed) if feed is not None else None,
            competitor_best_price=format_amount(competitor) if competitor is not None else None,
            offered_price=None,
            discount_amount=None,
            currency=currency,
            expires_at=expires_at,
            rationale=rationale,
            checked_at=checked,
            code_eligible=False,
            submit_via=[],
            submission_note="No Price Beat code should be requested for this decision.",
        )

    if transport_error:
        return hold(f"Price Beat request failed: {transport_error}")
    if http_status != 200:
        return hold(f"Price Beat HTTP {http_status}")
    if not isinstance(body, dict):
        return hold("Price Beat response was not a JSON object")

    reason = _hard_error(body)
    if reason:
        return hold(f"Price Beat response is an error: {reason}")

    source = _price_source(body)
    if source is not body:
        nested = _hard_error(source)
        if nested:
            return hold(f"Price Beat response is an error: {nested}")

    price = to_decimal(source.get("price"))
    best = to_decimal(source.get("bestPrice"))
    offered = to_decimal(source.get("discountedPrice"))
    currency = _first_text(source, ("currency", "currencyCode", "currency_code")) or _first_text(
        body, ("currency", "currencyCode", "currency_code")
    )
    expires_at = _first_text(source, ("expiresAt", "expires_at", "expiry", "validUntil", "valid_until")) or _first_text(
        body, ("expiresAt", "expires_at", "expiry", "validUntil", "valid_until")
    )
    api_sku = _first_text(source, ("sku", "productSku", "refId")) or _first_text(body, ("sku", "productSku", "refId"))
    sku_out = sku or api_sku

    policy = _policy_hold(body) or (None if source is body else _policy_hold(source))
    if policy:
        return hold(
            f"Price Beat is disengaged: {policy}.",
            feed=price,
            competitor=best,
            currency=currency,
            expires_at=expires_at,
            sku_out=sku_out,
        )

    if current_price is not None:
        parsed_current = to_decimal(current_price)
        if price is None or parsed_current is None or parsed_current != price:
            return hold(
                "Feed price does not match current_price, so Price Beat is disengaged.",
                feed=price,
                competitor=best,
                currency=currency,
                expires_at=expires_at,
                sku_out=sku_out,
            )

    decision, rationale = _classify(price, best, offered)
    decision, rationale, suppressed = _apply_mode(decision, rationale, mode)
    if suppressed or decision == "hold":
        return hold(
            rationale,
            feed=price,
            competitor=best,
            currency=currency,
            expires_at=expires_at,
            sku_out=sku_out,
        )

    discount = _discount_for(decision, price, offered)
    code_eligible = decision == "beat" and discount is not None and discount > 0
    return PriceBeatCheck(
        decision=decision,
        product_url=url,
        sku=sku_out,
        retailer=retailer,
        retailer_price=format_amount(price) if price is not None else None,
        competitor_best_price=format_amount(best) if best is not None else None,
        offered_price=format_amount(offered) if offered is not None else None,
        discount_amount=format_amount(discount) if discount is not None else None,
        currency=currency,
        expires_at=expires_at,
        rationale=rationale,
        checked_at=checked,
        code_eligible=code_eligible,
        submit_via=list(_SUBMIT_VIA) if code_eligible else [],
        submission_note=SUBMISSION_NOTE if code_eligible else "No Price Beat code should be requested for this decision.",
    )


_DEMO_CATALOG = {
    DEMO_BEAT_URL: {
        "sku": "DEMO-BEAT",
        "price": Decimal("119.00"),
        "best": Decimal("112.00"),
        "offered": Decimal("111.90"),
        "currency": "AUD",
    },
    DEMO_AFFIRM_URL: {
        "sku": "DEMO-AFFIRM",
        "price": Decimal("26.00"),
        "best": Decimal("29.99"),
        "offered": Decimal("26.00"),
        "currency": "AUD",
    },
    DEMO_HOLD_URL: {
        "sku": "DEMO-HOLD",
        "price": Decimal("89.00"),
        "best": None,
        "offered": None,
        "currency": "AUD",
    },
}


def demo_price_beat(
    product_url: str,
    current_price: Any = None,
    sku: Optional[str] = None,
    *,
    now: Optional[datetime] = None,
) -> PriceBeatCheck:
    """Three canned decisions. Does not call the network."""

    url = product_url.strip()
    item = _DEMO_CATALOG.get(url)
    if item is None:
        result = interpret_price_beat(
            http_status=200,
            body={"status": "unverified"},
            product_url=url,
            retailer="demo",
            current_price=None,
            sku=sku,
            now=now,
        )
        result.simulation = True
        result.notice = SIMULATION_NOTICE
        result.code_eligible = False
        result.rationale = SIMULATION_NOTICE + " This URL is not one of the three demo SKUs."
        return result

    body: dict[str, Any] = {
        "price": format_amount(item["price"]),
        "currency": item["currency"],
        "sku": item["sku"],
    }
    if item["best"] is None or item["offered"] is None:
        body["verified"] = False
    else:
        body["bestPrice"] = format_amount(item["best"])
        body["discountedPrice"] = format_amount(item["offered"])
    result = interpret_price_beat(
        http_status=200,
        body=body,
        product_url=url,
        retailer="demo",
        current_price=current_price,
        sku=sku or item["sku"],
        now=now,
    )
    result.simulation = True
    result.notice = SIMULATION_NOTICE
    result.code_eligible = False
    if not result.rationale.startswith("SIMULATION"):
        result.rationale = SIMULATION_NOTICE + " " + result.rationale
    if result.decision == "beat":
        result.submission_note = SIMULATION_NOTICE + " No coupon is assigned in demo mode. " + SUBMISSION_NOTE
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
    current_price: Any = None,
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
            current_price=current_price,
            sku=sku,
            mode=settings.mode,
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
            current_price=current_price,
            sku=sku,
            mode=settings.mode,
            now=now,
            transport_error=error,
        )
    if error == "response was not JSON":
        return interpret_price_beat(
            http_status=status,
            body=None,
            product_url=product_url,
            retailer=settings.retailer or "",
            current_price=current_price,
            sku=sku,
            mode=settings.mode,
            now=now,
        )
    return interpret_price_beat(
        http_status=status,
        body=body,
        product_url=product_url,
        retailer=settings.retailer or "",
        current_price=current_price,
        sku=sku,
        mode=settings.mode,
        now=now,
    )


@dataclass
class _Stored:
    result: PriceBeatCheck
    stored_at: float


class DecisionStore:
    """In-process beat decisions. A later hold or non-beat clears eligibility."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, _Stored] = {}

    def remember(self, result: PriceBeatCheck, *, now: Optional[float] = None) -> None:
        key = result.product_url.strip()
        with self._lock:
            if result.decision == "beat" and result.code_eligible and not result.simulation:
                self._items[key] = _Stored(result, time.time() if now is None else now)
            else:
                self._items.pop(key, None)

    def fresh_beat(self, product_url: str, *, now: float, ttl: float) -> Optional[PriceBeatCheck]:
        key = product_url.strip()
        with self._lock:
            stored = self._items.get(key)
        if stored is None:
            return None
        if now - stored.stored_at > ttl:
            return None
        result = stored.result
        if result.decision != "beat" or not result.code_eligible:
            return None
        expires = _parse_time(result.expires_at)
        if expires is not None and expires.timestamp() <= now:
            return None
        return result


def _coupon_refusal(url: str, retailer: str, rationale: str, *, sku: Optional[str] = None, simulation: bool = False) -> PriceBeatCoupon:
    return PriceBeatCoupon(
        issued=False,
        code=None,
        amount=None,
        currency=None,
        expires_at=None,
        binding=CheckoutBinding(product_url=url, sku=sku, retailer=retailer, amount=None),
        rationale=rationale,
        simulation=simulation,
        submit_via=list(_SUBMIT_VIA),
    )


def interpret_coupon(
    *,
    http_status: int,
    body: Any,
    beat: PriceBeatCheck,
    transport_error: Optional[str] = None,
) -> PriceBeatCoupon:
    """Accept only code 0 plus a non-empty payload string. Never invent a code."""

    binding = CheckoutBinding(
        product_url=beat.product_url,
        sku=beat.sku,
        retailer=beat.retailer,
        amount=beat.discount_amount,
        currency=beat.currency,
        expires_at=beat.expires_at,
    )

    def refuse(rationale: str) -> PriceBeatCoupon:
        return PriceBeatCoupon(
            issued=False,
            code=None,
            amount=None,
            currency=beat.currency,
            expires_at=None,
            binding=CheckoutBinding(
                product_url=beat.product_url,
                sku=beat.sku,
                retailer=beat.retailer,
                amount=None,
                currency=beat.currency,
            ),
            beat_checked_at=beat.checked_at,
            rationale=rationale,
            submit_via=list(_SUBMIT_VIA),
        )

    if transport_error:
        return refuse(f"Coupon request failed: {transport_error}")
    if http_status != 200:
        return refuse(f"Coupon HTTP {http_status}")
    if not isinstance(body, dict):
        return refuse("Coupon response was not a JSON object")
    status_code = body.get("code")
    if status_code not in (0, "0"):
        return refuse(
            "Coupon response status is not 0. payload was ignored so a failed assignment cannot be returned as a code."
        )
    payload = body.get("payload")
    if not isinstance(payload, str) or not payload.strip():
        return refuse("Coupon response did not include a code in payload.")
    expires_at = _first_text(body, ("expiresAt", "expires_at", "expiry", "validUntil", "valid_until")) or beat.expires_at
    api_type = body.get("type") if isinstance(body.get("type"), int) and not isinstance(body.get("type"), bool) else None
    binding.expires_at = expires_at
    return PriceBeatCoupon(
        issued=True,
        code=payload.strip(),
        amount=beat.discount_amount,
        currency=beat.currency,
        expires_at=expires_at,
        binding=binding,
        beat_checked_at=beat.checked_at,
        rationale=(
            "Assigned a Price Beat code that Particular Audience provisioned in the retailer promo engine. "
            + SUBMISSION_NOTE
        ),
        submit_via=list(_SUBMIT_VIA),
        api_status=0,
        api_type=api_type,
    )


def issue_coupon(
    settings: PriceBeatSettings,
    store: DecisionStore,
    product_url: str,
    customer_id: str,
    sku: Optional[str] = None,
    *,
    http_get: Callable[..., Any] = requests.get,
    now: Optional[float] = None,
) -> PriceBeatCoupon:
    url = product_url.strip()
    retailer = "demo" if settings.demo else (settings.retailer or "")
    if settings.demo:
        return _coupon_refusal(
            url,
            retailer,
            SIMULATION_NOTICE + " Demo mode does not assign a coupon and does not call the coupon API.",
            sku=sku,
            simulation=True,
        )
    blocked = settings.live_block_reason()
    if blocked:
        return _coupon_refusal(url, retailer, f"Coupon tool is not configured ({blocked}).", sku=sku)
    if not customer_id or not customer_id.strip():
        return _coupon_refusal(url, retailer, "customer_id is required by the Price Beat coupon API (query parameter c).", sku=sku)
    moment = time.time() if now is None else now
    beat = store.fresh_beat(url, now=moment, ttl=settings.ttl_seconds or 0)
    if beat is None:
        return _coupon_refusal(
            url,
            retailer,
            "A fresh beat decision for this URL is required. Call check_price_beat and receive decision beat before assigning a code.",
            sku=sku,
        )
    if sku and beat.sku and sku.strip() != beat.sku:
        return _coupon_refusal(url, retailer, "sku does not match the fresh beat decision for this URL.", sku=sku)
    discount = to_decimal(beat.discount_amount)
    if discount is None or discount <= 0:
        return _coupon_refusal(url, retailer, "The beat decision has no positive discount to assign.", sku=beat.sku)
    endpoint, params, headers = build_coupon_request(settings, discount, customer_id.strip())
    status, body, error = _call_json(http_get, endpoint, params, headers)
    if error and status == 0:
        return interpret_coupon(http_status=0, body=None, beat=beat, transport_error=error)
    if error == "response was not JSON":
        return interpret_coupon(http_status=status, body=None, beat=beat, transport_error="response was not JSON")
    return interpret_coupon(http_status=status, body=body, beat=beat)


def run_check(
    settings: PriceBeatSettings,
    store: DecisionStore,
    product_url: str,
    current_price: Any = None,
    sku: Optional[str] = None,
    *,
    http_get: Callable[..., Any] = requests.get,
) -> PriceBeatCheck:
    if settings.demo:
        result = demo_price_beat(product_url, current_price, sku)
    else:
        result = live_price_beat(
            settings,
            product_url,
            current_price,
            sku,
            http_get=http_get,
        )
    store.remember(result)
    return result


def register_price_beat_tools(mcp: Any, settings: Optional[PriceBeatSettings] = None) -> list[str]:
    """Register tools when demo mode is on, or when live Price Beat config is complete.

    A missing flag or missing credentials is logged and skipped. Search tools are untouched.
    The coupon tool is registered only when PRICE_BEAT_ENABLE_COUPONS is also on.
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
                logger.warning(
                    "PRICE_BEAT_ENABLE_COUPONS is on, but check_price_beat is not registered, so no coupon tool was added."
                )
            return names

        store = DecisionStore()
        if resolved.demo:
            logger.info("Price Beat demo tool registered (simulation, no network).")
        else:
            logger.info("Price Beat tool registered (auth=%s).", resolved.auth_mode)

        @mcp.tool("check_price_beat")
        async def check_price_beat(
            product_url: str,
            current_price: Optional[float] = None,
            sku: Optional[str] = None,
        ) -> PriceBeatCheck:
            """Decide whether to beat, match, affirm, or hold a product price.

            product_url is the product page URL sent to the Price Beat API.
            current_price is optional. When it is set and it differs from the feed
            price, the decision is hold and no offer is returned.
            This tool does not change a price and does not assign a coupon.
            A later code, if one is assigned, is submitted by the agent as
            discounts.codes on ACP or UCP, or in the retailer checkout. The retailer
            redeems it.
            """

            return run_check(resolved, store, product_url, current_price, sku)

        names.append("check_price_beat")

        if resolved.coupons:
            @mcp.tool("issue_price_beat_coupon")
            async def issue_price_beat_coupon(
                product_url: str,
                customer_id: str,
                sku: Optional[str] = None,
            ) -> PriceBeatCoupon:
                """Assign a Price Beat code PA has already provisioned in the retailer promo engine.

                Financial write. Use only in a trusted retailer-controlled checkout context.
                Requires a fresh beat decision for this same product_url from check_price_beat.
                The code comes from the PA coupon API. This tool does not invent a code and does
                not redeem it. Submit the returned code as discounts.codes on an ACP or UCP
                checkout, or in the retailer's own checkout. The retailer redeems it.
                customer_id is the coupon API's c parameter. There is no mark-as-used call.
                """

                return issue_coupon(resolved, store, product_url, customer_id, sku)

            names.append("issue_price_beat_coupon")
            logger.warning(
                "issue_price_beat_coupon is enabled. It assigns a PA-provisioned code. "
                "The agent must not redeem it."
            )
        return names
    except Exception:
        logger.exception("Price Beat registration failed. Search tools are unchanged.")
        return []
