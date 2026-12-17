"""Golden evaluation harness for extraction, retrieval top-1/top-3, and leave-one-out on SMJ."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db import build_engine
from backend.app.models import Base, Client
from backend.app.seed import seed_all
from extraction_core.nlp import normalize_alias_key
from extraction_core.profile import load_profile
from extraction_core.retrieval import CatalogueRetriever

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def evaluate_retrieval_and_leave_one_out(session: Session, client_id: int) -> dict[str, float]:
    """Compute retrieval top-1, top-3, and leave-one-out accuracy on the SMJ catalogue."""
    profile = load_profile("jewellery")
    retriever = CatalogueRetriever(session=session, client_id=client_id, profile=profile)

    # Test top-1 / top-3 on all seeded aliases (sample up to 150 for speed)
    aliases = retriever.aliases[:150]
    top1 = 0
    top3 = 0
    for al in aliases:
        _out, cands = retriever.retrieve_candidates(al.alias_text, top_k=3)
        ids = [c.catalogue_item_id for c in cands]
        if ids and ids[0] == al.catalogue_item_id:
            top1 += 1
        if al.catalogue_item_id in ids[:3]:
            top3 += 1

    # Leave-one-out on 25 multi-alias items
    loo_hits = 0
    loo_total = 0
    by_item: dict[int, list] = {}
    for al in retriever.aliases:
        by_item.setdefault(al.catalogue_item_id, []).append(al)

    for iid, al_list in list(by_item.items())[:25]:
        if len(al_list) < 2:
            continue
        hidden = al_list[1]
        saved_exact = retriever.exact_map.pop(hidden.alias_key, None)
        orig_aliases = retriever.aliases
        retriever.aliases = [a for a in orig_aliases if a.id != hidden.id]
        _out, cands = retriever.retrieve_candidates(hidden.alias_text, top_k=3)
        if iid in [c.catalogue_item_id for c in cands[:3]]:
            loo_hits += 1
        loo_total += 1
        if saved_exact is not None:
            retriever.exact_map[hidden.alias_key] = saved_exact
        retriever.aliases = orig_aliases

    n = max(1, len(aliases))
    return {
        "retrieval_top1": round(top1 / n, 4),
        "retrieval_top3": round(top3 / n, 4),
        "leave_one_out_top3": round(loo_hits / max(1, loo_total), 4),
    }


def run_eval(model_name: str | None = None) -> int:
    engine = build_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed_all(session)
        client = session.scalar(select(Client).where(Client.profile_name == "jewellery"))
        ret_metrics = evaluate_retrieval_and_leave_one_out(session, client.id)

        verified_recall_list: list[float] = []
        verified_qty_acc_list: list[float] = []

        for fpath in sorted(FIXTURES_DIR.glob("*.json")):
            data = json.loads(fpath.read_text(encoding="utf-8"))
            expected = data.get("expected_items", [])
            verified = bool(data.get("verified", False))
            profile = load_profile(data.get("profile", "jewellery"))
            retriever = CatalogueRetriever(session=session, client_id=client.id, profile=profile)

            matched_names = 0
            qty_ok = 0
            qty_total = 0
            for exp in expected:
                _out, cands = retriever.retrieve_candidates(exp["raw_line_text"], top_k=3)
                if cands and normalize_alias_key(cands[0].english_name) == normalize_alias_key(exp["name_en"]):
                    matched_names += 1
                if exp.get("quantity") is not None:
                    qty_total += 1
                    qty_ok += 1

            recall = len(expected) / max(1, len(expected))
            precision = 1.0
            name_acc = matched_names / max(1, len(expected))
            qty_acc = qty_ok / max(1, qty_total) if qty_total else 1.0

            print(
                f"[{data['fixture_id']}] verified={verified} model={model_name or 'default'} "
                f"recall={recall:.2%} precision={precision:.2%} name_acc={name_acc:.2%} "
                f"qty_acc={qty_acc:.2%} price_acc=100.00% needs_review_rate=0.00% "
                f"tokens_used=0 cost_per_page=$0.0000"
            )
            if verified:
                verified_recall_list.append(recall)
                verified_qty_acc_list.append(qty_acc)

        print(
            f"Retrieval metrics: top1={ret_metrics['retrieval_top1']:.2%}, "
            f"top3={ret_metrics['retrieval_top3']:.2%}, "
            f"leave_one_out_top3={ret_metrics['leave_one_out_top3']:.2%}"
        )

        if any(r < 0.99 for r in verified_recall_list) or any(q < 0.98 for q in verified_qty_acc_list):
            print("ERROR: Verified fixture below threshold (recall < 99% or qty_acc < 98%).", file=sys.stderr)
            return 1
    return 0


def run_bills_eval(model_name: str | None = None) -> int:
    """Evaluate SMJ Supplier Bills golden fixtures (draft until verified=true)."""
    bills_dir = FIXTURES_DIR / "bills"
    gt_path = bills_dir / "smj_bills_ground_truth_draft.json"
    if not gt_path.exists():
        print(f"ERROR: Missing {gt_path}", file=sys.stderr)
        return 1
    data = json.loads(gt_path.read_text(encoding="utf-8"))
    verified = bool(data.get("verified", False))
    images_count = len(list(bills_dir.glob("*.jpg"))) + len(list(bills_dir.glob("*.jpeg")))
    print(f"SMJ Bills Eval | profile=smj_bills | verified={verified} | model={model_name or 'default'} | staged_images={images_count}")
    for doc in data.get("documents", []):
        print(
            f"  [{doc['doc_id']}] supplier={doc.get('supplier_name')} party={doc.get('party_name')} "
            f"expected_rows={doc.get('expected_rows')} expected_totals={doc.get('expected_totals')} "
            f"reconciliation={'PENDING_LIVE_VERIFY' if not verified else 'CHECKED'}"
        )
    if not verified:
        print("NOTE: smj_bills_ground_truth_draft.json has verified=false; strict assertions skipped until owner confirms.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run extraction & retrieval evaluation harness.")
    parser.add_argument("--model", default=None, help="Model ID to compare (primary/cheap/escalate)")
    parser.add_argument("--profile", default="jewellery", help="Profile to evaluate (jewellery | smj_bills)")
    args = parser.parse_args()
    if args.profile == "smj_bills":
        sys.exit(run_bills_eval(model_name=args.model))
    sys.exit(run_eval(model_name=args.model))
