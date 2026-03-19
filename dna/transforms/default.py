"""Default invoice transform: VendorX → internal schema."""

import json
import sys
from datetime import datetime, timezone


def transform(payload: dict) -> dict:
    """Transform a VendorX invoice payload into the internal accounting schema."""
    line_items = []
    for item in payload.get("line_items", []):
        unit_price_cents = int(round(item["unit_price"] * 100))
        quantity = item["quantity"]
        line_items.append({
            "description": item["description"],
            "quantity": quantity,
            "unit_price_cents": unit_price_cents,
            "total_cents": int(round(quantity * unit_price_cents)),
        })

    return {
        "source": payload.get("vendor_name", "unknown").lower().replace(" ", ""),
        "source_invoice_id": payload["invoice_id"],
        "total_cents": int(round(payload["amount"] * 100)),
        "currency": payload["currency"],
        "issue_date": payload.get("issue_date"),
        "due_date": payload.get("due_date"),
        "line_items": line_items,
        "processed_at": datetime.now(timezone.utc).isoformat(),
        "raw_payload": payload,
    }


if __name__ == "__main__":
    raw = json.load(sys.stdin)
    result = transform(raw)
    json.dump(result, sys.stdout, indent=2)
