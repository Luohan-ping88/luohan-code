"""生成 PL5 架构图 SVG（分层模块依赖 + 16 步主链）。纯文件产物，无副作用。"""

import os, json

OUT = r"F:\PL5\results\architecture_audit_20260905"
data = json.load(open(os.path.join(OUT, "module_deps.json"), encoding="utf-8"))
edges = data["edges"]
fbg = data["files_by_group"]

# ---- 模块依赖图（分层）----
# 层: 3=入口 2=编排/工具 1=子系统 0=基座
layout = {
    "main": (300, 70, 3),
    "pl5_daily": (560, 70, 3),
    "pl5_launcher": (560, 70, 3),
    "app": (300, 210, 2),
    "scripts": (560, 210, 2),
    "ai": (120, 370, 1),
    "research": (310, 370, 1),
    "utils": (500, 370, 1),
    "monitor": (690, 370, 1),
    "core": (400, 520, 0),
}
W, H = 900, 640
BW, BH = 150, 46
nodes = {k: (x, y) for k, (x, y, _) in layout.items() if k in fbg or k in edges}


def center(k):
    x, y = nodes[k]
    return x + BW / 2, y + BH / 2


svg = [
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" font-family="Segoe UI, Arial, sans-serif">'
    % (W, H)
]
svg.append('<rect width="%d" height="%d" fill="#f7f8fa"/>' % (W, H))
svg.append(
    '<text x="%d" y="34" font-size="20" font-weight="bold" fill="#1a2b4a">PL5 模块依赖架构图（内部 import 关系，分层）</text>'
    % (W // 2)
)
# 层标签
for ly, lbl, yy in [
    (3, "L3 入口", 60),
    (2, "L2 编排/工具", 200),
    (1, "L1 子系统", 360),
    (0, "L0 基座 core", 510),
]:
    svg.append('<text x="20" y="%d" font-size="12" fill="#8a93a6">%s</text>' % (yy + 30, lbl))

# 边（dependent 在上，dependency 在下；箭头指向下方依赖）
for src, tgts in edges.items():
    if src not in nodes:
        continue
    x1, y1 = center(src)
    for t in tgts:
        if t not in nodes or t == src:
            continue
        x2, y2 = center(t)
        # 从 src 底边中点 到 t 顶边中点
        sx, sy = x1, y1 + BH / 2
        tx, ty = x2, y2 - BH / 2
        # 折线
        my = (sy + ty) / 2
        d = "M%d,%d C%d,%d %d,%d %d,%d" % (sx, sy, sx, my, tx, my, tx, ty)
        svg.append(
            '<path d="%s" stroke="#9aa7bd" stroke-width="1.6" fill="none" marker-end="url(#arr)"/>'
            % d
        )

svg.append(
    '<defs><marker id="arr" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto" markerUnits="strokeWidth"><path d="M0,0 L8,3 L0,6 z" fill="#9aa7bd"/></marker></defs>'
)

# 节点
colors = {3: "#2f6fed", 2: "#147d8a", 1: "#6b46c1", 0: "#1f9d55"}
for k, (x, y, ly) in layout.items():
    if k not in nodes:
        continue
    cnt = fbg.get(k, 0)
    svg.append(
        '<rect x="%d" y="%d" width="%d" height="%d" rx="8" fill="%s" stroke="#ffffff" stroke-width="2"/>'
        % (x, y, BW, BH, colors[ly])
    )
    svg.append(
        '<text x="%d" y="%d" font-size="14" font-weight="bold" fill="#fff" text-anchor="middle">%s</text>'
        % (x + BW / 2, y + 19, k)
    )
    svg.append(
        '<text x="%d" y="%d" font-size="11" fill="#e8eefc" text-anchor="middle">%d 文件</text>'
        % (x + BW / 2, y + 36, cnt)
    )

svg.append("</svg>")
open(os.path.join(OUT, "architecture_deps.svg"), "w", encoding="utf-8").write("\n".join(svg))
print("wrote architecture_deps.svg")

# ---- 16 步主链图 ----
steps = [
    "data_fetch",
    "reconcile_archive",
    "evaluation",
    "optimization",
    "training",
    "self_evolve",
    "incremental_training",
    "first_prediction_verification",
    "second_prediction_verification",
    "third_prediction_verification",
    "deep_strategy_optimization",
    "prediction_preview",
    "final_prediction",
    "final_prediction_verification",
    "pre_sale_prediction",
    "send_report",
]
W2, H2 = 920, 360
CW, CH = 168, 44
GX, GY = 14, 18
per_row = 5
svg2 = [
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" font-family="Segoe UI, Arial, sans-serif">'
    % (W2, H2)
]
svg2.append('<rect width="%d" height="%d" fill="#f7f8fa"/>' % (W2, H2))
svg2.append(
    '<text x="%d" y="30" font-size="18" font-weight="bold" fill="#1a2b4a" text-anchor="middle">PL5 16 步日循环主链（auto_scheduler_v8.expected_order）</text>'
    % (W2 // 2)
)
for i, s in enumerate(steps):
    r, c = divmod(i, per_row)
    x = 30 + c * (CW + GX)
    y = 56 + r * (CH + GY + 26)
    fill = "#2f6fed" if i < 7 else ("#c2410c" if 7 <= i < 10 else "#6b46c1")
    svg2.append(
        '<rect x="%d" y="%d" width="%d" height="%d" rx="7" fill="%s"/>' % (x, y, CW, CH, fill)
    )
    svg2.append(
        '<text x="%d" y="%d" font-size="11" fill="#fff" text-anchor="middle">%d. %s</text>'
        % (x + CW / 2, y + 27, i + 1, s)
    )
    # 箭头
    if c < per_row - 1 and i < len(steps) - 1:
        ax = x + CW + 2
        svg2.append(
            '<text x="%d" y="%d" font-size="16" fill="#9aa7bd" text-anchor="middle">&#8594;</text>'
            % (ax + GX / 2, y + CH / 2 + 5)
        )
    if c == per_row - 1 and r == 0:
        # 换行箭头
        svg2.append(
            '<text x="%d" y="%d" font-size="16" fill="#9aa7bd" text-anchor="middle">&#8595;</text>'
            % (x + CW / 2, y + CH + 16)
        )
svg2.append("</svg>")
open(os.path.join(OUT, "pipeline_steps.svg"), "w", encoding="utf-8").write("\n".join(svg2))
print("wrote pipeline_steps.svg")
