import json
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np

# Consistent colorblind-friendly palette per model
MODEL_STYLES = {
    "llama-3.2-3b": {"label": "LLaMA 3.2 3B (Edge)", "color": "#2b5c8f"},
    "mistral-7b": {"label": "Mistral 7B v0.3 (General)", "color": "#d97724"},
    "qwen2.5-coder-7b": {"label": "Qwen 2.5 Coder 7B (Code)", "color": "#2a8c66"},
}


def plot_roc_quadrant(runs: dict, condition: str, title: str, out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7.4, 6.0), dpi=300)

    # Diagonal baseline connecting Always-Clean (0,0) and Always-Buggy (100,100)
    ax.plot(
        [0, 100],
        [0, 100],
        linestyle=":",
        color="#666666",
        linewidth=1.4,
        label="Baseline: Always-Clean to Always-Buggy (Recall = FPR)",
        zorder=2,
    )

    # Hypothesis threshold lines
    ax.axvline(20, linestyle="--", color="#c0392b", linewidth=1.3, label="Hypothesis FPR Threshold (20%)", zorder=2)
    ax.axhline(50, linestyle="--", color="#2980b9", linewidth=1.3, label="Hypothesis Recall Target (50%)", zorder=2)

    # Shaded target hypothesis region (FPR > 20% and Recall >= 50%)
    ax.fill_between([20, 100], 50, 100, color="#fdebd0", alpha=0.35, zorder=1)
    ax.text(
        97,
        52.5,
        "Predicted Over-Flagging Zone\n(FPR > 20%, Recall ≥ 50%)",
        fontsize=8,
        color="#9c640c",
        ha="right",
        va="bottom",
    )

    # Extreme baseline anchors
    ax.scatter([0], [0], color="#444444", marker="s", s=60, zorder=4)
    ax.annotate("Always-Clean\n(0%, 0%)", (0, 0), textcoords="offset points", xytext=(8, 8), fontsize=8.5, color="#333333")

    ax.scatter([100], [100], color="#444444", marker="s", s=60, zorder=4)
    ax.annotate("Always-Buggy\n(100%, 100%)", (100, 100), textcoords="offset points", xytext=(-72, -24), fontsize=8.5, color="#333333")

    # Plot each model with 95% Wilson CI error bars
    for m_key, style in MODEL_STYLES.items():
        r = runs.get(f"{m_key}__{condition}")
        if not r:
            continue
        fpr = r["FPR"] * 100.0
        rec = r["Recall"] * 100.0
        fpr_lo, fpr_hi = [v * 100.0 for v in r["FPR_95CI"]]
        rec_lo, rec_hi = [v * 100.0 for v in r["Recall_95CI"]]

        ax.errorbar(
            fpr,
            rec,
            xerr=[[max(0.0, fpr - fpr_lo)], [max(0.0, fpr_hi - fpr)]],
            yerr=[[max(0.0, rec - rec_lo)], [max(0.0, rec_hi - rec)]],
            fmt="o",
            markersize=8.5,
            color=style["color"],
            ecolor=style["color"],
            capsize=4,
            linewidth=1.5,
            label=f"{style['label']} ({fpr:.0f}% FPR, {rec:.0f}% Rec)",
            zorder=5,
        )

    ax.set_xlim(-4, 106)
    ax.set_ylim(-4, 106)
    ax.set_xlabel("False-Positive Rate on Clean Code — Phantom Bugs (%)", fontsize=10)
    ax.set_ylabel("Defect Recall on Buggy Code (%)", fontsize=10)
    ax.set_title(title, fontsize=11.5, fontweight="bold")
    ax.grid(True, linestyle=":", alpha=0.35)
    ax.legend(loc="lower right", fontsize=8, framealpha=0.94)

    fig.tight_layout()
    fig.savefig(out_path, dpi=300)
    plt.close(fig)


def plot_grouped_metrics(runs: dict, condition: str, title: str, out_path: Path) -> None:
    metrics = ["FPR", "Recall", "Precision", "Accuracy"]
    metric_labels = ["FPR\n(Phantom Bugs)", "Recall\n(Bug Sensitivity)", "Precision\n(Alert Trust)", "Accuracy\n(Balanced)"]
    x = np.arange(len(metrics))
    width = 0.25

    fig, ax = plt.subplots(figsize=(8.0, 5.0), dpi=300)

    for idx, (m_key, style) in enumerate(MODEL_STYLES.items()):
        r = runs.get(f"{m_key}__{condition}")
        if not r:
            continue
        vals = [r[m] * 100.0 for m in metrics]
        offset = (idx - 1) * width
        bars = ax.bar(x + offset, vals, width, label=style["label"], color=style["color"], alpha=0.92)
        for b in bars:
            h = b.get_height()
            ax.annotate(
                f"{h:.0f}%",
                xy=(b.get_x() + b.get_width() / 2, h),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=8,
            )

    ax.axhline(50, linestyle="--", color="#7f8c8d", linewidth=1.1, label="50% Reference (Chance / Recall Target)")
    ax.axhline(20, linestyle=":", color="#c0392b", linewidth=1.2, label="20% FPR Hypothesis Threshold")

    ax.set_ylim(0, 102)
    ax.set_xticks(x)
    ax.set_xticklabels(metric_labels, fontsize=9.5)
    ax.set_ylabel("Percentage (%)", fontsize=10)
    ax.set_title(title, fontsize=11.5, fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.35)
    ax.legend(loc="upper right", fontsize=8.2, framealpha=0.94)

    fig.tight_layout()
    fig.savefig(out_path, dpi=300)
    plt.close(fig)


def plot_confusion_stacked(runs: dict, out_path: Path) -> None:
    order = [
        ("llama-3.2-3b__with_docs", "LLaMA 3.2 3B\n(With Docs)"),
        ("llama-3.2-3b__no_docs", "LLaMA 3.2 3B\n(No Docs)"),
        ("mistral-7b__with_docs", "Mistral 7B\n(With Docs)"),
        ("mistral-7b__no_docs", "Mistral 7B\n(No Docs)"),
        ("qwen2.5-coder-7b__with_docs", "Qwen Coder 7B\n(With Docs)"),
        ("qwen2.5-coder-7b__no_docs", "Qwen Coder 7B\n(No Docs)"),
    ]
    labels = [lbl for k, lbl in order if k in runs]
    keys = [k for k, lbl in order if k in runs]

    tp = np.array([runs[k]["TP"] for k in keys])
    tn = np.array([runs[k]["TN"] for k in keys])
    fp = np.array([runs[k]["FP"] for k in keys])
    fn = np.array([runs[k]["FN"] for k in keys])

    x = np.arange(len(keys))
    fig, ax = plt.subplots(figsize=(8.6, 5.2), dpi=300)

    ax.bar(x, tp, label="TP (Bug Caught)", color="#2a8c66")
    ax.bar(x, tn, bottom=tp, label="TN (Clean Confirmed)", color="#5dade2")
    ax.bar(x, fp, bottom=tp + tn, label="FP (Phantom Bug Hallucination)", color="#e74c3c")
    ax.bar(x, fn, bottom=tp + tn + fp, label="FN (Missed Bug)", color="#bdc3c7")

    for i in range(len(keys)):
        segments = [(tp[i], 0), (tn[i], tp[i]), (fp[i], tp[i] + tn[i]), (fn[i], tp[i] + tn[i] + fp[i])]
        for val, bot in segments:
            if val >= 7:
                ax.text(i, bot + val / 2.0, str(val), ha="center", va="center", color="white", fontsize=8.5, fontweight="bold")

    ax.set_ylim(0, 108)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8.8)
    ax.set_ylabel("Count out of 100 Functions", fontsize=10)
    ax.set_title("Prediction Outcome Breakdown Across All 600 Runs (TP / TN / FP / FN)", fontsize=11.5, fontweight="bold")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=4, fontsize=8.3, frameon=False)

    fig.tight_layout()
    fig.savefig(out_path, dpi=300)
    plt.close(fig)


def plot_docstring_shift(runs: dict, out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7.4, 5.8), dpi=300)

    ax.plot([0, 100], [0, 100], linestyle=":", color="#666666", linewidth=1.3, label="Baseline: Recall = FPR")
    ax.axvline(20, linestyle="--", color="#c0392b", linewidth=1.2, label="FPR = 20% Threshold")
    ax.axhline(50, linestyle="--", color="#2980b9", linewidth=1.2, label="Recall = 50% Target")

    for m_key, style in MODEL_STYLES.items():
        rw = runs.get(f"{m_key}__with_docs")
        rwo = runs.get(f"{m_key}__no_docs")
        if not (rw and rwo):
            continue
        x0, y0 = rwo["FPR"] * 100.0, rwo["Recall"] * 100.0
        x1, y1 = rw["FPR"] * 100.0, rw["Recall"] * 100.0

        # Hollow marker = No Docs, Filled marker = With Docs
        ax.scatter([x0], [y0], facecolors="white", edgecolors=style["color"], s=85, linewidths=2.0, zorder=5)
        ax.scatter([x1], [y1], color=style["color"], s=90, zorder=6, label=f"{style['label']} (No Docs → With Docs)")
        ax.annotate(
            "",
            xy=(x1, y1),
            xytext=(x0, y0),
            arrowprops=dict(arrowstyle="->", color=style["color"], lw=1.8, shrinkA=5, shrinkB=5),
            zorder=4,
        )

    # Legend key for hollow vs filled markers
    ax.scatter([], [], facecolors="white", edgecolors="black", s=70, linewidths=1.6, label="Hollow = Without Docstrings")
    ax.scatter([], [], color="black", s=70, label="Filled = With Docstrings")

    ax.set_xlim(-4, 106)
    ax.set_ylim(-4, 106)
    ax.set_xlabel("False-Positive Rate on Clean Code (%)", fontsize=10)
    ax.set_ylabel("Defect Recall on Buggy Code (%)", fontsize=10)
    ax.set_title("Effect of Docstrings: Shift from Stripped to Full Code", fontsize=11.5, fontweight="bold")
    ax.grid(True, linestyle=":", alpha=0.35)
    ax.legend(loc="lower right", fontsize=7.8, framealpha=0.94)

    fig.tight_layout()
    fig.savefig(out_path, dpi=300)
    plt.close(fig)

def plot_side_by_side(runs: dict, out_path: Path) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 5.5), dpi=300)

    for ax, cond, title in [
        (ax1, "with_docs", "With Docstrings (n = 100)"),
        (ax2, "no_docs", "Without Docstrings (n = 100)"),
    ]:
        ax.plot([0, 100], [0, 100], linestyle=":", color="#666666", linewidth=1.3, label="Baseline (0%,0%)–(100%,100%)")
        ax.axvline(20, linestyle="--", color="#c0392b", linewidth=1.2, label="FPR = 20%")
        ax.axhline(50, linestyle="--", color="#2980b9", linewidth=1.2, label="Recall = 50%")
        ax.scatter([0, 100], [0, 100], color="#444444", marker="s", s=50)

        for m_key, style in MODEL_STYLES.items():
            r = runs.get(f"{m_key}__{cond}")
            if not r:
                continue
            fpr = r["FPR"] * 100.0
            rec = r["Recall"] * 100.0
            fpr_lo, fpr_hi = [v * 100.0 for v in r["FPR_95CI"]]
            rec_lo, rec_hi = [v * 100.0 for v in r["Recall_95CI"]]

            ax.errorbar(
                fpr,
                rec,
                xerr=[[max(0.0, fpr - fpr_lo)], [max(0.0, fpr_hi - fpr)]],
                yerr=[[max(0.0, rec - rec_lo)], [max(0.0, rec_hi - rec)]],
                fmt="o",
                markersize=7.5,
                color=style["color"],
                ecolor=style["color"],
                capsize=3.5,
                linewidth=1.4,
                label=f"{style['label']} ({fpr:.0f}%, {rec:.0f}%)",
            )

        ax.set_xlim(-4, 106)
        ax.set_ylim(-4, 106)
        ax.set_xlabel("False-Positive Rate (%)")
        ax.set_ylabel("Defect Recall (%)")
        ax.set_title(title, fontsize=11, fontweight="bold")
        ax.grid(True, linestyle=":", alpha=0.35)
        ax.legend(loc="lower right", fontsize=7.5, framealpha=0.92)

    fig.suptitle("FPR vs. Defect Recall Across Models (95% Wilson CIs)", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=300)
    plt.close(fig)


def main() -> None:
    summary_path = Path("analysis_summary.json")
    if not summary_path.exists():
        raise FileNotFoundError("Run analyze_results.py first so analysis_summary.json exists.")

    data = json.loads(summary_path.read_text(encoding="utf-8"))
    runs = data["runs"]

    out_dir = Path("figures")
    out_dir.mkdir(parents=True, exist_ok=True)

    plot_roc_quadrant(
        runs,
        condition="with_docs",
        title="Phantom-Bug FPR vs. Defect Recall (With Docstrings, n = 100)",
        out_path=out_dir / "chart1_roc_tradeoff_with_docs.png",
    )
    plot_roc_quadrant(
        runs,
        condition="no_docs",
        title="Phantom-Bug FPR vs. Defect Recall (Without Docstrings, n = 100)",
        out_path=out_dir / "chart2_roc_tradeoff_no_docs.png",
    )
    plot_grouped_metrics(
        runs,
        condition="with_docs",
        title="Classification Metrics by Model (With Docstrings)",
        out_path=out_dir / "chart3_grouped_metrics_with_docs.png",
    )
    plot_confusion_stacked(
        runs,
        out_path=out_dir / "chart4_confusion_breakdown.png",
    )
    plot_docstring_shift(
        runs,
        out_path=out_dir / "chart5_docstring_shift_arrows.png",
    )

    plot_side_by_side(
        runs,
        out_path=out_dir / "chart_side_by_side_fpr_recall.png",
    )

    print(f"Generated 6 charts in: {out_dir.resolve()}")


if __name__ == "__main__":
    main()