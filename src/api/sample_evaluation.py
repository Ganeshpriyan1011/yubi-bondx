"""Run deterministic end-to-end API checks without external services."""

import json

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.sample_data import (
    SAMPLE_SNAPSHOT_ID,
    sample_bond_payload,
    sample_bond_terms,
)
from src.cashflows.cashflows import generate_cashflows


def run_sample_evaluation() -> dict[str, object]:
    client = TestClient(create_app())
    bond = sample_bond_payload()

    health = client.get("/health")
    assert health.status_code == 200 and health.json()["status"] == "ok"

    snapshots = client.get("/v1/market-data/snapshots")
    assert snapshots.status_code == 200
    assert snapshots.json()["snapshots"][0]["snapshot_id"] == SAMPLE_SNAPSHOT_ID

    snapshot = client.get(f"/v1/market-data/snapshots/{SAMPLE_SNAPSHOT_ID}")
    assert snapshot.status_code == 200 and snapshot.json()["nodes"]

    pricing = client.post(
        "/v1/pricing",
        json={
            "bond": bond,
            "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID,
        },
    )
    assert pricing.status_code == 200
    price_result = pricing.json()
    assert price_result["dirty_price"] and price_result["clean_price"]

    ytm = client.post(
        "/v1/yield-to-maturity",
        json={
            "bond": bond,
            "market_price": price_result["dirty_price"],
            "market_price_type": "dirty",
        },
    )
    assert ytm.status_code == 200 and ytm.json()["annual_yield"]

    risk = client.post(
        "/v1/risk",
        json={"bond": bond, "annual_yield": ytm.json()["annual_yield"]},
    )
    assert risk.status_code == 200 and risk.json()["dv01"]

    sensitivity = client.post(
        "/v1/sensitivity",
        json={
            "bond": bond,
            "base_yield": ytm.json()["annual_yield"],
            "yield_shocks": ["-0.001", "0.001"],
        },
    )
    assert sensitivity.status_code == 200
    assert len(sensitivity.json()["scenarios"]) == 2

    batch = client.post(
        "/v1/pricing/batch",
        json={
            "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID,
            "bonds": [bond, sample_bond_payload("SAMPLE-USD") | {"currency": "USD"}],
        },
    )
    assert batch.status_code == 200
    assert [row["input_index"] for row in batch.json()["outcomes"]] == [0, 1]
    assert [row["status"] for row in batch.json()["outcomes"]] == [
        "success",
        "failure",
    ]

    demand = client.post(
        "/v1/demand/scenarios",
        json={
            "baseline_quantity": "1000",
            "reference_price": "100",
            "elasticity": "-0.8",
            "scenario_prices": ["90", "100", "110"],
        },
    )
    assert demand.status_code == 200
    assert len(demand.json()["scenarios"]) == 3

    invalid = client.post(
        "/v1/pricing",
        json={
            "bond": bond | {"face_value": "0"},
            "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID,
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "request_validation_error"

    missing_snapshot = client.post(
        "/v1/pricing",
        json={"bond": bond, "market_data_snapshot_id": "missing-snapshot"},
    )
    assert missing_snapshot.status_code == 404
    assert (
        missing_snapshot.json()["error"]["code"]
        == "market_data_snapshot_not_found"
    )

    terms = sample_bond_terms()
    cashflows = generate_cashflows(terms)

    return {
        "status": "passed",
        "checks": [
            "health",
            "market_data",
            "pricing",
            "yield_to_maturity",
            "risk",
            "sensitivity",
            "batch",
            "demand",
            "invalid_input",
        ],
        "bond_terms": bond,
        "market_snapshot": snapshot.json(),
        "cashflows": [
            {
                "contractual_payment_date": flow.contractual_payment_date.isoformat(),
                "payment_date": flow.payment_date.isoformat(),
                "accrual_start": flow.accrual_start.isoformat(),
                "accrual_end": flow.accrual_end.isoformat(),
                "accrual_fraction": str(flow.accrual_fraction),
                "coupon_amount": str(flow.coupon_amount),
                "principal_repayment": str(flow.principal_repayment),
                "total_cash_flow": str(flow.total_cash_flow),
                "currency": flow.currency,
                "status": (
                    "future"
                    if flow.payment_date > terms.settlement_date
                    else "excluded_on_or_before_settlement"
                ),
            }
            for flow in cashflows
        ],
        "pricing": price_result,
        "yield_to_maturity": ytm.json(),
        "risk": risk.json(),
        "sensitivity": sensitivity.json(),
        "batch": batch.json(),
        "demand": {
            "baseline_quantity": "1000",
            "reference_price": "100",
            "elasticity": "-0.8",
            "scenarios": demand.json()["scenarios"],
        },
    }


def render_financial_report(report: dict[str, object]) -> str:
    """Render actual sample-evaluation results as a readable financial report."""
    bond = report["bond_terms"]
    snapshot = report["market_snapshot"]
    pricing = report["pricing"]
    ytm = report["yield_to_maturity"]
    risk = report["risk"]
    sensitivity = report["sensitivity"]
    batch = report["batch"]
    demand = report["demand"]
    cashflows = report["cashflows"]

    lines = [
        "",
        "=" * 78,
        "BondX - Offline Sample Financial Evaluation",
        "=" * 78,
        "",
        "1. Bond terms and market snapshot",
        (
            f"Bond: {bond['instrument_id']} | {bond['currency']} "
            f"{bond['face_value']} face | coupon {bond['coupon_rate']} "
            f"({bond['coupon_frequency']})"
        ),
        (
            f"Issue: {bond['issue_date']} | Settlement: {bond['settlement_date']} "
            f"| Maturity: {bond['maturity_date']}"
        ),
        (
            f"Coupon day count: {bond['day_count_convention']} | "
            f"Yield day count: {bond.get('yield_day_count_convention') or bond['day_count_convention']} "
            f"| Compounding: {bond['compounding_convention']}"
        ),
        (
            f"Calendar: {bond['business_calendar']} | "
            f"Payment adjustment: {bond['business_day_convention']}"
        ),
        (
            f"Snapshot: {snapshot['snapshot_id']} v{snapshot['version']} | "
            f"Curve: {snapshot['curve_id']} | Currency: {snapshot['currency']}"
        ),
        (
            f"Curve reference: {snapshot['reference_date']} | "
            f"Quotes: {snapshot['quote_type']} | "
            f"Interpolation: {snapshot['interpolation']} | "
            f"Extrapolation: {snapshot['extrapolation']}"
        ),
        "Curve nodes (maturity date | value):",
    ]
    lines.extend(
        f"{node['maturity_date']} | {node['value']}"
        for node in snapshot["nodes"]
    )
    lines.extend(
        [
            "",
            "2. Cash-flow schedule",
            (
                "Contract date | Payment date | Accrual period | Fraction | "
                "Coupon | Principal | Total | Settlement status"
            ),
        ]
    )

    for flow in cashflows:
        lines.append(
            f"{flow['contractual_payment_date']} | {flow['payment_date']} | "
            f"{flow['accrual_start']} to {flow['accrual_end']} | "
            f"{flow['accrual_fraction']} | {flow['coupon_amount']} | "
            f"{flow['principal_repayment']} | {flow['total_cash_flow']} | "
            f"{flow['status']}"
        )

    lines.extend(
        [
            "",
            "3. Settlement pricing",
            f"Dirty price:       {pricing['dirty_price']} {pricing['currency']}",
            f"Accrued interest:  {pricing['accrued_interest']} {pricing['currency']}",
            f"Clean price:       {pricing['clean_price']} {pricing['currency']}",
            (
                "Discounted remaining cash flows: "
                f"{pricing['discounted_cash_flow_count']}"
            ),
            "",
            "4. Yield to maturity",
            f"Quote basis: {ytm['market_price_type']}",
            f"Annual yield: {ytm['annual_yield']}",
            f"Solver iterations: {ytm['iterations']}",
            f"Log-price residual: {ytm['log_price_residual']}",
            f"Effective settlement: {ytm['settlement_date']}",
            "",
            "5. Duration",
            f"Macaulay duration: {risk['macaulay_duration_years']} years",
            f"Modified duration: {risk['modified_duration_years']} years",
            "",
            "6. Convexity and DV01",
            f"Convexity: {risk['convexity_years_squared']} years squared",
            (
                f"DV01: {risk['dv01']} {risk['currency']} per instrument "
                "(positive loss magnitude per +1 bp)"
            ),
            "",
            "7. Yield sensitivity (dirty-price basis)",
            (
                "Shock | Scenario yield | Dirty price | Price change | "
                "Change (%) | Duration approx. | Duration+convexity approx."
            ),
        ]
    )

    for scenario in sensitivity["scenarios"]:
        lines.append(
            f"{scenario['yield_shock']} | {scenario['scenario_yield']} | "
            f"{scenario['dirty_price']} | {scenario['price_change']} | "
            f"{scenario['percentage_price_change']} | "
            f"{scenario['duration_price_change']} | "
            f"{scenario['duration_convexity_price_change']}"
        )

    lines.extend(
        [
            "",
            "8. Batch pricing",
            "Index | Instrument | Status | Dirty price / error",
        ]
    )
    for outcome in batch["outcomes"]:
        if outcome["price_result"] is not None:
            result = outcome["price_result"]
            detail = (
                f"dirty={result['dirty_price']} {result['currency']}; "
                f"clean={result['clean_price']} {result['currency']}"
            )
        else:
            detail = (
                f"{outcome['error']['code']}: {outcome['error']['message']}"
            )
        lines.append(
            f"{outcome['input_index']} | {outcome['instrument_id']} | "
            f"{outcome['status']} | {detail}"
        )

    lines.extend(
        [
            "",
            "9. Demand elasticity projections",
            (
                f"Model: Q0={demand['baseline_quantity']}, "
                f"P0={demand['reference_price']}, "
                f"epsilon={demand['elasticity']} (configurable assumption)"
            ),
            "Price | Quantity | Quantity change | Change (%)",
        ]
    )
    for scenario in demand["scenarios"]:
        lines.append(
            f"{scenario['scenario_price']} | {scenario['demand_quantity']} | "
            f"{scenario['absolute_quantity_change']} | "
            f"{scenario['percentage_quantity_change']}"
        )

    lines.extend(
        [
            "",
            (
                f"Summary: {len(report['checks'])} evaluation checks passed; "
                f"{len(cashflows)} scheduled cash flows; "
                f"{len(sensitivity['scenarios'])} yield shocks; "
                f"{len(batch['outcomes'])} batch outcomes; "
                f"{len(demand['scenarios'])} demand scenarios."
            ),
            "All market data is deterministic and bundled; no external feed was used.",
            "=" * 78,
        ]
    )
    return "\n".join(lines)


def main() -> None:
    report = run_sample_evaluation()
    print(render_financial_report(report))
    print(
        json.dumps(
            {"status": report["status"], "checks": report["checks"]},
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
