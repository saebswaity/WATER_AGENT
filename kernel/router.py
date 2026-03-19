"""
The deterministic router — the core of Mode 2.

Receives webhook requests, runs them through the pipeline:
authenticate → log → fingerprint → match capability → transform → validate → anomaly check → forward

No LLM. Pure deterministic. ~500 lines.
"""

import json
import time
import uuid
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from kernel.config import load_dna, load_schema, get_capability, get_transform_path, DNA_DIR, BASE_DIR
from kernel.validator import validate, ValidationError
from kernel.dlq import enqueue as dlq_enqueue
from kernel.fingerprint import check_and_record as fingerprint_check
from kernel.anomaly import update_stats as anomaly_update
from kernel.db import get_connection

import logging

logger = logging.getLogger("water.router")


class RouteResult:
    """Result of routing a single request through the pipeline."""

    def __init__(self):
        self.request_id: str = str(uuid.uuid4())
        self.status: str = "pending"
        self.capability: str | None = None
        self.transform_output: dict | None = None
        self.forward_status: int | None = None
        self.error_message: str | None = None
        self.anomalies: list[dict] = []
        self.fingerprint_info: dict | None = None
        self.duration_ms: float = 0
        self.dlq_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "status": self.status,
            "capability": self.capability,
            "error_message": self.error_message,
            "anomalies": self.anomalies,
            "fingerprint_drift": self.fingerprint_info.get("drift", False) if self.fingerprint_info else False,
            "forward_status": self.forward_status,
            "duration_ms": round(self.duration_ms, 2),
        }


class Router:
    """The deterministic webhook router."""

    def __init__(self):
        self.dna = load_dna()
        self._reload_schemas()

    def _reload_schemas(self):
        """Reload DNA and schemas from disk."""
        self.dna = load_dna()
        cap = get_capability(self.dna, "transform_invoice")
        if cap:
            self.input_schema = load_schema(cap["input_schema"])
            self.output_schema = load_schema(cap["output_schema"])
            self.transform_path = get_transform_path(cap)
            self.transform_function = cap["function"]
        else:
            self.input_schema = None
            self.output_schema = None
            self.transform_path = None
            self.transform_function = None

    def reload(self):
        """Reload DNA after a healing cycle commits."""
        self._reload_schemas()
        logger.info("Router reloaded DNA")

    def route(self, payload: dict, api_key: str | None = None) -> RouteResult:
        """Route a single request through the full pipeline."""
        result = RouteResult()
        start = time.time()

        try:
            # Step 1: Authenticate
            self._authenticate(api_key)

            # Step 2: Log raw payload
            self._log_request(result.request_id, payload, "processing")

            # Step 3: Fingerprint check
            result.fingerprint_info = fingerprint_check(payload)
            if result.fingerprint_info.get("drift"):
                logger.warning(f"[{result.request_id}] Payload structure drift detected")

            # Step 4: Match capability
            capability = self._match_capability(payload)
            if capability is None:
                result.status = "unknown_input"
                result.error_message = "No matching capability"
                result.dlq_id = dlq_enqueue(
                    result.request_id, payload, "unknown_input", "No matching capability"
                )
                self._update_log(result.request_id, result.status, result.error_message)
                return result
            result.capability = capability["name"]

            # Step 5: Validate input
            try:
                validate(payload, self.input_schema)
            except ValidationError as e:
                # Input doesn't match schema — still try transform (vendor may have changed format)
                logger.warning(f"[{result.request_id}] Input validation warning: {e}")

            # Step 6: Run transform
            try:
                output = self._run_transform(payload)
            except TransformError as e:
                result.status = "transform_error"
                result.error_message = str(e)
                result.dlq_id = dlq_enqueue(
                    result.request_id, payload, "transform_error", str(e)
                )
                self._update_log(result.request_id, result.status, result.error_message)
                self._check_failure_threshold(result.request_id)
                return result

            result.transform_output = output

            # Step 7: Validate output
            try:
                validate(output, self.output_schema)
            except ValidationError as e:
                result.status = "validation_error"
                result.error_message = f"Output validation failed: {e}"
                result.dlq_id = dlq_enqueue(
                    result.request_id, payload, "validation_error", str(e)
                )
                self._update_log(result.request_id, result.status, result.error_message)
                self._check_failure_threshold(result.request_id)
                return result

            # Step 8: Anomaly check (non-blocking)
            result.anomalies = anomaly_update(output)
            if result.anomalies:
                logger.warning(f"[{result.request_id}] Anomalies detected: {result.anomalies}")

            # Step 9: Forward to internal system
            forward_url = self.dna["forwarding"].get("target_url")
            if forward_url:
                try:
                    result.forward_status = self._forward(output, forward_url)
                except ForwardError as e:
                    result.status = "forwarding_error"
                    result.error_message = str(e)
                    result.dlq_id = dlq_enqueue(
                        result.request_id, payload, "forwarding_error", str(e)
                    )
                    self._update_log(result.request_id, result.status, result.error_message)
                    return result

            # Success
            result.status = "success"
            self._update_log(
                result.request_id, "success", None,
                transform_output=json.dumps(output),
                forward_status=result.forward_status,
            )

        except AuthenticationError as e:
            result.status = "auth_error"
            result.error_message = str(e)

        except Exception as e:
            result.status = "internal_error"
            result.error_message = str(e)
            logger.exception(f"[{result.request_id}] Unhandled error")

        finally:
            result.duration_ms = (time.time() - start) * 1000

        return result

    def _authenticate(self, api_key: str | None) -> None:
        """Authenticate the request. For MVP, accept all requests or check env var."""
        import os
        expected = os.environ.get("WEBHOOK_API_KEY")
        if expected and api_key != expected:
            raise AuthenticationError("Invalid or missing API key")

    def _match_capability(self, payload: dict) -> dict | None:
        """Match a payload to a capability. MVP: always returns the first capability."""
        capabilities = self.dna.get("capabilities", [])
        if not capabilities:
            return None
        return capabilities[0]

    def _run_transform(self, payload: dict) -> dict:
        """Execute the transform script as a subprocess for isolation."""
        try:
            proc = subprocess.run(
                [sys.executable, str(self.transform_path)],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            raise TransformError("Transform timed out (30s)")

        if proc.returncode != 0:
            raise TransformError(f"Transform failed (exit {proc.returncode}): {proc.stderr[:500]}")

        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise TransformError(f"Transform output is not valid JSON: {proc.stdout[:200]}")

    def _forward(self, output: dict, target_url: str) -> int:
        """Forward the transformed output to the internal system."""
        headers = dict(self.dna["forwarding"].get("target_headers", {}))
        timeout = self.dna["forwarding"].get("timeout_seconds", 30)
        retries = self.dna["forwarding"].get("retry_count", 2)

        # Resolve environment variables in headers
        import os
        for k, v in headers.items():
            if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
                env_var = v[2:-1]
                headers[k] = os.environ.get(env_var, "")

        last_error = None
        for attempt in range(retries + 1):
            try:
                resp = httpx.post(target_url, json=output, headers=headers, timeout=timeout)
                if resp.status_code < 400:
                    return resp.status_code
                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except httpx.RequestError as e:
                last_error = str(e)

        raise ForwardError(f"Forwarding failed after {retries + 1} attempts: {last_error}")

    def _log_request(self, request_id: str, payload: dict, status: str) -> None:
        """Log a request to state.db."""
        conn = get_connection(self.dna["memory"]["db_path"])
        conn.execute(
            "INSERT INTO request_log (id, raw_payload, status) VALUES (?, ?, ?)",
            (request_id, json.dumps(payload), status),
        )
        conn.commit()
        conn.close()

    def _update_log(
        self,
        request_id: str,
        status: str,
        error_message: str | None = None,
        transform_output: str | None = None,
        forward_status: int | None = None,
    ) -> None:
        """Update a request log entry."""
        conn = get_connection(self.dna["memory"]["db_path"])
        conn.execute(
            """UPDATE request_log SET status = ?, error_message = ?,
               transform_output = ?, forward_status = ? WHERE id = ?""",
            (status, error_message, transform_output, forward_status, request_id),
        )
        conn.commit()
        conn.close()

    def _check_failure_threshold(self, request_id: str) -> None:
        """Check if failures exceed the threshold, signaling that healing is needed."""
        window = self.dna["behavior"]["failure_window_minutes"]
        threshold = self.dna["behavior"]["failure_threshold"]

        conn = get_connection(self.dna["memory"]["db_path"])
        row = conn.execute(
            """SELECT COUNT(*) as cnt FROM request_log
               WHERE status IN ('transform_error', 'validation_error')
               AND timestamp > datetime('now', ? || ' minutes')""",
            (f"-{window}",),
        ).fetchone()
        conn.close()

        if row["cnt"] >= threshold:
            logger.warning(
                f"Failure threshold reached ({row['cnt']}/{threshold} in {window}min). "
                f"Healing cycle should be triggered."
            )
            self._signal_healing_needed(request_id)

    def _signal_healing_needed(self, trigger_request_id: str) -> None:
        """Signal that a healing cycle is needed. Sets a flag for the background task."""
        # Write a flag file that the healing monitor picks up
        flag_path = BASE_DIR / "db" / "healing_needed"
        flag_path.parent.mkdir(parents=True, exist_ok=True)
        flag_path.write_text(trigger_request_id)
        logger.info(f"Healing signal written for request {trigger_request_id}")

    def get_failure_count(self) -> int:
        """Get recent failure count."""
        window = self.dna["behavior"]["failure_window_minutes"]
        conn = get_connection(self.dna["memory"]["db_path"])
        row = conn.execute(
            """SELECT COUNT(*) as cnt FROM request_log
               WHERE status IN ('transform_error', 'validation_error')
               AND timestamp > datetime('now', ? || ' minutes')""",
            (f"-{window}",),
        ).fetchone()
        conn.close()
        return row["cnt"]

    def get_stats(self) -> dict:
        """Get router statistics."""
        conn = get_connection(self.dna["memory"]["db_path"])
        total = conn.execute("SELECT COUNT(*) as cnt FROM request_log").fetchone()["cnt"]
        success = conn.execute("SELECT COUNT(*) as cnt FROM request_log WHERE status = 'success'").fetchone()["cnt"]
        failed = conn.execute(
            "SELECT COUNT(*) as cnt FROM request_log WHERE status IN ('transform_error', 'validation_error', 'forwarding_error')"
        ).fetchone()["cnt"]
        conn.close()

        return {
            "total_requests": total,
            "successful": success,
            "failed": failed,
            "success_rate": round(success / total * 100, 1) if total > 0 else 100.0,
            "recent_failures": self.get_failure_count(),
        }


class TransformError(Exception):
    pass


class ForwardError(Exception):
    pass


class AuthenticationError(Exception):
    pass
