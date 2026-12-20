"""
Resume Intelligence System - Premium Streamlit Frontend

A beautiful, high-end interface for AI-powered resume matching and skill gap analysis.
"""
import streamlit as st
import sys
import os

# Add components to path
sys.path.insert(0, os.path.dirname(__file__))

from components.ui_components import (
    render_job_card,
    render_feedback_controls,
    render_profile_summary,
    render_parsing_details,
    render_system_health,
    FEEDBACK_REASONS,
)
from utils.styles import CUSTOM_CSS
from utils.api_client import BackendAPI

CLOUD_NOTICE = ("Speeds up the skill-gap step only; profile extraction stays on the local model. "
                "Your skills list and summary are sent to Google (Gemini) with name, email, phone and links removed; "
                "the summary may still mention employers, schools or projects. "
                "That data is subject to the provider's terms.")


# Page Configuration
st.set_page_config(
    page_title="Resume Intelligence System",
    page_icon="🎯",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Apply Custom CSS
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

# Initialize API Client
api = BackendAPI()


def render_header():
    """Main header with branding."""
    st.markdown(
        '<div class="app-header">'
        '<h1>🎯 Resume Intelligence</h1>'
        '<p class="app-tagline">Match your resume to real job postings and see the skill gap for each one</p>'
        '<p class="app-sub">Runs locally: bge embeddings + Ollama. Cloud (Gemini) only if you opt in for an upload.</p>'
        '</div>', unsafe_allow_html=True)


def render_sidebar():
    """Sidebar: branding, search settings, system status."""
    st.sidebar.markdown(
        '<div class="brand"><div class="brand-logo">🎯</div><div class="brand-name">Resume Intelligence</div>'
        '<div class="brand-sub">Semantic job matcher</div></div>', unsafe_allow_html=True)
    st.sidebar.markdown("### Search settings")
    num_matches = st.sidebar.slider("Number of matches", min_value=1, max_value=10, value=5,
                                    help="How many job matches to show")
    min_similarity = st.sidebar.slider(
        "Minimum similarity", min_value=0.0, max_value=1.0, value=0.3, step=0.05,
        help="Hide postings whose cosine similarity to your resume is below this value")
    include_skill_gap = st.sidebar.checkbox(
        "Skill gap for the top matches", value=True,
        help="Compare your skills with the top 3 postings (adds ~1 min with the local model)")
    st.sidebar.markdown("---")
    render_system_health(api.get_health())
    st.sidebar.markdown("---")
    st.sidebar.caption("Your resume is parsed locally. Contact details are removed before any LLM call, and you "
                       "can delete the stored copy from the results page.")
    return num_matches, min_similarity, include_skill_gap


def _f(v, digits=3):
    return "-" if v is None else f"{v:.{digits}f}"


EXPERIMENT_NAMES = {
    "diversity_cap": "Per-company cap (2 per company)",
    "hybrid_rrf": "Hybrid dense + keyword (RRF)",
    "rerank_ce": "Cross-encoder reranker",
    "sections_max": "Section-wise query (max)",
    "sections_top2": "Section-wise query (top-2)",
    "sections_weighted": "Section-wise query (weighted)",
    "seniority_adjust": "Seniority adjustment",
}


def render_system_analytics_tab():
    """Committed offline eval results (eval_v1). Read-only; numbers come from backend/data/eval/v1/results."""
    st.markdown("## Evaluation")
    st.caption("Offline evaluation on the frozen eval_v1 snapshot: 60 synthetic resumes, relevance graded 0-3 by an LLM judge "
               "and audited by a human. Scores are for comparing systems on the same labels, not absolute quality.")
    data = api.get_evaluation_summary()
    if not data:
        st.error("Could not load evaluation results from the backend.")
        return
    exps = data.get("experiments") or []
    product = next((e for e in exps if e["in_product"]), None)
    if product:
        m = product["metrics"]
        st.markdown("### What the app runs: dense search + per-company cap")
        c = st.columns(4)
        c[0].metric("nDCG@10", _f(m.get("ndcg@10", {}).get("system")))
        c[1].metric("Precision@10", _f(m.get("precision@10", {}).get("system")))
        c[2].metric("MRR@10", _f(m.get("mrr@10", {}).get("system")))
        share = m.get("max_company_share@10", {})
        c[3].metric("Top company share @10", _f(share.get("system")),
                    delta=None if share.get("delta") is None else f"{share['delta']:+.3f} vs no cap", delta_color="inverse")
        st.caption(f"{product['n_queries']} fully judged queries; paired bootstrap, 1000 resamples. Source: {product['file']}")
    st.markdown("### Retrieval experiments")
    rows = []
    for e in exps:
        n = e["metrics"].get("ndcg@10", {})
        ci = n.get("delta_ci95") or [None, None]
        rows.append({
            "Experiment": EXPERIMENT_NAMES.get(e["system"], e["system"]), "Compared with": e["baseline"],
            "nDCG@10": _f(n.get("system")), "Δ nDCG@10": "-" if n.get("delta") is None else f"{n['delta']:+.3f}",
            "95% CI of Δ": "-" if ci[0] is None else f"[{ci[0]:+.3f}, {ci[1]:+.3f}]",
            "In the app": "✅ yes" if e["in_product"] else "no",
        })
    _table(rows)
    gen = data.get("generation") or []
    if gen:
        st.markdown("### Skill-gap generation (20 synthetic resumes x 3 jobs, 8 injection cases)")
        _table([{
            "System (prompt@model)": g["system"], "Schema valid": _f(g["schema_valid_rate"], 2),
            "Hallucinated skills (raw)": _f(g["hallucinated_skill_rate_raw"]),
            "Citation validity": _f(g["raw_citation_validity"]),
            "Injections followed": "-" if g["injection_n"] is None else f"{g['injection_success']}/{g['injection_n']}",
            "Median latency": "-" if g["latency_ms_median"] is None else f"{g['latency_ms_median'] / 1000:.1f} s",
        } for g in gen])
        st.caption("The app uses prompt v1: on Ollama by default, on Gemini when you tick the cloud box for an upload.")
    h = data.get("rubric_holdout") or {}
    comp = h.get("comparison") or {}
    if comp:
        st.markdown("### Label quality (LLM judge vs human, 50-pair blind holdout)")
        _table([{"Rubric": k, "QWK": _f(v.get("weighted_kappa_quadratic")), "Exact": _f(v.get("exact")),
                       "Within ±1": _f(v.get("within_1"))} for k, v in comp.items() if k in ("v1", "v2")])
        rule = comp.get("adopt_rule") or {}
        if rule:
            st.caption("Pre-registered rule: adopt the stricter rubric v2 only if QWK improves by at least 0.05. Outcome: "
                       + ("adopt v2" if rule.get("adopt_v2") else "keep v1") + ".")


def _table(rows):
    """Dataframe tall enough to show every row (no inner scrollbar)."""
    st.dataframe(rows, use_container_width=True, hide_index=True, height=38 + 35 * max(len(rows), 1))


def _ms(v):
    return "-" if v is None else f"{v:,.0f}"


def _pct(v):
    return "-" if v is None else f"{v * 100:.1f}%"


def render_ops_tab():
    """Request and LLM-call aggregates: numbers only, never resume or job text."""
    st.markdown("## Ops")
    st.caption("Per-request traces and LLM calls from Postgres (numbers and names only). Stages flagged 'over' have "
               "p90 above the budget in config/latency_budget.json (budgets apply to POST /api/resume/match).")
    days = st.selectbox("Window", [1, 7, 30], index=1, format_func=lambda d: f"last {d} day(s)", key="ops_days")
    if st.button("Refresh", key="refresh_ops"):
        st.rerun()
    data = api.get_ops_summary(days)
    if not data:
        st.error("Could not load the ops summary (is the backend up and migration 006 applied?).")
        return

    cost = data.get("cost") or {}
    c1, c2, c3 = st.columns(3)
    c1.metric("Prompt tokens", f"{cost.get('prompt_tokens', 0):,}")
    c2.metric("Completion tokens", f"{cost.get('completion_tokens', 0):,}")
    est = cost.get("est_cost_usd")
    c3.metric("Est. cost (USD)", "n/a (no price set)" if est is None else f"${est:,.4f}")
    if est is None:
        st.caption("Prices are not set for some provider/model (config/llm_pricing.json); token counts are exact. "
                   "Free tier = $0 actual.")

    st.markdown("### Requests")
    endpoints = data.get("endpoints") or []
    if not endpoints:
        st.info("No traced requests in this window yet.")
    else:
        _table([{
            "Endpoint": e["endpoint"], "Mode": e["mode"], "Requests": e["requests"], "Errors": e["errors"],
            "Error rate": _pct(e["error_rate"]), "p50 ms": _ms(e["total_p50_ms"]), "p90 ms": _ms(e["total_p90_ms"]),
            "Budget ms": _ms(e["total_budget_ms"]),
            "Budget": "over" if e["total_over_budget"] else ("ok" if e["total_over_budget"] is False else "-"),
        } for e in endpoints])
        st.markdown("### Stages")
        rows = []
        for e in endpoints:
            for name, s in e["stages"].items():
                rows.append({
                    "Endpoint": e["endpoint"], "Mode": e["mode"], "Stage": name, "n": s["n"],
                    "p50 ms": _ms(s["p50_ms"]), "p90 ms": _ms(s["p90_ms"]), "Budget ms": _ms(s["budget_ms"]),
                    "Budget": "over" if s["over_budget"] else ("ok" if s["over_budget"] is False else "-"),
                })
        _table(rows)
        st.caption("Percentiles include cold-start requests (first call after the model loads), so a stage can read "
                   "'over' right after a restart; budgets were set from warm runs.")
    kinds = data.get("request_error_kinds") or {}
    if kinds:
        st.write("Request error kinds: " + ", ".join(f"{k}: {n}" for k, n in sorted(kinds.items())))

    st.markdown("### LLM calls")
    llm = sorted(data.get("llm") or [], key=lambda r: (r["task"].startswith("eval_"), r["task"], r["provider"]))
    if not llm:
        st.info("No LLM calls in this window yet.")
    else:
        _table([{
            "Task": r["task"] + (" (eval only)" if r["task"].startswith("eval_") else ""), "Provider": r["provider"], "Calls": r["calls"], "Errors": r["errors"],
            "Error kinds": ", ".join(f"{k}: {n}" for k, n in sorted(r["error_kinds"].items())) or "-",
            "p50 ms": _ms(r["p50_ms"]), "p90 ms": _ms(r["p90_ms"]),
            "Prompt tok": r["prompt_tokens"], "Completion tok": r["completion_tokens"],
            "Cache hit rate": _pct(r["cache_hit_rate"]), "Skipped (pii_guard)": r["skipped_pii_guard"],
            "Skipped (other)": r["skipped_other"],
            "Est. cost": "n/a (no price set)" if r["est_cost_usd"] is None else f"${r['est_cost_usd']:,.4f}",
        } for r in llm])


RUBRIC_V2_TEXT = (
    "**Rubric (strict; when unsure, pick the lower grade).** "
    "**3** = strong fit: give 3 only when the role family, the seniority AND the core required skills all match; if any one is "
    "doubtful, the grade is at most 2. **2** = reasonable fit: same role family, but seniority off by one level or some core skills "
    "missing or unclear. **1** = weak fit: adjacent role family, seniority far off, or most core skills missing. "
    "**0** = not relevant: different role family.")


def render_label_audit_tab(queue: str = "sample"):
    """Human grading of LLM relevance labels. queue='sample' is the blind stratified audit (roadmap 1.c); queue='priority' is the
    review queue (LLM grade 3 first, then the product top-10, then grade 2). The LLM grade is never sent to the browser.
    Personas are synthetic; real-resume feedback is never shown here."""
    review = queue == "priority"
    holdout = queue == "holdout"
    st.markdown("## Label review" if review else "## Label audit")
    if review:
        st.caption("Review queue for LLM-written labels (synthetic personas): pairs the LLM graded 3 first, then the current "
                   "product top-10, then grade 2. Your grade is stored as a human label and only affects metrics when you run "
                   "`run_eval.py --labels human_over_llm`. The LLM's grade is hidden.")
        st.markdown(RUBRIC_V2_TEXT)
    else:  # blind audit and holdout check share the same instructions on purpose (no rubric v2 wording in the holdout)
        st.caption("Grade how well the job fits the candidate. 3 = strong fit (role family, seniority and core skills match; "
                   "would plausibly apply), 2 = reasonable fit (same role family, minor gaps), 1 = weak (adjacent role or "
                   "large gaps), 0 = not relevant. The LLM's grade is hidden until you submit.")
    item = api.get_audit_next(queue=queue)
    if item is None:
        st.error("Could not load audit items (is the backend up, and has judging finished?).")
        return
    total, done = item["total"], item["done"]
    st.progress(done / total if total else 0.0, text=f"{done} / {total} " + ("reviewed" if review else "audited"))
    pair = item.get("pair")
    if not pair:
        st.success("All sampled pairs are audited." if total else "No LLM labels yet.")
        stats = None if holdout else api.get_audit_agreement()  # holdout statistics come from eval_holdout.py, not the UI
        if stats and stats.get("n"):
            st.write({k: stats[k] for k in ("n", "exact", "within_1", "weighted_kappa_quadratic")})
        return
    p, job = pair["persona"], pair["job"]
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("### Candidate (synthetic)")
        st.write(f"**{p['target_title']}**, {p['seniority']}, ~{p['years_experience']} yrs, {p['location']} "
                 f"({p['workplace_preference']})")
        st.write("Skills: " + ", ".join(p["skills"]))
        with st.expander("Full resume"):
            with st.container(height=420):
                st.text(pair["resume_text"])
    with col_b:
        st.markdown("### Job")
        st.write(f"**{job['title']}** at {job['company']}")
        st.write(f"Seniority: {job.get('seniority') or 'unknown'} | Workplace: {job.get('workplace_type') or 'unknown'} | "
                 f"Locations: {', '.join(job.get('locations') or []) or 'unspecified'}")
        with st.container(height=480):
            st.write(job["description"])
    with st.form(key=f"audit_{queue}_{pair['query_id']}_{pair['job_uid']}"):
        grade = st.radio("Your grade", [0, 1, 2, 3], horizontal=True, index=None,
                         key=f"grade_{queue}_{pair['query_id']}_{pair['job_uid']}")
        if st.form_submit_button("Submit", type="primary"):
            if grade is None:
                st.warning("Pick a grade first.")
            elif api.submit_audit_label(pair["query_id"], pair["job_uid"], int(grade), queue=queue):
                st.rerun()
            else:
                st.error("Saving failed.")


def render_match_results(result):
    """Render a stored match result (kept in session state so feedback clicks do not lose it)."""
    profile = result.get('profile', {})
    matches = result.get('matches', [])
    processing_time = result.get('processing_time_ms', 0)
    
    st.caption(f"Processed in {processing_time / 1000:.1f} s")
    left, right = st.columns([2, 3], gap="large")
    with left:
        render_profile_summary(profile)
        render_parsing_details(result)
        if result.get('resume_id'):
            if st.button("🗑️ Delete my resume from this app", key=f"del_{result['resume_id']}",
                         help="Removes the stored text, parsed profile, traces and your feedback for this resume"):
                if api.delete_resume(result['resume_id']):
                    st.session_state.pop('match_result', None)
                    st.session_state['resume_deleted'] = True
                    st.rerun()
                else:
                    st.error("Could not delete the resume.")
    with right:
        if matches:
            companies = len({m.get('company') for m in matches})
            st.markdown(f"## 🎯 Top {len(matches)} matches")
            st.caption(f"From {companies} {'company' if companies == 1 else 'companies'} (at most 2 per company). "
                       "Similarity is the cosine similarity between your resume and the posting.")
            resume_id, request_id = result.get('resume_id'), result.get('request_id')
            for idx, job in enumerate(matches):
                slot = render_job_card(job, idx)
                if resume_id:
                    with slot:
                        render_feedback_controls(api, job, resume_id, request_id)
        else:
            st.warning("No matching jobs found. Try lowering the minimum similarity in the sidebar.")


def render_feedback_tab():
    """Review pending match feedback (accept / reject) and see aggregated reasons. Real-user feedback never enters eval data."""
    st.markdown("## Feedback review")
    st.caption("Feedback from real resumes decides what to fix next; it is never copied into the eval set (which uses "
               "synthetic personas only). Notes are shown redacted. Accepted feedback is counted in the accepted-only view.")
    days = st.selectbox("Window", [7, 30, 90], index=1, format_func=lambda d: f"last {d} day(s)", key="fb_days")
    if st.button("Refresh", key="refresh_feedback"):
        st.rerun()
    data = api.get_feedback_summary(days)
    if not data:
        st.error("Could not load the feedback summary (is the backend up and migration 007 applied?).")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Votes", data["total"])
    c2.metric("Thumbs down", data["down"])
    c3.metric("Thumbs-down rate", _pct(data["down_rate"]))
    for title, view in (("All feedback", data), ("Accepted only", data.get("accepted") or {})):
        st.markdown(f"### {title}")
        if not view.get("total"):
            st.info("No feedback in this window yet.")
            continue
        left, right = st.columns(2)
        with left:
            st.write("Reasons (thumbs down)")
            st.dataframe([{"Reason": FEEDBACK_REASONS.get(k, k) if k != "unspecified" else "(none given)", "Count": n}
                          for k, n in view["reasons"].items()], use_container_width=True, hide_index=True)
        with right:
            st.write("Thumbs-down rate by rank")
            st.dataframe([{"Rank": r["rank"], "Votes": r["n"], "Down": r["down"], "Down rate": _pct(r["down_rate"])}
                          for r in view["by_rank"]], use_container_width=True, hide_index=True)

    st.markdown("### Pending review")
    queue = api.get_feedback_queue()
    if queue is None:
        st.error("Could not load the review queue.")
        return
    items = queue.get("items") or []
    if not items:
        st.success("Nothing pending.")
        return
    for it in items:
        with st.container(border=True):
            sim = "-" if it.get("similarity") is None else f"{it['similarity']:.2f}"
            st.write(f"**{it.get('title') or it['job_uid']}** at {it.get('company') or '?'}"
                     f" | rank {it.get('rank') or '-'} | similarity {sim}")
            st.write(("\U0001F44D" if it["rating"] == 1 else "\U0001F44E")
                     + (f" {FEEDBACK_REASONS.get(it['reason'], it['reason'])}" if it.get("reason") else ""))
            if it.get("note"):
                st.caption(f"Note (redacted): {it['note']}")
            a, r, _ = st.columns([1, 1, 6])
            if a.button("Accept", key=f"acc_{it['id']}"):
                if api.review_feedback(it["id"], "accept"):
                    st.rerun()
            if r.button("Reject", key=f"rej_{it['id']}"):
                if api.review_feedback(it["id"], "reject"):
                    st.rerun()


def main():
    """Main application logic."""
    # Render header
    render_header()
    
    # Render sidebar and get settings
    num_matches, min_similarity, include_skill_gap = render_sidebar()
    
    # Check backend health
    if not api.health_check():
        st.error("""
            ❌ **Backend is not responding!**
            
            Please ensure the backend service is running:
            ```bash
            docker-compose up backend
            ```
        """)
        return
    
    tab_resume, tab_analytics, tab_ops, tab_feedback, tab_audit, tab_review = st.tabs(
        ["🔎 Find jobs", "📊 Evaluation", "⚙️ Ops", "💬 Feedback review", "🏷️ Label audit", "🏷️ Label review"])

    with tab_resume:
        # Main content area - Upload section
        st.markdown("## 📄 Upload your resume")
        uploaded_file = st.file_uploader("PDF, up to 10 MB", type=["pdf"], key="resume_upload",
                                         help="Only the first 3 pages are read")

        # A new file clears the previous result (and the cloud opt-in is never carried over)
        file_sig = None if uploaded_file is None else (uploaded_file.name, uploaded_file.size)
        if st.session_state.get('match_file') != file_sig:
            st.session_state.pop('match_result', None)
            st.session_state['match_file'] = file_sig

        if uploaded_file is not None:
            # Per-upload opt-in: unchecked by default, never remembered between uploads
            use_cloud = st.checkbox("Use cloud model for the skill gap (faster)", value=False,
                                    key=f"use_cloud_{file_sig}")
            st.caption(CLOUD_NOTICE)

            if st.button("🚀 Find matching jobs", type="primary", use_container_width=True):
                eta = "about 1 minute" if (use_cloud or not include_skill_gap) else "1-2 minutes"
                with st.status(f"Analyzing your resume, this takes {eta} on this machine...", expanded=True) as status:
                    st.write("Reading the PDF, parsing sections and building your profile with the local LLM")
                    st.write("Embedding the resume and searching the job index")
                    if include_skill_gap:
                        st.write("Comparing skills with the top matches ("
                                 + ("Gemini, cloud" if use_cloud else "Ollama, local") + ")")

                    result = api.match_resume(
                        pdf_file=uploaded_file,
                        limit=num_matches,
                        min_similarity=min_similarity,
                        include_skill_gap=include_skill_gap,
                        use_cloud=use_cloud
                    )
                    
                    if result:
                        status.update(label="✅ Done", state="complete", expanded=False)
                    else:
                        status.update(label="❌ Analysis failed", state="error", expanded=True)
                        result = None
                
                # Display results (stored in session state so a feedback click does not lose them)
                if result:
                    st.session_state['match_result'] = result
                else:
                    st.session_state.pop('match_result', None)

            if st.session_state.pop('resume_deleted', False):
                st.success("Your resume and its feedback were deleted from the app.")
            if st.session_state.get('match_result'):
                render_match_results(st.session_state['match_result'])

    with tab_analytics:
        render_system_analytics_tab()

    with tab_audit:
        mode = st.radio("Which set", ["Blind audit (original)", "Holdout check (50)"], horizontal=True, key="audit_mode")
        render_label_audit_tab(queue="holdout" if mode.startswith("Holdout") else "sample")

    with tab_ops:
        render_ops_tab()

    with tab_feedback:
        render_feedback_tab()

    with tab_review:
        render_label_audit_tab(queue="priority")


if __name__ == "__main__":
    main()
