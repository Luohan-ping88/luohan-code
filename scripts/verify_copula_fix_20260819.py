"""Validate copula anti-information fix (2026-08-19).

Fits a Gaussian MultivariateCopula on i.i.d. uniform 0-9 data (simulating lottery
digits), then compares per-digit get_joint_probability across a target position:
  - OLD (replicated) formula  -> inverted-U bell (anti-info)
  - NEW (fixed) code          -> ~constant ≈1 (neutral, honest for i.i.d.)
Mirrors the predictor's p_copula = adj / adj.sum() normalization.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
from scipy import stats  # noqa: E402

from src.core.models.advanced_sequence import MultivariateCopula  # noqa: E402


def old_get_joint_probability(cop, values):
    """Replicate the PRE-fix get_joint_probability + gaussian density (numerator only)."""
    values = np.asarray(values).reshape(-1, cop.n_positions)
    u = np.zeros(cop.n_positions)
    for i in range(cop.n_positions):
        m = cop.marginals[i]["mean"]
        s = max(cop.marginals[i]["std"], 1e-10)
        u[i] = stats.norm.cdf((values[0, i] - m) / s)
    u = np.clip(u, 1e-6, 1 - 1e-6)
    z = stats.norm.ppf(u)
    cov = cop.correlation_matrix + cop.regularization * np.eye(cop.n_positions)
    det = np.linalg.det(cov)
    inv = np.linalg.inv(cov)
    mahal = z @ inv @ z
    # OLD: returns φ_R(z) (MVN density), MISSING denominator
    num = (1 / np.sqrt((2 * np.pi) ** cop.n_positions * abs(det) + 1e-10)) * np.exp(-0.5 * mahal)
    return float(num)


def main():
    rng = np.random.default_rng(42)
    data = rng.integers(0, 10, size=(4000, 5)).astype(float)  # i.i.d. uniform digits

    cop = MultivariateCopula(copula_type="gaussian")
    cop.fit(data)
    # Confirm near-independent
    tau_offdiag = cop.correlation_matrix - np.eye(5)
    print(f"corr matrix off-diagonal max |.| = {np.abs(tau_offdiag).max():.4f} (≈0 = i.i.d.)")

    others = [3, 7, 2, 8]  # fixed "recent" digits for the other 4 positions
    new_adj, old_adj = [], []
    for d in range(10):
        tv = np.array([d] + others)
        new_adj.append(cop.get_joint_probability(tv))
        old_adj.append(old_get_joint_probability(cop, tv))

    new_adj = np.array(new_adj)
    old_adj = np.array(old_adj)
    new_p = new_adj / (new_adj.sum() + 1e-12)
    old_p = old_adj / (old_adj.sum() + 1e-12)

    print("\nDigit :  0     1     2     3     4     5     6     7     8     9")
    print("OLD p_copula(bell/anti-info): " + " ".join(f"{x:.3f}" for x in old_p))
    print("NEW p_copula(neutral)       : " + " ".join(f"{x:.3f}" for x in new_p))
    print(f"\nOLD p_copula spread(max-min)={old_p.max()-old_p.min():.3f}  (bell)")
    print(f"NEW p_copula spread(max-min)={new_p.max()-new_p.min():.3f}  (≈0 = uniform/neutral)")
    print(f"OLD mean={old_p.mean():.3f}  NEW mean={new_p.mean():.3f}  target uniform=0.100")

    # Acceptance: new must be near-uniform; old must be a clear bell
    ok = (new_p.max() - new_p.min()) < 0.02 and (old_p.max() - old_p.min()) > 0.05
    print("\nRESULT:", "PASS — bell removed, copula now neutral for i.i.d." if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
