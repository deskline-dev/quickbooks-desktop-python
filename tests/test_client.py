import hashlib
import hmac
import json
import time
import unittest

from deskline_quickbooks import (
    DesklineError,
    DesklineQuickBooksClient,
    verify_webhook_signature,
)


def make_client(responder):
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": headers,
                      "body": body})
        status, payload = responder(url, method, len(calls))
        return status, {"x-request-id": "req_test"}, json.dumps(payload).encode()

    client = DesklineQuickBooksClient(
        api_key="sk_test", transport=transport, sleep_fn=lambda s: None)
    return client, calls


class ClientTests(unittest.TestCase):
    def test_requires_api_key(self):
        import os
        saved = os.environ.pop("DESKLINE_API_KEY", None)
        try:
            with self.assertRaises(ValueError):
                DesklineQuickBooksClient(transport=lambda *a: (200, {}, b"{}"))
        finally:
            if saved:
                os.environ["DESKLINE_API_KEY"] = saved

    def test_list_builds_url_and_sends_bearer(self):
        client, calls = make_client(
            lambda url, m, n: (200, {"data": [{"id": "1", "name": "Acme"}],
                                     "nextCursor": None}))
        page = client.for_connection("conn 1").list_records("invoices", limit=10)
        self.assertEqual(page["data"][0]["name"], "Acme")
        self.assertIn("/v1/connections/conn%201/invoices?limit=10", calls[0]["url"])
        self.assertEqual(calls[0]["headers"]["authorization"], "Bearer sk_test")

    def test_auto_pagination_follows_cursors(self):
        def responder(url, m, n):
            if "cursor=c2" in url:
                return 200, {"data": [{"id": "2"}], "nextCursor": None}
            return 200, {"data": [{"id": "1"}], "nextCursor": "c2"}

        client, _ = make_client(responder)
        all_records = client.for_connection("c").list_all_records("customers")
        self.assertEqual([r["id"] for r in all_records], ["1", "2"])

    def test_create_sends_idempotency_key(self):
        client, calls = make_client(lambda url, m, n: (200, {"id": "9"}))
        client.for_connection("c").create_customer({"name": "New"})
        self.assertTrue(calls[0]["headers"].get("idempotency-key"))
        self.assertEqual(calls[0]["method"], "POST")

    def test_typed_wrapper_uses_right_type(self):
        client, calls = make_client(lambda url, m, n: (200, {"id": "5"}))
        client.create_invoice("c", {"customerId": "1"})
        self.assertIn("/v1/connections/c/invoices", calls[0]["url"])

    def test_error_envelope(self):
        client, _ = make_client(lambda url, m, n: (404, {
            "error": {"code": "NOT_FOUND", "message": "No such record.",
                      "fix": "Check the ID.", "guideUrl": "/help/not-found",
                      "details": {"requestId": "req_1"}}}))
        with self.assertRaises(DesklineError) as ctx:
            client.for_connection("c").get_invoice("nope")
        err = ctx.exception
        self.assertEqual(err.status, 404)
        self.assertEqual(err.code, "NOT_FOUND")
        self.assertEqual(err.fix, "Check the ID.")
        self.assertEqual(err.request_id, "req_1")

    def test_webhook_signature(self):
        secret = "whsec_test"
        body = b'{"id":"evt_1"}'
        t = int(time.time())
        v1 = hmac.new(secret.encode(), ("%d." % t).encode() + body,
                      hashlib.sha256).hexdigest()
        self.assertTrue(verify_webhook_signature(secret, body, "t=%d,v1=%s" % (t, v1)))
        self.assertFalse(verify_webhook_signature(secret, body, "t=%d,v1=%s" % (t, "0" * 64)))


if __name__ == "__main__":
    unittest.main()
