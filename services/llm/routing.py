"""Task -> provider chain routing, with the PII guard for tasks that carry resume data."""
import logging
import os
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)

CLOUD_PROVIDERS = {"groq", "gemini"}
KNOWN_PROVIDERS = CLOUD_PROVIDERS | {"ollama"}

TASKS: Dict[str, dict] = {
    # `cloud_chain` is used ONLY when the caller passes allow_cloud_resume_data=True for that call (per-upload opt-in);
    # otherwise the task stays on `chain` (local) and the PII guard applies as before.
    # resume_profile has NO cloud_chain: gemini did not meet the pre-registered profile criterion (skill keep-rate
    # 0.9735 < ollama 0.9803, docs/guides/evaluation.md), so profile extraction stays local even for opted-in uploads.
    # Round 2 and round 3 (with the model-addressed-line mitigation) both failed the injection criterion (round 3: 1/12), see the same doc.
    # Enabling it later is one line: "cloud_chain": ["gemini", "ollama"].
    "resume_profile": {"chain": ["ollama"], "json": True, "contains_resume_data": True},
    "skill_gap": {"chain": ["ollama"], "cloud_chain": ["gemini", "ollama"], "json": True, "contains_resume_data": True},
    "eval_generate": {"chain": ["groq", "gemini", "ollama"], "json": False, "contains_resume_data": False},
    # Generation eval on SYNTHETIC personas only (never route real resume text here): lets the eval compare the
    # skill-gap prompt on Groq without loosening the PII guard of the product task `skill_gap`.
    # The chain is overridden per run with LLM_ROUTE_EVAL_SKILL_GAP (run_gen_eval sets it to groq or gemini).
    "eval_skill_gap": {"chain": ["groq"], "json": True, "contains_resume_data": False},
    # Profile-extraction eval on SYNTHETIC personas (run_profile_eval.py); chain overridden with LLM_ROUTE_EVAL_RESUME_PROFILE.
    "eval_resume_profile": {"chain": ["gemini"], "json": True, "contains_resume_data": False},
    # Judge should differ from the generator where possible.
    "eval_judge": {"chain": ["gemini", "groq"], "json": True, "contains_resume_data": False},
}


def _truthy(value: str) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def cloud_resume_data_allowed() -> bool:
    return _truthy(os.getenv("LLM_ALLOW_CLOUD_RESUME_DATA", "false"))


def task_config(task: str) -> dict:
    if task not in TASKS:
        raise ValueError(f"Unknown LLM task: {task}")
    return TASKS[task]


def eval_mode() -> bool:
    return _truthy(os.getenv("LLM_EVAL_MODE", "false"))


def resolve_chain(task: str, allow_cloud_resume_data: bool = False) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Returns (usable providers in order, [(provider, reason)] for providers skipped by routing/PII guard).

    allow_cloud_resume_data=True is the explicit per-call opt-in (one upload, user ticked the box): the task's
    `cloud_chain` is used and cloud providers pass the guard for this call only. The env flag
    LLM_ALLOW_CLOUD_RESUME_DATA is unchanged and still decides every call that does not opt in."""
    cfg = task_config(task)
    # eval_* tasks skip the PII guard (synthetic data only), so they only run from the eval scripts,
    # which set LLM_EVAL_MODE=true. The backend never sets it, so product code can't reach them.
    if task.startswith("eval_") and not eval_mode():
        raise PermissionError(f"LLM task {task} is eval-only; set LLM_EVAL_MODE=true in eval scripts")
    opt_in = bool(allow_cloud_resume_data) and cfg["contains_resume_data"] and "cloud_chain" in cfg
    env_name = f"LLM_ROUTE_{task.upper()}" + ("_CLOUD" if opt_in else "")
    override = os.getenv(env_name, "").strip()
    default_chain = cfg["cloud_chain"] if opt_in else cfg["chain"]
    chain = [p.strip().lower() for p in override.split(",") if p.strip()] if override else list(default_chain)

    usable, skipped = [], []
    for provider in chain:
        if provider not in KNOWN_PROVIDERS:
            logger.warning("Task %s: unknown provider %r in route, ignoring", task, provider)
            skipped.append((provider, "unknown_provider"))
        elif (cfg["contains_resume_data"] and provider in CLOUD_PROVIDERS and not cloud_resume_data_allowed()
              and not opt_in):
            logger.warning("Task %s carries resume data: skipping cloud provider %s "
                           "(set LLM_ALLOW_CLOUD_RESUME_DATA=true to allow)", task, provider)
            skipped.append((provider, "pii_guard"))
        else:
            usable.append(provider)
    return usable, skipped
