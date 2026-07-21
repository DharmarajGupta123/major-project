import pytest

from app.services.xai_service import explain_from_analysis_results, explain_from_request_payload, explain_prediction
from app.api.routes.enhanced_analysis import enhanced_bp


def test_explain_prediction_returns_top_contributions():
    result = explain_prediction(
        features={
            "mri_confidence": 0.87,
            "risk_overall_score": 0.42,
            "cognitive_composite_score": 18,
        },
        prediction="Mild Demented",
        confidence=0.82,
        top_k=2,
    )

    assert result["prediction"] == "Mild Demented"
    assert result["confidence"] == 0.82
    assert len(result["top_feature_contributions"]) == 2
    assert "summary" in result
    assert result["method"] in {"shap", "shap_proxy", "fallback"}


def test_explain_from_analysis_results_extracts_pipeline_fields():
    result = explain_from_analysis_results(
        {
            "final_stage": {"stage": "Very Mild Demented", "confidence": 0.77},
            "mri": {"confidence": 0.9},
            "risk_profile": {"overall_risk_score": 0.35},
        }
    )

    assert result["prediction"] == "Very Mild Demented"
    assert result["confidence"] == 0.77
    assert result["top_feature_contributions"]


def test_explain_from_request_payload_requires_payload():
    with pytest.raises(ValueError):
        explain_from_request_payload({})


def test_explain_endpoint_success():
    from flask import Flask

    app = Flask(__name__)
    app.register_blueprint(enhanced_bp)
    client = app.test_client()

    resp = client.post(
        "/api/analysis/explain",
        json={
            "features": {
                "mri_confidence": 0.9,
                "risk_overall_score": 0.4,
                "cognitive_composite_score": 20,
            },
            "prediction": "Mild Demented",
            "confidence": 0.8,
        },
    )

    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True
    assert "top_feature_contributions" in payload["results"]


def test_explain_endpoint_missing_body():
    from flask import Flask

    app = Flask(__name__)
    app.register_blueprint(enhanced_bp)
    client = app.test_client()

    resp = client.post("/api/analysis/explain", json={})
    assert resp.status_code == 400
    payload = resp.get_json()
    assert payload["success"] is False
