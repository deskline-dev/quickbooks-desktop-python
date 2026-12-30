"""Async Deskline QuickBooks Desktop client.

Mirrors the sync client. Without an ``async_transport``, requests run
the standard library transport in an executor; pass your own async
transport to use a native async HTTP stack. Behaviour (retries,
idempotency, error envelope) is identical either way.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, AsyncIterator, Callable, Dict, List, Mapping, Optional

from .client import (
    IdempotencyKey, _Base, _list_params, _query, _segment,
    _urllib_transport,
)
from .errors import APIConnectionError, DesklineError

_RETRYABLE_STATUSES = (429, 502, 503, 504)


class AsyncDesklineQuickBooksClient(_Base):
    """Async client. Server-side only: keep the key out of browsers."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: float = 120.0,
        max_retries: int = 2,
        retry_base_seconds: float = 0.25,
        async_transport=None,
        sleep_fn: Callable = asyncio.sleep,
    ) -> None:
        super().__init__(
            base_url or os.environ.get("DESKLINE_BASE_URL"),
            api_key or os.environ.get("DESKLINE_API_KEY"),
            timeout_seconds, max_retries, retry_base_seconds)
        self._async_transport = async_transport
        self._sleep = sleep_fn

    async def _call_transport(self, method, url, headers, payload):
        if self._async_transport is not None:
            return await self._async_transport(
                method, url, headers, payload, self.timeout_seconds)
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, lambda: _urllib_transport(
                method, url, headers, payload, self.timeout_seconds))

    async def _request(self, method, path, body=None, idempotency_key=None):
        url, headers, payload, safe = self._prepare(method, path, body, idempotency_key)
        last_error: Optional[BaseException] = None
        for attempt in range(self.max_retries + 1):
            try:
                status, resp_headers, raw = await self._call_transport(
                    method, url, headers, payload)
            except Exception as err:
                wrapped = APIConnectionError(
                    "Deskline request did not complete: %s" % (err,))
                wrapped.__cause__ = err
                last_error = wrapped
                if not safe or attempt == self.max_retries:
                    raise wrapped
                await self._sleep(self._backoff_seconds(attempt, None))
                continue
            try:
                return self._parse(status, resp_headers, raw)
            except DesklineError as err:
                last_error = err
                if not safe or status not in _RETRYABLE_STATUSES or attempt == self.max_retries:
                    raise
                await self._sleep(self._backoff_seconds(attempt, resp_headers))
        assert last_error is not None
        raise last_error

    async def request(self, method: str, path: str, body=None) -> Any:
        """Generic request helper for any documented operation."""
        return await self._request(method, path, body)

    async def health(self) -> Any:
        return await self._request("GET", "/health")

    async def list_end_users(self) -> Any:
        return await self._request("GET", "/v1/end-users")

    async def create_end_user(self, input_data) -> Any:
        return await self._request("POST", "/v1/end-users", input_data)

    async def get_end_user(self, end_user_id: str) -> Any:
        return await self._request("GET", "/v1/end-users/%s" % _segment(end_user_id))

    async def create_auth_session(self, input_data) -> Any:
        return await self._request("POST", "/v1/auth-sessions", input_data)

    async def list_auth_sessions(self) -> Any:
        return await self._request("GET", "/v1/auth-sessions")

    async def list_connections(self) -> Any:
        return await self._request("GET", "/v1/connections")

    def for_connection(self, connection_id: str) -> "AsyncBoundConnection":
        return AsyncBoundConnection(self, connection_id)

    async def list_records(self, connection_id, record_type, limit=None, cursor=None,
                           sort=None, updated_after=None):
        path = "/v1/connections/%s/%s" % (_segment(connection_id), record_type)
        return await self._request(
            "GET", path + _query(_list_params(limit, cursor, sort, updated_after)))

    async def get_record(self, connection_id, record_type, record_id):
        return await self._request(
            "GET", "/v1/connections/%s/%s/%s"
            % (_segment(connection_id), record_type, _segment(record_id)))

    async def create_record(self, connection_id, record_type, input_data, idempotency_key=None):
        return await self._request(
            "POST", "/v1/connections/%s/%s" % (_segment(connection_id), record_type),
            input_data, idempotency_key)

    async def update_record(self, connection_id, record_type, record_id, input_data):
        return await self._request(
            "PATCH", "/v1/connections/%s/%s/%s"
            % (_segment(connection_id), record_type, _segment(record_id)), input_data)

    async def void_record(self, connection_id, record_type, record_id, edit_sequence):
        return await self._request(
            "POST", "/v1/connections/%s/%s/%s/void"
            % (_segment(connection_id), record_type, _segment(record_id)),
            {"editSequence": edit_sequence, "confirm": True})

    async def delete_record(self, connection_id, record_type, record_id, edit_sequence):
        return await self._request(
            "DELETE", "/v1/connections/%s/%s/%s"
            % (_segment(connection_id), record_type, _segment(record_id)),
            {"editSequence": edit_sequence, "confirm": True})

    async def iterate_records(self, connection_id, record_type, limit=None, cursor=None,
                              sort=None, updated_after=None) -> AsyncIterator[Dict[str, Any]]:
        current = cursor
        seen = set()
        while True:
            page = await self.list_records(
                connection_id, record_type, limit, current, sort, updated_after)
            data = page.get("data") or []
            for record in data:
                yield record
            nxt = page.get("nextCursor")
            if not nxt or not data or nxt in seen:
                return
            seen.add(nxt)
            current = nxt

    async def list_all_records(self, connection_id, record_type, **opts) -> List[Dict[str, Any]]:
        return [r async for r in self.iterate_records(connection_id, record_type, **opts)]

    async def batch(self, connection_id, operations, preview: bool = False):
        body: Dict[str, Any] = {"operations": [dict(op) for op in operations]}
        if preview:
            body["preview"] = True
        return await self._request(
            "POST", "/v1/connections/%s/batch" % _segment(connection_id), body)

    async def raw_qbxml(self, connection_id, qbxml=None, json_body=None, response_format=None):
        body: Dict[str, Any] = {}
        if qbxml is not None:
            body["qbxml"] = qbxml
        if json_body is not None:
            body["json"] = dict(json_body)
        if response_format is not None:
            body["responseFormat"] = response_format
        return await self._request(
            "POST", "/v1/connections/%s/raw-qbxml" % _segment(connection_id), body)

    async def list_reports(self, connection_id) -> Any:
        return await self._request(
            "GET", "/v1/connections/%s/reports" % _segment(connection_id))

    async def get_report(self, connection_id, report_type, **params) -> Any:
        return await self._request(
            "GET", "/v1/connections/%s/reports/%s" % (
                _segment(connection_id), _segment(report_type)) + _query(params))

    async def list_customers(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "customers", **opts)
    async def get_customer(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "customers", record_id)
    async def create_customer(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "customers", input_data, idempotency_key)
    async def update_customer(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "customers", record_id, input_data)
    async def delete_customer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "customers", record_id, edit_sequence)
    async def list_items(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "items", **opts)
    async def get_item(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "items", record_id)
    async def create_item(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "items", input_data, idempotency_key)
    async def update_item(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "items", record_id, input_data)
    async def delete_item(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "items", record_id, edit_sequence)
    async def list_invoices(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "invoices", **opts)
    async def get_invoice(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "invoices", record_id)
    async def create_invoice(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "invoices", input_data, idempotency_key)
    async def update_invoice(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "invoices", record_id, input_data)
    async def void_invoice(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "invoices", record_id, edit_sequence)
    async def delete_invoice(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "invoices", record_id, edit_sequence)
    async def list_payments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "payments", **opts)
    async def get_payment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "payments", record_id)
    async def create_payment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "payments", input_data, idempotency_key)
    async def update_payment(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "payments", record_id, input_data)
    async def void_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "payments", record_id, edit_sequence)
    async def delete_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "payments", record_id, edit_sequence)
    async def list_vendors(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "vendors", **opts)
    async def get_vendor(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "vendors", record_id)
    async def create_vendor(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "vendors", input_data, idempotency_key)
    async def update_vendor(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "vendors", record_id, input_data)
    async def delete_vendor(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "vendors", record_id, edit_sequence)
    async def list_bills(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "bills", **opts)
    async def get_bill(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "bills", record_id)
    async def create_bill(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "bills", input_data, idempotency_key)
    async def update_bill(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "bills", record_id, input_data)
    async def void_bill(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "bills", record_id, edit_sequence)
    async def delete_bill(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "bills", record_id, edit_sequence)
    async def list_bill_payments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "bill-payments", **opts)
    async def get_bill_payment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "bill-payments", record_id)
    async def create_bill_payment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "bill-payments", input_data, idempotency_key)
    async def update_bill_payment(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "bill-payments", record_id, input_data)
    async def void_bill_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "bill-payments", record_id, edit_sequence)
    async def delete_bill_payment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "bill-payments", record_id, edit_sequence)
    async def list_accounts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "accounts", **opts)
    async def get_account(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "accounts", record_id)
    async def create_account(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "accounts", input_data, idempotency_key)
    async def update_account(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "accounts", record_id, input_data)
    async def delete_account(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "accounts", record_id, edit_sequence)
    async def list_classes(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "classes", **opts)
    async def get_classe(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "classes", record_id)
    async def create_classe(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "classes", input_data, idempotency_key)
    async def update_classe(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "classes", record_id, input_data)
    async def delete_classe(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "classes", record_id, edit_sequence)
    async def list_terms(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "terms", **opts)
    async def get_term(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "terms", record_id)
    async def create_term(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "terms", input_data, idempotency_key)
    async def update_term(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "terms", record_id, input_data)
    async def delete_term(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "terms", record_id, edit_sequence)
    async def list_estimates(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "estimates", **opts)
    async def get_estimate(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "estimates", record_id)
    async def create_estimate(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "estimates", input_data, idempotency_key)
    async def update_estimate(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "estimates", record_id, input_data)
    async def delete_estimate(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "estimates", record_id, edit_sequence)
    async def list_sales_orders(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "sales-orders", **opts)
    async def get_sales_order(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "sales-orders", record_id)
    async def create_sales_order(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "sales-orders", input_data, idempotency_key)
    async def update_sales_order(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "sales-orders", record_id, input_data)
    async def delete_sales_order(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "sales-orders", record_id, edit_sequence)
    async def list_sales_receipts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "sales-receipts", **opts)
    async def get_sales_receipt(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "sales-receipts", record_id)
    async def create_sales_receipt(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "sales-receipts", input_data, idempotency_key)
    async def update_sales_receipt(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "sales-receipts", record_id, input_data)
    async def void_sales_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "sales-receipts", record_id, edit_sequence)
    async def delete_sales_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "sales-receipts", record_id, edit_sequence)
    async def list_credit_memos(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "credit-memos", **opts)
    async def get_credit_memo(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "credit-memos", record_id)
    async def create_credit_memo(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "credit-memos", input_data, idempotency_key)
    async def update_credit_memo(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "credit-memos", record_id, input_data)
    async def void_credit_memo(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "credit-memos", record_id, edit_sequence)
    async def delete_credit_memo(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "credit-memos", record_id, edit_sequence)
    async def list_purchase_orders(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "purchase-orders", **opts)
    async def get_purchase_order(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "purchase-orders", record_id)
    async def create_purchase_order(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "purchase-orders", input_data, idempotency_key)
    async def update_purchase_order(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "purchase-orders", record_id, input_data)
    async def delete_purchase_order(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "purchase-orders", record_id, edit_sequence)
    async def list_employees(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "employees", **opts)
    async def get_employee(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "employees", record_id)
    async def create_employee(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "employees", input_data, idempotency_key)
    async def update_employee(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "employees", record_id, input_data)
    async def delete_employee(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "employees", record_id, edit_sequence)
    async def list_customer_types(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "customer-types", **opts)
    async def get_customer_type(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "customer-types", record_id)
    async def create_customer_type(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "customer-types", input_data, idempotency_key)
    async def update_customer_type(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "customer-types", record_id, input_data)
    async def delete_customer_type(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "customer-types", record_id, edit_sequence)
    async def list_vendor_types(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "vendor-types", **opts)
    async def get_vendor_type(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "vendor-types", record_id)
    async def create_vendor_type(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "vendor-types", input_data, idempotency_key)
    async def update_vendor_type(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "vendor-types", record_id, input_data)
    async def delete_vendor_type(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "vendor-types", record_id, edit_sequence)
    async def list_job_types(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "job-types", **opts)
    async def get_job_type(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "job-types", record_id)
    async def create_job_type(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "job-types", input_data, idempotency_key)
    async def update_job_type(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "job-types", record_id, input_data)
    async def delete_job_type(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "job-types", record_id, edit_sequence)
    async def list_sales_reps(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "sales-reps", **opts)
    async def get_sales_rep(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "sales-reps", record_id)
    async def create_sales_rep(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "sales-reps", input_data, idempotency_key)
    async def update_sales_rep(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "sales-reps", record_id, input_data)
    async def delete_sales_rep(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "sales-reps", record_id, edit_sequence)
    async def list_sales_tax_codes(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "sales-tax-codes", **opts)
    async def get_sales_tax_code(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "sales-tax-codes", record_id)
    async def create_sales_tax_code(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "sales-tax-codes", input_data, idempotency_key)
    async def update_sales_tax_code(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "sales-tax-codes", record_id, input_data)
    async def delete_sales_tax_code(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "sales-tax-codes", record_id, edit_sequence)
    async def list_payment_methods(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "payment-methods", **opts)
    async def get_payment_method(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "payment-methods", record_id)
    async def create_payment_method(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "payment-methods", input_data, idempotency_key)
    async def update_payment_method(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "payment-methods", record_id, input_data)
    async def delete_payment_method(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "payment-methods", record_id, edit_sequence)
    async def list_ship_methods(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "ship-methods", **opts)
    async def get_ship_method(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "ship-methods", record_id)
    async def create_ship_method(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "ship-methods", input_data, idempotency_key)
    async def update_ship_method(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "ship-methods", record_id, input_data)
    async def delete_ship_method(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "ship-methods", record_id, edit_sequence)
    async def list_currencies(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "currencies", **opts)
    async def get_currency(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "currencies", record_id)
    async def create_currency(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "currencies", input_data, idempotency_key)
    async def update_currency(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "currencies", record_id, input_data)
    async def delete_currency(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "currencies", record_id, edit_sequence)
    async def list_price_levels(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "price-levels", **opts)
    async def get_price_level(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "price-levels", record_id)
    async def create_price_level(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "price-levels", input_data, idempotency_key)
    async def update_price_level(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "price-levels", record_id, input_data)
    async def delete_price_level(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "price-levels", record_id, edit_sequence)
    async def list_checks(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "checks", **opts)
    async def get_check(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "checks", record_id)
    async def create_check(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "checks", input_data, idempotency_key)
    async def update_check(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "checks", record_id, input_data)
    async def void_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "checks", record_id, edit_sequence)
    async def delete_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "checks", record_id, edit_sequence)
    async def list_deposits(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "deposits", **opts)
    async def get_deposit(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "deposits", record_id)
    async def create_deposit(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "deposits", input_data, idempotency_key)
    async def update_deposit(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "deposits", record_id, input_data)
    async def void_deposit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "deposits", record_id, edit_sequence)
    async def delete_deposit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "deposits", record_id, edit_sequence)
    async def list_journal_entries(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "journal-entries", **opts)
    async def get_journal_entry(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "journal-entries", record_id)
    async def create_journal_entry(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "journal-entries", input_data, idempotency_key)
    async def update_journal_entry(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "journal-entries", record_id, input_data)
    async def void_journal_entry(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "journal-entries", record_id, edit_sequence)
    async def delete_journal_entry(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "journal-entries", record_id, edit_sequence)
    async def list_transfers(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "transfers", **opts)
    async def get_transfer(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "transfers", record_id)
    async def create_transfer(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "transfers", input_data, idempotency_key)
    async def update_transfer(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "transfers", record_id, input_data)
    async def void_transfer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "transfers", record_id, edit_sequence)
    async def delete_transfer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "transfers", record_id, edit_sequence)
    async def list_vendor_credits(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "vendor-credits", **opts)
    async def get_vendor_credit(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "vendor-credits", record_id)
    async def create_vendor_credit(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "vendor-credits", input_data, idempotency_key)
    async def update_vendor_credit(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "vendor-credits", record_id, input_data)
    async def void_vendor_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "vendor-credits", record_id, edit_sequence)
    async def delete_vendor_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "vendor-credits", record_id, edit_sequence)
    async def list_item_receipts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "item-receipts", **opts)
    async def get_item_receipt(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "item-receipts", record_id)
    async def create_item_receipt(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "item-receipts", input_data, idempotency_key)
    async def update_item_receipt(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "item-receipts", record_id, input_data)
    async def void_item_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "item-receipts", record_id, edit_sequence)
    async def delete_item_receipt(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "item-receipts", record_id, edit_sequence)
    async def list_other_names(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "other-names", **opts)
    async def get_other_name(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "other-names", record_id)
    async def create_other_name(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "other-names", input_data, idempotency_key)
    async def update_other_name(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "other-names", record_id, input_data)
    async def delete_other_name(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "other-names", record_id, edit_sequence)
    async def list_customer_messages(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "customer-messages", **opts)
    async def get_customer_message(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "customer-messages", record_id)
    async def create_customer_message(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "customer-messages", input_data, idempotency_key)
    async def update_customer_message(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "customer-messages", record_id, input_data)
    async def delete_customer_message(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "customer-messages", record_id, edit_sequence)
    async def list_vehicles(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "vehicles", **opts)
    async def get_vehicle(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "vehicles", record_id)
    async def create_vehicle(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "vehicles", input_data, idempotency_key)
    async def update_vehicle(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "vehicles", record_id, input_data)
    async def delete_vehicle(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "vehicles", record_id, edit_sequence)
    async def list_date_driven_terms(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "date-driven-terms", **opts)
    async def get_date_driven_term(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "date-driven-terms", record_id)
    async def create_date_driven_term(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "date-driven-terms", input_data, idempotency_key)
    async def update_date_driven_term(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "date-driven-terms", record_id, input_data)
    async def delete_date_driven_term(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "date-driven-terms", record_id, edit_sequence)
    async def list_credit_card_charges(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "credit-card-charges", **opts)
    async def get_credit_card_charge(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "credit-card-charges", record_id)
    async def create_credit_card_charge(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "credit-card-charges", input_data, idempotency_key)
    async def update_credit_card_charge(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "credit-card-charges", record_id, input_data)
    async def void_credit_card_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "credit-card-charges", record_id, edit_sequence)
    async def delete_credit_card_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "credit-card-charges", record_id, edit_sequence)
    async def list_credit_card_credits(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "credit-card-credits", **opts)
    async def get_credit_card_credit(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "credit-card-credits", record_id)
    async def create_credit_card_credit(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "credit-card-credits", input_data, idempotency_key)
    async def update_credit_card_credit(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "credit-card-credits", record_id, input_data)
    async def void_credit_card_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "credit-card-credits", record_id, edit_sequence)
    async def delete_credit_card_credit(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "credit-card-credits", record_id, edit_sequence)
    async def list_charges(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "charges", **opts)
    async def get_charge(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "charges", record_id)
    async def create_charge(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "charges", input_data, idempotency_key)
    async def update_charge(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "charges", record_id, input_data)
    async def void_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "charges", record_id, edit_sequence)
    async def delete_charge(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "charges", record_id, edit_sequence)
    async def list_time_trackings(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "time-trackings", **opts)
    async def get_time_tracking(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "time-trackings", record_id)
    async def create_time_tracking(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "time-trackings", input_data, idempotency_key)
    async def update_time_tracking(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "time-trackings", record_id, input_data)
    async def delete_time_tracking(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "time-trackings", record_id, edit_sequence)
    async def list_sales_tax_payment_checks(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "sales-tax-payment-checks", **opts)
    async def get_sales_tax_payment_check(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "sales-tax-payment-checks", record_id)
    async def create_sales_tax_payment_check(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "sales-tax-payment-checks", input_data, idempotency_key)
    async def update_sales_tax_payment_check(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "sales-tax-payment-checks", record_id, input_data)
    async def void_sales_tax_payment_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "sales-tax-payment-checks", record_id, edit_sequence)
    async def delete_sales_tax_payment_check(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "sales-tax-payment-checks", record_id, edit_sequence)
    async def list_bill_payment_credit_cards(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "bill-payment-credit-cards", **opts)
    async def get_bill_payment_credit_card(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "bill-payment-credit-cards", record_id)
    async def create_bill_payment_credit_card(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "bill-payment-credit-cards", input_data, idempotency_key)
    async def update_bill_payment_credit_card(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "bill-payment-credit-cards", record_id, input_data)
    async def void_bill_payment_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "bill-payment-credit-cards", record_id, edit_sequence)
    async def delete_bill_payment_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "bill-payment-credit-cards", record_id, edit_sequence)
    async def list_ar_refund_credit_cards(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "ar-refund-credit-cards", **opts)
    async def get_ar_refund_credit_card(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "ar-refund-credit-cards", record_id)
    async def create_ar_refund_credit_card(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "ar-refund-credit-cards", input_data, idempotency_key)
    async def update_ar_refund_credit_card(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "ar-refund-credit-cards", record_id, input_data)
    async def void_ar_refund_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.void_record(connection_id, "ar-refund-credit-cards", record_id, edit_sequence)
    async def delete_ar_refund_credit_card(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "ar-refund-credit-cards", record_id, edit_sequence)
    async def list_vehicle_mileages(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "vehicle-mileages", **opts)
    async def get_vehicle_mileage(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "vehicle-mileages", record_id)
    async def create_vehicle_mileage(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "vehicle-mileages", input_data, idempotency_key)
    async def update_vehicle_mileage(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "vehicle-mileages", record_id, input_data)
    async def delete_vehicle_mileage(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "vehicle-mileages", record_id, edit_sequence)
    async def list_inventory_adjustments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "inventory-adjustments", **opts)
    async def get_inventory_adjustment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "inventory-adjustments", record_id)
    async def create_inventory_adjustment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "inventory-adjustments", input_data, idempotency_key)
    async def delete_inventory_adjustment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "inventory-adjustments", record_id, edit_sequence)
    async def list_build_assemblies(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "build-assemblies", **opts)
    async def get_build_assembly(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "build-assemblies", record_id)
    async def create_build_assembly(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "build-assemblies", input_data, idempotency_key)
    async def delete_build_assembly(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "build-assemblies", record_id, edit_sequence)
    async def list_inventory_transfers(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "inventory-transfers", **opts)
    async def get_inventory_transfer(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "inventory-transfers", record_id)
    async def create_inventory_transfer(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "inventory-transfers", input_data, idempotency_key)
    async def delete_inventory_transfer(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "inventory-transfers", record_id, edit_sequence)
    async def list_liability_adjustments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "liability-adjustments", **opts)
    async def get_liability_adjustment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "liability-adjustments", record_id)
    async def create_liability_adjustment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "liability-adjustments", input_data, idempotency_key)
    async def delete_liability_adjustment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "liability-adjustments", record_id, edit_sequence)
    async def list_ytd_adjustments(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "ytd-adjustments", **opts)
    async def get_ytd_adjustment(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "ytd-adjustments", record_id)
    async def create_ytd_adjustment(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "ytd-adjustments", input_data, idempotency_key)
    async def delete_ytd_adjustment(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "ytd-adjustments", record_id, edit_sequence)
    async def list_billing_rates(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "billing-rates", **opts)
    async def get_billing_rate(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "billing-rates", record_id)
    async def create_billing_rate(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "billing-rates", input_data, idempotency_key)
    async def update_billing_rate(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "billing-rates", record_id, input_data)
    async def delete_billing_rate(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "billing-rates", record_id, edit_sequence)
    async def list_payroll_wage_items(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "payroll-wage-items", **opts)
    async def get_payroll_wage_item(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "payroll-wage-items", record_id)
    async def create_payroll_wage_item(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "payroll-wage-items", input_data, idempotency_key)
    async def update_payroll_wage_item(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "payroll-wage-items", record_id, input_data)
    async def delete_payroll_wage_item(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "payroll-wage-items", record_id, edit_sequence)
    async def list_payroll_non_wage_items(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "payroll-non-wage-items", **opts)
    async def get_payroll_non_wage_item(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "payroll-non-wage-items", record_id)
    async def create_payroll_non_wage_item(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "payroll-non-wage-items", input_data, idempotency_key)
    async def update_payroll_non_wage_item(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "payroll-non-wage-items", record_id, input_data)
    async def delete_payroll_non_wage_item(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "payroll-non-wage-items", record_id, edit_sequence)
    async def list_inventory_sites(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "inventory-sites", **opts)
    async def get_inventory_site(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "inventory-sites", record_id)
    async def create_inventory_site(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "inventory-sites", input_data, idempotency_key)
    async def update_inventory_site(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "inventory-sites", record_id, input_data)
    async def delete_inventory_site(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "inventory-sites", record_id, edit_sequence)
    async def list_inventory_site_locations(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "inventory-site-locations", **opts)
    async def get_inventory_site_location(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "inventory-site-locations", record_id)
    async def create_inventory_site_location(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "inventory-site-locations", input_data, idempotency_key)
    async def update_inventory_site_location(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "inventory-site-locations", record_id, input_data)
    async def delete_inventory_site_location(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "inventory-site-locations", record_id, edit_sequence)
    async def list_unit_of_measure_sets(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "unit-of-measure-sets", **opts)
    async def get_unit_of_measure_set(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "unit-of-measure-sets", record_id)
    async def create_unit_of_measure_set(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "unit-of-measure-sets", input_data, idempotency_key)
    async def update_unit_of_measure_set(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "unit-of-measure-sets", record_id, input_data)
    async def delete_unit_of_measure_set(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "unit-of-measure-sets", record_id, edit_sequence)
    async def list_workers_comp_codes(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "workers-comp-codes", **opts)
    async def get_workers_comp_code(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "workers-comp-codes", record_id)
    async def create_workers_comp_code(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "workers-comp-codes", input_data, idempotency_key)
    async def update_workers_comp_code(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "workers-comp-codes", record_id, input_data)
    async def delete_workers_comp_code(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "workers-comp-codes", record_id, edit_sequence)
    async def list_to_dos(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "to-dos", **opts)
    async def get_to_do(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "to-dos", record_id)
    async def create_to_do(self, connection_id: str, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self.create_record(connection_id, "to-dos", input_data, idempotency_key)
    async def update_to_do(self, connection_id: str, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self.update_record(connection_id, "to-dos", record_id, input_data)
    async def delete_to_do(self, connection_id: str, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self.delete_record(connection_id, "to-dos", record_id, edit_sequence)
    async def list_company(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "company", **opts)
    async def get_company(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "company", record_id)
    async def list_host(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "host", **opts)
    async def get_host(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "host", record_id)
    async def list_preferences(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "preferences", **opts)
    async def get_preference(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "preferences", record_id)
    async def list_special_accounts(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "special-accounts", **opts)
    async def get_special_account(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "special-accounts", record_id)
    async def list_item_sites(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "item-sites", **opts)
    async def get_item_site(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "item-sites", record_id)
    async def list_deleted_lists(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "deleted-lists", **opts)
    async def get_deleted_list(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "deleted-lists", record_id)
    async def list_deleted_transactions(self, connection_id: str, **opts: Any) -> Dict[str, Any]:
        return await self.list_records(connection_id, "deleted-transactions", **opts)
    async def get_deleted_transaction(self, connection_id: str, record_id: str) -> Dict[str, Any]:
        return await self.get_record(connection_id, "deleted-transactions", record_id)

class AsyncBoundConnection:
    """An async client bound to one connection (one company file)."""

    def __init__(self, client: AsyncDesklineQuickBooksClient, connection_id: str) -> None:
        self._client = client
        self.connection_id = connection_id

    async def list_records(self, record_type, **opts):
        return await self._client.list_records(self.connection_id, record_type, **opts)

    async def get_record(self, record_type, record_id):
        return await self._client.get_record(self.connection_id, record_type, record_id)

    async def create_record(self, record_type, input_data, idempotency_key=None):
        return await self._client.create_record(
            self.connection_id, record_type, input_data, idempotency_key)

    async def update_record(self, record_type, record_id, input_data):
        return await self._client.update_record(
            self.connection_id, record_type, record_id, input_data)

    async def void_record(self, record_type, record_id, edit_sequence):
        return await self._client.void_record(
            self.connection_id, record_type, record_id, edit_sequence)

    async def delete_record(self, record_type, record_id, edit_sequence):
        return await self._client.delete_record(
            self.connection_id, record_type, record_id, edit_sequence)

    def iterate_records(self, record_type, **opts):
        return self._client.iterate_records(self.connection_id, record_type, **opts)

    async def list_all_records(self, record_type, **opts):
        return await self._client.list_all_records(self.connection_id, record_type, **opts)

    async def batch(self, operations, preview: bool = False):
        return await self._client.batch(self.connection_id, operations, preview)

    async def raw_qbxml(self, **kwargs):
        return await self._client.raw_qbxml(self.connection_id, **kwargs)

    async def list_reports(self):
        return await self._client.list_reports(self.connection_id)

    async def get_report(self, report_type, **params):
        return await self._client.get_report(self.connection_id, report_type, **params)

    async def list_customers(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_customers(self.connection_id, **opts)
    async def get_customer(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_customer(self.connection_id, record_id)
    async def create_customer(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_customer(self.connection_id, input_data, idempotency_key)
    async def update_customer(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_customer(self.connection_id, record_id, input_data)
    async def delete_customer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_customer(self.connection_id, record_id, edit_sequence)
    async def list_items(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_items(self.connection_id, **opts)
    async def get_item(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_item(self.connection_id, record_id)
    async def create_item(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_item(self.connection_id, input_data, idempotency_key)
    async def update_item(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_item(self.connection_id, record_id, input_data)
    async def delete_item(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_item(self.connection_id, record_id, edit_sequence)
    async def list_invoices(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_invoices(self.connection_id, **opts)
    async def get_invoice(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_invoice(self.connection_id, record_id)
    async def create_invoice(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_invoice(self.connection_id, input_data, idempotency_key)
    async def update_invoice(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_invoice(self.connection_id, record_id, input_data)
    async def void_invoice(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_invoice(self.connection_id, record_id, edit_sequence)
    async def delete_invoice(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_invoice(self.connection_id, record_id, edit_sequence)
    async def list_payments(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_payments(self.connection_id, **opts)
    async def get_payment(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_payment(self.connection_id, record_id)
    async def create_payment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_payment(self.connection_id, input_data, idempotency_key)
    async def update_payment(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_payment(self.connection_id, record_id, input_data)
    async def void_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_payment(self.connection_id, record_id, edit_sequence)
    async def delete_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_payment(self.connection_id, record_id, edit_sequence)
    async def list_vendors(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_vendors(self.connection_id, **opts)
    async def get_vendor(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_vendor(self.connection_id, record_id)
    async def create_vendor(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_vendor(self.connection_id, input_data, idempotency_key)
    async def update_vendor(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_vendor(self.connection_id, record_id, input_data)
    async def delete_vendor(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_vendor(self.connection_id, record_id, edit_sequence)
    async def list_bills(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_bills(self.connection_id, **opts)
    async def get_bill(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_bill(self.connection_id, record_id)
    async def create_bill(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_bill(self.connection_id, input_data, idempotency_key)
    async def update_bill(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_bill(self.connection_id, record_id, input_data)
    async def void_bill(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_bill(self.connection_id, record_id, edit_sequence)
    async def delete_bill(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_bill(self.connection_id, record_id, edit_sequence)
    async def list_bill_payments(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_bill_payments(self.connection_id, **opts)
    async def get_bill_payment(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_bill_payment(self.connection_id, record_id)
    async def create_bill_payment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_bill_payment(self.connection_id, input_data, idempotency_key)
    async def update_bill_payment(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_bill_payment(self.connection_id, record_id, input_data)
    async def void_bill_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_bill_payment(self.connection_id, record_id, edit_sequence)
    async def delete_bill_payment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_bill_payment(self.connection_id, record_id, edit_sequence)
    async def list_accounts(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_accounts(self.connection_id, **opts)
    async def get_account(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_account(self.connection_id, record_id)
    async def create_account(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_account(self.connection_id, input_data, idempotency_key)
    async def update_account(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_account(self.connection_id, record_id, input_data)
    async def delete_account(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_account(self.connection_id, record_id, edit_sequence)
    async def list_classes(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_classes(self.connection_id, **opts)
    async def get_classe(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_classe(self.connection_id, record_id)
    async def create_classe(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_classe(self.connection_id, input_data, idempotency_key)
    async def update_classe(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_classe(self.connection_id, record_id, input_data)
    async def delete_classe(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_classe(self.connection_id, record_id, edit_sequence)
    async def list_terms(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_terms(self.connection_id, **opts)
    async def get_term(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_term(self.connection_id, record_id)
    async def create_term(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_term(self.connection_id, input_data, idempotency_key)
    async def update_term(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_term(self.connection_id, record_id, input_data)
    async def delete_term(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_term(self.connection_id, record_id, edit_sequence)
    async def list_estimates(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_estimates(self.connection_id, **opts)
    async def get_estimate(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_estimate(self.connection_id, record_id)
    async def create_estimate(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_estimate(self.connection_id, input_data, idempotency_key)
    async def update_estimate(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_estimate(self.connection_id, record_id, input_data)
    async def delete_estimate(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_estimate(self.connection_id, record_id, edit_sequence)
    async def list_sales_orders(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_sales_orders(self.connection_id, **opts)
    async def get_sales_order(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_sales_order(self.connection_id, record_id)
    async def create_sales_order(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_sales_order(self.connection_id, input_data, idempotency_key)
    async def update_sales_order(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_sales_order(self.connection_id, record_id, input_data)
    async def delete_sales_order(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_sales_order(self.connection_id, record_id, edit_sequence)
    async def list_sales_receipts(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_sales_receipts(self.connection_id, **opts)
    async def get_sales_receipt(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_sales_receipt(self.connection_id, record_id)
    async def create_sales_receipt(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_sales_receipt(self.connection_id, input_data, idempotency_key)
    async def update_sales_receipt(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_sales_receipt(self.connection_id, record_id, input_data)
    async def void_sales_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_sales_receipt(self.connection_id, record_id, edit_sequence)
    async def delete_sales_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_sales_receipt(self.connection_id, record_id, edit_sequence)
    async def list_credit_memos(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_credit_memos(self.connection_id, **opts)
    async def get_credit_memo(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_credit_memo(self.connection_id, record_id)
    async def create_credit_memo(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_credit_memo(self.connection_id, input_data, idempotency_key)
    async def update_credit_memo(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_credit_memo(self.connection_id, record_id, input_data)
    async def void_credit_memo(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_credit_memo(self.connection_id, record_id, edit_sequence)
    async def delete_credit_memo(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_credit_memo(self.connection_id, record_id, edit_sequence)
    async def list_purchase_orders(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_purchase_orders(self.connection_id, **opts)
    async def get_purchase_order(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_purchase_order(self.connection_id, record_id)
    async def create_purchase_order(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_purchase_order(self.connection_id, input_data, idempotency_key)
    async def update_purchase_order(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_purchase_order(self.connection_id, record_id, input_data)
    async def delete_purchase_order(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_purchase_order(self.connection_id, record_id, edit_sequence)
    async def list_employees(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_employees(self.connection_id, **opts)
    async def get_employee(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_employee(self.connection_id, record_id)
    async def create_employee(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_employee(self.connection_id, input_data, idempotency_key)
    async def update_employee(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_employee(self.connection_id, record_id, input_data)
    async def delete_employee(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_employee(self.connection_id, record_id, edit_sequence)
    async def list_customer_types(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_customer_types(self.connection_id, **opts)
    async def get_customer_type(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_customer_type(self.connection_id, record_id)
    async def create_customer_type(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_customer_type(self.connection_id, input_data, idempotency_key)
    async def update_customer_type(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_customer_type(self.connection_id, record_id, input_data)
    async def delete_customer_type(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_customer_type(self.connection_id, record_id, edit_sequence)
    async def list_vendor_types(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_vendor_types(self.connection_id, **opts)
    async def get_vendor_type(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_vendor_type(self.connection_id, record_id)
    async def create_vendor_type(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_vendor_type(self.connection_id, input_data, idempotency_key)
    async def update_vendor_type(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_vendor_type(self.connection_id, record_id, input_data)
    async def delete_vendor_type(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_vendor_type(self.connection_id, record_id, edit_sequence)
    async def list_job_types(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_job_types(self.connection_id, **opts)
    async def get_job_type(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_job_type(self.connection_id, record_id)
    async def create_job_type(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_job_type(self.connection_id, input_data, idempotency_key)
    async def update_job_type(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_job_type(self.connection_id, record_id, input_data)
    async def delete_job_type(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_job_type(self.connection_id, record_id, edit_sequence)
    async def list_sales_reps(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_sales_reps(self.connection_id, **opts)
    async def get_sales_rep(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_sales_rep(self.connection_id, record_id)
    async def create_sales_rep(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_sales_rep(self.connection_id, input_data, idempotency_key)
    async def update_sales_rep(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_sales_rep(self.connection_id, record_id, input_data)
    async def delete_sales_rep(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_sales_rep(self.connection_id, record_id, edit_sequence)
    async def list_sales_tax_codes(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_sales_tax_codes(self.connection_id, **opts)
    async def get_sales_tax_code(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_sales_tax_code(self.connection_id, record_id)
    async def create_sales_tax_code(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_sales_tax_code(self.connection_id, input_data, idempotency_key)
    async def update_sales_tax_code(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_sales_tax_code(self.connection_id, record_id, input_data)
    async def delete_sales_tax_code(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_sales_tax_code(self.connection_id, record_id, edit_sequence)
    async def list_payment_methods(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_payment_methods(self.connection_id, **opts)
    async def get_payment_method(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_payment_method(self.connection_id, record_id)
    async def create_payment_method(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_payment_method(self.connection_id, input_data, idempotency_key)
    async def update_payment_method(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_payment_method(self.connection_id, record_id, input_data)
    async def delete_payment_method(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_payment_method(self.connection_id, record_id, edit_sequence)
    async def list_ship_methods(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_ship_methods(self.connection_id, **opts)
    async def get_ship_method(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_ship_method(self.connection_id, record_id)
    async def create_ship_method(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_ship_method(self.connection_id, input_data, idempotency_key)
    async def update_ship_method(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_ship_method(self.connection_id, record_id, input_data)
    async def delete_ship_method(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_ship_method(self.connection_id, record_id, edit_sequence)
    async def list_currencies(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_currencies(self.connection_id, **opts)
    async def get_currency(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_currency(self.connection_id, record_id)
    async def create_currency(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_currency(self.connection_id, input_data, idempotency_key)
    async def update_currency(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_currency(self.connection_id, record_id, input_data)
    async def delete_currency(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_currency(self.connection_id, record_id, edit_sequence)
    async def list_price_levels(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_price_levels(self.connection_id, **opts)
    async def get_price_level(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_price_level(self.connection_id, record_id)
    async def create_price_level(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_price_level(self.connection_id, input_data, idempotency_key)
    async def update_price_level(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_price_level(self.connection_id, record_id, input_data)
    async def delete_price_level(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_price_level(self.connection_id, record_id, edit_sequence)
    async def list_checks(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_checks(self.connection_id, **opts)
    async def get_check(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_check(self.connection_id, record_id)
    async def create_check(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_check(self.connection_id, input_data, idempotency_key)
    async def update_check(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_check(self.connection_id, record_id, input_data)
    async def void_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_check(self.connection_id, record_id, edit_sequence)
    async def delete_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_check(self.connection_id, record_id, edit_sequence)
    async def list_deposits(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_deposits(self.connection_id, **opts)
    async def get_deposit(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_deposit(self.connection_id, record_id)
    async def create_deposit(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_deposit(self.connection_id, input_data, idempotency_key)
    async def update_deposit(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_deposit(self.connection_id, record_id, input_data)
    async def void_deposit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_deposit(self.connection_id, record_id, edit_sequence)
    async def delete_deposit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_deposit(self.connection_id, record_id, edit_sequence)
    async def list_journal_entries(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_journal_entries(self.connection_id, **opts)
    async def get_journal_entry(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_journal_entry(self.connection_id, record_id)
    async def create_journal_entry(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_journal_entry(self.connection_id, input_data, idempotency_key)
    async def update_journal_entry(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_journal_entry(self.connection_id, record_id, input_data)
    async def void_journal_entry(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_journal_entry(self.connection_id, record_id, edit_sequence)
    async def delete_journal_entry(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_journal_entry(self.connection_id, record_id, edit_sequence)
    async def list_transfers(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_transfers(self.connection_id, **opts)
    async def get_transfer(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_transfer(self.connection_id, record_id)
    async def create_transfer(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_transfer(self.connection_id, input_data, idempotency_key)
    async def update_transfer(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_transfer(self.connection_id, record_id, input_data)
    async def void_transfer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_transfer(self.connection_id, record_id, edit_sequence)
    async def delete_transfer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_transfer(self.connection_id, record_id, edit_sequence)
    async def list_vendor_credits(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_vendor_credits(self.connection_id, **opts)
    async def get_vendor_credit(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_vendor_credit(self.connection_id, record_id)
    async def create_vendor_credit(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_vendor_credit(self.connection_id, input_data, idempotency_key)
    async def update_vendor_credit(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_vendor_credit(self.connection_id, record_id, input_data)
    async def void_vendor_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_vendor_credit(self.connection_id, record_id, edit_sequence)
    async def delete_vendor_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_vendor_credit(self.connection_id, record_id, edit_sequence)
    async def list_item_receipts(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_item_receipts(self.connection_id, **opts)
    async def get_item_receipt(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_item_receipt(self.connection_id, record_id)
    async def create_item_receipt(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_item_receipt(self.connection_id, input_data, idempotency_key)
    async def update_item_receipt(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_item_receipt(self.connection_id, record_id, input_data)
    async def void_item_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_item_receipt(self.connection_id, record_id, edit_sequence)
    async def delete_item_receipt(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_item_receipt(self.connection_id, record_id, edit_sequence)
    async def list_other_names(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_other_names(self.connection_id, **opts)
    async def get_other_name(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_other_name(self.connection_id, record_id)
    async def create_other_name(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_other_name(self.connection_id, input_data, idempotency_key)
    async def update_other_name(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_other_name(self.connection_id, record_id, input_data)
    async def delete_other_name(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_other_name(self.connection_id, record_id, edit_sequence)
    async def list_customer_messages(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_customer_messages(self.connection_id, **opts)
    async def get_customer_message(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_customer_message(self.connection_id, record_id)
    async def create_customer_message(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_customer_message(self.connection_id, input_data, idempotency_key)
    async def update_customer_message(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_customer_message(self.connection_id, record_id, input_data)
    async def delete_customer_message(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_customer_message(self.connection_id, record_id, edit_sequence)
    async def list_vehicles(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_vehicles(self.connection_id, **opts)
    async def get_vehicle(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_vehicle(self.connection_id, record_id)
    async def create_vehicle(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_vehicle(self.connection_id, input_data, idempotency_key)
    async def update_vehicle(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_vehicle(self.connection_id, record_id, input_data)
    async def delete_vehicle(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_vehicle(self.connection_id, record_id, edit_sequence)
    async def list_date_driven_terms(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_date_driven_terms(self.connection_id, **opts)
    async def get_date_driven_term(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_date_driven_term(self.connection_id, record_id)
    async def create_date_driven_term(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_date_driven_term(self.connection_id, input_data, idempotency_key)
    async def update_date_driven_term(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_date_driven_term(self.connection_id, record_id, input_data)
    async def delete_date_driven_term(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_date_driven_term(self.connection_id, record_id, edit_sequence)
    async def list_credit_card_charges(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_credit_card_charges(self.connection_id, **opts)
    async def get_credit_card_charge(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_credit_card_charge(self.connection_id, record_id)
    async def create_credit_card_charge(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_credit_card_charge(self.connection_id, input_data, idempotency_key)
    async def update_credit_card_charge(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_credit_card_charge(self.connection_id, record_id, input_data)
    async def void_credit_card_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_credit_card_charge(self.connection_id, record_id, edit_sequence)
    async def delete_credit_card_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_credit_card_charge(self.connection_id, record_id, edit_sequence)
    async def list_credit_card_credits(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_credit_card_credits(self.connection_id, **opts)
    async def get_credit_card_credit(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_credit_card_credit(self.connection_id, record_id)
    async def create_credit_card_credit(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_credit_card_credit(self.connection_id, input_data, idempotency_key)
    async def update_credit_card_credit(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_credit_card_credit(self.connection_id, record_id, input_data)
    async def void_credit_card_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_credit_card_credit(self.connection_id, record_id, edit_sequence)
    async def delete_credit_card_credit(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_credit_card_credit(self.connection_id, record_id, edit_sequence)
    async def list_charges(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_charges(self.connection_id, **opts)
    async def get_charge(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_charge(self.connection_id, record_id)
    async def create_charge(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_charge(self.connection_id, input_data, idempotency_key)
    async def update_charge(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_charge(self.connection_id, record_id, input_data)
    async def void_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_charge(self.connection_id, record_id, edit_sequence)
    async def delete_charge(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_charge(self.connection_id, record_id, edit_sequence)
    async def list_time_trackings(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_time_trackings(self.connection_id, **opts)
    async def get_time_tracking(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_time_tracking(self.connection_id, record_id)
    async def create_time_tracking(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_time_tracking(self.connection_id, input_data, idempotency_key)
    async def update_time_tracking(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_time_tracking(self.connection_id, record_id, input_data)
    async def delete_time_tracking(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_time_tracking(self.connection_id, record_id, edit_sequence)
    async def list_sales_tax_payment_checks(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_sales_tax_payment_checks(self.connection_id, **opts)
    async def get_sales_tax_payment_check(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_sales_tax_payment_check(self.connection_id, record_id)
    async def create_sales_tax_payment_check(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_sales_tax_payment_check(self.connection_id, input_data, idempotency_key)
    async def update_sales_tax_payment_check(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_sales_tax_payment_check(self.connection_id, record_id, input_data)
    async def void_sales_tax_payment_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_sales_tax_payment_check(self.connection_id, record_id, edit_sequence)
    async def delete_sales_tax_payment_check(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_sales_tax_payment_check(self.connection_id, record_id, edit_sequence)
    async def list_bill_payment_credit_cards(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_bill_payment_credit_cards(self.connection_id, **opts)
    async def get_bill_payment_credit_card(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_bill_payment_credit_card(self.connection_id, record_id)
    async def create_bill_payment_credit_card(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_bill_payment_credit_card(self.connection_id, input_data, idempotency_key)
    async def update_bill_payment_credit_card(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_bill_payment_credit_card(self.connection_id, record_id, input_data)
    async def void_bill_payment_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_bill_payment_credit_card(self.connection_id, record_id, edit_sequence)
    async def delete_bill_payment_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_bill_payment_credit_card(self.connection_id, record_id, edit_sequence)
    async def list_ar_refund_credit_cards(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_ar_refund_credit_cards(self.connection_id, **opts)
    async def get_ar_refund_credit_card(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_ar_refund_credit_card(self.connection_id, record_id)
    async def create_ar_refund_credit_card(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_ar_refund_credit_card(self.connection_id, input_data, idempotency_key)
    async def update_ar_refund_credit_card(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_ar_refund_credit_card(self.connection_id, record_id, input_data)
    async def void_ar_refund_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.void_ar_refund_credit_card(self.connection_id, record_id, edit_sequence)
    async def delete_ar_refund_credit_card(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_ar_refund_credit_card(self.connection_id, record_id, edit_sequence)
    async def list_vehicle_mileages(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_vehicle_mileages(self.connection_id, **opts)
    async def get_vehicle_mileage(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_vehicle_mileage(self.connection_id, record_id)
    async def create_vehicle_mileage(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_vehicle_mileage(self.connection_id, input_data, idempotency_key)
    async def update_vehicle_mileage(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_vehicle_mileage(self.connection_id, record_id, input_data)
    async def delete_vehicle_mileage(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_vehicle_mileage(self.connection_id, record_id, edit_sequence)
    async def list_inventory_adjustments(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_inventory_adjustments(self.connection_id, **opts)
    async def get_inventory_adjustment(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_inventory_adjustment(self.connection_id, record_id)
    async def create_inventory_adjustment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_inventory_adjustment(self.connection_id, input_data, idempotency_key)
    async def delete_inventory_adjustment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_inventory_adjustment(self.connection_id, record_id, edit_sequence)
    async def list_build_assemblies(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_build_assemblies(self.connection_id, **opts)
    async def get_build_assembly(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_build_assembly(self.connection_id, record_id)
    async def create_build_assembly(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_build_assembly(self.connection_id, input_data, idempotency_key)
    async def delete_build_assembly(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_build_assembly(self.connection_id, record_id, edit_sequence)
    async def list_inventory_transfers(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_inventory_transfers(self.connection_id, **opts)
    async def get_inventory_transfer(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_inventory_transfer(self.connection_id, record_id)
    async def create_inventory_transfer(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_inventory_transfer(self.connection_id, input_data, idempotency_key)
    async def delete_inventory_transfer(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_inventory_transfer(self.connection_id, record_id, edit_sequence)
    async def list_liability_adjustments(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_liability_adjustments(self.connection_id, **opts)
    async def get_liability_adjustment(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_liability_adjustment(self.connection_id, record_id)
    async def create_liability_adjustment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_liability_adjustment(self.connection_id, input_data, idempotency_key)
    async def delete_liability_adjustment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_liability_adjustment(self.connection_id, record_id, edit_sequence)
    async def list_ytd_adjustments(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_ytd_adjustments(self.connection_id, **opts)
    async def get_ytd_adjustment(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_ytd_adjustment(self.connection_id, record_id)
    async def create_ytd_adjustment(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_ytd_adjustment(self.connection_id, input_data, idempotency_key)
    async def delete_ytd_adjustment(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_ytd_adjustment(self.connection_id, record_id, edit_sequence)
    async def list_billing_rates(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_billing_rates(self.connection_id, **opts)
    async def get_billing_rate(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_billing_rate(self.connection_id, record_id)
    async def create_billing_rate(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_billing_rate(self.connection_id, input_data, idempotency_key)
    async def update_billing_rate(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_billing_rate(self.connection_id, record_id, input_data)
    async def delete_billing_rate(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_billing_rate(self.connection_id, record_id, edit_sequence)
    async def list_payroll_wage_items(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_payroll_wage_items(self.connection_id, **opts)
    async def get_payroll_wage_item(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_payroll_wage_item(self.connection_id, record_id)
    async def create_payroll_wage_item(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_payroll_wage_item(self.connection_id, input_data, idempotency_key)
    async def update_payroll_wage_item(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_payroll_wage_item(self.connection_id, record_id, input_data)
    async def delete_payroll_wage_item(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_payroll_wage_item(self.connection_id, record_id, edit_sequence)
    async def list_payroll_non_wage_items(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_payroll_non_wage_items(self.connection_id, **opts)
    async def get_payroll_non_wage_item(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_payroll_non_wage_item(self.connection_id, record_id)
    async def create_payroll_non_wage_item(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_payroll_non_wage_item(self.connection_id, input_data, idempotency_key)
    async def update_payroll_non_wage_item(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_payroll_non_wage_item(self.connection_id, record_id, input_data)
    async def delete_payroll_non_wage_item(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_payroll_non_wage_item(self.connection_id, record_id, edit_sequence)
    async def list_inventory_sites(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_inventory_sites(self.connection_id, **opts)
    async def get_inventory_site(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_inventory_site(self.connection_id, record_id)
    async def create_inventory_site(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_inventory_site(self.connection_id, input_data, idempotency_key)
    async def update_inventory_site(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_inventory_site(self.connection_id, record_id, input_data)
    async def delete_inventory_site(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_inventory_site(self.connection_id, record_id, edit_sequence)
    async def list_inventory_site_locations(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_inventory_site_locations(self.connection_id, **opts)
    async def get_inventory_site_location(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_inventory_site_location(self.connection_id, record_id)
    async def create_inventory_site_location(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_inventory_site_location(self.connection_id, input_data, idempotency_key)
    async def update_inventory_site_location(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_inventory_site_location(self.connection_id, record_id, input_data)
    async def delete_inventory_site_location(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_inventory_site_location(self.connection_id, record_id, edit_sequence)
    async def list_unit_of_measure_sets(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_unit_of_measure_sets(self.connection_id, **opts)
    async def get_unit_of_measure_set(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_unit_of_measure_set(self.connection_id, record_id)
    async def create_unit_of_measure_set(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_unit_of_measure_set(self.connection_id, input_data, idempotency_key)
    async def update_unit_of_measure_set(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_unit_of_measure_set(self.connection_id, record_id, input_data)
    async def delete_unit_of_measure_set(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_unit_of_measure_set(self.connection_id, record_id, edit_sequence)
    async def list_workers_comp_codes(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_workers_comp_codes(self.connection_id, **opts)
    async def get_workers_comp_code(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_workers_comp_code(self.connection_id, record_id)
    async def create_workers_comp_code(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_workers_comp_code(self.connection_id, input_data, idempotency_key)
    async def update_workers_comp_code(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_workers_comp_code(self.connection_id, record_id, input_data)
    async def delete_workers_comp_code(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_workers_comp_code(self.connection_id, record_id, edit_sequence)
    async def list_to_dos(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_to_dos(self.connection_id, **opts)
    async def get_to_do(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_to_do(self.connection_id, record_id)
    async def create_to_do(self, input_data: Mapping[str, Any], idempotency_key: IdempotencyKey = None) -> Dict[str, Any]:
        return await self._client.create_to_do(self.connection_id, input_data, idempotency_key)
    async def update_to_do(self, record_id: str, input_data: Mapping[str, Any]) -> Dict[str, Any]:
        return await self._client.update_to_do(self.connection_id, record_id, input_data)
    async def delete_to_do(self, record_id: str, edit_sequence: str) -> Dict[str, Any]:
        return await self._client.delete_to_do(self.connection_id, record_id, edit_sequence)
    async def list_company(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_company(self.connection_id, **opts)
    async def get_company(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_company(self.connection_id, record_id)
    async def list_host(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_host(self.connection_id, **opts)
    async def get_host(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_host(self.connection_id, record_id)
    async def list_preferences(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_preferences(self.connection_id, **opts)
    async def get_preference(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_preference(self.connection_id, record_id)
    async def list_special_accounts(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_special_accounts(self.connection_id, **opts)
    async def get_special_account(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_special_account(self.connection_id, record_id)
    async def list_item_sites(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_item_sites(self.connection_id, **opts)
    async def get_item_site(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_item_site(self.connection_id, record_id)
    async def list_deleted_lists(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_deleted_lists(self.connection_id, **opts)
    async def get_deleted_list(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_deleted_list(self.connection_id, record_id)
    async def list_deleted_transactions(self, **opts: Any) -> Dict[str, Any]:
        return await self._client.list_deleted_transactions(self.connection_id, **opts)
    async def get_deleted_transaction(self, record_id: str) -> Dict[str, Any]:
        return await self._client.get_deleted_transaction(self.connection_id, record_id)
