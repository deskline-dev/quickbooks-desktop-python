# quickbooks-desktop-python

### QuickBooks Desktop and Enterprise real-time API for Python, Node.js, and REST

[Website](https://deskline.dev) - [Docs](https://deskline.dev/docs) - [API reference](api.md)

Deskline gives your application live access to a QuickBooks Desktop or
QuickBooks Enterprise company file. Records are read and written as the
company file changes, through the Intuit Web Connector running on the
machine where QuickBooks lives. There is no synced copy and no cache
layer between you and QuickBooks: a list call returns what QuickBooks
holds right now.

This repository is the Deskline **Python** library, for Python 3.9 and
later. For Node.js, see
[quickbooks-desktop-node](https://github.com/deskline-dev/quickbooks-desktop-node).

## MCP server

Deskline hosts an MCP server your AI tools can call directly:

```
https://deskline.dev/mcp
```

The read-only variant, `https://deskline.dev/mcp/read-only`, refuses
writes. Sign-in is OAuth in the browser, so no API key is copied into
the AI tool. QuickBooks Desktop and the Web Connector must be running
on the connected computer.

## Installation

```sh
pip install deskline-quickbooks-desktop
```

Not on PyPI yet in this first release line: install from the
repository checkout with `pip install .`. The library has **zero
runtime dependencies**; it is built on the Python standard library
only.

## Usage

```python
import os
from deskline_quickbooks import DesklineQuickBooksClient

client = DesklineQuickBooksClient(
    api_key=os.environ["DESKLINE_API_KEY"],
)

# One end user per customer, then a hosted connect session so they
# can link their company file in the browser.
end_user = client.create_end_user({"name": "Acme Co"})
session = client.create_auth_session({"endUserId": end_user["id"]})
print("Send your customer here:", session["url"])

# Once a company file is connected, bind to its connection.
qbd = client.for_connection("conn_...")

# Auto-pagination: this walks every page for you.
for invoice in qbd.iterate_records("invoices", limit=50):
    print(invoice["id"], invoice.get("totalAmount"))

customer = qbd.create_customer({"name": "New Customer"})
print("created", customer["id"])
```

Every record call takes the connection from the bound client, so a
call cannot land in the wrong company file.

### Async usage

`AsyncDesklineQuickBooksClient` mirrors the sync client:

```python
import asyncio
from deskline_quickbooks import AsyncDesklineQuickBooksClient

async def main():
    client = AsyncDesklineQuickBooksClient()
    qbd = client.for_connection("conn_...")
    customers = await qbd.list_all_records("customers")
    print(len(customers))

asyncio.run(main())
```

## What is covered

- **63 record types**: list, get, create, update, and
  safeguarded delete, plus void on the 18 types QuickBooks
  allows voiding, as typed methods (`list_customers`, `create_invoice`,
  `void_payment`, and so on) and as generic record calls. The full list
  is in [api.md](api.md).
- **90 reports**, including profit and loss, balance sheet,
  trial balance, general ledger, AR and AP aging, and sales and
  purchasing summaries, through `list_reports` and `get_report`.
- **Custom fields** on records and lines, with `set_custom_fields`
  merging instead of overwriting.
- **Batch**: up to 25 operations per call against one connection, in
  order, with per-operation results and a preview mode.
- **Raw qbXML passthrough** for anything the typed surface does not
  model yet.
- **Change feed**: an opt-in per-connection feed of creates, updates,
  and deletes, including deleted IDs.
- **Webhooks** with signed deliveries, plus a signature verification
  helper in this package.
- **Hosted connect**: end users and auth sessions, so your customers
  connect QuickBooks through a Deskline-hosted page.

## Handling errors

Every error uses one envelope, and this library raises it as a
`DesklineError` with `status`, `code`, `message`, `fix`, `guide_url`,
and `request_id` attributes:

```python
from deskline_quickbooks import DesklineError

try:
    qbd.get_invoice("80000001-1234567890")
except DesklineError as err:
    print(err.status, err.code, err.message)
    print("Fix:", err.fix, "Request:", err.request_id)
```

Network failures raise `APIConnectionError`, and timeouts raise
`APIConnectionTimeoutError`.

### Retries

Reads are retried up to 2 times by default with exponential backoff.
Writes are retried only when they carry an idempotency key, and this
client attaches one to every write automatically unless you pass
`idempotency_key=False`, so a retried write cannot create a duplicate
record. Configure with `max_retries` on the client. Statuses retried:
429, 502, 503, 504, plus connection errors.

### Timeouts

Requests time out after 120 seconds by default, because a record call
can wait for the Web Connector to check in. Set `timeout_seconds` on
the client to change it. A timed-out request follows the same retry
rules.

## Auto-pagination

```python
page = qbd.list_records("invoices", limit=100)
for invoice in page["data"]:
    print(invoice["id"])

# Or walk everything:
for invoice in qbd.iterate_records("invoices", limit=100):
    print(invoice["id"])
all_invoices = qbd.list_all_records("invoices")
```

Cursors stay valid for 24 hours. Iteration stops on an empty page or
a repeated cursor, so it cannot loop forever.

## Advanced usage

### Custom requests

`client.request(method, path, body)` calls any documented operation
directly, including the ones in [openapi.json](openapi.json) that do
not have a typed wrapper yet.

### Custom transport

Pass `transport=` to the sync client (or `async_transport=` to the
async client) to route requests through your own HTTP stack, proxy,
or test double. A transport receives
`(method, url, headers, body_bytes, timeout_seconds)` and returns
`(status, response_headers, response_body_bytes)`.

### Updates and editSequence

QuickBooks guards concurrent edits with an `editSequence` value on
every record. Updates must send the current value; a stale value
fails with a typed error and changes nothing. Deletes need a
delete-scoped API key, `confirm: True` (this client sends it), and
the current `editSequence`.

## Versioning

This library follows semantic versioning. The version is managed by
release-please; see [CHANGELOG.md](CHANGELOG.md).

## Requirements

Python 3.9 or later.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Most of this library is
generated from the Deskline OpenAPI document bundled at
[openapi.json](openapi.json); hand-written code lives in the client
core.

## License

Apache License 2.0. See [LICENSE](LICENSE). This license covers this
client library and the bundled API specification only. The Deskline
service itself is a hosted product and is not part of this repository.
