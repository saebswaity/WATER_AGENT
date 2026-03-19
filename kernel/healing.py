"""Healing cycle orchestrator — the soul of the cell."""

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from kernel.config import load_dna, get_capability, DNA_DIR, BASE_DIR
from kernel.db import get_connection
from kernel.lab import Lab, LabError
from kernel.golden import run_golden_tests, save_golden_test, run_transform

logger = logging.getLogger("water.healing")

# States: triggered → experimenting → validating → pending_approval → approved → committed
#                                                                    → rejected → idle
#                        ↓ (max attempts) → failed → idle


class HealingCycle:
    """Manages a single healing cycle from detection to resolution."""

    def __init__(self):
        self.dna = load_dna()
        self.lab = Lab()

    def get_active_cycle(self) -> dict | None:
        conn = get_connection(self.dna["memory"]["db_path"])
        row = conn.execute(
            "SELECT * FROM healing_cycles WHERE status NOT IN ('committed', 'rejected', 'failed') ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    def get_cycle(self, cycle_id: str) -> dict | None:
        conn = get_connection(self.dna["memory"]["db_path"])
        row = conn.execute("SELECT * FROM healing_cycles WHERE id = ?", (cycle_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def list_cycles(self, limit: int = 20) -> list[dict]:
        conn = get_connection(self.dna["memory"]["db_path"])
        rows = conn.execute(
            "SELECT * FROM healing_cycles ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def trigger(self, trigger_payload_id: str) -> str:
        """Start a new healing cycle."""
        # Check for existing active cycle
        active = self.get_active_cycle()
        if active:
            logger.info(f"Healing cycle already active: {active['id']}")
            return active["id"]

        cycle_id = f"heal-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"

        conn = get_connection(self.dna["memory"]["db_path"])
        conn.execute(
            """INSERT INTO healing_cycles (id, status, trigger_payload_id)
               VALUES (?, 'triggered', ?)""",
            (cycle_id, trigger_payload_id),
        )
        conn.commit()
        conn.close()

        logger.info(f"Healing cycle triggered: {cycle_id}")
        return cycle_id

    async def run_experiment(self, cycle_id: str) -> dict:
        """Run the full experimentation loop."""
        cycle = self.get_cycle(cycle_id)
        if not cycle:
            return {"error": "Cycle not found"}

        # Get the failing payload from the request log
        conn = get_connection(self.dna["memory"]["db_path"])
        req_row = conn.execute(
            "SELECT * FROM request_log WHERE id = ?", (cycle["trigger_payload_id"],)
        ).fetchone()
        conn.close()

        if not req_row:
            self._update_status(cycle_id, "failed", error="Trigger payload not found in log")
            return {"error": "Trigger payload not found"}

        failing_payload = json.loads(req_row["raw_payload"])
        error_message = req_row["error_message"]

        # Read current transform
        cap = get_capability(self.dna, "transform_invoice")
        current_transform = (DNA_DIR / cap["script"]).read_text()
        out_schema_path = DNA_DIR / cap["output_schema"]

        import yaml
        with open(out_schema_path) as f:
            out_schema = yaml.safe_load(f)

        max_attempts = self.dna["healing"]["max_lab_attempts"]

        for attempt in range(1, max_attempts + 1):
            self._update_status(cycle_id, "experimenting", attempt=attempt)
            logger.info(f"[{cycle_id}] Experiment attempt {attempt}/{max_attempts}")

            try:
                # Create lab branch
                if not self.lab.has_active_lab():
                    self.lab.create_lab(cycle_id)

                # Ask LLM to write a new transform
                new_code = await self._ask_llm_for_fix(
                    current_transform, failing_payload, error_message, out_schema
                )

                if not new_code:
                    logger.warning(f"[{cycle_id}] LLM returned empty code")
                    continue

                # Write experiment
                transform_path = self.lab.write_experiment(new_code)
                self.lab.commit_experiment(cycle_id, f"Attempt {attempt}: new transform")

                # Validate
                self._update_status(cycle_id, "validating")

                # Layer 1: Golden tests (hard gate)
                golden_results = run_golden_tests(transform_path, cap["function"])
                if golden_results["failed"] > 0:
                    logger.warning(
                        f"[{cycle_id}] Golden tests failed: {golden_results['errors']}"
                    )
                    self.lab.discard_lab(cycle_id)
                    continue

                # Test against the triggering payload
                try:
                    output = run_transform(transform_path, cap["function"], failing_payload)
                    from kernel.validator import validate
                    validate(output, out_schema)
                except Exception as e:
                    logger.warning(f"[{cycle_id}] New transform still fails on trigger: {e}")
                    self.lab.discard_lab(cycle_id)
                    continue

                # Layer 2: LLM self-evaluation
                confidence = await self._llm_evaluate(failing_payload, output, out_schema)

                # Get diff
                diff = self.lab.get_diff()

                # Update cycle with results
                self._update_status(
                    cycle_id, "pending_approval",
                    attempt=attempt,
                    confidence=confidence,
                    golden_pass=1,
                    diff=diff,
                )

                logger.info(
                    f"[{cycle_id}] Experiment succeeded (attempt {attempt}). "
                    f"Confidence: {confidence}. Awaiting approval."
                )

                return {
                    "status": "pending_approval",
                    "cycle_id": cycle_id,
                    "attempt": attempt,
                    "confidence": confidence,
                    "golden_tests": golden_results,
                    "diff": diff,
                }

            except LabError as e:
                logger.error(f"[{cycle_id}] Lab error: {e}")
                self.lab.discard_lab(cycle_id)
                continue
            except Exception as e:
                logger.exception(f"[{cycle_id}] Experiment error: {e}")
                if self.lab.has_active_lab():
                    self.lab.discard_lab(cycle_id)
                continue

        # All attempts exhausted
        self._update_status(cycle_id, "failed")
        logger.error(f"[{cycle_id}] All {max_attempts} attempts failed")
        return {"status": "failed", "cycle_id": cycle_id}

    def approve(self, cycle_id: str) -> dict:
        """Approve a pending healing cycle — promote lab to DNA."""
        cycle = self.get_cycle(cycle_id)
        if not cycle or cycle["status"] != "pending_approval":
            return {"error": "Cycle not found or not pending approval"}

        try:
            # Get the triggering payload and output for golden test
            conn = get_connection(self.dna["memory"]["db_path"])
            req_row = conn.execute(
                "SELECT * FROM request_log WHERE id = ?", (cycle["trigger_payload_id"],)
            ).fetchone()
            conn.close()

            # Promote to main
            commit_sha = self.lab.promote_to_main(cycle_id)

            # Save new golden test from the triggering input/output
            if req_row:
                failing_payload = json.loads(req_row["raw_payload"])
                cap = get_capability(self.dna, "transform_invoice")
                transform_path = DNA_DIR / cap["script"]
                output = run_transform(transform_path, cap["function"], failing_payload)
                save_golden_test(
                    f"heal_{cycle_id}",
                    f"Auto-generated from healing cycle {cycle_id}",
                    failing_payload,
                    output,
                    match_mode="schema_only",
                )
                # Commit the new golden test
                self.lab.repo.git.add(A=True)
                self.lab.repo.index.commit(f"Add golden test from healing cycle {cycle_id}")

            self._update_status(cycle_id, "committed")

            logger.info(f"[{cycle_id}] Approved and committed: {commit_sha}")
            return {"status": "committed", "commit": commit_sha}

        except Exception as e:
            logger.exception(f"[{cycle_id}] Approval failed: {e}")
            return {"error": str(e)}

    def reject(self, cycle_id: str) -> dict:
        """Reject a pending healing cycle — discard the lab branch."""
        cycle = self.get_cycle(cycle_id)
        if not cycle or cycle["status"] != "pending_approval":
            return {"error": "Cycle not found or not pending approval"}

        self.lab.discard_lab(cycle_id)
        self._update_status(cycle_id, "rejected")
        logger.info(f"[{cycle_id}] Rejected")
        return {"status": "rejected"}

    async def _ask_llm_for_fix(
        self, current_code: str, failing_payload: dict, error_msg: str, out_schema: dict
    ) -> str | None:
        """Ask the LLM to write a fixed transform."""
        try:
            import litellm

            model = f"{self.dna['healing']['llm_provider']}/{self.dna['healing']['llm_model']}"
            # litellm uses format like "openai/gpt-4o"

            response = await litellm.acompletion(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a code repair agent. You fix Python transform functions that process webhook payloads. "
                            "Output ONLY the complete Python file content. No explanations, no markdown fences. "
                            "The file must have: imports at top, a `def transform(payload: dict) -> dict:` function, "
                            "and a `if __name__ == '__main__':` block that reads JSON from stdin and writes to stdout."
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps({
                            "task": "Fix this transform so it handles the failing payload correctly",
                            "current_code": current_code,
                            "failing_payload": failing_payload,
                            "error": error_msg,
                            "output_schema": out_schema,
                        }),
                    },
                ],
                temperature=0.2,
                max_tokens=2000,
            )

            code = response.choices[0].message.content.strip()

            # Strip markdown fences if the LLM wrapped it
            if code.startswith("```python"):
                code = code[len("```python"):].strip()
            if code.startswith("```"):
                code = code[3:].strip()
            if code.endswith("```"):
                code = code[:-3].strip()

            return code

        except Exception as e:
            logger.error(f"LLM call failed: {e}")
            return None

    async def _llm_evaluate(self, payload: dict, output: dict, schema: dict) -> float:
        """Ask the LLM to evaluate the output quality. Returns confidence 0-1."""
        try:
            import litellm

            model = f"{self.dna['healing']['llm_provider']}/{self.dna['healing']['llm_model']}"

            response = await litellm.acompletion(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You evaluate data transform outputs. Given an input payload and transform output, "
                            "rate your confidence that the output correctly represents the input data on a scale of 0.0 to 1.0. "
                            "Respond with ONLY a number between 0.0 and 1.0."
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps({
                            "input": payload,
                            "output": output,
                            "expected_schema": schema,
                        }),
                    },
                ],
                temperature=0.0,
                max_tokens=10,
            )

            score_text = response.choices[0].message.content.strip()
            return min(1.0, max(0.0, float(score_text)))

        except Exception:
            return 0.5  # Default confidence if LLM fails

    def _update_status(
        self,
        cycle_id: str,
        status: str,
        attempt: int | None = None,
        confidence: float | None = None,
        golden_pass: int | None = None,
        diff: str | None = None,
        error: str | None = None,
    ) -> None:
        conn = get_connection(self.dna["memory"]["db_path"])
        updates = ["status = ?", "updated_at = CURRENT_TIMESTAMP"]
        params: list = [status]

        if attempt is not None:
            updates.append("attempt_number = ?")
            params.append(attempt)
        if confidence is not None:
            updates.append("llm_confidence = ?")
            params.append(confidence)
        if golden_pass is not None:
            updates.append("golden_test_pass = ?")
            params.append(golden_pass)
        if diff is not None:
            updates.append("diff = ?")
            params.append(diff)

        params.append(cycle_id)
        conn.execute(f"UPDATE healing_cycles SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()
        conn.close()
