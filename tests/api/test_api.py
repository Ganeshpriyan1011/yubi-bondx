from decimal import Decimal, localcontext

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

import src.api.routes as api_routes
from src.api.app import create_app
from src.api.sample_data import SAMPLE_SNAPSHOT_ID, sample_bond_payload


@pytest.fixture
def client():
    return TestClient(create_app(), raise_server_exceptions=False)


def pricing_payload():
    return {
        "bond": sample_bond_payload(),
        "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID,
    }


def test_health_endpoint_returns_service_status(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_market_data_snapshot_list_and_inspection(client):
    listing = client.get("/v1/market-data/snapshots")
    assert listing.status_code == 200
    assert listing.json()["snapshots"][0]["snapshot_id"] == SAMPLE_SNAPSHOT_ID

    snapshot = client.get(
        f"/v1/market-data/snapshots/{SAMPLE_SNAPSHOT_ID}"
    )
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert body["currency"] == "INR"
    assert body["quote_type"] == "continuous_zero_rate"
    assert body["nodes"]


def test_unknown_snapshot_returns_structured_not_found(client):
    response = client.get("/v1/market-data/snapshots/not-loaded")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "market_data_snapshot_not_found"


def test_empty_snapshot_registry_does_not_load_sample_data():
    empty_client = TestClient(
        create_app({}),
        raise_server_exceptions=False,
    )
    assert empty_client.get("/v1/market-data/snapshots").json() == {
        "snapshots": []
    }


def test_single_pricing_returns_decimal_strings_and_consistent_quote_basis(client):
    response = client.post("/v1/pricing", json=pricing_payload())
    assert response.status_code == 200
    result = response.json()
    assert result["market_data_snapshot_id"] == SAMPLE_SNAPSHOT_ID
    assert isinstance(result["dirty_price"], str)
    assert isinstance(result["clean_price"], str)
    assert Decimal(result["dirty_price"]) == (
        Decimal(result["clean_price"]) + Decimal(result["accrued_interest"])
    )


@pytest.mark.parametrize("price_type", ("dirty", "clean"))
def test_yield_solver_accepts_clean_and_dirty_market_quotes(client, price_type):
    priced = client.post("/v1/pricing", json=pricing_payload()).json()
    quote = priced[f"{price_type}_price"]
    response = client.post(
        "/v1/yield-to-maturity",
        json={
            "bond": sample_bond_payload(),
            "market_price": quote,
            "market_price_type": price_type,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["market_price_type"] == price_type
    assert result["settlement_date"] == "2025-02-15"
    assert Decimal(result["annual_yield"]).is_finite()
    assert Decimal(result["dirty_price"]) == (
        Decimal(result["clean_price"]) + Decimal(result["accrued_interest"])
    )


def test_yield_response_echoes_effective_settlement_date(client):
    settlement = "2025-08-15"
    pricing = client.post(
        "/v1/pricing",
        json={
            **pricing_payload(),
            "settlement_date": settlement,
        },
    )
    assert pricing.status_code == 200
    response = client.post(
        "/v1/yield-to-maturity",
        json={
            "bond": sample_bond_payload(),
            "market_price": pricing.json()["clean_price"],
            "market_price_type": "clean",
            "settlement_date": settlement,
        },
    )
    assert response.status_code == 200
    assert response.json()["settlement_date"] == settlement


def test_risk_endpoint_returns_documented_metric_fields(client):
    response = client.post(
        "/v1/risk",
        json={
            "bond": sample_bond_payload(),
            "annual_yield": "0.035",
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert Decimal(result["macaulay_duration_years"]) > 0
    assert Decimal(result["modified_duration_years"]) > 0
    assert Decimal(result["convexity_years_squared"]) > 0
    assert Decimal(result["dv01"]) > 0
    assert all(
        isinstance(result[field], str)
        for field in (
            "dirty_price",
            "accrued_interest",
            "macaulay_duration_years",
            "modified_duration_years",
            "convexity_years_squared",
            "dv01",
        )
    )


def test_sensitivity_returns_dirty_price_scenarios(client):
    response = client.post(
        "/v1/sensitivity",
        json={
            "bond": sample_bond_payload(),
            "base_yield": "0.035",
            "yield_shocks": ["0.001", "-0.001"],
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert len(result["scenarios"]) == 2
    assert [scenario["yield_shock"] for scenario in result["scenarios"]] == [
        "0.001",
        "-0.001",
    ]
    for scenario in result["scenarios"]:
        assert Decimal(scenario["price_change"]) == (
            Decimal(scenario["dirty_price"])
            - Decimal(result["base_dirty_price"])
        )
        assert Decimal(scenario["percentage_price_change"]) == (
            Decimal(scenario["price_change"])
            / Decimal(result["base_dirty_price"])
            * Decimal("100")
        )
    assert result["accrued_interest"]


def test_batch_preserves_order_and_isolates_pricing_and_term_errors(client):
    valid_bond = sample_bond_payload("VALID")
    wrong_currency = sample_bond_payload("WRONG-CURRENCY") | {"currency": "USD"}
    invalid_terms = sample_bond_payload("INVALID-TERMS") | {
        "maturity_date": "2023-12-01"
    }
    response = client.post(
        "/v1/pricing/batch",
        json={
            "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID,
            "bonds": [valid_bond, wrong_currency, invalid_terms],
        },
    )
    assert response.status_code == 200
    outcomes = response.json()["outcomes"]
    assert len(outcomes) == 3
    assert [row["input_index"] for row in outcomes] == [0, 1, 2]
    assert [row["instrument_id"] for row in outcomes] == [
        "VALID",
        "WRONG-CURRENCY",
        "INVALID-TERMS",
    ]
    assert [row["status"] for row in outcomes] == [
        "success",
        "failure",
        "failure",
    ]
    assert outcomes[0]["price_result"]["clean_price"]
    assert outcomes[1]["error"]["code"] == "market_data.currency"
    assert outcomes[2]["error"]["code"] == "validation_error"


def test_batch_requires_snapshot_and_preserves_input_order(client):
    body = {
        "bonds": [
            sample_bond_payload("A"),
            sample_bond_payload("B"),
        ]
    }
    missing = client.post("/v1/pricing/batch", json=body)
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "request_validation_error"

    unknown = client.post(
        "/v1/pricing/batch",
        json={
            **body,
            "market_data_snapshot_id": "unknown",
        },
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "market_data_snapshot_not_found"


def test_demand_scenarios_are_ordered_and_decimal_serialized(client):
    response = client.post(
        "/v1/demand/scenarios",
        json={
            "baseline_quantity": "1000",
            "reference_price": "100",
            "elasticity": "-0.8",
            "scenario_prices": ["110", "100", "90"],
        },
    )
    assert response.status_code == 200
    scenarios = response.json()["scenarios"]
    assert [item["scenario_price"] for item in scenarios] == ["110", "100", "90"]
    assert Decimal(scenarios[0]["demand_quantity"]) < Decimal("1000")
    assert Decimal(scenarios[1]["demand_quantity"]) == Decimal("1000")
    assert Decimal(scenarios[2]["demand_quantity"]) > Decimal("1000")
    with localcontext() as context:
        context.prec = 34
        for item in scenarios:
            quantity_change = Decimal(item["demand_quantity"]) - Decimal("1000")
            assert Decimal(item["absolute_quantity_change"]) == quantity_change
            assert Decimal(item["percentage_quantity_change"]) == (
                quantity_change / Decimal("1000") * Decimal("100")
            )


@pytest.mark.parametrize(
    "mutate",
    (
        lambda body: body["bond"].update(face_value="0"),
        lambda body: body["bond"].update(coupon_rate=0.045),
        lambda body: body["bond"].update(unexpected="field"),
    ),
)
def test_malformed_pricing_input_uses_structured_422(client, mutate):
    body = pricing_payload()
    mutate(body)
    response = client.post("/v1/pricing", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"
    assert isinstance(response.json()["error"]["details"], list)
    assert "detail" not in response.json()


def test_pricing_requires_explicit_snapshot_id(client):
    response = client.post(
        "/v1/pricing",
        json={"bond": sample_bond_payload()},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


def test_cross_field_bond_validation_returns_structured_422(client):
    body = pricing_payload()
    body["bond"]["maturity_date"] = "2023-12-01"
    response = client.post("/v1/pricing", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"
    assert response.json()["error"]["details"]


def test_market_data_currency_error_returns_structured_422(client):
    body = pricing_payload()
    body["bond"]["currency"] = "USD"
    response = client.post("/v1/pricing", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "market_data_error"


def test_unexpected_api_error_is_logged_and_sanitized(client, monkeypatch, caplog):
    def fail_unexpectedly(*_args, **_kwargs):
        raise RuntimeError("private implementation detail")

    monkeypatch.setattr(api_routes, "price_bond", fail_unexpectedly)
    response = client.post("/v1/pricing", json=pricing_payload())

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "private implementation detail" not in response.text
    assert "Unhandled BondX API exception" in caplog.text


def test_internal_pydantic_validation_error_is_not_mapped_to_client_422(
    client,
    monkeypatch,
    caplog,
):
    class InternalResult(BaseModel):
        count: int

    with pytest.raises(ValidationError) as validation_error:
        InternalResult(count="not-an-integer")

    def fail_with_internal_validation(*_args, **_kwargs):
        raise validation_error.value

    monkeypatch.setattr(api_routes, "price_bond", fail_with_internal_validation)
    response = client.post("/v1/pricing", json=pricing_payload())

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "not-an-integer" not in response.text
    assert "Unhandled BondX API exception" in caplog.text


def test_openapi_documents_api_routes(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/v1/pricing" in paths
    assert "/v1/pricing/batch" in paths
    assert "/v1/demand/scenarios" in paths
