import csv
import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MODELS = ["llama-3.2-3b", "mistral-7b", "qwen2.5-coder-7b"]
CONDITION_DIRS = {
    "with_docs": Path("outputs/full_with_docs"),
    "no_docs": Path("outputs/full_no_docs"),
}


def wilson_ci(k: int, n: int, z: float = 1.95996) -> Tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def mcnemar_chi2(b: int, c: int) -> float:
    """
    b = count where condition/model A is correct and B is wrong
    c = count where condition/model A is wrong and B is correct
    Continuity-corrected McNemar chi-square (df = 1).
    """
    n_disc = b + c
    if n_disc == 0:
        return 0.0
    return round(((abs(b - c) - 1.0) ** 2) / n_disc, 4)


def metrics_from_counts(tp: int, fp: int, tn: int, fn: int) -> Dict:
    n_clean = fp + tn
    n_buggy = tp + fn
    n_total = tp + fp + tn + fn
    fpr = (fp / n_clean) if n_clean else 0.0
    recall = (tp / n_buggy) if n_buggy else 0.0
    precision = (tp / (tp + fp)) if (tp + fp) else 0.0
    accuracy = ((tp + tn) / n_total) if n_total else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "n": n_total,
        "TP": tp,
        "FP": fp,
        "TN": tn,
        "FN": fn,
        "FPR": round(fpr, 4),
        "FPR_95CI": list(wilson_ci(fp, n_clean)),
        "Recall": round(recall, 4),
        "Recall_95CI": list(wilson_ci(tp, n_buggy)),
        "Precision": round(precision, 4),
        "Accuracy": round(accuracy, 4),
        "F1": round(f1, 4),
    }


def load_summary(model: str, cond: str, base_dir: Path) -> Optional[Dict]:
    p = base_dir / model / "metrics_summary.json"
    if not p.exists():
        return None
    raw = json.loads(p.read_text(encoding="utf-8"))
    row = raw[0] if isinstance(raw, list) and raw else raw
    m = metrics_from_counts(int(row["TP"]), int(row["FP"]), int(row["TN"]), int(row["FN"]))
    m["model"] = model
    m["condition"] = cond
    m["path"] = str(p)
    return m


def load_per_item_correctness(model: str, cond: str, base_dir: Path) -> Dict[str, int]:
    p = base_dir / model / "results_raw.csv"
    if not p.exists():
        return {}
    correct_map: Dict[str, int] = {}
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            if str(r.get("pred_buggy", "")).strip() == "":
                continue
            gt = int(r["ground_truth"])
            pred = int(r["pred_buggy"])
            correct_map[r["task_id"]] = int(gt == pred)
    return correct_map


def main() -> None:
    baselines = {
        "always_clean_0pct_recall_0pct_fpr": metrics_from_counts(0, 0, 50, 50),
        "always_buggy_100pct_recall_100pct_fpr": metrics_from_counts(50, 50, 0, 0),
    }

    summaries: Dict[str, Dict] = {}
    correct_by_key: Dict[str, Dict[str, int]] = {}

    for cond, bdir in CONDITION_DIRS.items():
        for mod in MODELS:
            key = f"{mod}__{cond}"
            s = load_summary(mod, cond, bdir)
            if s:
                summaries[key] = s
            correct_by_key[key] = load_per_item_correctness(mod, cond, bdir)

    # With-docs minus No-docs differences & paired McNemar test
    doc_diffs: Dict[str, Dict] = {}
    for mod in MODELS:
        k_w = f"{mod}__with_docs"
        k_wo = f"{mod}__no_docs"
        sw, swo = summaries.get(k_w), summaries.get(k_wo)
        if sw and swo:
            map_w = correct_by_key.get(k_w, {})
            map_wo = correct_by_key.get(k_wo, {})
            common = sorted(set(map_w) & set(map_wo))
            b_cnt = sum(1 for t in common if map_w[t] == 1 and map_wo[t] == 0)
            c_cnt = sum(1 for t in common if map_w[t] == 0 and map_wo[t] == 1)
            doc_diffs[mod] = {
                "d_FPR": round(sw["FPR"] - swo["FPR"], 4),
                "d_Recall": round(sw["Recall"] - swo["Recall"], 4),
                "d_Precision": round(sw["Precision"] - swo["Precision"], 4),
                "d_Accuracy": round(sw["Accuracy"] - swo["Accuracy"], 4),
                "d_F1": round(sw["F1"] - swo["F1"], 4),
                "discordant_with_right_no_wrong": b_cnt,
                "discordant_no_right_with_wrong": c_cnt,
                "mcnemar_chi2": mcnemar_chi2(b_cnt, c_cnt) if common else None,
            }

    # Cross-model differences per condition
    model_diffs: Dict[str, Dict] = {}
    for cond in CONDITION_DIRS:
        for i in range(len(MODELS)):
            for j in range(i + 1, len(MODELS)):
                m1, m2 = MODELS[i], MODELS[j]
                k1, k2 = f"{m1}__{cond}", f"{m2}__{cond}"
                r1, r2 = summaries.get(k1), summaries.get(k2)
                if r1 and r2:
                    map1 = correct_by_key.get(k1, {})
                    map2 = correct_by_key.get(k2, {})
                    common = sorted(set(map1) & set(map2))
                    b_cnt = sum(1 for t in common if map1[t] == 1 and map2[t] == 0)
                    c_cnt = sum(1 for t in common if map1[t] == 0 and map2[t] == 1)
                    model_diffs[f"{m1}_minus_{m2}__{cond}"] = {
                        "d_FPR": round(r1["FPR"] - r2["FPR"], 4),
                        "d_Recall": round(r1["Recall"] - r2["Recall"], 4),
                        "d_Precision": round(r1["Precision"] - r2["Precision"], 4),
                        "d_Accuracy": round(r1["Accuracy"] - r2["Accuracy"], 4),
                        "discordant_m1_right_m2_wrong": b_cnt,
                        "discordant_m2_right_m1_wrong": c_cnt,
                        "mcnemar_chi2": mcnemar_chi2(b_cnt, c_cnt) if common else None,
                    }

    bundle = {
        "baselines": baselines,
        "runs": summaries,
        "with_minus_no_docs_diffs": doc_diffs,
        "cross_model_diffs": model_diffs,
    }
    Path("analysis_summary.json").write_text(json.dumps(bundle, indent=2), encoding="utf-8")

    print("=== BASELINES ===")
    for k, v in baselines.items():
        print(f"{k:38s} | FPR={v['FPR']:.2%} | Recall={v['Recall']:.2%} | Prec={v['Precision']:.2%} | Acc={v['Accuracy']:.2%}")

    print("\n=== RUNS ===")
    for k, v in summaries.items():
        print(
            f"{k:28s} | TP={v['TP']:2d} FP={v['FP']:2d} TN={v['TN']:2d} FN={v['FN']:2d} | "
            f"FPR={v['FPR']:.2%} {v['FPR_95CI']} | Recall={v['Recall']:.2%} {v['Recall_95CI']} | "
            f"Prec={v['Precision']:.2%} | Acc={v['Accuracy']:.2%}"
        )

    print("\n=== WITH-DOCS MINUS NO-DOCS DIFFS ===")
    for mod, d in doc_diffs.items():
        print(f"{mod:18s} -> {d}")

    print("\n=== CROSS-MODEL DIFFS ===")
    for pair, d in model_diffs.items():
        print(f"{pair:38s} -> {d}")


if __name__ == "__main__":
    main()