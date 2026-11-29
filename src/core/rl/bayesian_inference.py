"""
贝叶斯推理模块 - 提供不确定性量化和概率校准
"""

import logging

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin

logger = logging.getLogger("PL5.src.core.rl.bayesian_inference")


class BayesianEnsemble:
    def __init__(self, base_estimators: list[BaseEstimator], n_bootstrap: int = 30):
        self.base_estimators = base_estimators
        self.n_bootstrap = n_bootstrap
        self.fitted_estimators: list[list[BaseEstimator]] = []
        self.is_fitted = False

    def fit(self, X: np.ndarray, y: np.ndarray) -> "BayesianEnsemble":
        n_samples = len(X)
        self.fitted_estimators = []

        for _ in range(self.n_bootstrap):
            boot_indices = np.random.choice(n_samples, n_samples, replace=True)
            X_boot = X[boot_indices]
            y_boot = y[boot_indices]

            estimators = []
            for est in self.base_estimators:
                from sklearn.base import clone

                est_clone = clone(est)
                est_clone.fit(X_boot, y_boot)
                estimators.append(est_clone)

            self.fitted_estimators.append(estimators)

        self.is_fitted = True
        return self

    def predict_proba_with_uncertainty(
        self, X: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if not self.is_fitted:
            raise ValueError("Model not fitted")

        all_predictions = []

        for estimators in self.fitted_estimators:
            for est in estimators:
                if hasattr(est, "predict_proba"):
                    pred = est.predict_proba(X)
                    all_predictions.append(pred)

        if not all_predictions:
            n_classes = 10
            return (
                np.ones((len(X), n_classes)) / n_classes,
                np.zeros((len(X), n_classes)),
                np.zeros(len(X)),
            )

        all_predictions = np.array(all_predictions)

        mean_pred = np.mean(all_predictions, axis=0)
        std_pred = np.std(all_predictions, axis=0)

        entropy = -np.sum(mean_pred * np.log(mean_pred + 1e-10), axis=1)

        return mean_pred, std_pred, entropy

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        mean, _, _ = self.predict_proba_with_uncertainty(X)
        return mean

    def predict(self, X: np.ndarray) -> np.ndarray:
        proba = self.predict_proba(X)
        return np.argmax(proba, axis=1)


class MCDropoutEstimator(BaseEstimator, ClassifierMixin):
    def __init__(
        self, base_estimator: BaseEstimator = None, dropout_rate: float = 0.2, n_samples: int = 50
    ):
        self.base_estimator = base_estimator
        self.dropout_rate = dropout_rate
        self.n_samples = n_samples
        self.classes_ = np.arange(10)
        self.fitted_model_ = None
        self.use_torch_dropout = False
        self.torch_model_ = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> "MCDropoutEstimator":
        try:
            import torch  # 可用性探测/受保护导入（Spec 3.2.2 保留）  # noqa: F401
            from torch import nn  # 可用性探测/受保护导入（Spec 3.2.2 保留）  # noqa: F401

            self._fit_torch_model(X, y)
            self.use_torch_dropout = True
            return self
        except ImportError:
            logger.warning('[silent-except] src/core/rl/bayesian_inference.py:L104 in fit: ImportError 异常被静默吞掉，已留痕', exc_info=True)

        from sklearn.base import clone

        if self.base_estimator is None:
            from sklearn.ensemble import RandomForestClassifier

            self.base_estimator = RandomForestClassifier(
                n_estimators=50, max_depth=8, random_state=42
            )

        self.fitted_model_ = clone(self.base_estimator)
        self.fitted_model_.fit(X, y)
        return self

    def _fit_torch_model(self, X: np.ndarray, y: np.ndarray):
        import torch
        from torch import nn

        n_features = X.shape[1]
        n_classes = len(self.classes_)

        class DropoutNN(nn.Module):
            def __init__(self, n_features, n_classes, dropout_rate):
                super().__init__()
                self.fc1 = nn.Linear(n_features, 256)
                self.dropout1 = nn.Dropout(dropout_rate)
                self.fc2 = nn.Linear(256, 128)
                self.dropout2 = nn.Dropout(dropout_rate)
                self.fc3 = nn.Linear(128, n_classes)

            def forward(self, x):
                x = torch.relu(self.fc1(x))
                x = self.dropout1(x)
                x = torch.relu(self.fc2(x))
                x = self.dropout2(x)
                x = self.fc3(x)
                return torch.softmax(x, dim=1)

        self.torch_model_ = DropoutNN(n_features, n_classes, self.dropout_rate)
        X_tensor = torch.tensor(X, dtype=torch.float32)
        y_tensor = torch.tensor(y, dtype=torch.long)

        optimizer = torch.optim.Adam(self.torch_model_.parameters(), lr=0.001)
        criterion = nn.CrossEntropyLoss()

        for epoch in range(100):
            optimizer.zero_grad()
            outputs = self.torch_model_(X_tensor)
            loss = criterion(outputs, y_tensor)
            loss.backward()
            optimizer.step()

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        if self.use_torch_dropout and self.torch_model_ is not None:
            return self._predict_proba_torch(X)

        if self.fitted_model_ is None:
            return np.ones((len(X), 10)) / 10

        proba_list = []
        for _ in range(self.n_samples):
            mask = np.random.rand(*X.shape) >= self.dropout_rate
            X_subset = X * mask

            if hasattr(self.fitted_model_, "predict_proba"):
                proba = self.fitted_model_.predict_proba(X_subset)
            else:
                proba = np.zeros((len(X), 10))
                predictions = self.fitted_model_.predict(X_subset)
                for i, pred in enumerate(predictions):
                    proba[i, int(pred)] = 1.0

            proba_list.append(proba)

        return np.mean(proba_list, axis=0)

    def _predict_proba_torch(self, X: np.ndarray) -> np.ndarray:
        import torch

        X_tensor = torch.tensor(X, dtype=torch.float32)

        self.torch_model_.train()

        proba_list = []
        for _ in range(self.n_samples):
            with torch.no_grad():
                outputs = self.torch_model_(X_tensor)
                proba_list.append(outputs.cpu().numpy())

        self.torch_model_.eval()

        return np.mean(proba_list, axis=0)

    def predict(self, X: np.ndarray) -> np.ndarray:
        proba = self.predict_proba(X)
        return np.argmax(proba, axis=1)

    def predict_proba_with_uncertainty(
        self, X: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.use_torch_dropout and self.torch_model_ is not None:
            return self._predict_proba_with_uncertainty_torch(X)

        if self.fitted_model_ is None:
            n_classes = 10
            return (
                np.ones((len(X), n_classes)) / n_classes,
                np.zeros((len(X), n_classes)),
                np.zeros(len(X)),
            )

        proba_list = []
        for _ in range(self.n_samples):
            mask = np.random.rand(*X.shape) >= self.dropout_rate
            X_subset = X * mask

            if hasattr(self.fitted_model_, "predict_proba"):
                proba = self.fitted_model_.predict_proba(X_subset)
            else:
                proba = np.zeros((len(X), 10))
                predictions = self.fitted_model_.predict(X_subset)
                for i, pred in enumerate(predictions):
                    proba[i, int(pred)] = 1.0

            proba_list.append(proba)

        proba_array = np.array(proba_list)
        mean_pred = np.mean(proba_array, axis=0)
        std_pred = np.std(proba_array, axis=0)
        entropy = -np.sum(mean_pred * np.log(mean_pred + 1e-10), axis=1)

        return mean_pred, std_pred, entropy

    def _predict_proba_with_uncertainty_torch(
        self, X: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        import torch

        X_tensor = torch.tensor(X, dtype=torch.float32)

        self.torch_model_.train()

        proba_list = []
        for _ in range(self.n_samples):
            with torch.no_grad():
                outputs = self.torch_model_(X_tensor)
                proba_list.append(outputs.cpu().numpy())

        self.torch_model_.eval()

        proba_array = np.array(proba_list)
        mean_pred = np.mean(proba_array, axis=0)
        std_pred = np.std(proba_array, axis=0)
        entropy = -np.sum(mean_pred * np.log(mean_pred + 1e-10), axis=1)

        return mean_pred, std_pred, entropy


class CalibrationEvaluator:
    def __init__(self, n_bins: int = 10):
        self.n_bins = n_bins
        self.confidences: list[float] = []
        self.accuracies: list[bool] = []

    def add_prediction(self, confidence: float, is_correct: bool):
        self.confidences.append(confidence)
        self.accuracies.append(is_correct)

    def get_calibration_error(self) -> float:
        if len(self.confidences) < 10:
            return 1.0

        confidences = np.array(self.confidences)
        accuracies = np.array(self.accuracies, dtype=float)

        bin_boundaries = np.linspace(0, 1, self.n_bins + 1)
        ece = 0.0

        for i in range(self.n_bins):
            bin_lower = bin_boundaries[i]
            bin_upper = bin_boundaries[i + 1]

            mask = (confidences > bin_lower) & (confidences <= bin_upper)
            if mask.sum() > 0:
                bin_confidence = confidences[mask].mean()
                bin_accuracy = accuracies[mask].mean()
                ece += mask.sum() * abs(bin_confidence - bin_accuracy)

        ece /= len(self.confidences)
        return ece

    def get_reliability_diagram(self) -> dict:
        if len(self.confidences) < 10:
            return {"bins": [], "confidences": [], "accuracies": []}

        confidences = np.array(self.confidences)
        accuracies = np.array(self.accuracies, dtype=float)

        bin_boundaries = np.linspace(0, 1, self.n_bins + 1)
        bins = []
        confidences_per_bin = []
        accuracies_per_bin = []

        for i in range(self.n_bins):
            bin_lower = bin_boundaries[i]
            bin_upper = bin_boundaries[i + 1]

            mask = (confidences > bin_lower) & (confidences <= bin_upper)
            if mask.sum() > 0:
                bins.append((bin_lower + bin_upper) / 2)
                confidences_per_bin.append(confidences[mask].mean())
                accuracies_per_bin.append(accuracies[mask].mean())

        return {"bins": bins, "confidences": confidences_per_bin, "accuracies": accuracies_per_bin}


class UncertaintyAwarePredictor:
    def __init__(self, base_predictor):
        self.base_predictor = base_predictor
        self.calibration = CalibrationEvaluator()
        self.uncertainty_threshold = 0.3

    def predict_with_uncertainty(self, X: np.ndarray) -> dict:
        mean_pred, std_pred, entropy = self.base_predictor.predict_proba_with_uncertainty(X)

        predictions = np.argmax(mean_pred, axis=1)

        high_uncertainty_mask = entropy > self.uncertainty_threshold

        results = []
        for i in range(len(X)):
            uncertainty_level = "low"
            if entropy[i] > self.uncertainty_threshold * 2:
                uncertainty_level = "high"
            elif entropy[i] > self.uncertainty_threshold:
                uncertainty_level = "medium"

            results.append(
                {
                    "prediction": int(predictions[i]),
                    "confidence": float(mean_pred[i].max()),
                    "uncertainty": float(entropy[i]),
                    "uncertainty_level": uncertainty_level,
                    "std": float(std_pred[i].mean()),
                    "is_uncertain": bool(high_uncertainty_mask[i]),
                }
            )

        return {"predictions": results, "mean_prediction": mean_pred, "uncertainty": entropy}

    def calibrate(self, X_cal: np.ndarray, y_cal: np.ndarray):
        proba = self.base_predictor.predict_proba(X_cal)
        predictions = np.argmax(proba, axis=1)
        confidences = proba[np.arange(len(proba)), predictions]

        for conf, pred, true in zip(confidences, predictions, y_cal):
            self.calibration.add_prediction(float(conf), int(pred) == int(true))

        ece = self.calibration.get_calibration_error()
        logger.info(f"[UncertaintyAware] Calibration ECE: {ece:.4f}")
        return ece
