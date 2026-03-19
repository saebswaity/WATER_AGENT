"""Statistical anomaly detection for numeric fields (Semantic Drift Layer A)."""

import math

from kernel.db import get_connection
from kernel.config import load_dna

# Fields to track — these are the numeric fields in the output schema
TRACKED_FIELDS = ["total_cents"]


def _conn():
    dna = load_dna()
    return get_connection(dna["memory"]["db_path"])


def update_stats(output: dict) -> list[dict]:
    """Update running statistics and return any anomalies detected."""
    anomalies = []
    conn = _conn()

    for field in TRACKED_FIELDS:
        value = output.get(field)
        if value is None or not isinstance(value, (int, float)):
            continue

        row = conn.execute(
            "SELECT * FROM anomaly_stats WHERE field_name = ?", (field,)
        ).fetchone()

        if row is None:
            conn.execute(
                "INSERT INTO anomaly_stats (field_name, count, mean, m2) VALUES (?, 1, ?, 0.0)",
                (field, float(value)),
            )
        else:
            # Welford's online algorithm
            count = row["count"] + 1
            delta = value - row["mean"]
            new_mean = row["mean"] + delta / count
            delta2 = value - new_mean
            new_m2 = row["m2"] + delta * delta2

            conn.execute(
                "UPDATE anomaly_stats SET count = ?, mean = ?, m2 = ? WHERE field_name = ?",
                (count, new_mean, new_m2, field),
            )

            # Check for anomaly after enough data points
            if count >= 10:
                variance = row["m2"] / (count - 1)
                stddev = math.sqrt(variance) if variance > 0 else 0
                if stddev > 0:
                    z_score = abs(value - row["mean"]) / stddev
                    if z_score > 3.0:
                        anomalies.append({
                            "field": field,
                            "value": value,
                            "mean": row["mean"],
                            "stddev": round(stddev, 2),
                            "z_score": round(z_score, 2),
                        })

    conn.commit()
    conn.close()
    return anomalies
