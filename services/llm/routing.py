"""Task -> provider chain routing, with the PII guard for tasks that carry resume data."""
import logging
import os
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)

CLOUD_PROVIDERS = {"groq", "gemini"}
KNOWN_PROVIDERS = CLOUD_PROVIDERS | {"ollama"}

TASKS: Dict[str, dict] = {
    "resume_profile": {"chain": ["ollama"], "json": True, "contains_resume_data": True},
    "skill_gap": {"chain": ["ollama"], "json": True, "contains_resume_data": True},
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


def resolve_chain(task: str) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Returns (usable providers in order, [(provider, reason)] for providers skipped by routing/PII guard)."""
    cfg = task_config(task)
    # eval_* tasks skip the PII guard (synthetic data only), so they only run from the eval scripts,
    # which set LLM_EVAL_MODE=true. The backend never sets it, so product code can't reach them.
    if task.startswith("eval_") and not eval_mode():
        raise PermissionError(f"LLM task {task} is eval-only; set LLM_EVAL_MODE=true in eval scripts")
    override = os.getenv(f"LLM_ROUTE_{task.upper()}", "").strip()
    chain = [p.strip().lower() for p in override.split(",") if p.strip()] if override else list(cfg["chain"])

    usable, skipped = [], []
    for provider in chain:
        if provider not in KNOWN_PROVIDERS:
            logger.warning("Task %s: unknown provider %r in route, ignoring", task, provider)
            skipped.append((provider, "unknown_provider"))
        elif cfg["contains_resume_data"] and provider in CLOUD_PROVIDERS and not cloud_resume_data_allowed():
            logger.warning("Task %s carries resume data: skipping cloud provider %s "
                           "(set LLM_ALLOW_CLOUD_RESUME_DATA=true to allow)", task, provider)
            skipped.append((provider, "pii_guard"))
        else:
            usable.append(provider)
    return usable, skipped
