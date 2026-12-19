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
    render_profile_summary,
    render_parsing_details,
    render_system_health,
    render_circular_progress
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
    """Render the main header with branding."""
    st.markdown("""
        <div style="text-align: center; padding: 20px 0;">
            <h1 style="font-size: 3.5rem; margin-bottom: 10px; color: #ffffff;">
                🎯 Resume Intelligence System
            </h1>
            <p style="color: #a78bfa; font-size: 1.2rem; font-weight: 500;">
                AI-Powered Job Matching & Career Intelligence
            </p>
            <p style="color: #9ca3af; font-size: 0.95rem;">
                Local embeddings + local LLM (Ollama) for resume analysis
            </p>
        </div>
    """, unsafe_allow_html=True)


def render_sidebar():
    """Render the sidebar with branding and controls."""
    # Logo Placeholder
    st.sidebar.markdown("""
        <div style="text-align: center; padding: 20px 0;">
            <div style="width: 100px; height: 100px; margin: 0 auto; 
                        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                        border-radius: 20px; display: flex; align-items: center; 
                        justify-content: center; font-size: 3rem; box-shadow: 0 8px 20px rgba(102, 126, 234, 0.4);">
                🎯
            </div>
            <h2 style="color: #ffffff; margin-top: 15px; font-size: 1.5rem;">
                Resume AI
            </h2>
            <p style="color: #a78bfa; font-size: 0.85rem;">
                v2.0 - Multi-Key Edition
            </p>
        </div>
    """, unsafe_allow_html=True)
    
    st.sidebar.markdown("---")
    
    # Settings
    st.sidebar.markdown("### ⚙️ Settings")
    
    num_matches = st.sidebar.slider(
        "Number of Matches",
        min_value=1,
        max_value=10,
        value=5,
        help="Maximum number of job matches to return"
    )
    
    min_similarity = st.sidebar.slider(
        "Minimum Similarity",
        min_value=0.0,
        max_value=1.0,
        value=0.3,
        step=0.05,
        help="Minimum similarity threshold (0-1)"
    )
    
    include_skill_gap = st.sidebar.checkbox(
        "Include Skill Gap Analysis",
        value=True,
        help="Analyze skill gaps for top matches"
    )
    
    # System Health
    render_system_health(api_keys_count=3)
    
    # About
    st.sidebar.markdown("---")
    st.sidebar.markdown("### ℹ️ About")
    st.sidebar.info("""
        This system uses advanced AI to:
        - Extract professional profiles from resumes
        - Match you with relevant job opportunities
        - Analyze skill gaps and provide recommendations
        
        **Features:**
        - Multi-key rotation (3x capacity)
        - Real-time skill gap analysis
        - 768-dim semantic embeddings
        - Glassmorphism UI design
    """)
    
    return num_matches, min_similarity, include_skill_gap


def render_system_analytics_tab():
    """Display latest offline retrieval evaluation metrics."""
    st.markdown("## System Analytics")
    st.markdown(
        "Synthetic-resume retrieval evaluation: **Hit Rate@1**, **Precision@3**, and **Recall@5** "
        "(ground truth = randomly sampled source job; synthetic ideal resume generated via the eval_generate LLM route)."
    )
    if st.button("Refresh metrics", key="refresh_eval_metrics"):
        st.rerun()

    data = api.get_evaluation_latest()
    if not data:
        st.info(
            "No evaluation file is available yet. Run the evaluation script from the "
            "repo (with Postgres running), then refresh this page."
        )
        st.code(
            "docker compose exec backend python scripts/evaluate_retrieval.py",
            language="bash",
        )
        return

    m = data.get("metrics") or {}
    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("Hit Rate@1", f"{m.get('hit_rate_at_1', 0):.4f}")
    with col2:
        st.metric("Precision@3", f"{m.get('precision_at_3', 0):.4f}")
    with col3:
        st.metric("Recall@5", f"{m.get('recall_at_5', 0):.4f}")

    st.caption(
        f"Generated: {data.get('generated_at', '—')} · "
        f"Queries: {data.get('num_queries', '—')} · "
        f"Corpus: {data.get('corpus_size', '—')} jobs"
    )

    rows = data.get("per_query") or []
    if rows:
        st.markdown("### Per-query summary")
        table_data = []
        for r in rows:
            table_data.append(
                {
                    "Source job ID": r.get("source_job_id", ""),
                    "Position": r.get("position", ""),
                    "Company": r.get("company", ""),
                    "Rank": r.get("rank", ""),
                    "H@1": f"{r.get('hit_rate_at_1', 0):.4f}",
                    "P@3": f"{r.get('precision_at_3', 0):.4f}",
                    "R@5": f"{r.get('recall_at_5', 0):.4f}",
                }
            )
        st.dataframe(table_data, use_container_width=True, hide_index=True)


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
        st.dataframe([{
            "Endpoint": e["endpoint"], "Mode": e["mode"], "Requests": e["requests"], "Errors": e["errors"],
            "Error rate": _pct(e["error_rate"]), "p50 ms": _ms(e["total_p50_ms"]), "p90 ms": _ms(e["total_p90_ms"]),
            "Budget ms": _ms(e["total_budget_ms"]),
            "Budget": "over" if e["total_over_budget"] else ("ok" if e["total_over_budget"] is False else "-"),
        } for e in endpoints], use_container_width=True, hide_index=True)
        st.markdown("### Stages")
        rows = []
        for e in endpoints:
            for name, s in e["stages"].items():
                rows.append({
                    "Endpoint": e["endpoint"], "Mode": e["mode"], "Stage": name, "n": s["n"],
                    "p50 ms": _ms(s["p50_ms"]), "p90 ms": _ms(s["p90_ms"]), "Budget ms": _ms(s["budget_ms"]),
                    "Budget": "over" if s["over_budget"] else ("ok" if s["over_budget"] is False else "-"),
                })
        st.dataframe(rows, use_container_width=True, hide_index=True)
    kinds = data.get("request_error_kinds") or {}
    if kinds:
        st.write("Request error kinds: " + ", ".join(f"{k}: {n}" for k, n in sorted(kinds.items())))

    st.markdown("### LLM calls")
    llm = data.get("llm") or []
    if not llm:
        st.info("No LLM calls in this window yet.")
    else:
        st.dataframe([{
            "Task": r["task"], "Provider": r["provider"], "Calls": r["calls"], "Errors": r["errors"],
            "Error kinds": ", ".join(f"{k}: {n}" for k, n in sorted(r["error_kinds"].items())) or "-",
            "p50 ms": _ms(r["p50_ms"]), "p90 ms": _ms(r["p90_ms"]),
            "Prompt tok": r["prompt_tokens"], "Completion tok": r["completion_tokens"],
            "Cache hit rate": _pct(r["cache_hit_rate"]), "Skipped (pii_guard)": r["skipped_pii_guard"],
            "Skipped (other)": r["skipped_other"],
            "Est. cost": "n/a (no price set)" if r["est_cost_usd"] is None else f"${r['est_cost_usd']:,.4f}",
        } for r in llm], use_container_width=True, hide_index=True)


def render_label_audit_tab():
    """Blind human audit of LLM relevance labels (roadmap 1.c). The LLM grade is never sent to the browser."""
    st.markdown("## Label audit")
    st.caption("Grade how well the job fits the candidate. 3 = strong fit (role family, seniority and core skills match; "
               "would plausibly apply), 2 = reasonable fit (same role family, minor gaps), 1 = weak (adjacent role or "
               "large gaps), 0 = not relevant. The LLM's grade is hidden until you submit.")
    item = api.get_audit_next()
    if item is None:
        st.error("Could not load audit items (is the backend up, and has judging finished?).")
        return
    total, done = item["total"], item["done"]
    st.progress(done / total if total else 0.0, text=f"{done} / {total} audited")
    pair = item.get("pair")
    if not pair:
        st.success("All sampled pairs are audited." if total else "No LLM labels yet.")
        stats = api.get_audit_agreement()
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
            st.text(pair["resume_text"])
    with col_b:
        st.markdown("### Job")
        st.write(f"**{job['title']}** at {job['company']}")
        st.write(f"Seniority: {job.get('seniority') or 'unknown'} | Workplace: {job.get('workplace_type') or 'unknown'} | "
                 f"Locations: {', '.join(job.get('locations') or []) or 'unspecified'}")
        st.write(job["description"])
    with st.form(key=f"audit_{pair['query_id']}_{pair['job_uid']}"):
        grade = st.radio("Your grade", [0, 1, 2, 3], horizontal=True, index=None)
        if st.form_submit_button("Submit", type="primary"):
            if grade is None:
                st.warning("Pick a grade first.")
            elif api.submit_audit_label(pair["query_id"], pair["job_uid"], int(grade)):
                st.rerun()
            else:
                st.error("Saving failed.")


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
    
    tab_resume, tab_analytics, tab_audit, tab_ops = st.tabs(
        ["Resume Intelligence", "System Analytics", "Label audit", "Ops"])

    with tab_resume:
        # Main content area - Upload section
        st.markdown("## 📄 Upload Your Resume")
        st.markdown("Upload your resume in PDF format to get AI-powered job recommendations and skill gap analysis.")
        
        uploaded_file = st.file_uploader(
            "Choose a PDF file",
            type=["pdf"],
            help="Upload your resume in PDF format (max 10MB)"
        )
        
        if uploaded_file is not None:
            # Display file info
            file_size = len(uploaded_file.getvalue()) / 1024  # KB
            st.success(f"✅ File uploaded: **{uploaded_file.name}** ({file_size:.1f} KB)")
            
            # Per-upload opt-in: unchecked by default, never remembered between uploads
            use_cloud = st.checkbox("Use cloud model (faster)", value=False, key="use_cloud_upload")
            st.caption(CLOUD_NOTICE)

            # Analyze button
            if st.button("🚀 Analyze Resume & Find Matches", type="primary", use_container_width=True):
                # Show loading state with status
                with st.status("🤖 AI is analyzing your resume...", expanded=True) as status:
                    st.write("📄 Extracting text from PDF...")
                    st.write("🧠 Creating professional profile with the " + ("cloud" if use_cloud else "local") + " LLM...")
                    st.write("🔄 Rotating through API keys for optimal performance...")
                    st.write("🎯 Generating 768-dimensional semantic embedding...")
                    st.write("🔍 Searching for matching job opportunities...")
                    
                    if include_skill_gap:
                        st.write("📊 Analyzing skill gaps with combined AI analysis...")
                    
                    # Make API call
                    result = api.match_resume(
                        pdf_file=uploaded_file,
                        limit=num_matches,
                        min_similarity=min_similarity,
                        include_skill_gap=include_skill_gap,
                        use_cloud=use_cloud
                    )
                    
                    if result:
                        status.update(label="✅ Analysis Complete!", state="complete", expanded=False)
                    else:
                        status.update(label="❌ Analysis Failed", state="error", expanded=False)
                        result = None
                
                # Display results
                if result:
                    profile = result.get('profile', {})
                    matches = result.get('matches', [])
                    processing_time = result.get('processing_time_ms', 0)
                    
                    # Show processing time
                    st.info(f"⚡ Processing completed in {processing_time / 1000:.2f} seconds")
                    
                    # Profile Summary
                    render_profile_summary(profile)
                    render_parsing_details(result)
                    
                    # Job Matches
                    if matches:
                        st.markdown(f"## 🎯 Top {len(matches)} Job Matches")
                        st.markdown(f"Found **{len(matches)}** matching opportunities based on your profile")
                        
                        # Show average similarity
                        avg_similarity = sum(m.get('similarity', 0) for m in matches) / len(matches)
                        
                        col1, col2, col3 = st.columns(3)
                        
                        with col1:
                            st.metric("Total Matches", len(matches))
                        
                        with col2:
                            st.metric("Average Match", f"{int(avg_similarity * 100)}%")
                        
                        with col3:
                            best_match = max(matches, key=lambda x: x.get('similarity', 0))
                            st.metric("Best Match", f"{int(best_match.get('similarity', 0) * 100)}%")
                        
                        # Render each job card
                        for idx, job in enumerate(matches):
                            render_job_card(job, idx)
                    else:
                        st.warning("No matching jobs found. Try lowering the minimum similarity threshold.")

    with tab_analytics:
        render_system_analytics_tab()

    with tab_audit:
        render_label_audit_tab()

    with tab_ops:
        render_ops_tab()


if __name__ == "__main__":
    main()
