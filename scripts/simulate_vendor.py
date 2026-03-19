"""Simulate vendor webhook payloads for testing the cell."""

import argparse
import json
import httpx
import sys


GOOD_PAYLOAD = {
    "invoice_id": "INV-2026-100",
    "vendor_name": "VendorX",
    "amount": 750.00,
    "currency": "USD",
    "issue_date": "2026-03-15",
    "due_date": "2026-04-15",
    "line_items": [
        {"description": "Consulting Hours", "quantity": 10, "unit_price": 75.00},
    ],
}

# This payload simulates a vendor format change (renamed fields)
BREAKING_PAYLOAD = {
    "id": "INV-2026-101",  # was invoice_id
    "vendor": "VendorX",  # was vendor_name
    "total": 500.00,  # was amount
    "curr": "USD",  # was currency
    "items": [  # was line_items
        {"desc": "Support Plan", "qty": 1, "price": 500.00},
    ],
}

# This payload has unusual amounts (for anomaly detection)
ANOMALOUS_PAYLOAD = {
    "invoice_id": "INV-2026-102",
    "vendor_name": "VendorX",
    "amount": 999999.99,
    "currency": "USD",
    "line_items": [
        {"description": "Bulk Order", "quantity": 10000, "unit_price": 100.00},
    ],
}


def send(url: str, payload: dict, label: str) -> None:
    print(f"\n{'='*60}")
    print(f"Sending: {label}")
    print(f"{'='*60}")
    print(json.dumps(payload, indent=2))

    try:
        resp = httpx.post(url, json=payload, timeout=30)
        print(f"\nStatus: {resp.status_code}")
        print(json.dumps(resp.json(), indent=2))
    except Exception as e:
        print(f"\nError: {e}")


def main():
    parser = argparse.ArgumentParser(description="Simulate vendor webhooks")
    parser.add_argument("--url", default="http://localhost:8000/webhook", help="Webhook URL")
    parser.add_argument(
        "--mode",
        choices=["good", "break", "anomaly", "all"],
        default="all",
        help="Which payloads to send",
    )
    parser.add_argument("--count", type=int, default=1, help="Number of times to send")
    args = parser.parse_args()

    for i in range(args.count):
        if args.mode in ("good", "all"):
            send(args.url, GOOD_PAYLOAD, f"Good payload ({i+1})")

        if args.mode in ("anomaly", "all"):
            send(args.url, ANOMALOUS_PAYLOAD, f"Anomalous payload ({i+1})")

        if args.mode in ("break", "all"):
            send(args.url, BREAKING_PAYLOAD, f"Breaking payload ({i+1})")


if __name__ == "__main__":
    main()
