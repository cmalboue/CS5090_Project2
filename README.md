# CS590 Project 2: Phantom Bugs in Local Code-Review LLMs

This repository contains the scripts, dataset files, experiment outputs, and figures for evaluating how often locally run LLMs flag non-existent ("phantom") bugs on functionally clean Python code alongside real bug detection.

Models evaluated:
- LLaMA 3.2 (3B-Instruct)
- Mistral (7B-Instruct-v0.3)
- Qwen 2.5 Coder (7B-Instruct)

Dataset and runs:
- 100 EvalPlus functions (50 verified-clean canonical solutions + 50 AST-parsable failing completions generated with deepseek-coder-1.3b-instruct)
- Evaluated under two docstring conditions (with_docs and no_docs) using greedy decoding (do_sample=False, seed=112), for 600 total inference runs.

## Repository Layout
- run_phantom_bug_study.py: Runs deterministic bug-detection inference with the neutral prompt and writes results_raw.csv, parse_errors.json, metrics_summary.json, and readable_report.md.
- generate_failing_50.py & finalize_buggy_50.py: Collects and finalizes the 50 failing EvalPlus completions.
- analyze_metrics.py & create_graphs.py: Computes FPR, Recall, Precision, Accuracy, 95% Wilson confidence intervals, and McNemar's tests, and saves plots to figures/ and summary stats to analysis_summary.json.
- data/: Holds evalplus_failing_50_final.jsonl and dataset_100.json under full_with_docs/ and full_no_docs/.
- outputs/: Holds per-model, per-condition outputs under full_with_docs/ and full_no_docs/.
- figures/: Holds generated figures used in the final report and presentation.

## Setup
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

## Hugging Face Account & Model Access (Including Meta LLaMA)
Models are downloaded automatically from Hugging Face Hub on first run and cached locally (note that requirements.txt installs Python libraries, not the models).

1. Create a Hugging Face account:
  - Go to https://huggingface.co/join and sign up (using email, Google, or GitHub), then confirm your email address.
2. Accept Meta's terms for LLaMA 3.2 3B-Instruct:
  - While signed in to Hugging Face, open https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct.
  - Fill out the access request form, agree to Meta's license/terms of use, and submit.
  - Wait for access approval before running the LLaMA model (approval can be quick or take longer depending on review).
3. Create a token and log in locally:
  - Go to https://huggingface.co/settings/tokens, create a Read token, and copy it.
  - Run the login command in your virtual environment and paste your token when prompted:
     .venv\Scripts\hf.exe auth login

## Data and Data Processing
1. Clean set (50 functions): Sampled from evalplus/humanevalplus canonical solutions (seed=112) that pass EvalPlus test suites, disjoint from the buggy task IDs.
2. Buggy set (50 functions): Generated from HumanEval+ prompts using deepseek-coder-1.3b-instruct (up to 4 attempts per task, max 1 completion per task), filtered to AST-parsable completions that fail EvalPlus tests, and saved to data/evalplus_failing_50_final.jsonl.
3. Docstring conditions: Each function is evaluated both with docstrings (with_docs) and with docstrings stripped while keeping valid indentation and syntax (no_docs).

To regenerate the 50-item buggy set from candidates:
.venv\Scripts\python.exe finalize_buggy_50.py

## Reproducing the Main Experiment

### 1. Run Inference (With Docstrings)
.venv\Scripts\python.exe run_phantom_bug_study.py --models llama-3.2-3b --n-per-class 50 --no-strip-docs --buggy-jsonl data\evalplus_failing_50_final.jsonl --data-dir data\full_with_docs --out-dir outputs\full_with_docs\llama-3.2-3b

---

.venv\Scripts\python.exe run_phantom_bug_study.py --models mistral-7b --n-per-class 50 --no-strip-docs --buggy-jsonl data\evalplus_failing_50_final.jsonl --data-dir data\full_with_docs --out-dir outputs\full_with_docs\mistral-7b

---

.venv\Scripts\python.exe run_phantom_bug_study.py --models qwen2.5-coder-7b --n-per-class 50 --no-strip-docs --buggy-jsonl data\evalplus_failing_50_final.jsonl --data-dir data\full_with_docs --out-dir outputs\full_with_docs\qwen2.5-coder-7b

### 2. Run Inference (Without Docstrings)
.venv\Scripts\python.exe run_phantom_bug_study.py --models llama-3.2-3b --n-per-class 50 --buggy-jsonl data\evalplus_failing_50_final.jsonl --data-dir data\full_no_docs --out-dir outputs\full_no_docs\llama-3.2-3b

---

.venv\Scripts\python.exe run_phantom_bug_study.py --models mistral-7b --n-per-class 50 --buggy-jsonl data\evalplus_failing_50_final.jsonl --data-dir data\full_no_docs --out-dir outputs\full_no_docs\mistral-7b

---

.venv\Scripts\python.exe run_phantom_bug_study.py --models qwen2.5-coder-7b --n-per-class 50 --buggy-jsonl data\evalplus_failing_50_final.jsonl --data-dir data\full_no_docs --out-dir outputs\full_no_docs\qwen2.5-coder-7b

### 3. Recompute Metrics and Figures
.venv\Scripts\python.exe analyze_metrics.py

---

.venv\Scripts\python.exe create_graphs.py
