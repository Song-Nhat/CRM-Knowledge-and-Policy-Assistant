import csv
import json
import statistics
import sys
from pathlib import Path

from src.ai_gateway.local_onnx import get_local_onnx_embedder, get_local_onnx_reranker
from src.config import settings
from src.modules.audit.evaluation.harness import (
    _build_corpus_code_index,
    _earliest_effective_vn_date,
    _eval_user_for_role,
    _is_in_recall_denominator,
    _resolve_gold_passage_ids,
    _should_allow_historical,
    load_corpus_passages_csv,
    load_eval_cases_from_csv,
    load_eval_cases_from_json,
)
from src.modules.knowledge.retrieval.service import (
    RetrievalService,
    _is_predominantly_unaccented_query,
)


ds_path = Path(sys.argv[1])
corpus_path = (
    Path(sys.argv[2])
    if len(sys.argv) > 2
    else Path("/app/data/g1/full/Policy_Corpus_G1_Full.csv")
)
corpus = load_corpus_passages_csv(corpus_path)
corpus_by_id = {p.passage_id: p for p in corpus}
dataset = (
    load_eval_cases_from_json(ds_path)
    if ds_path.suffix.lower() == ".json"
    else load_eval_cases_from_csv(ds_path)
)

if ds_path.suffix.lower() == ".json":
    raw_obj = json.loads(ds_path.read_text(encoding="utf-8-sig"))
    raw_rows = (
        raw_obj
        if isinstance(raw_obj, list)
        else next((v for v in raw_obj.values() if isinstance(v, list)), [])
    )
    raw_keys = sorted(
        {k for r in raw_rows if isinstance(r, dict) for k in r.keys()}
    )
else:
    with ds_path.open(encoding="utf-8-sig", newline="") as f:
        raw_keys = list(csv.DictReader(f).fieldnames or [])

retrieval = RetrievalService()
embedder = get_local_onnx_embedder()
reranker = get_local_onnx_reranker()
orig_max = settings.ANSWER_MAX_PASSAGES
settings.ANSWER_MAX_PASSAGES = max(len(corpus), 200)
try:
    code_idx = _build_corpus_code_index(corpus_by_id)
    earliest = _earliest_effective_vn_date(corpus_by_id)
    rows_out, by_doc, by_fam, by_category, by_task_type = [], {}, {}, {}, {}
    for c in dataset.cases:
        user = _eval_user_for_role(c.role)
        allow_hist = _should_allow_historical(c, earliest)
        golds = _resolve_gold_passage_ids(c.gold_passage_ids, corpus_by_id, code_idx)
        in_rec = _is_in_recall_denominator(
            c,
            golds,
            user,
            corpus_by_id,
            allow_historical=allow_hist,
        )
        norm, exp = retrieval.normalize_query_vi(c.question)
        elig = retrieval.prefilter_passages(
            user,
            corpus,
            governing_date=c.governing_date,
            scope_filter=c.scope,
            allow_historical=allow_hist,
            enforce_limit=False,
        )
        bm25, trgm, scope_s, qterms = retrieval._compute_bm25_and_header_trgm(
            normalized_query=norm,
            expanded_terms=exp,
            prefiltered=elig,
            scope_filter=c.scope,
            allow_unaccent_folding=_is_predominantly_unaccented_query(c.question),
        )
        nq = retrieval._neural_query_text(c.question, norm)
        v_ranks, d_sims = retrieval._compute_local_dense_scores(nq, elig)
        ranked = retrieval._fuse_and_sort_ranked(
            prefiltered=elig,
            bm25_scores=bm25,
            trgm_scores=trgm,
            vector_ranks=v_ranks,
            dense_sims=d_sims,
            soft_scope_scores=scope_s,
            neural_query=nq,
            raw_query=c.question,
            query_terms=qterms,
            top_k=len(elig),
        )
        bm25_ord = {
            pid: i
            for i, pid in enumerate(
                sorted(
                    (
                        p.passage_id
                        for p in elig
                        if bm25.get(p.passage_id, 0) > 0
                    ),
                    key=lambda x: (-bm25[x], x),
                ),
                1,
            )
        }
        trgm_ord = {
            pid: i
            for i, pid in enumerate(
                sorted(
                    (
                        p.passage_id
                        for p in elig
                        if trgm.get(p.passage_id, 0) > 0
                    ),
                    key=lambda x: (-trgm[x], x),
                ),
                1,
            )
        }
        fin_ord = {p.passage_id: i for i, p in enumerate(ranked, 1)}
        gold_set = set(golds)
        best = lambda m: min(
            (m[g] for g in gold_set if g in m),
            default=None,
        )
        fin_r = best(fin_ord)
        hit5 = (fin_r is not None and fin_r <= 5) if in_rec else None
        gold_docs = sorted(
            {
                corpus_by_id[g].document_id
                for g in gold_set
                if g in corpus_by_id
            }
        )
        gold_statuses = sorted(
            {
                corpus_by_id[g].status.value
                for g in gold_set
                if g in corpus_by_id
            }
        )
        elig_ids = {p.passage_id for p in elig}
        top1_doc = ranked[0].document_id if ranked else None
        if in_rec:
            for d in gold_docs or ["NONE"]:
                by_doc.setdefault(d, [0, 0])
                by_doc[d][1] += 1
                by_doc[d][0] += int(bool(hit5))
            fam = c.policy_family.value
            by_fam.setdefault(fam, [0, 0])
            by_fam[fam][1] += 1
            by_fam[fam][0] += int(bool(hit5))
            category = c.category
            by_category.setdefault(category, [0, 0])
            by_category[category][1] += 1
            by_category[category][0] += int(bool(hit5))
            task_type = c.task_type.value
            by_task_type.setdefault(task_type, [0, 0])
            by_task_type[task_type][1] += 1
            by_task_type[task_type][0] += int(bool(hit5))
        rows_out.append(
            {
                "case_id": c.case_id,
                "category": c.category,
                "family": c.policy_family.value,
                "task_type": c.task_type.value,
                "expected_status": c.expected_decision_status.value,
                "in_recall": in_rec,
                "in_recall_subset": c.in_recall_subset,
                "hit5": hit5,
                "gold_count": len(gold_set),
                "gold_in_elig": bool(gold_set & elig_ids),
                "gold_docs": gold_docs,
                "gold_statuses": gold_statuses,
                "top1_same_doc": (top1_doc in gold_docs) if top1_doc else False,
                "elig_n": len(elig),
                "q_words": len(c.question.split()),
                "unaccent": _is_predominantly_unaccented_query(c.question),
                "default_scope": c.scope
                == "company:SN;branch:all;role:all",
                "has_gov_date": c.governing_date is not None,
                "allow_hist": allow_hist,
                "bm25_r": best(bm25_ord),
                "trgm_r": best(trgm_ord),
                "dense_r": best(v_ranks),
                "dense_cos": (
                    round(
                        max(
                            (d_sims[g] for g in gold_set if g in d_sims),
                            default=0.0,
                        ),
                        4,
                    )
                    if d_sims
                    else None
                ),
                "top1_cos": (
                    round(max(d_sims.values(), default=0.0), 4)
                    if d_sims
                    else None
                ),
                "final_r": fin_r,
            }
        )
finally:
    settings.ANSWER_MAX_PASSAGES = orig_max


def _agg(sub):
    if not sub:
        return {"n": 0}
    return {
        "n": len(sub),
        "q_words_med": statistics.median(r["q_words"] for r in sub),
        "unaccent_n": sum(r["unaccent"] for r in sub),
        "default_scope_n": sum(r["default_scope"] for r in sub),
        "multi_gold_n": sum(r["gold_count"] > 1 for r in sub),
        "has_gov_date_n": sum(r["has_gov_date"] for r in sub),
        "top1_same_doc_n": sum(r["top1_same_doc"] for r in sub),
    }


print(
    json.dumps(
        {
            "onnx_embedder_loaded": embedder is not None,
            "onnx_reranker_loaded": reranker is not None,
            "local_onnx_enabled": settings.LOCAL_ONNX_RETRIEVAL_ENABLED,
            "local_reranker_enabled": settings.LOCAL_RERANKER_ENABLED,
            "raw_schema_keys": raw_keys,
            "usable": len(rows_out),
            "in_recall": sum(1 for r in rows_out if r["in_recall"]),
            "hits_at_5": sum(1 for r in rows_out if r["hit5"] is True),
            "by_gold_doc_hit_total": by_doc,
            "by_family_hit_total": by_fam,
            "by_category_hit_total": by_category,
            "by_task_type_hit_total": by_task_type,
            "hit_stats": _agg(
                [r for r in rows_out if r["hit5"] is True]
            ),
            "miss_stats": _agg(
                [r for r in rows_out if r["hit5"] is False]
            ),
            "misses": [r for r in rows_out if r["hit5"] is False],
        },
        indent=2,
        ensure_ascii=False,
    )
)
