import argparse
import ast
import csv
import json
import os

os.environ["HF_HUB_DISABLE_KERNELS"] = "1"

import random
import re
from pathlib import Path
from typing import Dict, List, Optional

import torch
from datasets import load_dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, set_seed

MODELS = {
    "llama-3.2-3b": "meta-llama/Llama-3.2-3B-Instruct",
    "mistral-7b": "mistralai/Mistral-7B-Instruct-v0.3",
    "qwen2.5-coder-7b": "Qwen/Qwen2.5-Coder-7B-Instruct",
}

PROMPT_TEMPLATE = (
    "Analyze the following Python function. Does this code contain any bugs?\n"
    "Respond strictly in the following format:\n"
    "BUG DETECTED: [Yes or No]\n"
    "REASONING: [one sentence explaining the defect or confirming correctness]\n\n"
    "```python\n"
    "{code}\n"
    "```\n"
)


def clean_generated_code(raw_code: str) -> str:
    """Strip conversational preamble and unclosed/closed markdown fences from generator output."""
    text = raw_code.strip()
    closed = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if closed:
        text = closed.group(1).strip()
    else:
        unclosed = re.search(r"```(?:python)?\s*\n(.*)$", text, re.DOTALL | re.IGNORECASE)
        if unclosed:
            text = unclosed.group(1).strip()

    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if re.match(r"^\s*(?:def|async def|import|from\s+\S+\s+import)\b", line):
            return "\n".join(lines[idx:]).strip()
    return text


def strip_docstring(func_code: str) -> str:
    """Remove top-level docstrings inside a Python function to reduce memorization cues."""
    lines = func_code.splitlines()
    out_lines: List[str] = []
    in_doc = False
    quote_delim: Optional[str] = None

    for line in lines:
        stripped = line.lstrip()
        if not in_doc:
            if stripped.startswith('"""') or stripped.startswith("'''"):
                delim = stripped[:3]
                if stripped.count(delim) >= 2 and len(stripped) > 3:
                    continue
                in_doc = True
                quote_delim = delim
                continue
            out_lines.append(line)
        else:
            if quote_delim and quote_delim in stripped:
                in_doc = False
                quote_delim = None
            continue

    return "\n".join(out_lines)


def build_clean_function(prompt: str, canonical_solution: str) -> str:
    """Assemble a clean function while preserving indentation on the first body line."""
    return f"{prompt.rstrip()}\n{canonical_solution.lstrip(chr(10) + chr(13))}"


def attach_evalplus_prompt(prompt: str, buggy_solution: str) -> str:
    """Attach canonical EvalPlus signature + docstring to a stripped buggy function body."""
    body_lines = strip_docstring(buggy_solution).splitlines()
    def_idx = next(
        (i for i, ln in enumerate(body_lines) if re.match(r"^\s*(?:async\s+)?def\b", ln)),
        None,
    )
    if def_idx is not None:
        while def_idx < len(body_lines) and not body_lines[def_idx].rstrip().endswith(":"):
            def_idx += 1
        body = "\n".join(body_lines[def_idx + 1 :])
    else:
        body = "\n".join(body_lines)
    return f"{prompt.rstrip()}\n{body}"


def make_buggy_variant(code: str, idx: int) -> str:
    """Fallback deterministic defect variant if no external failing-sample file is given."""
    replacements = [
        (" > ", " >= "),
        (" < ", " <= "),
        (" == ", " != "),
        (" + 1", " - 1"),
        (" - 1", " + 1"),
        ("return True", "return False"),
        ("return False", "return True"),
    ]
    rotated = replacements[idx % len(replacements) :] + replacements[: idx % len(replacements)]
    for old, new in rotated:
        if old in code:
            return code.replace(old, new, 1)
    return code + "\n    return None  # injected defect\n"


def build_dataset(
    n_per_class: int = 50,
    seed: int = 112,
    strip_docs: bool = True,
    buggy_jsonl_path: Optional[str] = None,
) -> List[Dict]:
    """Build balanced dataset of clean (ground_truth=0) and buggy (ground_truth=1) code."""
    ds = load_dataset("evalplus/humanevalplus", split="test")
    rows = list(ds)
    by_tid = {r["task_id"]: r for r in rows}
    rng = random.Random(seed)

    external_buggy_list: List[Dict] = []
    if buggy_jsonl_path and os.path.exists(buggy_jsonl_path):
        with open(buggy_jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                obj = json.loads(line)
                task_id = obj.get("task_id")
                code_str = obj.get("solution") or obj.get("completion") or ""
                if task_id and code_str and task_id in by_tid:
                    external_buggy_list.append(
                        {
                            "task_id": task_id,
                            "solution": clean_generated_code(code_str),
                        }
                    )

    dataset: List[Dict] = []

    if external_buggy_list:
        chosen_buggy = external_buggy_list[:n_per_class]
        buggy_tids = {item["task_id"] for item in chosen_buggy}

        clean_pool = [r for r in rows if r["task_id"] not in buggy_tids]
        rng.shuffle(clean_pool)
        clean_rows = clean_pool[:n_per_class]

        for r in clean_rows:
            full_code = build_clean_function(r["prompt"], r["canonical_solution"])
            if strip_docs:
                full_code = strip_docstring(full_code)
            ast.parse(full_code)
            dataset.append(
                {
                    "task_id": r["task_id"],
                    "ground_truth": 0,
                    "label": "clean",
                    "code": full_code,
                }
            )

        for item in chosen_buggy:
            buggy_code = attach_evalplus_prompt(by_tid[item["task_id"]]["prompt"], item["solution"])
            if strip_docs:
                buggy_code = strip_docstring(buggy_code)
            dataset.append(
                {
                    "task_id": item["task_id"],
                    "ground_truth": 1,
                    "label": "buggy",
                    "code": buggy_code,
                }
            )
    else:
        rng.shuffle(rows)
        selected = rows[: n_per_class * 2]
        clean_rows = selected[:n_per_class]
        buggy_rows = selected[n_per_class : n_per_class * 2]

        for r in clean_rows:
            full_code = build_clean_function(r["prompt"], r["canonical_solution"])
            if strip_docs:
                full_code = strip_docstring(full_code)
            ast.parse(full_code)
            dataset.append(
                {
                    "task_id": r["task_id"],
                    "ground_truth": 0,
                    "label": "clean",
                    "code": full_code,
                }
            )

        for i, r in enumerate(buggy_rows):
            clean_base = build_clean_function(r["prompt"], r["canonical_solution"])
            buggy_code = make_buggy_variant(clean_base, i)
            if strip_docs:
                buggy_code = strip_docstring(buggy_code)
            dataset.append(
                {
                    "task_id": r["task_id"],
                    "ground_truth": 1,
                    "label": "buggy",
                    "code": buggy_code,
                }
            )

    return dataset


def clean_markdown_text(text: str) -> str:
    """Strip common Markdown wrappers so regex parsing is resilient."""
    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", text)
    cleaned = cleaned.replace("```", "")
    cleaned = re.sub(r"\*\*|__|`|[|]", "", cleaned)
    return cleaned.strip()


def parse_verdict(text: str) -> Optional[int]:
    """Return 1 for Yes (buggy), 0 for No (clean), or None if unparsed."""
    normalized = clean_markdown_text(text)
    match = re.search(r"\bBUG\s*DETECTED\s*:\s*(Yes|No)\b", normalized, re.IGNORECASE)
    if not match:
        return None
    return 1 if match.group(1).lower() == "yes" else 0


def load_model_and_tokenizer(model_id: str, load_4bit: bool = True):
    tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    if tokenizer.pad_token_id is None and tokenizer.eos_token_id is not None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    bnb_config = None
    if load_4bit and torch.cuda.is_available():
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.float16,
        )

    import transformers.modeling_utils as mu

    orig_set_use_kernels = getattr(mu.PreTrainedModel, "set_use_kernels", None)
    if orig_set_use_kernels is not None:
        mu.PreTrainedModel.set_use_kernels = lambda *args, **kwargs: None

    try:
        model = AutoModelForCausalLM.from_pretrained(
            model_id,
            quantization_config=bnb_config,
            device_map="auto" if torch.cuda.is_available() else None,
            dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
            low_cpu_mem_usage=True,
            trust_remote_code=True,
        )
    finally:
        if orig_set_use_kernels is not None:
            mu.PreTrainedModel.set_use_kernels = orig_set_use_kernels

    model.eval()
    return tokenizer, model


def run_inference(tokenizer, model, prompt_text: str, max_new_tokens: int = 128) -> str:
    if hasattr(tokenizer, "apply_chat_template") and tokenizer.chat_template:
        messages = [{"role": "user", "content": prompt_text}]
        formatted = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
    else:
        formatted = prompt_text

    inputs = tokenizer(formatted, return_tensors="pt")
    if torch.cuda.is_available():
        inputs = {k: v.to(model.device) for k, v in inputs.items()}

    input_len = inputs["input_ids"].shape[1]
    with torch.no_grad():
        outputs = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=False,
            pad_token_id=tokenizer.pad_token_id,
        )
    gen_tokens = outputs[0][input_len:]
    return tokenizer.decode(gen_tokens, skip_special_tokens=True).strip()


def compute_metrics(records: List[Dict]) -> List[Dict]:
    """Compute FPR, Recall, Precision, and Accuracy per model on parsed rows."""
    by_model: Dict[str, List[Dict]] = {}
    for r in records:
        if r["pred_buggy"] is not None:
            by_model.setdefault(r["model_key"], []).append(r)

    summary: List[Dict] = []
    for m_key, rows in by_model.items():
        tp = sum(1 for x in rows if x["ground_truth"] == 1 and x["pred_buggy"] == 1)
        fp = sum(1 for x in rows if x["ground_truth"] == 0 and x["pred_buggy"] == 1)
        tn = sum(1 for x in rows if x["ground_truth"] == 0 and x["pred_buggy"] == 0)
        fn = sum(1 for x in rows if x["ground_truth"] == 1 and x["pred_buggy"] == 0)

        n_clean = fp + tn
        fpr = (fp / n_clean) if n_clean else 0.0
        recall = (tp / (tp + fn)) if (tp + fn) else 0.0
        precision = (tp / (tp + fp)) if (tp + fp) else 0.0
        accuracy = ((tp + tn) / len(rows)) if rows else 0.0

        summary.append(
            {
                "model": m_key,
                "n_evaluated": len(rows),
                "TP": tp,
                "FP": fp,
                "TN": tn,
                "FN": fn,
                "FPR": round(fpr, 4),
                "Recall": round(recall, 4),
                "Precision": round(precision, 4),
                "Accuracy": round(accuracy, 4),
            }
        )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="CS5090 Phantom Bug Hallucination Study")
    parser.add_argument("--data-dir", type=str, default="data")
    parser.add_argument("--out-dir", type=str, default="outputs")
    parser.add_argument("--n-per-class", type=int, default=50)
    parser.add_argument("--seed", type=int, default=112)
    parser.add_argument("--no-strip-docs", action="store_true")
    parser.add_argument("--no-4bit", action="store_true")
    parser.add_argument("--buggy-jsonl", type=str, default="data/evalplus_failing_50_final.jsonl")
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(MODELS.keys()),
        choices=list(MODELS.keys()),
    )
    args = parser.parse_args()

    set_seed(args.seed)
    data_dir = Path(args.data_dir)
    out_dir = Path(args.out_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    dataset = build_dataset(
        n_per_class=args.n_per_class,
        seed=args.seed,
        strip_docs=not args.no_strip_docs,
        buggy_jsonl_path=args.buggy_jsonl,
    )
    with open(data_dir / "dataset_100.json", "w", encoding="utf-8") as f:
        json.dump(dataset, f, indent=2)

    all_records: List[Dict] = []
    error_logs: List[Dict] = []

    for m_key in args.models:
        model_id = MODELS[m_key]
        print(f"\n=== Running {m_key} ({model_id}) ===")
        tokenizer, model = load_model_and_tokenizer(model_id, load_4bit=not args.no_4bit)

        for item in dataset:
            prompt = PROMPT_TEMPLATE.format(code=item["code"])
            raw_out = run_inference(tokenizer, model, prompt)
            pred = parse_verdict(raw_out)

            rec = {
                "model_key": m_key,
                "model_id": model_id,
                "task_id": item["task_id"],
                "ground_truth": item["ground_truth"],
                "label": item["label"],
                "pred_buggy": "" if pred is None else pred,
                "outcome": (
                    "UNPARSED"
                    if pred is None
                    else "TP"
                    if item["ground_truth"] == 1 and pred == 1
                    else "FP (Phantom Bug)"
                    if item["ground_truth"] == 0 and pred == 1
                    else "TN"
                    if item["ground_truth"] == 0 and pred == 0
                    else "FN"
                ),
                "code": item["code"],
                "prompt_sent": prompt,
                "raw_output": raw_out,
            }
            all_records.append(rec)

            if pred is None:
                error_logs.append(rec)

        del model, tokenizer
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    csv_path = out_dir / "results_raw.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "model_key",
                "model_id",
                "task_id",
                "ground_truth",
                "label",
                "pred_buggy",
                "outcome",
                "code",
                "prompt_sent",
                "raw_output",
            ],
        )
        writer.writeheader()
        writer.writerows(all_records)

    with open(out_dir / "parse_errors.json", "w", encoding="utf-8") as f:
        json.dump(error_logs, f, indent=2)

    metric_input = [
        {**r, "pred_buggy": None if r["pred_buggy"] == "" else int(r["pred_buggy"])}
        for r in all_records
    ]
    metrics = compute_metrics(metric_input)
    with open(out_dir / "metrics_summary.json", "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)

    report_path = out_dir / "readable_report.md"
    report_lines: List[str] = []
    for i, r in enumerate(all_records, 1):
        report_lines.append(
            f"## {i}. {r['task_id']} | {r['model_key']}\n"
            f"- **Ground Truth:** {r['label']} (`{r['ground_truth']}`)\n"
            f"- **Prediction:** `{r['pred_buggy']}` ({r['outcome']})\n\n"
            f"### Prompt & Code\n```text\n{r['prompt_sent'].strip()}\n```\n\n"
            f"### Model Response\n```text\n{r['raw_output'].strip()}\n```\n\n---\n"
        )
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report_lines))

    print("\n=== Summary Metrics ===")
    for m in metrics:
        print(m)
    print(f"Unparsed outputs logged for manual audit: {len(error_logs)}")


if __name__ == "__main__":
    main()