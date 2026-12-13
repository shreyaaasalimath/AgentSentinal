"""ROI calculator for an autonomous-refund deployment governed by AgentSentinel.

Every input is an assumption you supply about YOUR operation. The defaults are illustrative placeholders, not
benchmarks or customer data. The output separates labour savings (from automating refunds safely) from *avoided
exposure* (losses that controls are designed to prevent). Avoided exposure is an estimate of risk reduction, not
recovered revenue.

    python scripts/roi.py --refunds-per-month 20000 --avg-refund 42 --minutes-per-refund 6 --hourly-cost 38 \
        --automation-share 0.6 --incident-rate 0.002 --avg-incident-loss 180 --controls-effectiveness 0.9 --plan growth
"""
from __future__ import annotations

import argparse
import json

PLANS = {  # monthly list price in USD and included governed actions (see apps/api routes_org.PLANS)
    "developer": (0, 1_000, None), "growth": (499, 25_000, 15.0), "scale": (2_499, 250_000, 9.0), "enterprise": (10_000, None, None),
}


def compute(a: argparse.Namespace) -> dict:
    automated = a.refunds_per_month * a.automation_share
    labour = automated * a.minutes_per_refund / 60 * a.hourly_cost
    # Governed actions ≈ refunds plus downstream steps (accounting, CRM, notification, ticket) per automated refund.
    governed = automated * (1 + a.downstream_steps)
    price, included, overage_per_1000 = PLANS[a.plan]
    overage = 0.0
    if included is not None and overage_per_1000 and governed > included:
        overage = (governed - included) / 1000 * overage_per_1000
    platform = price + overage
    review_cost = automated * a.approval_share * a.review_minutes / 60 * a.hourly_cost
    exposure_unprotected = automated * a.incident_rate * a.avg_incident_loss
    avoided = exposure_unprotected * a.controls_effectiveness
    net = labour - review_cost - platform
    return {
        "assumptions": vars(a),
        "automated_refunds_per_month": round(automated),
        "governed_actions_per_month": round(governed),
        "labour_savings_usd": round(labour, 2),
        "human_review_cost_usd": round(review_cost, 2),
        "platform_cost_usd": round(platform, 2),
        "net_operating_benefit_usd": round(net, 2),
        "estimated_avoided_exposure_usd": round(avoided, 2),
        "note": ("Net operating benefit excludes avoided exposure. Avoided exposure is an estimate of losses the controls "
                 "are designed to prevent under your incident-rate assumption; it is not recovered revenue."),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refunds-per-month", type=float, default=10_000)
    ap.add_argument("--avg-refund", type=float, default=40.0, help="USD; informational")
    ap.add_argument("--minutes-per-refund", type=float, default=6.0, help="manual handling time today")
    ap.add_argument("--hourly-cost", type=float, default=35.0, help="loaded cost of a support agent hour, USD")
    ap.add_argument("--automation-share", type=float, default=0.5, help="share of refunds the AI agent handles")
    ap.add_argument("--approval-share", type=float, default=0.05, help="share of automated refunds routed to a human")
    ap.add_argument("--review-minutes", type=float, default=3.0)
    ap.add_argument("--downstream-steps", type=float, default=4.0)
    ap.add_argument("--incident-rate", type=float, default=0.002, help="share of unprotected agent refunds that go wrong")
    ap.add_argument("--avg-incident-loss", type=float, default=150.0, help="USD lost per incident (duplicate, over-refund, fraud)")
    ap.add_argument("--controls-effectiveness", type=float, default=0.8, help="share of those incidents the controls stop")
    ap.add_argument("--plan", choices=list(PLANS), default="growth")
    print(json.dumps(compute(ap.parse_args()), indent=2))


if __name__ == "__main__":
    main()
