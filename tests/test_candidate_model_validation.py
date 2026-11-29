import pickle

from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def test_candidate_model_validation_rejects_incomplete_model(tmp_path):
    predictor = EnhancedPL5Predictor()
    predictor.models_dir = tmp_path

    result = predictor.validate_candidate_model()

    assert result["passed"] is False
    assert result["checks"]["trained"] is False


def test_candidate_model_validation_requires_six_finite_weights():
    predictor = EnhancedPL5Predictor()
    predictor.is_trained = True
    predictor.feature_cols = ["f1"]
    predictor.trained_feature_dim = 1
    predictor.stacking = {"wan": object()}
    predictor.hmm_models = {"wan": object()}
    predictor.copula_model = object()
    predictor.bsts_models = {"wan": object()}
    predictor.weights = {
        "stacking": 1 / 6,
        "hmm": 1 / 6,
        "copula": 1 / 6,
        "bsts": 1 / 6,
        "mamba": 1 / 6,
        "itransformer": 1 / 6,
    }

    result = predictor.validate_candidate_model()

    assert result["passed"] is True
    assert result["checks"]["weights"] is True


def test_load_models_rejects_failed_integrity_check(tmp_path, monkeypatch):
    predictor = EnhancedPL5Predictor()
    predictor.models_dir = tmp_path
    model_path = tmp_path / "enhanced_predictor_v10.pkl"
    model_path.write_bytes(pickle.dumps({"model_version": "V10.0"}))

    monkeypatch.setattr(
        predictor.version_manager,
        "detect_version",
        lambda state: "V10.0",
    )
    monkeypatch.setattr(
        predictor.version_manager,
        "validate_model_integrity",
        lambda path: {"valid": False, "checksum_match": False, "errors": ["bad checksum"]},
    )

    assert predictor.load_models(validate_integrity=True, auto_migrate=False) is False
