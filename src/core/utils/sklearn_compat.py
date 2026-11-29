import logging

from sklearn.utils import validation

logger = logging.getLogger("PL5.src.core.utils.sklearn_compat")


def patch_force_all_finite():
    """Patch sklearn 1.8.0 compatibility - force_all_finite replaced by ensure_all_finite"""
    try:
        # Check if check_X_y has force_all_finite parameter
        import inspect

        sig = inspect.signature(validation.check_X_y)
        params = list(sig.parameters.keys())

        if "force_all_finite" not in params and "ensure_all_finite" in params:
            # Create wrapper functions that accept force_all_finite and map to ensure_all_finite
            original_check_X_y = validation.check_X_y
            original_check_array = validation.check_array

            def patched_check_X_y(X, y, **kwargs):
                if "force_all_finite" in kwargs:
                    kwargs["ensure_all_finite"] = kwargs.pop("force_all_finite")
                return original_check_X_y(X, y, **kwargs)

            def patched_check_array(array, **kwargs):
                if "force_all_finite" in kwargs:
                    kwargs["ensure_all_finite"] = kwargs.pop("force_all_finite")
                return original_check_array(array, **kwargs)

            validation.check_X_y = patched_check_X_y
            validation.check_array = patched_check_array
            logger.info("[sklearn_compat] patched force_all_finite -> ensure_all_finite")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[sklearn_compat] force_all_finite patch failed: {e}")


def patch_monotonic_cst():
    try:
        from sklearn.ensemble import (
            AdaBoostClassifier,
            ExtraTreesClassifier,
            GradientBoostingClassifier,
            RandomForestClassifier,
        )
        from sklearn.tree import DecisionTreeClassifier

        if not hasattr(DecisionTreeClassifier, "monotonic_cst"):
            DecisionTreeClassifier.monotonic_cst = None
        for cls in [
            RandomForestClassifier,
            GradientBoostingClassifier,
            ExtraTreesClassifier,
            AdaBoostClassifier,
        ]:
            if not hasattr(cls, "_support_missing_values"):

                def _support_missing_values(self, X):
                    return False

                cls._support_missing_values = _support_missing_values
        logger.info("[sklearn_compat] patched monotonic_cst")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[sklearn_compat] patch failed: {e}")


# Apply all patches
patch_force_all_finite()
patch_monotonic_cst()
