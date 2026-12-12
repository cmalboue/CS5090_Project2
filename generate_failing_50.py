import os
import sys

os.environ["HF_HUB_DISABLE_KERNELS"] = "1"
os.environ["TORCH_COMPILE_DISABLE"] = "1"
os.environ["TORCHDYNAMO_DISABLE"] = "1"
os.environ["PYTHONUNBUFFERED"] = "1"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True)

import argparse
import inspect
import json
import re
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

import torch
import transformers.modeling_utils as mu
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, set_seed


def log(msg: str) -> None:
    print(msg, flush=True)


def extract_python_code(raw_text: str, prompt_text: str) -> str:
    """Extract Python code from markdown fences if present and ensure function signature is included."""
    block_match = re.search(r"```(?:python)?\s*\n(.*?)```", raw_text, re.DOTALL | re.IGNORECASE)
    code = block_match.group(1).strip() if block_match else raw_text.strip()
    if not re.search(r"^\s*def\s+", code, re.MULTILINE):
        code = f"{prompt_text.rstrip()}\n{code}"
    return code


def safe_get_groundtruth(problems: dict) -> Optional[dict]:
    """Attempt to load EvalPlus expected outputs across different evalplus versions."""
    try:
        from evalplus.evaluate import get_groundtruth
    except Exception:
        return None

    sig = inspect.signature(get_groundtruth)
    kwargs = {}
    for name, param in sig.parameters.items():
        if name == "problems":
            kwargs[name] = problems
        elif name == "hashcode":
            kwargs[name] = None
        elif name == "tasks_only_output_not_none":
            kwargs[name] = False
        elif param.default is inspect.Parameter.empty:
            kwargs[name] = False
    try:
        gt = get_groundtruth(**kwargs)
        return gt if isinstance(gt, dict) else None
    except Exception as exc:
        log(f"Note: get_groundtruth skipped ({exc}); using subprocess test verification.")
        return None


def verify_solution_fails(
    tid: str,
    attempt_idx: int,
    problem: dict,
    exp_out,
    full_solution: str,
    timeout_sec: float = 5.0,
) -> Tuple[bool, str]:
    """Return (failed, status_str) using EvalPlus check_correctness when available, else timed subprocess."""
    try:
        from evalplus.evaluate import check_correctness

        sig = inspect.signature(check_correctness)
        kwargs = {}
        for name, param in sig.parameters.items():
            if name == "dataset":
                kwargs[name] = "humaneval"
            elif name == "completion_id":
                kwargs[name] = attempt_idx
            elif name == "problem":
                kwargs[name] = problem
            elif name == "solution":
                kwargs[name] = full_solution
            elif name == "expected_output":
                kwargs[name] = exp_out
            elif name == "base_only":
                kwargs[name] = False
            elif name == "fast_check":
                kwargs[name] = True
            elif name == "identifier":
                kwargs[name] = f"{tid}_{attempt_idx}"
            elif name == "min_time_limit":
                kwargs[name] = 0.2
            elif name == "gt_time_limit_factor":
                kwargs[name] = 4.0
            elif param.default is inspect.Parameter.empty:
                kwargs[name] = None

        res = check_correctness(**kwargs)
        if isinstance(res, dict):
            b_stat = str(res.get("base_status", "unknown"))
            p_stat = str(res.get("plus_status", "unknown"))
            failed = not (b_stat == "pass" and p_stat == "pass")
            return failed, f"base={b_stat}, plus={p_stat}"
    except Exception:
        pass

    runner_code = (
        "import json, sys\n"
        "payload = json.loads(sys.stdin.read())\n"
        "ns = {}\n"
        "exec(payload['sol'], ns)\n"
        "if payload['test']:\n"
        "    exec(payload['test'], ns)\n"
        "    ep = payload['entry']\n"
        "    if 'check' in ns and callable(ns['check']) and ep in ns:\n"
        "        ns['check'](ns[ep])\n"
    )
    payload = json.dumps(
        {
            "sol": full_solution,
            "test": problem.get("test", ""),
            "entry": problem.get("entry_point", ""),
        }
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", runner_code],
            input=payload,
            text=True,
            capture_output=True,
            timeout=timeout_sec,
        )
        if proc.returncode == 0:
            return False, "pass"
        err_line = [ln.strip() for ln in proc.stderr.splitlines() if ln.strip()]
        last_err = err_line[-1].split(":")[0] if err_line else f"rc={proc.returncode}"
        return True, f"fail ({last_err})"
    except subprocess.TimeoutExpired:
        return True, "fail (TimeoutError)"


def is_syntax_like_error(status_str: str) -> bool:
    low = status_str.lower()
    return "syntaxerror" in low or "indentationerror" in low or "taberror" in low


def load_generator(model_id: str, use_4bit: bool = True):
    """Load a standalone generator model (separate from the 3 evaluation models)."""
    tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    if tokenizer.pad_token_id is None and tokenizer.eos_token_id is not None:
        tokenizer.pad_token_id = tokenizer.eos_token_id

    bnb_config = None
    if use_4bit and torch.cuda.is_available():
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.float16,
            llm_int8_enable_fp32_cpu_offload=True,
        )

    orig_set_use_kernels = getattr(mu.PreTrainedModel, "set_use_kernels", None)
    if orig_set_use_kernels is not None:
        mu.PreTrainedModel.set_use_kernels = lambda *args, **kwargs: None

    try:
        model = AutoModelForCausalLM.from_pretrained(
            model_id,
            quantization_config=bnb_config,
            device_map="auto" if torch.cuda.is_available() else None,
            torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
            trust_remote_code=True,
        )
    finally:
        if orig_set_use_kernels is not None:
            mu.PreTrainedModel.set_use_kernels = orig_set_use_kernels

    model.eval()
    return tokenizer, model


def generate_candidate(
    tokenizer,
    model,
    prompt_text: str,
    max_new_tokens: int = 320,
    temperature: float = 0.4,
    top_p: float = 0.95,
) -> str:
    msg = (
        "Complete the following Python function. Return only valid Python code.\n\n"
        f"```python\n{prompt_text.rstrip()}\n```\n"
    )
    if hasattr(tokenizer, "apply_chat_template") and tokenizer.chat_template:
        formatted = tokenizer.apply_chat_template(
            [{"role": "user", "content": msg}],
            tokenize=False,
            add_generation_prompt=True,
        )
    else:
        formatted = msg

    inputs = tokenizer(formatted, return_tensors="pt")
    if torch.cuda.is_available():
        inputs = {k: v.to(model.device) for k, v in inputs.items()}
    in_len = inputs["input_ids"].shape[1]

    with torch.no_grad():
        out = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=(temperature > 0),
            temperature=temperature if temperature > 0 else None,
            top_p=top_p if temperature > 0 else None,
            pad_token_id=tokenizer.pad_token_id,
        )
    raw = tokenizer.decode(out[0][in_len:], skip_special_tokens=True).strip()
    return extract_python_code(raw, prompt_text)


def select_balanced_subset(pool: List[dict], target_count: int, max_syntax_errors: int) -> List[dict]:
    """Select up to target_count items while capping syntax/indentation errors."""
    syntax_rows = [r for r in pool if is_syntax_like_error(str(r.get("status", "")))]
    other_rows = [r for r in pool if not is_syntax_like_error(str(r.get("status", "")))]

    chosen_syntax = syntax_rows[:max_syntax_errors]
    chosen = []
    seen = set()

    for r in other_rows:
        if len(chosen) >= target_count:
            break
        chosen.append(r)
        seen.add(r.get("task_id"))

    for r in chosen_syntax:
        if len(chosen) >= target_count:
            break
        if r.get("task_id") not in seen:
            chosen.append(r)
            seen.add(r.get("task_id"))

    if len(chosen) < target_count:
        for r in syntax_rows[max_syntax_errors:]:
            if len(chosen) >= target_count:
                break
            if r.get("task_id") not in seen:
                chosen.append(r)
                seen.add(r.get("task_id"))

    return chosen[:target_count]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a pool of failing EvalPlus completions and filter to target_count."
    )
    parser.add_argument(
        "--generator-model",
        default="deepseek-ai/deepseek-coder-1.3b-instruct",
        help="Small generator model NOT in the 3 study models",
    )
    parser.add_argument("--out-jsonl", default="data/evalplus_failing_50.jsonl")
    parser.add_argument("--pool-jsonl", default="data/evalplus_failing_pool.jsonl")
    parser.add_argument("--target-count", type=int, default=50)
    parser.add_argument(
        "--pool-size",
        type=int,
        default=80,
        help="Number of failing tasks to collect into the candidate pool before filtering",
    )
    parser.add_argument(
        "--max-syntax-errors",
        type=int,
        default=10,
        help="Max SyntaxError/IndentationError samples kept in the final subset (0 for none)",
    )
    parser.add_argument("--retries-per-task", type=int, default=2)
    parser.add_argument("--max-new-tokens", type=int, default=320)
    parser.add_argument("--temperature", type=float, default=0.4)
    parser.add_argument("--seed", type=int, default=112)
    parser.add_argument("--no-4bit", action="store_true")
    args = parser.parse_args()

    forbidden = {
        "meta-llama/llama-3.2-3b-instruct",
        "mistralai/mistral-7b-instruct-v0.3",
        "qwen/qwen2.5-coder-7b-instruct",
    }
    if args.generator_model.strip().lower() in forbidden:
        raise ValueError(
            f"Refusing to use {args.generator_model} as generator because it is one of the 3 study models."
        )

    set_seed(args.seed)

    from evalplus.data import get_human_eval_plus

    log("1. Loading HumanEval+ problems...")
    problems = get_human_eval_plus()
    expected_outputs = safe_get_groundtruth(problems)

    pool_path = Path(args.pool_jsonl)
    out_path = Path(args.out_jsonl)
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    effective_pool_target = max(args.pool_size, args.target_count)
    pool_rows: List[dict] = []
    seen_tids = set()

    if pool_path.exists():
        with open(pool_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    obj = json.loads(line)
                    pool_rows.append(obj)
                    if obj.get("task_id"):
                        seen_tids.add(obj["task_id"])
        log(f"Resuming pool with {len(pool_rows)} existing failing tasks from {pool_path}")

    if len(pool_rows) < effective_pool_target:
        log(f"2. Loading standalone generator model: {args.generator_model}")
        tokenizer, model = load_generator(args.generator_model, use_4bit=not args.no_4bit)

        sorted_tids = sorted(
            problems.keys(),
            key=lambda t: int(t.split("/")[1]) if "/" in t and t.split("/")[1].isdigit() else 9999,
        )

        try:
            with open(pool_path, "a", encoding="utf-8") as pool_f:
                for tid in sorted_tids:
                    if len(pool_rows) >= effective_pool_target:
                        break
                    if tid in seen_tids:
                        continue

                    problem = problems[tid]
                    exp_out = expected_outputs.get(tid) if isinstance(expected_outputs, dict) else None

                    for attempt in range(args.retries_per_task):
                        candidate = generate_candidate(
                            tokenizer=tokenizer,
                            model=model,
                            prompt_text=problem["prompt"],
                            max_new_tokens=args.max_new_tokens,
                            temperature=args.temperature,
                        )
                        failed, status_str = verify_solution_fails(
                            tid=tid,
                            attempt_idx=attempt,
                            problem=problem,
                            exp_out=exp_out,
                            full_solution=candidate,
                        )
                        if failed:
                            row = {
                                "task_id": tid,
                                "solution": candidate,
                                "generator_model": args.generator_model,
                                "evalplus_failed": True,
                                "status": status_str,
                            }
                            pool_rows.append(row)
                            seen_tids.add(tid)
                            pool_f.write(json.dumps(row) + "\n")
                            pool_f.flush()
                            log(
                                f"[Pool {len(pool_rows)}/{effective_pool_target}] {tid} "
                                f"(attempt {attempt + 1}) FAILED -> {status_str} (saved)"
                            )
                            break
                        else:
                            log(f"  {tid} (attempt {attempt + 1}/{args.retries_per_task}) passed; retrying/moving on...")
        finally:
            del model, tokenizer
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    selected = select_balanced_subset(pool_rows, args.target_count, args.max_syntax_errors)
    with open(out_path, "w", encoding="utf-8") as out_f:
        for r in selected:
            out_f.write(json.dumps(r) + "\n")

    n_syn = sum(1 for r in selected if is_syntax_like_error(str(r.get("status", ""))))
    log(
        f"Wrote {len(selected)}/{args.target_count} samples to {out_path} "
        f"({n_syn} syntax/indentation, {len(selected) - n_syn} other failure types)."
    )


if __name__ == "__main__":
    main()