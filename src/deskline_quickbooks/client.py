"""Sync and async Deskline QuickBooks Desktop clients.

Zero runtime dependencies: the sync client uses ``urllib.request``
from the standard library, and the async client runs the same
transport in an executor unless you pass your own async transport.

A transport is any callable with this shape::

    transport(method, url, headers, body_bytes, timeout_seconds)
        -> (status, response_headers, response_body_bytes)

Response header names may use any case. A transport raises an
exception for network-level failures; HTTP error statuses are
returned, not raised.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.utils import parsedate_to_datetime
from typing import (
    Any, AsyncIterator, Awaitable, Callable, Dict, Iterator, List,
    Mapping, Optional, Tuple, Union,
)

from .errors import APIConnectionError, APIConnectionTimeoutError, DesklineError

__version__ = "0.1.0"

Transport = Callable[
    [str, str, Dict[str, str], Optional[bytes], float],
    Tuple[int, Mapping[str, str], bytes],
]
AsyncTransport = Callable[
    [str, str, Dict[str, str], Optional[bytes], float],
    Awaitable[Tuple[int, Mapping[str, str], bytes]],
]

# An idempotency key argument: None generates one (the default on
# writes), a string uses that key, False opts out and sends no key.
IdempotencyKey = Union[str, bool, None]

RECORD_TYPES = (
    "customers", "items", "invoices", "payments",
    "vendors", "bills", "bill-payments", "accounts",
    "classes", "terms", "estimates", "sales-orders",
    "sales-receipts", "credit-memos", "purchase-orders", "employees",
    "customer-types", "vendor-types", "job-types", "sales-reps",
    "sales-tax-codes", "payment-methods", "ship-methods", "currencies",
    "price-levels", "checks", "deposits", "journal-entries",
    "transfers", "vendor-credits", "item-receipts", "other-names",
    "customer-messages", "vehicles", "date-driven-terms", "credit-card-charges",
    "credit-card-credits", "charges", "time-trackings", "sales-tax-payment-checks",
    "bill-payment-credit-cards", "ar-refund-credit-cards", "vehicle-mileages", "inventory-adjustments",
    "build-assemblies", "inventory-transfers", "liability-adjustments", "ytd-adjustments",
    "billing-rates", "payroll-wage-items", "payroll-non-wage-items", "inventory-sites",
    "inventory-site-locations", "unit-of-measure-sets", "workers-comp-codes", "to-dos",
    "company", "host", "preferences", "special-accounts",
    "item-sites", "deleted-lists", "deleted-transactions",
)

REPORT_TYPES = (
    "profit-and-loss", "balance-sheet", "trial-balance", "general-ledger",
    "ar-aging", "ap-aging", "sales-by-customer", "sales-by-item",
    "purchases-by-vendor", "purchases-by-account", "inventory-valuation", "inventory-stock-status",
    "job-profitability", "budget-vs-actual", "open-sales-orders", "open-purchase-orders",
    "profit-and-loss-by-class", "profit-and-loss-by-month", "profit-and-loss-by-quarter", "profit-and-loss-by-year",
    "cash-flow-summary", "cash-flow-by-month", "cash-flow-by-account", "general-ledger-by-account",
    "income-by-account", "expenses-by-account", "expenses-by-vendor", "expenses-by-class",
    "sales-summary", "sales-by-class", "sales-by-sales-rep", "sales-by-customer-type",
    "sales-by-payment-method", "sales-by-terms", "sales-by-month", "sales-by-item-type",
    "customer-sales-detail", "open-invoices", "overdue-invoices", "ar-aging-detail",
    "customer-balance-summary", "customer-ledger", "payments-received-by-customer", "payments-received-by-method",
    "unapplied-payments", "open-credit-memos", "purchases-summary", "purchases-by-item",
    "purchases-by-class", "purchases-by-terms", "purchases-by-month", "purchases-by-vendor-type",
    "open-bills", "overdue-bills", "ap-aging-detail", "vendor-balance-summary",
    "vendor-ledger", "bill-payments-by-method", "unapplied-bill-payments", "open-vendor-credits",
    "purchase-orders-by-item", "item-receipts-by-vendor", "inventory-by-item-type", "inventory-by-account",
    "inventory-negative-stock", "inventory-missing-cost", "inventory-sales-velocity", "item-margin-summary",
    "job-profitability-by-job-type", "job-estimates-vs-actuals", "job-cost-summary", "budget-vs-actual-by-month",
    "budget-vs-actual-by-account", "budget-vs-actual-by-class", "sales-tax-summary", "sales-tax-by-code",
    "sales-tax-by-customer", "payroll-summary-derived", "transaction-list", "transaction-list-by-type",
    "transaction-list-by-status", "transaction-list-by-month", "voided-transactions", "deposits-by-account",
    "journal-entries-by-account", "transfers-by-account", "estimates-by-customer", "sales-orders-by-customer",
    "account-listing", "item-listing",
)

_RETRYABLE_STATUSES = (429, 502, 503, 504)
_DEFAULT_BASE_URL = "https://deskline.dev"


def _urllib_transport(method, url, headers, body, timeout):
    request = urllib.request.Request(url, data=body, method=method)
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()) if err.headers else {}, err.read()


def _query(params: Mapping[str, Any]) -> str:
    pairs = [(k, str(v)) for k, v in params.items() if v is not None]
    return ("?" + urllib.parse.urlencode(pairs)) if pairs else ""


def _segment(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def get_custom_field(record: Mapping[str, Any], name: str) -> Optional[str]:
    """Read one custom field from a record, or None when absent."""
    fields = record.get("customFields")
    if isinstance(fields, Mapping):
        value = fields.get(name)
        return value if isinstance(value, str) else None
    return None


def with_custom_fields(input_data: Mapping[str, Any], fields: Mapping[str, str]) -> Dict[str, Any]:
    """Merge custom fields into an input without dropping existing ones."""
    merged = dict(input_data)
    existing = merged.get("customFields")
    combined: Dict[str, Any] = dict(existing) if isinstance(existing, Mapping) else {}
    combined.update(fields)
    merged["customFields"] = combined
    return merged


class _Base:
    def __init__(self, base_url, api_key, timeout_seconds, max_retries, retry_base_seconds):
        if not api_key:
            raise ValueError(
                "A Deskline API key is required: pass api_key or set DESKLINE_API_KEY.")
        self.base_url = (base_url or _DEFAULT_BASE_URL).rstrip("/")
        self.api_key = api_key
        # Record calls can wait on a Web Connector check-in, so the
        # default timeout is a patient 120 seconds.
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds

    def _prepare(self, method, path, body, idempotency_key):
        headers = {
            "authorization": "Bearer " + self.api_key,
            "content-type": "application/json",
            "accept": "application/json",
            "user-agent": "deskline-quickbooks-desktop-python/" + __version__,
        }
        if method != "GET":
            if isinstance(idempotency_key, str) and idempotency_key:
                headers["idempotency-key"] = idempotency_key
            elif idempotency_key is not False:
                headers["idempotency-key"] = str(uuid.uuid4())
        safe_to_retry = method == "GET" or "idempotency-key" in headers
        payload = None if body is None else json.dumps(body).encode("utf-8")
        return self.base_url + path, headers, payload, safe_to_retry

    def _parse(self, status, headers, raw):
        parsed: Any = {}
        if raw:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = {}
        if 200 <= status < 300:
            return parsed
        lowered = {k.lower(): v for k, v in headers.items()}
        raise DesklineError(status, parsed, lowered.get("x-request-id"))

    def _backoff_seconds(self, attempt, headers):
        if headers:
            lowered = {k.lower(): v for k, v in headers.items()}
            retry_after = lowered.get("retry-after")
            if retry_after:
                try:
                    return min(max(float(retry_after), 0.0), 30.0)
                except ValueError:
                    try:
                        when = parsedate_to_datetime(retry_after)
                    except (TypeError, ValueError):
                        when = None
                    if when is not None:
                        return min(max(when.timestamp() - time.time(), 0.0), 30.0)
        return self.retry_base_seconds * (2 ** attempt) + random.random() * self.retry_base_seconds


def _list_params(limit, cursor, sort, updated_after):
    return {"limit": limit, "cursor": cursor, "sort": sort,
            "updatedAfter": updated_after}

class DesklineQuickBooksClient(_Base):
    """Synchronous client. Server-side only: keep the key out of browsers."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: float = 120.0,
        max_retries: int = 2,
        retry_base_seconds: float = 0.25,
        transport: Optional[Transport] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(
            base_url or os.environ.get("DESKLINE_BASE_URL"),
            api_key or os.environ.get("DESKLINE_API_KEY"),
            timeout_seconds, max_retries, retry_base_seconds)
        self._transport: Transport = transport or _urllib_transport
        self._sleep = sleep_fn

    def _request(self, method, path, body=None, idempotency_key=None):
        url, headers, payload, safe = self._prepare(method, path, body, idempotency_key)
        last_error: Optional[BaseException] = None
        for attempt in range(self.max_retries + 1):
            try:
                status, resp_headers, raw = self._transport(
                    method, url, headers, payload, self.timeout_seconds)
            except Exception as err:
                wrapped = APIConnectionError(
                    "Deskline request did not complete: %s" % (err,))
                wrapped.__cause__ = err
                last_error = wrapped
                if not safe or attempt == self.max_retries:
                    raise wrapped
                self._sleep(self._backoff_seconds(attempt, None))
                continue
            try:
                return self._parse(status, resp_headers, raw)
            except DesklineError as err:
                last_error = err
                if not safe or status not in _RETRYABLE_STATUSES or attempt == self.max_retries:
                    raise
                self._sleep(self._backoff_seconds(attempt, resp_headers))
        assert last_error is not None
        raise last_error

    def request(self, method: str, path: str, body: Optional[Mapping[str, Any]] = None) -> Any:
        """Generic request helper for any documented operation."""
        return self._request(method, path, body)

    def health(self) -> Any:
        """Service health."""
        return self._request("GET", "/health")

    # -- hosted connect -------------------------------------------------
    def list_end_users(self) -> Any:
        return self._request("GET", "/v1/end-users")

    def create_end_user(self, input_data: Mapping[str, Any]) -> Any:
        return self._request("POST", "/v1/end-users", input_data)

    def get_end_user(self, end_user_id: str) -> Any:
        return self._request("GET", "/v1/end-users/%s" % _segment(end_user_id))

    def update_end_user(self, end_user_id: str, input_data: Mapping[str, Any]) -> Any:
        return self._request("PATCH", "/v1/end-users/%s" % _segment(end_user_id), input_data)

    def delete_end_user(self, end_user_id: str) -> Any:
        return self._request("DELETE", "/v1/end-users/%s" % _segment(end_user_id),
                             {"confirm": True})

    def transfer_end_user(self, end_user_id: str, input_data: Mapping[str, Any]) -> Any:
        return self._request(
            "POST", "/v1/end-users/%s/transfer" % _segment(end_user_id), input_data)

    def create_auth_session(self, input_data: Mapping[str, Any]) -> Any:
        """Create a hosted connect session and send the end user to its URL."""
        return self._request("POST", "/v1/auth-sessions", input_data)

    def list_auth_sessions(self) -> Any:
        return self._request("GET", "/v1/auth-sessions")

    def get_auth_session(self, session_id: str) -> Any:
        return self._request("GET", "/v1/auth-sessions/%s" % _segment(session_id))

    def revoke_auth_session(self, session_id: str) -> Any:
        return self._request(
            "POST", "/v1/auth-sessions/%s/revoke" % _segment(session_id), {})

    def regenerate_auth_session(self, session_id: str) -> Any:
        return self._request(
            "POST", "/v1/auth-sessions/%s/regenerate" % _segment(session_id), {})

    # -- connections and records ---------------------------------------
    def list_connections(self) -> Any:
        return self._request("GET", "/v1/connections")

    def for_connection(self, connection_id: str) -> "BoundConnection":
        """Bind to one connection so record calls cannot mix up company files."""
        return BoundConnection(self, connection_id)

    def list_records(self, connection_id, record_type, limit=None, cursor=None,
                     sort=None, updated_after=None):
        path = "/v1/connections/%s/%s" % (_segment(connection_id), record_type)
        return self._request(
            "GET", path + _query(_list_params(limit, cursor, sort, updated_after)))

    def get_record(self, connection_id, record_type, record_id):
        return self._request(
            "GET", "/v1/connections/%s/%s/%s"
            % (_segment(connection_id), record_type, _segment(record_id)))

    def create_record(self, connection_id, record_type, input_data, idempotency_key=None):
        return self._request(
            "POST", "/v1/connections/%s/%s" % (_segment(connection_id), record_type),
            input_data, idempotency_key)

    def update_record(self, connection_id, record_type, record_id, input_data):
        """Update a record. ``input_data`` must carry the current editSequence."""
        return self._request(
            "PATCH", "/v1/connections/%s/%s/%s"
            % (_segment(connection_id), record_type, _segment(record_id)), input_data)

    def void_record(self, connection_id, record_type, record_id, edit_sequence):
        return self._request(
            "POST", "/v1/connections/%s/%s/%s/void"
            % (_segment(connection_id), record_type, _segment(record_id)),
            {"editSequence": edit_sequence, "confirm": True})

    def delete_record(self, connection_id, record_type, record_id, edit_sequence):
        """Delete with safeguards: delete-scoped key, confirm, editSequence."""
        return self._request(
            "DELETE", "/v1/connections/%s/%s/%s"
            % (_segment(connection_id), record_type, _segment(record_id)),
            {"editSequence": edit_sequence, "confirm": True})

    def iterate_records(self, connection_id, record_type, limit=None, cursor=None,
                        sort=None, updated_after=None) -> Iterator[Dict[str, Any]]:
        """Yield every record across pages. Stops on an empty page, a
        missing cursor, or a repeated cursor, so it cannot loop forever."""
        current = cursor
        seen = set()
        while True:
            page = self.list_records(
                connection_id, record_type, limit, current, sort, updated_after)
            data = page.get("data") or []
            for record in data:
                yield record
            nxt = page.get("nextCursor")
            if not nxt or not data or nxt in seen:
                return
            seen.add(nxt)
            current = nxt

    def list_all_records(self, connection_id, record_type, **opts) -> List[Dict[str, Any]]:
        return list(self.iterate_records(connection_id, record_type, **opts))

    def set_custom_fields(self, connection_id, record_type, record_id, fields):
        """Merge custom fields into a record without dropping existing ones."""
        return self._request(
            "POST", "/v1/connections/%s/%s/%s/set-custom-fields"
            % (_segment(connection_id), record_type, _segment(record_id)),
            {"fields": dict(fields)})

    def batch(self, connection_id, operations, preview: bool = False):
        """Up to 25 operations against one connection, in order, not
        atomic, per-operation results, no rollback. Preview dry-runs
        every write."""
        body: Dict[str, Any] = {"operations": [dict(op) for op in operations]}
        if preview:
            body["preview"] = True
        return self._request(
            "POST", "/v1/connections/%s/batch" % _segment(connection_id), body)

    def raw_qbxml(self, connection_id, qbxml=None, json_body=None, response_format=None):
        """Raw qbXML passthrough: XML string or JSON tree body. Read
        keys run query qbXML only; non-query passthrough is never
        retried automatically, so a write cannot run twice."""
        body: Dict[str, Any] = {}
        if qbxml is not None:
            body["qbxml"] = qbxml
        if json_body is not None:
            body["json"] = dict(json_body)
        if response_format is not None:
            body["responseFormat"] = response_format
        return self._request(
            "POST", "/v1/connections/%s/raw-qbxml" % _segment(connection_id), body)

    def list_reports(self, connection_id) -> Any:
        return self._request(
            "GET", "/v1/connections/%s/reports" % _segment(connection_id))

    def get_report(self, connection_id, report_type, **params) -> Any:
        return self._request(
            "GET", "/v1/connections/%s/reports/%s" % (
                _segment(connection_id), _segment(report_type)) + _query(params))

    def list_changes(self, connection_id, limit=None, cursor=None) -> Any:
        """The opt-in per-connection change feed (90 day retention)."""
        return self._request(
            "GET", "/v1/connections/%s/changes" % _segment(connection_id)
            + _query({"limit": limit, "cursor": cursor}))

    # -- webhooks --------------------------------------------------------
    def list_webhook_endpoints(self) -> Any:
        return self._request("GET", "/v1/webhook-endpoints")

    def create_webhook_endpoint(self, input_data) -> Any:
        """Create a webhook endpoint. The signing secret is shown once."""
        return self._request("POST", "/v1/webhook-endpoints", input_data)

    def get_webhook_endpoint(self, endpoint_id) -> Any:
        return self._request("GET", "/v1/webhook-endpoints/%s" % _segment(endpoint_id))

    def update_webhook_endpoint(self, endpoint_id, input_data) -> Any:
        return self._request(
            "PATCH", "/v1/webhook-endpoints/%s" % _segment(endpoint_id), input_data)

    def delete_webhook_endpoint(self, endpoint_id) -> Any:
        return self._request(
            "DELETE", "/v1/webhook-endpoints/%s" % _segment(endpoint_id))

    def test_webhook_endpoint(self, endpoint_id) -> Any:
        return self._request(
            "POST", "/v1/webhook-endpoints/%s/test" % _segment(endpoint_id), {})

    def rotate_webhook_secret(self, endpoint_id) -> Any:
        return self._request(
            "POST", "/v1/webhook-endpoints/%s/rotate-secret" % _segment(endpoint_id), {})

    def list_webhook_deliveries(self) -> Any:
        return self._request("GET", "/v1/webhook-deliveries")

    def retry_webhook_delivery(self, delivery_id) -> Any:
        return self._request(
            "POST", "/v1/webhook-deliveries/%s/retry" % _segment(delivery_id), {})

    def replay_webhook_delivery(self, delivery_id) -> Any:
        return self._request(
            "POST", "/v1/webhook-deliveries/%s/replay" % _segment(delivery_id), {})

    def list_webhook_events(self) -> Any:
        return self._request("GET", "/v1/webhook-events")

    # -- typed per-type wrappers ----------------------------------------
    def list_customers(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "customers", **opts)
    def get_customer(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "customers", record_id)
    def create_customer(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "customers", input_data, idempotency_key)
    def update_customer(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "customers", record_id, input_data)
    def delete_customer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "customers", record_id, edit_sequence)
    def list_items(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "items", **opts)
    def get_item(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "items", record_id)
    def create_item(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "items", input_data, idempotency_key)
    def update_item(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "items", record_id, input_data)
    def delete_item(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "items", record_id, edit_sequence)
    def list_invoices(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "invoices", **opts)
    def get_invoice(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "invoices", record_id)
    def create_invoice(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "invoices", input_data, idempotency_key)
    def update_invoice(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "invoices", record_id, input_data)
    def void_invoice(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "invoices", record_id, edit_sequence)
    def delete_invoice(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "invoices", record_id, edit_sequence)
    def list_payments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "payments", **opts)
    def get_payment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "payments", record_id)
    def create_payment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "payments", input_data, idempotency_key)
    def update_payment(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "payments", record_id, input_data)
    def void_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "payments", record_id, edit_sequence)
    def delete_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "payments", record_id, edit_sequence)
    def list_vendors(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "vendors", **opts)
    def get_vendor(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "vendors", record_id)
    def create_vendor(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "vendors", input_data, idempotency_key)
    def update_vendor(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "vendors", record_id, input_data)
    def delete_vendor(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "vendors", record_id, edit_sequence)
    def list_bills(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "bills", **opts)
    def get_bill(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "bills", record_id)
    def create_bill(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "bills", input_data, idempotency_key)
    def update_bill(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "bills", record_id, input_data)
    def void_bill(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "bills", record_id, edit_sequence)
    def delete_bill(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "bills", record_id, edit_sequence)
    def list_bill_payments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "bill-payments", **opts)
    def get_bill_payment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "bill-payments", record_id)
    def create_bill_payment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "bill-payments", input_data, idempotency_key)
    def update_bill_payment(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "bill-payments", record_id, input_data)
    def void_bill_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "bill-payments", record_id, edit_sequence)
    def delete_bill_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "bill-payments", record_id, edit_sequence)
    def list_accounts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "accounts", **opts)
    def get_account(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "accounts", record_id)
    def create_account(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "accounts", input_data, idempotency_key)
    def update_account(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "accounts", record_id, input_data)
    def delete_account(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "accounts", record_id, edit_sequence)
    def list_classes(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "classes", **opts)
    def get_classe(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "classes", record_id)
    def create_classe(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "classes", input_data, idempotency_key)
    def update_classe(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "classes", record_id, input_data)
    def delete_classe(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "classes", record_id, edit_sequence)
    def list_terms(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "terms", **opts)
    def get_term(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "terms", record_id)
    def create_term(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "terms", input_data, idempotency_key)
    def update_term(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "terms", record_id, input_data)
    def delete_term(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "terms", record_id, edit_sequence)
    def list_estimates(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "estimates", **opts)
    def get_estimate(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "estimates", record_id)
    def create_estimate(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "estimates", input_data, idempotency_key)
    def update_estimate(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "estimates", record_id, input_data)
    def delete_estimate(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "estimates", record_id, edit_sequence)
    def list_sales_orders(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "sales-orders", **opts)
    def get_sales_order(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "sales-orders", record_id)
    def create_sales_order(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "sales-orders", input_data, idempotency_key)
    def update_sales_order(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "sales-orders", record_id, input_data)
    def delete_sales_order(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "sales-orders", record_id, edit_sequence)
    def list_sales_receipts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "sales-receipts", **opts)
    def get_sales_receipt(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "sales-receipts", record_id)
    def create_sales_receipt(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "sales-receipts", input_data, idempotency_key)
    def update_sales_receipt(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "sales-receipts", record_id, input_data)
    def void_sales_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "sales-receipts", record_id, edit_sequence)
    def delete_sales_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "sales-receipts", record_id, edit_sequence)
    def list_credit_memos(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "credit-memos", **opts)
    def get_credit_memo(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "credit-memos", record_id)
    def create_credit_memo(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "credit-memos", input_data, idempotency_key)
    def update_credit_memo(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "credit-memos", record_id, input_data)
    def void_credit_memo(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "credit-memos", record_id, edit_sequence)
    def delete_credit_memo(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "credit-memos", record_id, edit_sequence)
    def list_purchase_orders(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "purchase-orders", **opts)
    def get_purchase_order(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "purchase-orders", record_id)
    def create_purchase_order(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "purchase-orders", input_data, idempotency_key)
    def update_purchase_order(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "purchase-orders", record_id, input_data)
    def delete_purchase_order(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "purchase-orders", record_id, edit_sequence)
    def list_employees(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "employees", **opts)
    def get_employee(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "employees", record_id)
    def create_employee(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "employees", input_data, idempotency_key)
    def update_employee(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "employees", record_id, input_data)
    def delete_employee(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "employees", record_id, edit_sequence)
    def list_customer_types(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "customer-types", **opts)
    def get_customer_type(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "customer-types", record_id)
    def create_customer_type(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "customer-types", input_data, idempotency_key)
    def update_customer_type(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "customer-types", record_id, input_data)
    def delete_customer_type(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "customer-types", record_id, edit_sequence)
    def list_vendor_types(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "vendor-types", **opts)
    def get_vendor_type(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "vendor-types", record_id)
    def create_vendor_type(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "vendor-types", input_data, idempotency_key)
    def update_vendor_type(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "vendor-types", record_id, input_data)
    def delete_vendor_type(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "vendor-types", record_id, edit_sequence)
    def list_job_types(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "job-types", **opts)
    def get_job_type(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "job-types", record_id)
    def create_job_type(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "job-types", input_data, idempotency_key)
    def update_job_type(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "job-types", record_id, input_data)
    def delete_job_type(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "job-types", record_id, edit_sequence)
    def list_sales_reps(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "sales-reps", **opts)
    def get_sales_rep(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "sales-reps", record_id)
    def create_sales_rep(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "sales-reps", input_data, idempotency_key)
    def update_sales_rep(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "sales-reps", record_id, input_data)
    def delete_sales_rep(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "sales-reps", record_id, edit_sequence)
    def list_sales_tax_codes(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "sales-tax-codes", **opts)
    def get_sales_tax_code(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "sales-tax-codes", record_id)
    def create_sales_tax_code(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "sales-tax-codes", input_data, idempotency_key)
    def update_sales_tax_code(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "sales-tax-codes", record_id, input_data)
    def delete_sales_tax_code(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "sales-tax-codes", record_id, edit_sequence)
    def list_payment_methods(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "payment-methods", **opts)
    def get_payment_method(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "payment-methods", record_id)
    def create_payment_method(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "payment-methods", input_data, idempotency_key)
    def update_payment_method(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "payment-methods", record_id, input_data)
    def delete_payment_method(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "payment-methods", record_id, edit_sequence)
    def list_ship_methods(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "ship-methods", **opts)
    def get_ship_method(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "ship-methods", record_id)
    def create_ship_method(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "ship-methods", input_data, idempotency_key)
    def update_ship_method(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "ship-methods", record_id, input_data)
    def delete_ship_method(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "ship-methods", record_id, edit_sequence)
    def list_currencies(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "currencies", **opts)
    def get_currency(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "currencies", record_id)
    def create_currency(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "currencies", input_data, idempotency_key)
    def update_currency(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "currencies", record_id, input_data)
    def delete_currency(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "currencies", record_id, edit_sequence)
    def list_price_levels(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "price-levels", **opts)
    def get_price_level(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "price-levels", record_id)
    def create_price_level(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "price-levels", input_data, idempotency_key)
    def update_price_level(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "price-levels", record_id, input_data)
    def delete_price_level(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "price-levels", record_id, edit_sequence)
    def list_checks(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "checks", **opts)
    def get_check(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "checks", record_id)
    def create_check(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "checks", input_data, idempotency_key)
    def update_check(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "checks", record_id, input_data)
    def void_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "checks", record_id, edit_sequence)
    def delete_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "checks", record_id, edit_sequence)
    def list_deposits(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "deposits", **opts)
    def get_deposit(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "deposits", record_id)
    def create_deposit(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "deposits", input_data, idempotency_key)
    def update_deposit(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "deposits", record_id, input_data)
    def void_deposit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "deposits", record_id, edit_sequence)
    def delete_deposit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "deposits", record_id, edit_sequence)
    def list_journal_entries(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "journal-entries", **opts)
    def get_journal_entry(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "journal-entries", record_id)
    def create_journal_entry(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "journal-entries", input_data, idempotency_key)
    def update_journal_entry(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "journal-entries", record_id, input_data)
    def void_journal_entry(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "journal-entries", record_id, edit_sequence)
    def delete_journal_entry(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "journal-entries", record_id, edit_sequence)
    def list_transfers(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "transfers", **opts)
    def get_transfer(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "transfers", record_id)
    def create_transfer(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "transfers", input_data, idempotency_key)
    def update_transfer(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "transfers", record_id, input_data)
    def void_transfer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "transfers", record_id, edit_sequence)
    def delete_transfer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "transfers", record_id, edit_sequence)
    def list_vendor_credits(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "vendor-credits", **opts)
    def get_vendor_credit(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "vendor-credits", record_id)
    def create_vendor_credit(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "vendor-credits", input_data, idempotency_key)
    def update_vendor_credit(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "vendor-credits", record_id, input_data)
    def void_vendor_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "vendor-credits", record_id, edit_sequence)
    def delete_vendor_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "vendor-credits", record_id, edit_sequence)
    def list_item_receipts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "item-receipts", **opts)
    def get_item_receipt(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "item-receipts", record_id)
    def create_item_receipt(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "item-receipts", input_data, idempotency_key)
    def update_item_receipt(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "item-receipts", record_id, input_data)
    def void_item_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "item-receipts", record_id, edit_sequence)
    def delete_item_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "item-receipts", record_id, edit_sequence)
    def list_other_names(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "other-names", **opts)
    def get_other_name(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "other-names", record_id)
    def create_other_name(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "other-names", input_data, idempotency_key)
    def update_other_name(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "other-names", record_id, input_data)
    def delete_other_name(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "other-names", record_id, edit_sequence)
    def list_customer_messages(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "customer-messages", **opts)
    def get_customer_message(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "customer-messages", record_id)
    def create_customer_message(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "customer-messages", input_data, idempotency_key)
    def update_customer_message(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "customer-messages", record_id, input_data)
    def delete_customer_message(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "customer-messages", record_id, edit_sequence)
    def list_vehicles(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "vehicles", **opts)
    def get_vehicle(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "vehicles", record_id)
    def create_vehicle(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "vehicles", input_data, idempotency_key)
    def update_vehicle(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "vehicles", record_id, input_data)
    def delete_vehicle(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "vehicles", record_id, edit_sequence)
    def list_date_driven_terms(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "date-driven-terms", **opts)
    def get_date_driven_term(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "date-driven-terms", record_id)
    def create_date_driven_term(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "date-driven-terms", input_data, idempotency_key)
    def update_date_driven_term(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "date-driven-terms", record_id, input_data)
    def delete_date_driven_term(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "date-driven-terms", record_id, edit_sequence)
    def list_credit_card_charges(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "credit-card-charges", **opts)
    def get_credit_card_charge(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "credit-card-charges", record_id)
    def create_credit_card_charge(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "credit-card-charges", input_data, idempotency_key)
    def update_credit_card_charge(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "credit-card-charges", record_id, input_data)
    def void_credit_card_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "credit-card-charges", record_id, edit_sequence)
    def delete_credit_card_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "credit-card-charges", record_id, edit_sequence)
    def list_credit_card_credits(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "credit-card-credits", **opts)
    def get_credit_card_credit(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "credit-card-credits", record_id)
    def create_credit_card_credit(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "credit-card-credits", input_data, idempotency_key)
    def update_credit_card_credit(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "credit-card-credits", record_id, input_data)
    def void_credit_card_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "credit-card-credits", record_id, edit_sequence)
    def delete_credit_card_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "credit-card-credits", record_id, edit_sequence)
    def list_charges(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "charges", **opts)
    def get_charge(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "charges", record_id)
    def create_charge(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "charges", input_data, idempotency_key)
    def update_charge(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "charges", record_id, input_data)
    def void_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "charges", record_id, edit_sequence)
    def delete_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "charges", record_id, edit_sequence)
    def list_time_trackings(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "time-trackings", **opts)
    def get_time_tracking(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "time-trackings", record_id)
    def create_time_tracking(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "time-trackings", input_data, idempotency_key)
    def update_time_tracking(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "time-trackings", record_id, input_data)
    def delete_time_tracking(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "time-trackings", record_id, edit_sequence)
    def list_sales_tax_payment_checks(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "sales-tax-payment-checks", **opts)
    def get_sales_tax_payment_check(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "sales-tax-payment-checks", record_id)
    def create_sales_tax_payment_check(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "sales-tax-payment-checks", input_data, idempotency_key)
    def update_sales_tax_payment_check(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "sales-tax-payment-checks", record_id, input_data)
    def void_sales_tax_payment_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "sales-tax-payment-checks", record_id, edit_sequence)
    def delete_sales_tax_payment_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "sales-tax-payment-checks", record_id, edit_sequence)
    def list_bill_payment_credit_cards(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "bill-payment-credit-cards", **opts)
    def get_bill_payment_credit_card(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "bill-payment-credit-cards", record_id)
    def create_bill_payment_credit_card(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "bill-payment-credit-cards", input_data, idempotency_key)
    def update_bill_payment_credit_card(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "bill-payment-credit-cards", record_id, input_data)
    def void_bill_payment_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "bill-payment-credit-cards", record_id, edit_sequence)
    def delete_bill_payment_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "bill-payment-credit-cards", record_id, edit_sequence)
    def list_ar_refund_credit_cards(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "ar-refund-credit-cards", **opts)
    def get_ar_refund_credit_card(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "ar-refund-credit-cards", record_id)
    def create_ar_refund_credit_card(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "ar-refund-credit-cards", input_data, idempotency_key)
    def update_ar_refund_credit_card(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "ar-refund-credit-cards", record_id, input_data)
    def void_ar_refund_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.void_record(connection_id, "ar-refund-credit-cards", record_id, edit_sequence)
    def delete_ar_refund_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "ar-refund-credit-cards", record_id, edit_sequence)
    def list_vehicle_mileages(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "vehicle-mileages", **opts)
    def get_vehicle_mileage(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "vehicle-mileages", record_id)
    def create_vehicle_mileage(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "vehicle-mileages", input_data, idempotency_key)
    def update_vehicle_mileage(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "vehicle-mileages", record_id, input_data)
    def delete_vehicle_mileage(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "vehicle-mileages", record_id, edit_sequence)
    def list_inventory_adjustments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "inventory-adjustments", **opts)
    def get_inventory_adjustment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "inventory-adjustments", record_id)
    def create_inventory_adjustment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "inventory-adjustments", input_data, idempotency_key)
    def delete_inventory_adjustment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "inventory-adjustments", record_id, edit_sequence)
    def list_build_assemblies(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "build-assemblies", **opts)
    def get_build_assembly(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "build-assemblies", record_id)
    def create_build_assembly(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "build-assemblies", input_data, idempotency_key)
    def delete_build_assembly(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "build-assemblies", record_id, edit_sequence)
    def list_inventory_transfers(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "inventory-transfers", **opts)
    def get_inventory_transfer(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "inventory-transfers", record_id)
    def create_inventory_transfer(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "inventory-transfers", input_data, idempotency_key)
    def delete_inventory_transfer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "inventory-transfers", record_id, edit_sequence)
    def list_liability_adjustments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "liability-adjustments", **opts)
    def get_liability_adjustment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "liability-adjustments", record_id)
    def create_liability_adjustment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "liability-adjustments", input_data, idempotency_key)
    def delete_liability_adjustment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "liability-adjustments", record_id, edit_sequence)
    def list_ytd_adjustments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "ytd-adjustments", **opts)
    def get_ytd_adjustment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "ytd-adjustments", record_id)
    def create_ytd_adjustment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "ytd-adjustments", input_data, idempotency_key)
    def delete_ytd_adjustment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "ytd-adjustments", record_id, edit_sequence)
    def list_billing_rates(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "billing-rates", **opts)
    def get_billing_rate(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "billing-rates", record_id)
    def create_billing_rate(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "billing-rates", input_data, idempotency_key)
    def update_billing_rate(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "billing-rates", record_id, input_data)
    def delete_billing_rate(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "billing-rates", record_id, edit_sequence)
    def list_payroll_wage_items(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "payroll-wage-items", **opts)
    def get_payroll_wage_item(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "payroll-wage-items", record_id)
    def create_payroll_wage_item(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "payroll-wage-items", input_data, idempotency_key)
    def update_payroll_wage_item(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "payroll-wage-items", record_id, input_data)
    def delete_payroll_wage_item(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "payroll-wage-items", record_id, edit_sequence)
    def list_payroll_non_wage_items(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "payroll-non-wage-items", **opts)
    def get_payroll_non_wage_item(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "payroll-non-wage-items", record_id)
    def create_payroll_non_wage_item(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "payroll-non-wage-items", input_data, idempotency_key)
    def update_payroll_non_wage_item(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "payroll-non-wage-items", record_id, input_data)
    def delete_payroll_non_wage_item(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "payroll-non-wage-items", record_id, edit_sequence)
    def list_inventory_sites(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "inventory-sites", **opts)
    def get_inventory_site(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "inventory-sites", record_id)
    def create_inventory_site(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "inventory-sites", input_data, idempotency_key)
    def update_inventory_site(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "inventory-sites", record_id, input_data)
    def delete_inventory_site(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "inventory-sites", record_id, edit_sequence)
    def list_inventory_site_locations(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "inventory-site-locations", **opts)
    def get_inventory_site_location(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "inventory-site-locations", record_id)
    def create_inventory_site_location(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "inventory-site-locations", input_data, idempotency_key)
    def update_inventory_site_location(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "inventory-site-locations", record_id, input_data)
    def delete_inventory_site_location(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "inventory-site-locations", record_id, edit_sequence)
    def list_unit_of_measure_sets(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "unit-of-measure-sets", **opts)
    def get_unit_of_measure_set(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "unit-of-measure-sets", record_id)
    def create_unit_of_measure_set(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "unit-of-measure-sets", input_data, idempotency_key)
    def update_unit_of_measure_set(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "unit-of-measure-sets", record_id, input_data)
    def delete_unit_of_measure_set(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "unit-of-measure-sets", record_id, edit_sequence)
    def list_workers_comp_codes(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "workers-comp-codes", **opts)
    def get_workers_comp_code(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "workers-comp-codes", record_id)
    def create_workers_comp_code(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "workers-comp-codes", input_data, idempotency_key)
    def update_workers_comp_code(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "workers-comp-codes", record_id, input_data)
    def delete_workers_comp_code(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "workers-comp-codes", record_id, edit_sequence)
    def list_to_dos(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "to-dos", **opts)
    def get_to_do(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "to-dos", record_id)
    def create_to_do(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self.create_record(connection_id, "to-dos", input_data, idempotency_key)
    def update_to_do(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self.update_record(connection_id, "to-dos", record_id, input_data)
    def delete_to_do(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self.delete_record(connection_id, "to-dos", record_id, edit_sequence)
    def list_company(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "company", **opts)
    def get_company(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "company", record_id)
    def list_host(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "host", **opts)
    def get_host(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "host", record_id)
    def list_preferences(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "preferences", **opts)
    def get_preference(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "preferences", record_id)
    def list_special_accounts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "special-accounts", **opts)
    def get_special_account(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "special-accounts", record_id)
    def list_item_sites(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "item-sites", **opts)
    def get_item_site(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "item-sites", record_id)
    def list_deleted_lists(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "deleted-lists", **opts)
    def get_deleted_list(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "deleted-lists", record_id)
    def list_deleted_transactions(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return self.list_records(connection_id, "deleted-transactions", **opts)
    def get_deleted_transaction(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return self.get_record(connection_id, "deleted-transactions", record_id)
class BoundConnection:
    """A client bound to one connection (one company file)."""

    def __init__(self, client: DesklineQuickBooksClient, connection_id: str) -> None:
        self._client = client
        self.connection_id = connection_id

    def list_records(self, record_type, **opts):
        return self._client.list_records(self.connection_id, record_type, **opts)

    def get_record(self, record_type, record_id):
        return self._client.get_record(self.connection_id, record_type, record_id)

    def create_record(self, record_type, input_data, idempotency_key=None):
        return self._client.create_record(
            self.connection_id, record_type, input_data, idempotency_key)

    def update_record(self, record_type, record_id, input_data):
        return self._client.update_record(
            self.connection_id, record_type, record_id, input_data)

    def void_record(self, record_type, record_id, edit_sequence):
        return self._client.void_record(
            self.connection_id, record_type, record_id, edit_sequence)

    def delete_record(self, record_type, record_id, edit_sequence):
        return self._client.delete_record(
            self.connection_id, record_type, record_id, edit_sequence)

    def iterate_records(self, record_type, **opts):
        return self._client.iterate_records(self.connection_id, record_type, **opts)

    def list_all_records(self, record_type, **opts):
        return self._client.list_all_records(self.connection_id, record_type, **opts)

    def set_custom_fields(self, record_type, record_id, fields):
        return self._client.set_custom_fields(
            self.connection_id, record_type, record_id, fields)

    def batch(self, operations, preview: bool = False):
        return self._client.batch(self.connection_id, operations, preview)

    def raw_qbxml(self, **kwargs):
        return self._client.raw_qbxml(self.connection_id, **kwargs)

    def list_reports(self):
        return self._client.list_reports(self.connection_id)

    def get_report(self, report_type, **params):
        return self._client.get_report(self.connection_id, report_type, **params)

    def list_changes(self, **opts):
        return self._client.list_changes(self.connection_id, **opts)

    def list_customers(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_customers(self.connection_id, **opts)
    def get_customer(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_customer(self.connection_id, record_id)
    def create_customer(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_customer(self.connection_id, input_data, idempotency_key)
    def update_customer(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_customer(self.connection_id, record_id, input_data)
    def delete_customer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_customer(self.connection_id, record_id, edit_sequence)
    def list_items(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_items(self.connection_id, **opts)
    def get_item(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_item(self.connection_id, record_id)
    def create_item(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_item(self.connection_id, input_data, idempotency_key)
    def update_item(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_item(self.connection_id, record_id, input_data)
    def delete_item(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_item(self.connection_id, record_id, edit_sequence)
    def list_invoices(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_invoices(self.connection_id, **opts)
    def get_invoice(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_invoice(self.connection_id, record_id)
    def create_invoice(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_invoice(self.connection_id, input_data, idempotency_key)
    def update_invoice(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_invoice(self.connection_id, record_id, input_data)
    def void_invoice(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_invoice(self.connection_id, record_id, edit_sequence)
    def delete_invoice(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_invoice(self.connection_id, record_id, edit_sequence)
    def list_payments(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_payments(self.connection_id, **opts)
    def get_payment(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_payment(self.connection_id, record_id)
    def create_payment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_payment(self.connection_id, input_data, idempotency_key)
    def update_payment(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_payment(self.connection_id, record_id, input_data)
    def void_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_payment(self.connection_id, record_id, edit_sequence)
    def delete_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_payment(self.connection_id, record_id, edit_sequence)
    def list_vendors(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_vendors(self.connection_id, **opts)
    def get_vendor(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_vendor(self.connection_id, record_id)
    def create_vendor(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_vendor(self.connection_id, input_data, idempotency_key)
    def update_vendor(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_vendor(self.connection_id, record_id, input_data)
    def delete_vendor(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_vendor(self.connection_id, record_id, edit_sequence)
    def list_bills(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_bills(self.connection_id, **opts)
    def get_bill(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_bill(self.connection_id, record_id)
    def create_bill(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_bill(self.connection_id, input_data, idempotency_key)
    def update_bill(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_bill(self.connection_id, record_id, input_data)
    def void_bill(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_bill(self.connection_id, record_id, edit_sequence)
    def delete_bill(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_bill(self.connection_id, record_id, edit_sequence)
    def list_bill_payments(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_bill_payments(self.connection_id, **opts)
    def get_bill_payment(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_bill_payment(self.connection_id, record_id)
    def create_bill_payment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_bill_payment(self.connection_id, input_data, idempotency_key)
    def update_bill_payment(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_bill_payment(self.connection_id, record_id, input_data)
    def void_bill_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_bill_payment(self.connection_id, record_id, edit_sequence)
    def delete_bill_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_bill_payment(self.connection_id, record_id, edit_sequence)
    def list_accounts(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_accounts(self.connection_id, **opts)
    def get_account(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_account(self.connection_id, record_id)
    def create_account(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_account(self.connection_id, input_data, idempotency_key)
    def update_account(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_account(self.connection_id, record_id, input_data)
    def delete_account(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_account(self.connection_id, record_id, edit_sequence)
    def list_classes(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_classes(self.connection_id, **opts)
    def get_classe(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_classe(self.connection_id, record_id)
    def create_classe(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_classe(self.connection_id, input_data, idempotency_key)
    def update_classe(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_classe(self.connection_id, record_id, input_data)
    def delete_classe(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_classe(self.connection_id, record_id, edit_sequence)
    def list_terms(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_terms(self.connection_id, **opts)
    def get_term(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_term(self.connection_id, record_id)
    def create_term(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_term(self.connection_id, input_data, idempotency_key)
    def update_term(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_term(self.connection_id, record_id, input_data)
    def delete_term(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_term(self.connection_id, record_id, edit_sequence)
    def list_estimates(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_estimates(self.connection_id, **opts)
    def get_estimate(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_estimate(self.connection_id, record_id)
    def create_estimate(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_estimate(self.connection_id, input_data, idempotency_key)
    def update_estimate(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_estimate(self.connection_id, record_id, input_data)
    def delete_estimate(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_estimate(self.connection_id, record_id, edit_sequence)
    def list_sales_orders(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_sales_orders(self.connection_id, **opts)
    def get_sales_order(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_sales_order(self.connection_id, record_id)
    def create_sales_order(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_sales_order(self.connection_id, input_data, idempotency_key)
    def update_sales_order(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_sales_order(self.connection_id, record_id, input_data)
    def delete_sales_order(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_sales_order(self.connection_id, record_id, edit_sequence)
    def list_sales_receipts(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_sales_receipts(self.connection_id, **opts)
    def get_sales_receipt(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_sales_receipt(self.connection_id, record_id)
    def create_sales_receipt(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_sales_receipt(self.connection_id, input_data, idempotency_key)
    def update_sales_receipt(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_sales_receipt(self.connection_id, record_id, input_data)
    def void_sales_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_sales_receipt(self.connection_id, record_id, edit_sequence)
    def delete_sales_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_sales_receipt(self.connection_id, record_id, edit_sequence)
    def list_credit_memos(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_credit_memos(self.connection_id, **opts)
    def get_credit_memo(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_credit_memo(self.connection_id, record_id)
    def create_credit_memo(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_credit_memo(self.connection_id, input_data, idempotency_key)
    def update_credit_memo(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_credit_memo(self.connection_id, record_id, input_data)
    def void_credit_memo(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_credit_memo(self.connection_id, record_id, edit_sequence)
    def delete_credit_memo(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_credit_memo(self.connection_id, record_id, edit_sequence)
    def list_purchase_orders(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_purchase_orders(self.connection_id, **opts)
    def get_purchase_order(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_purchase_order(self.connection_id, record_id)
    def create_purchase_order(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_purchase_order(self.connection_id, input_data, idempotency_key)
    def update_purchase_order(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_purchase_order(self.connection_id, record_id, input_data)
    def delete_purchase_order(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_purchase_order(self.connection_id, record_id, edit_sequence)
    def list_employees(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_employees(self.connection_id, **opts)
    def get_employee(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_employee(self.connection_id, record_id)
    def create_employee(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_employee(self.connection_id, input_data, idempotency_key)
    def update_employee(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_employee(self.connection_id, record_id, input_data)
    def delete_employee(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_employee(self.connection_id, record_id, edit_sequence)
    def list_customer_types(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_customer_types(self.connection_id, **opts)
    def get_customer_type(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_customer_type(self.connection_id, record_id)
    def create_customer_type(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_customer_type(self.connection_id, input_data, idempotency_key)
    def update_customer_type(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_customer_type(self.connection_id, record_id, input_data)
    def delete_customer_type(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_customer_type(self.connection_id, record_id, edit_sequence)
    def list_vendor_types(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_vendor_types(self.connection_id, **opts)
    def get_vendor_type(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_vendor_type(self.connection_id, record_id)
    def create_vendor_type(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_vendor_type(self.connection_id, input_data, idempotency_key)
    def update_vendor_type(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_vendor_type(self.connection_id, record_id, input_data)
    def delete_vendor_type(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_vendor_type(self.connection_id, record_id, edit_sequence)
    def list_job_types(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_job_types(self.connection_id, **opts)
    def get_job_type(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_job_type(self.connection_id, record_id)
    def create_job_type(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_job_type(self.connection_id, input_data, idempotency_key)
    def update_job_type(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_job_type(self.connection_id, record_id, input_data)
    def delete_job_type(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_job_type(self.connection_id, record_id, edit_sequence)
    def list_sales_reps(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_sales_reps(self.connection_id, **opts)
    def get_sales_rep(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_sales_rep(self.connection_id, record_id)
    def create_sales_rep(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_sales_rep(self.connection_id, input_data, idempotency_key)
    def update_sales_rep(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_sales_rep(self.connection_id, record_id, input_data)
    def delete_sales_rep(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_sales_rep(self.connection_id, record_id, edit_sequence)
    def list_sales_tax_codes(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_sales_tax_codes(self.connection_id, **opts)
    def get_sales_tax_code(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_sales_tax_code(self.connection_id, record_id)
    def create_sales_tax_code(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_sales_tax_code(self.connection_id, input_data, idempotency_key)
    def update_sales_tax_code(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_sales_tax_code(self.connection_id, record_id, input_data)
    def delete_sales_tax_code(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_sales_tax_code(self.connection_id, record_id, edit_sequence)
    def list_payment_methods(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_payment_methods(self.connection_id, **opts)
    def get_payment_method(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_payment_method(self.connection_id, record_id)
    def create_payment_method(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_payment_method(self.connection_id, input_data, idempotency_key)
    def update_payment_method(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_payment_method(self.connection_id, record_id, input_data)
    def delete_payment_method(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_payment_method(self.connection_id, record_id, edit_sequence)
    def list_ship_methods(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_ship_methods(self.connection_id, **opts)
    def get_ship_method(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_ship_method(self.connection_id, record_id)
    def create_ship_method(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_ship_method(self.connection_id, input_data, idempotency_key)
    def update_ship_method(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_ship_method(self.connection_id, record_id, input_data)
    def delete_ship_method(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_ship_method(self.connection_id, record_id, edit_sequence)
    def list_currencies(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_currencies(self.connection_id, **opts)
    def get_currency(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_currency(self.connection_id, record_id)
    def create_currency(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_currency(self.connection_id, input_data, idempotency_key)
    def update_currency(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_currency(self.connection_id, record_id, input_data)
    def delete_currency(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_currency(self.connection_id, record_id, edit_sequence)
    def list_price_levels(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_price_levels(self.connection_id, **opts)
    def get_price_level(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_price_level(self.connection_id, record_id)
    def create_price_level(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_price_level(self.connection_id, input_data, idempotency_key)
    def update_price_level(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_price_level(self.connection_id, record_id, input_data)
    def delete_price_level(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_price_level(self.connection_id, record_id, edit_sequence)
    def list_checks(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_checks(self.connection_id, **opts)
    def get_check(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_check(self.connection_id, record_id)
    def create_check(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_check(self.connection_id, input_data, idempotency_key)
    def update_check(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_check(self.connection_id, record_id, input_data)
    def void_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_check(self.connection_id, record_id, edit_sequence)
    def delete_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_check(self.connection_id, record_id, edit_sequence)
    def list_deposits(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_deposits(self.connection_id, **opts)
    def get_deposit(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_deposit(self.connection_id, record_id)
    def create_deposit(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_deposit(self.connection_id, input_data, idempotency_key)
    def update_deposit(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_deposit(self.connection_id, record_id, input_data)
    def void_deposit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_deposit(self.connection_id, record_id, edit_sequence)
    def delete_deposit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_deposit(self.connection_id, record_id, edit_sequence)
    def list_journal_entries(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_journal_entries(self.connection_id, **opts)
    def get_journal_entry(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_journal_entry(self.connection_id, record_id)
    def create_journal_entry(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_journal_entry(self.connection_id, input_data, idempotency_key)
    def update_journal_entry(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_journal_entry(self.connection_id, record_id, input_data)
    def void_journal_entry(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_journal_entry(self.connection_id, record_id, edit_sequence)
    def delete_journal_entry(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_journal_entry(self.connection_id, record_id, edit_sequence)
    def list_transfers(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_transfers(self.connection_id, **opts)
    def get_transfer(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_transfer(self.connection_id, record_id)
    def create_transfer(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_transfer(self.connection_id, input_data, idempotency_key)
    def update_transfer(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_transfer(self.connection_id, record_id, input_data)
    def void_transfer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_transfer(self.connection_id, record_id, edit_sequence)
    def delete_transfer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_transfer(self.connection_id, record_id, edit_sequence)
    def list_vendor_credits(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_vendor_credits(self.connection_id, **opts)
    def get_vendor_credit(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_vendor_credit(self.connection_id, record_id)
    def create_vendor_credit(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_vendor_credit(self.connection_id, input_data, idempotency_key)
    def update_vendor_credit(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_vendor_credit(self.connection_id, record_id, input_data)
    def void_vendor_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_vendor_credit(self.connection_id, record_id, edit_sequence)
    def delete_vendor_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_vendor_credit(self.connection_id, record_id, edit_sequence)
    def list_item_receipts(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_item_receipts(self.connection_id, **opts)
    def get_item_receipt(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_item_receipt(self.connection_id, record_id)
    def create_item_receipt(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_item_receipt(self.connection_id, input_data, idempotency_key)
    def update_item_receipt(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_item_receipt(self.connection_id, record_id, input_data)
    def void_item_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_item_receipt(self.connection_id, record_id, edit_sequence)
    def delete_item_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_item_receipt(self.connection_id, record_id, edit_sequence)
    def list_other_names(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_other_names(self.connection_id, **opts)
    def get_other_name(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_other_name(self.connection_id, record_id)
    def create_other_name(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_other_name(self.connection_id, input_data, idempotency_key)
    def update_other_name(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_other_name(self.connection_id, record_id, input_data)
    def delete_other_name(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_other_name(self.connection_id, record_id, edit_sequence)
    def list_customer_messages(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_customer_messages(self.connection_id, **opts)
    def get_customer_message(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_customer_message(self.connection_id, record_id)
    def create_customer_message(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_customer_message(self.connection_id, input_data, idempotency_key)
    def update_customer_message(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_customer_message(self.connection_id, record_id, input_data)
    def delete_customer_message(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_customer_message(self.connection_id, record_id, edit_sequence)
    def list_vehicles(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_vehicles(self.connection_id, **opts)
    def get_vehicle(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_vehicle(self.connection_id, record_id)
    def create_vehicle(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_vehicle(self.connection_id, input_data, idempotency_key)
    def update_vehicle(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_vehicle(self.connection_id, record_id, input_data)
    def delete_vehicle(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_vehicle(self.connection_id, record_id, edit_sequence)
    def list_date_driven_terms(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_date_driven_terms(self.connection_id, **opts)
    def get_date_driven_term(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_date_driven_term(self.connection_id, record_id)
    def create_date_driven_term(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_date_driven_term(self.connection_id, input_data, idempotency_key)
    def update_date_driven_term(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_date_driven_term(self.connection_id, record_id, input_data)
    def delete_date_driven_term(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_date_driven_term(self.connection_id, record_id, edit_sequence)
    def list_credit_card_charges(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_credit_card_charges(self.connection_id, **opts)
    def get_credit_card_charge(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_credit_card_charge(self.connection_id, record_id)
    def create_credit_card_charge(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_credit_card_charge(self.connection_id, input_data, idempotency_key)
    def update_credit_card_charge(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_credit_card_charge(self.connection_id, record_id, input_data)
    def void_credit_card_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_credit_card_charge(self.connection_id, record_id, edit_sequence)
    def delete_credit_card_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_credit_card_charge(self.connection_id, record_id, edit_sequence)
    def list_credit_card_credits(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_credit_card_credits(self.connection_id, **opts)
    def get_credit_card_credit(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_credit_card_credit(self.connection_id, record_id)
    def create_credit_card_credit(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_credit_card_credit(self.connection_id, input_data, idempotency_key)
    def update_credit_card_credit(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_credit_card_credit(self.connection_id, record_id, input_data)
    def void_credit_card_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_credit_card_credit(self.connection_id, record_id, edit_sequence)
    def delete_credit_card_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_credit_card_credit(self.connection_id, record_id, edit_sequence)
    def list_charges(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_charges(self.connection_id, **opts)
    def get_charge(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_charge(self.connection_id, record_id)
    def create_charge(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_charge(self.connection_id, input_data, idempotency_key)
    def update_charge(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_charge(self.connection_id, record_id, input_data)
    def void_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_charge(self.connection_id, record_id, edit_sequence)
    def delete_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_charge(self.connection_id, record_id, edit_sequence)
    def list_time_trackings(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_time_trackings(self.connection_id, **opts)
    def get_time_tracking(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_time_tracking(self.connection_id, record_id)
    def create_time_tracking(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_time_tracking(self.connection_id, input_data, idempotency_key)
    def update_time_tracking(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_time_tracking(self.connection_id, record_id, input_data)
    def delete_time_tracking(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_time_tracking(self.connection_id, record_id, edit_sequence)
    def list_sales_tax_payment_checks(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_sales_tax_payment_checks(self.connection_id, **opts)
    def get_sales_tax_payment_check(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_sales_tax_payment_check(self.connection_id, record_id)
    def create_sales_tax_payment_check(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_sales_tax_payment_check(self.connection_id, input_data, idempotency_key)
    def update_sales_tax_payment_check(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_sales_tax_payment_check(self.connection_id, record_id, input_data)
    def void_sales_tax_payment_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_sales_tax_payment_check(self.connection_id, record_id, edit_sequence)
    def delete_sales_tax_payment_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_sales_tax_payment_check(self.connection_id, record_id, edit_sequence)
    def list_bill_payment_credit_cards(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_bill_payment_credit_cards(self.connection_id, **opts)
    def get_bill_payment_credit_card(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_bill_payment_credit_card(self.connection_id, record_id)
    def create_bill_payment_credit_card(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_bill_payment_credit_card(self.connection_id, input_data, idempotency_key)
    def update_bill_payment_credit_card(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_bill_payment_credit_card(self.connection_id, record_id, input_data)
    def void_bill_payment_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_bill_payment_credit_card(self.connection_id, record_id, edit_sequence)
    def delete_bill_payment_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_bill_payment_credit_card(self.connection_id, record_id, edit_sequence)
    def list_ar_refund_credit_cards(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_ar_refund_credit_cards(self.connection_id, **opts)
    def get_ar_refund_credit_card(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_ar_refund_credit_card(self.connection_id, record_id)
    def create_ar_refund_credit_card(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_ar_refund_credit_card(self.connection_id, input_data, idempotency_key)
    def update_ar_refund_credit_card(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_ar_refund_credit_card(self.connection_id, record_id, input_data)
    def void_ar_refund_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.void_ar_refund_credit_card(self.connection_id, record_id, edit_sequence)
    def delete_ar_refund_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_ar_refund_credit_card(self.connection_id, record_id, edit_sequence)
    def list_vehicle_mileages(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_vehicle_mileages(self.connection_id, **opts)
    def get_vehicle_mileage(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_vehicle_mileage(self.connection_id, record_id)
    def create_vehicle_mileage(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_vehicle_mileage(self.connection_id, input_data, idempotency_key)
    def update_vehicle_mileage(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_vehicle_mileage(self.connection_id, record_id, input_data)
    def delete_vehicle_mileage(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_vehicle_mileage(self.connection_id, record_id, edit_sequence)
    def list_inventory_adjustments(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_inventory_adjustments(self.connection_id, **opts)
    def get_inventory_adjustment(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_inventory_adjustment(self.connection_id, record_id)
    def create_inventory_adjustment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_inventory_adjustment(self.connection_id, input_data, idempotency_key)
    def delete_inventory_adjustment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_inventory_adjustment(self.connection_id, record_id, edit_sequence)
    def list_build_assemblies(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_build_assemblies(self.connection_id, **opts)
    def get_build_assembly(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_build_assembly(self.connection_id, record_id)
    def create_build_assembly(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_build_assembly(self.connection_id, input_data, idempotency_key)
    def delete_build_assembly(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_build_assembly(self.connection_id, record_id, edit_sequence)
    def list_inventory_transfers(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_inventory_transfers(self.connection_id, **opts)
    def get_inventory_transfer(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_inventory_transfer(self.connection_id, record_id)
    def create_inventory_transfer(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_inventory_transfer(self.connection_id, input_data, idempotency_key)
    def delete_inventory_transfer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_inventory_transfer(self.connection_id, record_id, edit_sequence)
    def list_liability_adjustments(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_liability_adjustments(self.connection_id, **opts)
    def get_liability_adjustment(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_liability_adjustment(self.connection_id, record_id)
    def create_liability_adjustment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_liability_adjustment(self.connection_id, input_data, idempotency_key)
    def delete_liability_adjustment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_liability_adjustment(self.connection_id, record_id, edit_sequence)
    def list_ytd_adjustments(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_ytd_adjustments(self.connection_id, **opts)
    def get_ytd_adjustment(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_ytd_adjustment(self.connection_id, record_id)
    def create_ytd_adjustment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_ytd_adjustment(self.connection_id, input_data, idempotency_key)
    def delete_ytd_adjustment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_ytd_adjustment(self.connection_id, record_id, edit_sequence)
    def list_billing_rates(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_billing_rates(self.connection_id, **opts)
    def get_billing_rate(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_billing_rate(self.connection_id, record_id)
    def create_billing_rate(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_billing_rate(self.connection_id, input_data, idempotency_key)
    def update_billing_rate(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_billing_rate(self.connection_id, record_id, input_data)
    def delete_billing_rate(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_billing_rate(self.connection_id, record_id, edit_sequence)
    def list_payroll_wage_items(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_payroll_wage_items(self.connection_id, **opts)
    def get_payroll_wage_item(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_payroll_wage_item(self.connection_id, record_id)
    def create_payroll_wage_item(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_payroll_wage_item(self.connection_id, input_data, idempotency_key)
    def update_payroll_wage_item(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_payroll_wage_item(self.connection_id, record_id, input_data)
    def delete_payroll_wage_item(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_payroll_wage_item(self.connection_id, record_id, edit_sequence)
    def list_payroll_non_wage_items(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_payroll_non_wage_items(self.connection_id, **opts)
    def get_payroll_non_wage_item(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_payroll_non_wage_item(self.connection_id, record_id)
    def create_payroll_non_wage_item(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_payroll_non_wage_item(self.connection_id, input_data, idempotency_key)
    def update_payroll_non_wage_item(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_payroll_non_wage_item(self.connection_id, record_id, input_data)
    def delete_payroll_non_wage_item(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_payroll_non_wage_item(self.connection_id, record_id, edit_sequence)
    def list_inventory_sites(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_inventory_sites(self.connection_id, **opts)
    def get_inventory_site(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_inventory_site(self.connection_id, record_id)
    def create_inventory_site(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_inventory_site(self.connection_id, input_data, idempotency_key)
    def update_inventory_site(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_inventory_site(self.connection_id, record_id, input_data)
    def delete_inventory_site(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_inventory_site(self.connection_id, record_id, edit_sequence)
    def list_inventory_site_locations(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_inventory_site_locations(self.connection_id, **opts)
    def get_inventory_site_location(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_inventory_site_location(self.connection_id, record_id)
    def create_inventory_site_location(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_inventory_site_location(self.connection_id, input_data, idempotency_key)
    def update_inventory_site_location(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_inventory_site_location(self.connection_id, record_id, input_data)
    def delete_inventory_site_location(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_inventory_site_location(self.connection_id, record_id, edit_sequence)
    def list_unit_of_measure_sets(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_unit_of_measure_sets(self.connection_id, **opts)
    def get_unit_of_measure_set(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_unit_of_measure_set(self.connection_id, record_id)
    def create_unit_of_measure_set(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_unit_of_measure_set(self.connection_id, input_data, idempotency_key)
    def update_unit_of_measure_set(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_unit_of_measure_set(self.connection_id, record_id, input_data)
    def delete_unit_of_measure_set(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_unit_of_measure_set(self.connection_id, record_id, edit_sequence)
    def list_workers_comp_codes(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_workers_comp_codes(self.connection_id, **opts)
    def get_workers_comp_code(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_workers_comp_code(self.connection_id, record_id)
    def create_workers_comp_code(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_workers_comp_code(self.connection_id, input_data, idempotency_key)
    def update_workers_comp_code(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_workers_comp_code(self.connection_id, record_id, input_data)
    def delete_workers_comp_code(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_workers_comp_code(self.connection_id, record_id, edit_sequence)
    def list_to_dos(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_to_dos(self.connection_id, **opts)
    def get_to_do(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_to_do(self.connection_id, record_id)
    def create_to_do(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return self._client.create_to_do(self.connection_id, input_data, idempotency_key)
    def update_to_do(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return self._client.update_to_do(self.connection_id, record_id, input_data)
    def delete_to_do(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return self._client.delete_to_do(self.connection_id, record_id, edit_sequence)
    def list_company(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_company(self.connection_id, **opts)
    def get_company(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_company(self.connection_id, record_id)
    def list_host(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_host(self.connection_id, **opts)
    def get_host(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_host(self.connection_id, record_id)
    def list_preferences(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_preferences(self.connection_id, **opts)
    def get_preference(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_preference(self.connection_id, record_id)
    def list_special_accounts(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_special_accounts(self.connection_id, **opts)
    def get_special_account(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_special_account(self.connection_id, record_id)
    def list_item_sites(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_item_sites(self.connection_id, **opts)
    def get_item_site(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_item_site(self.connection_id, record_id)
    def list_deleted_lists(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_deleted_lists(self.connection_id, **opts)
    def get_deleted_list(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_deleted_list(self.connection_id, record_id)
    def list_deleted_transactions(self, **opts: Any) -> Dict[str, Any]:
        return self._client.list_deleted_transactions(self.connection_id, **opts)
    def get_deleted_transaction(self, record_id: str) -> Dict[str, Any]:
        return self._client.get_deleted_transaction(self.connection_id, record_id)
