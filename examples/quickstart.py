"""Quickstart: list customers from a connected company file.

Run with DESKLINE_API_KEY set and a real connection ID:
    python examples/quickstart.py conn_...
"""

import sys

from deskline_quickbooks import DesklineQuickBooksClient


def main() -> None:
    client = DesklineQuickBooksClient()
    qbd = client.for_connection(sys.argv[1])
    for customer in qbd.iterate_records("customers", limit=50):
        print(customer["id"], customer.get("name"))


if __name__ == "__main__":
    main()
