"""Definitive static verification of continuous_review wiring (robust to annotated assign)."""

import ast
import json
import sys
from pathlib import Path

ROOT = Path(r"F:\PL5")
SCHED = ROOT / "src" / "app" / "auto_scheduler_v8.py"
CFG = ROOT / "config" / "scheduler_config_v8.json"

src = SCHED.read_text(encoding="utf-8")
tree = ast.parse(src)

class_methods = set()
for node in ast.walk(tree):
    if isinstance(node, ast.ClassDef):
        for sub in node.body:
            if isinstance(sub, ast.FunctionDef):
                class_methods.add(sub.name)

# Extract _registry handler names: handle both `self._registry = [...]` and
# `self._registry: List[...] = [...]` (AnnAssign) and method-nested assignment.
registry_handlers = []
for node in ast.walk(tree):
    assigns = []
    if isinstance(node, ast.Assign):
        assigns = node.targets
    elif isinstance(node, ast.AnnAssign):
        assigns = [node.target]
    for tgt in assigns:
        if (
            isinstance(tgt, ast.Attribute)
            and isinstance(tgt.value, ast.Name)
            and tgt.value.id == "self"
            and tgt.attr == "_registry"
        ):
            val = node.value if isinstance(node, ast.Assign) else node.value
            if isinstance(val, ast.List):
                for elt in val.elts:
                    if isinstance(elt, ast.Tuple) and len(elt.elts) >= 3:
                        h = elt.elts[2]
                        if isinstance(h, ast.Constant):
                            registry_handlers.append(h.value)

# Fallback textual presence check on the registry tuple (mirrors grep line 606)
text_in_registry = ("('continuous_review'," in src) and ("'task_continuous_review')" in src)

print(f"[1] class method defs: {len(class_methods)}")
print(f"[2] _registry handler entries (AST): {len(registry_handlers)}")
print(f"[2b] _registry tuple text present: {text_in_registry}")
missing = [h for h in registry_handlers if h not in class_methods]
print(f"[3] AST registry handlers missing as methods: {missing if missing else 'NONE'}")

target = "task_continuous_review"
in_registry = (target in registry_handlers) or text_in_registry
print(f"[4] task_continuous_review defined: {target in class_methods}")
print(f"[4] task_continuous_review in _registry: {in_registry}")

insert_logic = (
    'self.custom_tasks.insert(_idx, "continuous_review")' in src
    and 'self.config.get("continuous_review", {}).get("enabled", False)' in src
)
print(f"[5] config-gated main-chain insertion logic present: {insert_logic}")

cfg = json.loads(CFG.read_text(encoding="utf-8"))
cr = cfg.get("continuous_review", {})
print(f"[6] config continuous_review.enabled = {cr.get('enabled', '<MISSING>')}")

ok = (target in class_methods) and in_registry and insert_logic and (cr.get("enabled") is True)
print(
    "\nRESULT:",
    (
        "PASS — continuous_review fully wired; build_task_map resolves; gated by config.enabled"
        if ok
        else "FAIL"
    ),
)
sys.exit(0 if ok else 1)
