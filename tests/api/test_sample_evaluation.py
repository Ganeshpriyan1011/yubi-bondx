from decimal import Decimal

from src.api.sample_evaluation import (
    render_financial_report,
    run_sample_evaluation,
)


def test_sample_evaluation_report_contains_calculated_financial_results():
    report = run_sample_evaluation()
    rendered = render_financial_report(report)

    assert report["status"] == "passed"
    assert len(report["cashflows"]) > 0
    assert report["pricing"]["dirty_price"]
    assert report["yield_to_maturity"]["annual_yield"]
    assert report["risk"]["macaulay_duration_years"]
    assert report["risk"]["modified_duration_years"]
    assert report["risk"]["convexity_years_squared"]
    assert report["risk"]["dv01"]
    assert len(report["sensitivity"]["scenarios"]) == 2
    assert len(report["batch"]["outcomes"]) == 2
    assert len(report["demand"]["scenarios"]) == 3

    assert Decimal(report["pricing"]["dirty_price"]) == (
        Decimal(report["pricing"]["clean_price"])
        + Decimal(report["pricing"]["accrued_interest"])
    )
    assert Decimal(report["cashflows"][-1]["principal_repayment"]) == Decimal(
        report["bond_terms"]["face_value"]
    )

    for section in (
        "1. Bond terms and market snapshot",
        "2. Cash-flow schedule",
        "3. Settlement pricing",
        "4. Yield to maturity",
        "5. Duration",
        "6. Convexity and DV01",
        "7. Yield sensitivity",
        "8. Batch pricing",
        "9. Demand elasticity projections",
    ):
        assert section in rendered

    assert report["pricing"]["dirty_price"] in rendered
    assert report["risk"]["dv01"] in rendered
    assert report["demand"]["scenarios"][0]["demand_quantity"] in rendered
