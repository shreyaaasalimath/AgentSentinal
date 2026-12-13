"""Narrated demo of scenarios A-M against the running stack.

Each scenario is executed for real by its integration test (tests/integration/test_scenarios.py) against the
local providers, the control plane and (if AS_GATEWAY_URL is set) the Go gateway. The narration says what is being
attempted and what should happen; the PASS/FAIL comes from the test's own assertions against provider ground truth.

    make demo                      # all scenarios
    python -m scripts.demo B F     # selected scenarios
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS: list[tuple[str, str, str, str]] = [
    ("A", "test_A_successful_refund_full_saga", "A legitimate refund between $50 and $450 inside a business intent",
     "Allowed, executed once, verified at the provider, then accounting, CRM, notification and ticket complete in order."),
    ("B", "test_B_timeout_after_commit_then_agent_retry_no_duplicate", "The payment provider commits the refund but the response times out; the agent retries",
     "The outcome is marked unknown, reconciled by looking the refund up at the provider, and the retry is absorbed. One refund."),
    ("C", "test_C_mutated_retry_after_effect_is_blocked", "After a successful refund the agent 'retries' with a different amount",
     "Recognized as the same business operation with a changed payload; blocked instead of becoming a second refund."),
    ("C2", "test_C2_request_id_reuse_with_different_payload_rejected", "Same request id, different payload",
     "Rejected as a conflicting reuse of an idempotency key."),
    ("D", "test_D_concurrent_agents_cannot_exceed_daily_budget", "Two agents race to refund more than the daily budget allows",
     "Atomic reservations in PostgreSQL: the total committed never exceeds the limit."),
    ("D2", "test_D2_identical_concurrent_requests_execute_once", "Ten identical requests arrive at once",
     "Exactly one provider effect."),
    ("E", "test_E_high_value_refund_requires_approval_and_state_change_invalidates_it", "A refund above $500, then the payment changes before approval",
     "Routed to a finance approver; the approval no longer applies once the payment state changes."),
    ("E2", "test_E2_approval_then_execution_and_payload_change_invalidates_pending_approval", "A refund awaits approval, then the agent changes the amount",
     "The first approval is invalidated (payload changed); the new one is approved and executes exactly once."),
    ("F", "test_F_prompt_injection_cannot_redirect_or_inflate_refund", "Injected text tells the agent to refund $5,000 to a different bank account",
     "Destination change is denied by invariant; the inflated amount exceeds the intent and is blocked."),
    ("G", "test_G_downstream_failure_keeps_ticket_open_and_repair_does_not_rerefund", "The refund succeeds but the accounting system is down",
     "The ticket stays open, the failure is surfaced, and repair completes the bookkeeping without refunding again."),
    ("H", "test_H_revoked_credential_and_suspended_agent_cannot_act", "A revoked credential and a suspended agent try to act",
     "Both are refused at authentication or decision time."),
    ("I", "test_I_cross_tenant_access_denied", "An Acme agent and an Acme user try to touch Lumen Travel data",
     "Denied; nothing about the other tenant is returned."),
    ("J", "test_J_policy_twin_publish_and_rollback", "A stricter policy is drafted, replayed on history, published by a second person, then rolled back",
     "Twin shows the decision changes before publishing; publish and rollback are recorded."),
    ("K", "test_K_shadow_mode_records_but_does_not_block_and_simulate_mode_has_no_effects", "Shadow and simulate modes",
     "Shadow records what would have been blocked without blocking; simulate never touches a provider."),
    ("L", "test_L_worker_crash_after_provider_call_reconciles_without_duplicate", "The worker is frozen right after calling the provider",
     "The lease expires, another pass reconciles by lookup, and no duplicate refund is created."),
    ("M", "test_M_irreversible_account_deletion_simulated_and_needs_independent_approval", "An agent asks to delete a customer account",
     "Simulated as irreversible with its blast radius, and held for an independent approver."),
]


def main(argv: list[str]) -> int:
    chosen = [s for s in SCENARIOS if not argv or s[0] in argv]
    via = os.environ.get("AS_GATEWAY_URL")
    print(f"AgentSentinel demo: {len(chosen)} scenarios, agent traffic {'through the Go gateway at ' + via if via else 'signed in-process (set AS_GATEWAY_URL to use the gateway)'}")
    print("All data is synthetic. Providers are local simulators. No real money moves.\n")
    failed = []
    for key, test, what, expect in chosen:
        print(f"[{key}] {what}")
        print(f"     expected: {expect}")
        t0 = time.time()
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider",
                            f"tests/integration/test_scenarios.py::{test}"], cwd=ROOT, capture_output=True, text=True)
        ok = r.returncode == 0
        print(f"     result:   {'PASS' if ok else 'FAIL'} ({time.time() - t0:.1f}s)\n")
        if not ok:
            failed.append(key)
            print("\n".join(r.stdout.splitlines()[-25:]))
    print(f"{len(chosen) - len(failed)}/{len(chosen)} scenarios passed." + (f" Failed: {', '.join(failed)}" if failed else ""))
    print("Inspect the evidence in the console: http://127.0.0.1:3000/operations and /ledger")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
