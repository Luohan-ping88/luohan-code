"""把 results/*.json 生成为报告用的 SVG 图与 markdown 表（无 matplotlib 依赖）。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "results"
FIG = ROOT / "figures"
TAB = ROOT / "tables"
FIG.mkdir(parents=True, exist_ok=True)
TAB.mkdir(parents=True, exist_ok=True)


def load(name: str) -> dict:
    return json.loads((RES / name).read_text("utf-8"))


def svg_line_chart(path: Path, series: list[dict], title: str, y_label: str,
                   x_label: str = "n（位置-期样本）", y_max: float = 1.0) -> None:
    """series: [{name, points:[(x,y)], color}]，log-x 轴。"""
    W, H, PAD_L, PAD_R, PAD_T, PAD_B = 760, 420, 70, 200, 50, 55
    xs = sorted({x for s in series for x, _ in s["points"]})
    import math

    lx = [math.log10(x) for x in xs]
    lx_min, lx_max = min(lx), max(lx)

    def px(x: float) -> float:
        v = math.log10(x)
        return PAD_L + (v - lx_min) / max(lx_max - lx_min, 1e-9) * (W - PAD_L - PAD_R)

    def py(y: float) -> float:
        return H - PAD_B - (y / y_max) * (H - PAD_T - PAD_B)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
             f'viewBox="0 0 {W} {H}" font-family="sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             f'<text x="{PAD_L}" y="26" font-size="15" font-weight="bold">{title}</text>']
    for i in range(6):
        y = i / 5 * y_max
        parts.append(f'<line x1="{PAD_L}" y1="{py(y):.1f}" x2="{W - PAD_R}" '
                     f'y2="{py(y):.1f}" stroke="#e5e7eb"/>')
        parts.append(f'<text x="{PAD_L - 10}" y="{py(y) + 4:.1f}" font-size="11" '
                     f'text-anchor="end" fill="#374151">{y:.1f}</text>')
    for x in xs:
        parts.append(f'<text x="{px(x):.1f}" y="{H - PAD_B + 18}" font-size="10" '
                     f'text-anchor="middle" fill="#374151">{x}</text>')
    parts.append(f'<text x="{W - PAD_R + 8}" y="{H - 12}" font-size="11" fill="#6b7280">'
                 f'{x_label}</text>')
    parts.append(f'<text x="16" y="{PAD_T - 10}" font-size="11" fill="#6b7280">{y_label}</text>')
    for idx, s in enumerate(series):
        pts = " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in s["points"])
        parts.append(f'<polyline fill="none" stroke="{s["color"]}" stroke-width="2.2" '
                     f'points="{pts}"/>')
        for x, y in s["points"]:
            parts.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="2.6" '
                         f'fill="{s["color"]}"/>')
        ly = PAD_T + 18 * idx
        parts.append(f'<line x1="{W - PAD_R + 10}" y1="{ly}" x2="{W - PAD_R + 32}" y2="{ly}" '
                     f'stroke="{s["color"]}" stroke-width="2.2"/>')
        parts.append(f'<text x="{W - PAD_R + 38}" y="{ly + 4}" font-size="11" '
                     f'fill="#111827">{s["name"]}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def power_curves() -> None:
    data = load("02_power.json")
    ns = data["config"]["ns"]
    colors = {"old_accept": "#9ca3af", "new_explore_pass": "#2563eb", "new_land_pass": "#059669"}
    for effect_tag, fname, title in (
        ("aligned_effect_0.01", "power_effect_0.01.svg", "功效：真实效应 0.01 nats/样本"),
        ("aligned_effect_0.005", "power_effect_0.005.svg", "功效：真实效应 0.005 nats/样本"),
    ):
        curves = data["families"][effect_tag]["curves"]
        series = []
        for key, name in (("old_accept", "旧门控 ACCEPT"),
                          ("new_explore_pass", "新·探索轨 PASS"),
                          ("new_land_pass", "新·落地轨 PASS")):
            series.append({"name": name, "color": colors[key],
                           "points": [(n, curves[str(n)][key]) for n in ns]})
        svg_line_chart(FIG / fname, series, title, "通过率")


def tables() -> None:
    audit = load("01_audit.json")
    lines = ["| n | MDE 单侧 | MDE 双侧 | 等价热号概率倍数 |", "|---|---|---|---|"]
    for row in audit["mde_table"]:
        lines.append(f"| {row['n']} | {row['mde_one_sided']} | {row['mde_two_sided']} | "
                     f"×{1 + row['mde_equiv_prob_boost']:.2f} |")
    (TAB / "mde.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    lines = ["| 真实效应 | 旧门控 n=625 | n=2500 | n=10000 | 新探索轨 n=625 | 新落地轨 n=5000 |",
             "|---|---|---|---|---|---|"]
    for effect in ("0.002", "0.005", "0.01", "0.02", "0.05"):
        c = load("02_power.json")["families"][f"aligned_effect_{effect}"]["curves"]
        lines.append(
            f"| {effect} | {c['625']['old_accept']:.2f} | {c['2500']['old_accept']:.2f} | "
            f"{c['10000']['old_accept']:.2f} | {c['625']['new_explore_pass']:.2f} | "
            f"{c['5000']['new_land_pass']:.2f} |"
        )
    (TAB / "power.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    cand = load("03_candidates.json")
    lines = ["| 候选 | n | ΔNLL 均值 | 旧判定 | 新落地判定 | 新理由 |", "|---|---|---|---|---|---|"]
    for r in cand["prediction_candidates"]["rows"]:
        lines.append(f"| {r['candidate']} | {r['n']} | {r['delta_nll_mean']:+.4f} | "
                     f"{r['old_verdict']} | {r['new_land_verdict']} | "
                     f"{', '.join(r['new_land_reasons'])} |")
    (TAB / "candidates.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    rows = []
    for key, name in (("coverage_optimizer", "覆盖优化"), ("process_monitor", "过程监测"),
                      ("rme", "RME"), ("savce", "SAVCE")):
        d = cand[key]["decision"]
        rows.append(f"| {name} | {d['claim_type']} | {cand[key]['old_gate_equivalent']['verdict']} "
                    f"| {d['verdict']} | {', '.join(d['reasons'])} |")
    (TAB / "claim_types.md").write_text(
        "| 候选 | 主张类型 | 旧判定 | 新判定 | 理由 |\n|---|---|---|---|---|\n"
        + "\n".join(rows) + "\n", encoding="utf-8")


def main() -> None:
    power_curves()
    tables()
    print("figures:", sorted(p.name for p in FIG.glob("*.svg")))
    print("tables:", sorted(p.name for p in TAB.glob("*.md")))


if __name__ == "__main__":
    main()
