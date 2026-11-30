import sys

sys.path.insert(0, r"F:\PL5")

print("== health_check ==")
from src.platforms.artifact_bus import health_check  # noqa: E402

for r in health_check():
    print(f"  {r['artifact']:28s} {r['status']:8s} exists={r['exists']} -> {r['consumer']}")

print("== review->research export (LIVE) ==")
from src.research.review_to_research_bridge import export_review_hypotheses  # noqa: E402

print(" ", export_review_hypotheses())

print("== research->training emit (dry-run, enabled=False) ==")
from src.research.research_to_training_bridge import (  # noqa: E402
    emit_training_manifests,
    load_research_lock,
)

print(" ", emit_training_manifests(enabled=False))
print("== load_research_lock (should be empty dict) ==")
print(" ", load_research_lock())

print("OK")
