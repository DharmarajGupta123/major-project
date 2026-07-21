import logging
from typing import Any, Dict, List, Tuple

import numpy as np

logger = logging.getLogger(__name__)

try:
    import shap

    HAS_SHAP = True
except ImportError:
    HAS_SHAP = False


def explain_prediction(
    features: Dict[str, float],
    prediction: Any = None,
    confidence: Any = None,
    model: Any = None,
    top_k: int = 5,
) -> Dict[str, Any]:
    if not features:
        raise ValueError("No numeric features available for explanation")

    feature_names = list(features.keys())
    feature_values = np.array([[float(features[name]) for name in feature_names]], dtype=float)

    shap_values = _shap_values_for_model(model, feature_values) if model is not None else None
    method = "shap" if shap_values is not None else "fallback"
    if shap_values is None:
        shap_values = _shap_values_for_proxy_model(feature_values)
        if shap_values is not None:
            method = "shap_proxy"
    if shap_values is None:
        shap_values = feature_values[0]

    contributions = _format_contributions(feature_names, feature_values[0], shap_values, top_k=top_k)
    response = {
        "prediction": prediction,
        "confidence": confidence,
        "top_feature_contributions": contributions,
        "summary": _build_summary(prediction, confidence, contributions),
        "method": method,
    }

    if not HAS_SHAP:
        response["warning"] = "SHAP is not installed; returning fallback contribution scores."

    return response


def explain_from_analysis_results(results: Dict[str, Any], top_k: int = 5) -> Dict[str, Any]:
    features = _extract_analysis_features(results)
    prediction = (results.get("final_stage") or {}).get("stage")
    confidence = (results.get("final_stage") or {}).get("confidence")
    return explain_prediction(features=features, prediction=prediction, confidence=confidence, top_k=top_k)


def explain_from_request_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not payload:
        raise ValueError("Missing request payload")

    top_k = int(payload.get("top_k", 5))
    top_k = max(1, min(top_k, 20))

    if payload.get("analysis_results"):
        return explain_from_analysis_results(payload["analysis_results"], top_k=top_k)

    features = _coerce_features(payload.get("features"), payload.get("feature_names"))
    prediction = payload.get("prediction")
    confidence = payload.get("confidence")
    return explain_prediction(features=features, prediction=prediction, confidence=confidence, top_k=top_k)


def _coerce_features(features: Any, feature_names: Any = None) -> Dict[str, float]:
    if isinstance(features, dict):
        out: Dict[str, float] = {}
        for key, value in features.items():
            if value is None:
                continue
            try:
                out[str(key)] = float(value)
            except (TypeError, ValueError):
                continue
        return out

    if isinstance(features, list):
        row = features
        if features and isinstance(features[0], list):
            row = features[0]
        names = feature_names or [f"feature_{idx}" for idx in range(len(row))]
        out = {}
        for idx, value in enumerate(row):
            if idx >= len(names):
                break
            try:
                out[str(names[idx])] = float(value)
            except (TypeError, ValueError):
                continue
        return out

    return {}


def _extract_analysis_features(results: Dict[str, Any]) -> Dict[str, float]:
    candidates = {
        "mri_confidence": (results.get("mri") or {}).get("confidence"),
        "sentiment_risk_score": (results.get("sentiment") or {}).get("cognitive_risk_score"),
        "cognitive_composite_score": (results.get("cognitive") or {}).get("composite_score"),
        "risk_overall_score": (results.get("risk_profile") or {}).get("overall_risk_score"),
        "handwriting_risk_score": (results.get("handwriting") or {}).get("handwriting_risk_score"),
        "audio_risk_score": (results.get("audio_sentiment") or {}).get("cognitive_risk_score"),
        "visual_risk_score": (results.get("visual_emotion") or {}).get("visual_risk_score"),
    }
    return _coerce_features(candidates)


def _shap_values_for_proxy_model(X: np.ndarray) -> np.ndarray | None:
    if not HAS_SHAP:
        return None

    background = np.vstack([np.zeros(X.shape[1]), X[0]])

    def _proxy_model(arr: np.ndarray) -> np.ndarray:
        return np.sum(arr, axis=1)

    try:
        explainer = shap.Explainer(_proxy_model, background)
        shap_values = explainer(X)
        values = np.array(shap_values.values)
        if values.ndim == 2:
            return values[0]
        return values.reshape(-1)[: X.shape[1]]
    except Exception as exc:
        logger.warning("SHAP explanation failed, using fallback: %s", exc)
        return None


def _shap_values_for_model(model: Any, X: np.ndarray) -> np.ndarray | None:
    if not HAS_SHAP:
        return None

    model_type = _detect_model_type(model)
    background = np.vstack([np.zeros(X.shape[1]), X[0]])

    try:
        if model_type == "tree":
            explainer = shap.TreeExplainer(model)
            shap_values = explainer.shap_values(X)
            values = np.array(shap_values)
            if values.ndim == 3:
                values = values[0]
            if values.ndim == 2:
                values = values[0]
            return values.reshape(-1)[: X.shape[1]]

        if model_type == "linear":
            explainer = shap.LinearExplainer(model, background)
        else:
            predict_fn = model.predict_proba if hasattr(model, "predict_proba") else model.predict
            explainer = shap.Explainer(predict_fn, background)

        shap_values = explainer(X)
        values = np.array(shap_values.values)
        if values.ndim == 3:
            values = values[0, :, 0]
        elif values.ndim == 2:
            values = values[0]
        return values.reshape(-1)[: X.shape[1]]
    except Exception as exc:
        logger.warning("Model-specific SHAP failed for '%s' model: %s", model_type, exc)
        return None


def _detect_model_type(model: Any) -> str:
    name = model.__class__.__name__.lower()
    if hasattr(model, "estimators_") or hasattr(model, "tree_") or "forest" in name or "boost" in name or "tree" in name:
        return "tree"
    if hasattr(model, "coef_") or "linear" in name or "logistic" in name:
        return "linear"
    return "generic"


def _format_contributions(
    feature_names: List[str], feature_values: np.ndarray, contributions: np.ndarray, top_k: int = 5
) -> List[Dict[str, Any]]:
    pairs: List[Tuple[str, float, float]] = []
    for idx, name in enumerate(feature_names):
        contrib = float(contributions[idx]) if idx < len(contributions) else 0.0
        value = float(feature_values[idx]) if idx < len(feature_values) else 0.0
        pairs.append((name, value, contrib))

    pairs.sort(key=lambda item: abs(item[2]), reverse=True)
    top = pairs[:top_k]

    return [
        {
            "feature": name,
            "feature_value": value,
            "contribution": contribution,
            "abs_contribution": abs(contribution),
            "direction": "positive" if contribution >= 0 else "negative",
        }
        for name, value, contribution in top
    ]


def _build_summary(prediction: Any, confidence: Any, contributions: List[Dict[str, Any]]) -> str:
    if not contributions:
        return "No feature contributions were available for this prediction."

    strongest = contributions[0]
    direction = "increased" if strongest["direction"] == "positive" else "decreased"
    pred_text = f"prediction '{prediction}'" if prediction is not None else "the current prediction"
    conf_text = f" (confidence: {confidence})" if confidence is not None else ""
    return (
        f"The strongest driver for {pred_text}{conf_text} was "
        f"'{strongest['feature']}' ({direction} contribution {strongest['contribution']:.4f})."
    )
