"""Default invoice transform: VendorX → internal schema."""

import json
import sys
from datetime import datetime, timezone


def transform(payload: dict) -> dict:
    """Transform a VendorX invoice payload into the internal accounting schema."""
    line_items = []
    # Map 'items' from payload if 'line_items' is missing
    raw_items = payload.get("line_items") or payload.get("items", [])
    
    for item in raw_items:
        # Handle different key names for item fields
        price = item.get("unit_price") if "unit_price" in item else item.get("price", 0.0)
        quantity = item.get("quantity") if "quantity" in item else item.get("qty", 0)
        description = item.get("description") if "description" in item else item.get("desc", "")
        
        unit_price_cents = int(round(price * 100))
        line_items.append({
            "description": description,
            "quantity": quantity,
            "unit_price_cents": unit_price_cents,
            "total_cents": int(round(quantity * unit_price_cents)),
        })

    # Handle different key names for top-level fields
    source_invoice_id = payload.get("invoice_id") or payload.get("id")
    total_amount = payload.get("amount") if "amount" in payload else payload.get("total", 0.0)
    currency = payload.get("currency") or payload.get("curr")
    vendor_name = payload.get("vendor_name") or payload.get("vendor", "unknown")

    return {
        "source": vendor_name.lower().replace(" ", ""),
        "source_invoice_id": str(source_invoice_id),
        "total_cents": int(round(total_amount * 100)),
        "currency": currency,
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