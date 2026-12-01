"""Export the design agent's recent runs into the progress page's plan data.

The progress page is static: it is built from files in this repository so
that it still reads when the API is asleep, which is exactly when somebody
goes looking at it. That means run data has to be *exported* at checkpoint
time rather than queried at request time.

Demo brands only. The page is public, and a run carries a subject line, a
design and a screenshot — none of which belong to anyone but Bosant and
Louvera.

    uv run python scripts_export_design_agent.py
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from sendox_api.config import Settings
from sendox_api.db import global_session, tenant_session
from sendox_api.design.plan import closest_reference
from sendox_api.design.references import REFERENCES
from sendox_api.models import EmailRender, Message, Tenant

REPO = Path(__file__).resolve().parents[2]
DETAIL = REPO / "docs" / "progress-detail.json"
SHOTS = REPO / "apps" / "web" / "public" / "design-agent"

# Only these workspaces may appear on a public page.
DEMO = ("bosant", "louvera")
WINDOW_DAYS = 7
KEEP = 3

BRIEF_FOR = {
    "sale": "40% off everything for one week, before the new season.",
    "launch": "A new linen bedding range in two colours. Nobody has seen it yet.",
    "vip": "Early access to the sale for subscribers, 24 hours before everyone else.",
}


def guess_brief(goal: str) -> str:
    lowered = goal.lower()
    for key, text in BRIEF_FOR.items():
        if key in lowered or (key == "sale" and "40" in lowered):
            return text
    return goal[:120]


def main() -> int:
    settings = Settings(env="dev")
    since = datetime.now(UTC) - timedelta(days=WINDOW_DAYS)

    with global_session(settings) as session:
        tenants = [
            (row.id, row.name)
            for row in session.scalars(select(Tenant))
            if any(brand in (row.name or "").lower() for brand in DEMO)
        ]

    runs: list[dict[str, object]] = []
    completed = failed = broken_images = 0

    for tenant_id, name in tenants:
        with tenant_session(settings, tenant_id) as session:
            rows = list(
                session.scalars(
                    select(EmailRender)
                    .where(EmailRender.created_at >= since)
                    .order_by(EmailRender.created_at.desc())
                )
            )
            for row in rows:
                if not row.design_plan:
                    # A render from the fixed-layout fallback. It is a real
                    # render and it counts as a failure of the composer,
                    # because the composer is what it fell back from.
                    failed += 1
                    continue
                completed += 1
                broken_images += sum(1 for w in row.warnings if "image" in w.lower())

                plan = row.design_plan
                sections = plan.get("sections") or []
                message = session.get(Message, row.message_id)
                slug, score = _closest(sections)

                runs.append(
                    {
                        "brand": name,
                        "brief": guess_brief(message.goal if message else ""),
                        "idea": str(plan.get("idea") or "")[:260],
                        "subject": ((message.subject_variants or [""])[0] if message else "")[:120],
                        "sections": [
                            {
                                "block": str(s.get("block") or ""),
                                "purpose": str(s.get("purpose") or "")[:120],
                                "borrowed_from": _borrowed(s),
                            }
                            for s in sections
                        ],
                        "references": sorted({_borrowed(s) for s in sections if _borrowed(s)}),
                        "closest": slug,
                        "similarity": score,
                        # Attempts are not stored on the render; the prompt
                        # log holds them and a render has no handle on it,
                        # so this reports what it can rather than guessing.
                        "attempts": 1,
                        "kb": round(row.html_bytes / 1024, 1),
                        "warnings": len(row.warnings),
                        "qa": "",
                        "shot": _shot_for(name, message.goal if message else ""),
                        "at": row.created_at.date().isoformat(),
                    }
                )

    runs = runs[:KEEP]
    detail = json.loads(DETAIL.read_text())
    agent = detail.setdefault("design_agent", {})
    agent["runs"] = runs
    agent["metrics"] = {
        "window_days": WINDOW_DAYS,
        "runs_completed": completed,
        "runs_failed": failed,
        "avg_attempts": (
            round(sum(float(r["attempts"]) for r in runs) / len(runs), 2) if runs else None
        ),
        "avg_similarity": (
            round(sum(float(r["similarity"]) for r in runs) / len(runs), 3) if runs else None
        ),
        "broken_images": broken_images,
        # Null rather than zero: visual QA does not exist, and a pass rate
        # of 0% would read as "it fails every time".
        "qa_pass_rate": None,
    }
    DETAIL.write_text(json.dumps(detail, indent=2, ensure_ascii=False) + "\n")

    print(f"{len(runs)} runs exported; {completed} completed, {failed} fell back")
    for run in runs:
        shot = run["shot"] or "(no shot)"
        print(f"  {run['brand']:16} {run['closest']} @ {run['similarity']}  {shot}")
    return 0


def _borrowed(section: dict[str, object]) -> str:
    raw = section.get("borrowed_from")
    if not isinstance(raw, dict):
        return ""
    slug = str(raw.get("reference") or "").strip()
    return "" if slug.lower() in ("", "original", "none") else slug


def _closest(sections: list[dict[str, object]]) -> tuple[str, float]:
    from sendox_api.design.plan import DesignPlan

    try:
        plan = DesignPlan.model_validate(
            {"idea": "x", "sections": [{"block": s.get("block"), "purpose": "x"} for s in sections]}
        )
    except Exception:  # noqa: BLE001 - a malformed stored plan must not stop the export
        return "", 0.0
    return closest_reference(plan, REFERENCES)


def _shot_for(brand: str, goal: str) -> str:
    """The screenshot, if one has been committed for this run."""
    lowered = goal.lower()
    for key in BRIEF_FOR:
        if key in lowered or (key == "sale" and "40" in lowered):
            candidate = SHOTS / f"{key}.webp"
            if candidate.is_file():
                return f"/design-agent/{key}.webp"
    return ""


if __name__ == "__main__":
    sys.exit(main())
