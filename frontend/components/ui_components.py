"""
Reusable UI components for the frontend.
"""
import html

import streamlit as st


def render_similarity_badge(similarity: float) -> str:
    """Badge with the raw cosine similarity. It ranks postings against each other; it is not a probability of fit."""
    if similarity >= 0.7:
        badge_class = "similarity-high"
    elif similarity >= 0.5:
        badge_class = "similarity-medium"
    else:
        badge_class = "similarity-low"
    return (f'<div class="similarity-badge {badge_class}" title="Cosine similarity between your resume and this '
            f'posting (0-1). Use it to compare matches, not as a probability.">Similarity {similarity:.2f}</div>')


def render_circular_progress(value: float, label: str = "Match Score") -> None:
    """
    Render a circular progress indicator with color coding.
    
    Args:
        value: Progress value (0-1)
        label: Label for the progress
    """
    percentage = int(value * 100)
    
    # Determine color
    if value >= 0.7:
        color = "#10b981"  # Green
    elif value >= 0.5:
        color = "#f59e0b"  # Yellow
    else:
        color = "#ef4444"  # Red
    
    html = f"""
    <div style="text-align: center; margin: 20px 0;">
        <div style="position: relative; width: 150px; height: 150px; margin: 0 auto;">
            <svg width="150" height="150" style="transform: rotate(-90deg);">
                <circle cx="75" cy="75" r="65" fill="none" stroke="rgba(255,255,255,0.1)" stroke-width="10"/>
                <circle cx="75" cy="75" r="65" fill="none" stroke="{color}" stroke-width="10" 
                        stroke-dasharray="{408 * value} 408" stroke-linecap="round"
                        style="transition: stroke-dasharray 1s ease;"/>
            </svg>
            <div style="position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); 
                        font-size: 2rem; font-weight: 700; color: {color};">
                {percentage}%
            </div>
        </div>
        <div style="color: #ffffff; font-size: 1rem; margin-top: 10px; font-weight: 500;">
            {label}
        </div>
    </div>
    """
    
    st.markdown(html, unsafe_allow_html=True)


def render_skill_tags(skills: list, tag_type: str = "default") -> str:
    """HTML for a row of skill tags (default, missing or matching style). Skill names are escaped."""
    if not skills:
        return ""
    tag_class = {
        "default": "skill-tag",
        "missing": "skill-tag skill-tag-missing",
        "matching": "skill-tag skill-tag-matching"
    }.get(tag_type, "skill-tag")
    tags_html = "".join(f'<span class="{tag_class}">{_esc(skill)}</span>' for skill in skills)
    return f'<div class="skill-row">{tags_html}</div>'


def _esc(text) -> str:
    return html.escape(str(text or ''), quote=True)


def _why(label: str, quotes: list) -> str:
    """<details> block (Streamlit has no nested expanders): the skill plus the verbatim quotes behind it."""
    body = ''.join(f'<div style="color:#9ca3af;margin:4px 0;"><b>{_esc(src)}:</b> &ldquo;{_esc(q)}&rdquo;</div>'
                   for src, q in quotes)
    return (f'<details style="margin:6px 0;"><summary style="cursor:pointer;color:#e5e7eb;">{_esc(label)}'
            f' <span style="color:#a78bfa;">why?</span></summary>{body}</details>')


def _cites(citations: list) -> str:
    return ' | '.join(f"{c['source']}: \u201c{c['quote']}\u201d" for c in citations)


def _render_cited_gap(skill_gap: dict) -> None:
    """Cited skill gap (prompt v2): every item shows the exact words it rests on."""
    summary = skill_gap.get('fit_summary')
    if summary:
        st.markdown(f"**{summary['sentence']}**")
        st.caption(_cites(summary['citations']))
    st.markdown("### ✅ Your Strengths")
    matching = skill_gap.get('matching_details', [])
    if matching:
        st.markdown(''.join(_why(m['skill'], [('resume', m['resume_quote']), ('job', m['job_quote'])]) for m in matching),
                    unsafe_allow_html=True)
    else:
        st.info("No verified skill matches")
    st.markdown("### 📚 Skills to Learn")
    missing = skill_gap.get('missing_details', [])
    if missing:
        st.markdown(''.join(_why(m['skill'], [('job', m['job_quote'])]) for m in missing), unsafe_allow_html=True)
    else:
        st.success("No verified missing skills")
    explanation = skill_gap.get('explanation', [])
    if explanation:
        st.markdown("### 💬 Explanation")
        for e in explanation:
            st.markdown(f"- {e['sentence']}")
            st.caption(_cites(e['citations']))
    st.caption("Every quote was checked to appear word for word in your resume or the job posting.")


def _posted(iso) -> str:
    if not iso:
        return ""
    try:
        from datetime import datetime, timezone
        days = (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days
        posted = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if days <= 0:
            return "posted today"
        if days < 60:
            return f"posted {days} day{'s' if days != 1 else ''} ago"
        return f"posted {posted:%b %Y}"
    except ValueError:
        return ""


def render_job_card(job: dict, index: int):
    """One match: header (title, company, location, workplace, age, similarity), skills, skill gap, link.
    Everything for a match sits in one bordered container; HTML is built in one block so no tags leak."""
    similarity = job.get('similarity', 0)
    skill_gap = job.get('skill_gap')
    meta = [f"📍 {_esc(job.get('location') or 'Location not specified')}"]
    if job.get('workplace_type') and job['workplace_type'] != 'unknown':
        meta.append(f"🏢 {_esc(job['workplace_type'].replace('_', ' ').title())}")
    if _posted(job.get('posted_at')):
        meta.append(f"🕒 {_posted(job.get('posted_at'))}")
    header = (
        '<div class="job-header">'
        '<div class="job-header-text">'
        f'<div class="job-title">#{index + 1} {_esc(job.get("position") or "Unknown position")}</div>'
        f'<div class="job-company">{_esc(job.get("company") or "Unknown company")}</div>'
        f'<div class="job-meta">{" &nbsp;·&nbsp; ".join(meta)}</div>'
        '</div>'
        f'{render_similarity_badge(similarity)}'
        '</div>'
    )
    with st.container(border=True):
        st.markdown(header, unsafe_allow_html=True)
        if job.get('summary'):
            st.caption(job['summary'])
        if job.get('skills'):
            st.markdown('<div class="section-label">Skills in this posting</div>' + render_skill_tags(job['skills'][:12]),
                        unsafe_allow_html=True)
        if skill_gap:
            with st.expander("🎯 Skill gap for this job", expanded=False):
                if skill_gap.get('matching_details') or skill_gap.get('missing_details') or skill_gap.get('explanation'):
                    _render_cited_gap(skill_gap)
                else:
                    col1, col2 = st.columns(2)
                    with col1:
                        st.markdown("**✅ You already have**")
                        matching = skill_gap.get('matching_skills', [])
                        if matching:
                            st.markdown(render_skill_tags(matching[:8], "matching"), unsafe_allow_html=True)
                        else:
                            st.caption("No direct skill matches found")
                    with col2:
                        st.markdown("**📚 Worth learning**")
                        missing = skill_gap.get('missing_skills', [])
                        if missing:
                            st.markdown(render_skill_tags(missing, "missing"), unsafe_allow_html=True)
                        else:
                            st.caption("No missing skills found")
                    recommendations = skill_gap.get('recommendations', [])
                    if recommendations:
                        st.markdown("**💡 Recommendations**")
                        for rec in recommendations:
                            st.markdown(f"- {rec}")
        if job.get('url'):
            st.link_button("View job posting ↗", job['url'])
        slot = st.container()
    return slot


FEEDBACK_REASONS = {
    "wrong_role": "Wrong role",
    "wrong_seniority": "Wrong seniority",
    "wrong_location": "Wrong location",
    "missing_key_skills": "Missing key skills",
    "company_repeat": "Too many from the same company",
    "posting_stale": "Posting looks stale",
    "other": "Other",
}


def render_feedback_controls(api, job: dict, resume_id: str, request_id=None) -> None:
    """Thumbs up / down for one match card. One submit per click; the vote can be changed (the backend upserts)."""
    job_uid = job["id"]
    key = f"fb_{resume_id}_{job_uid}"
    votes = st.session_state.setdefault("feedback_votes", {})
    vote = votes.get(key)
    c_label, c_up, c_down, c_msg = st.columns([3, 1, 1, 5], gap="small")
    c_label.caption("Good match?")
    if c_up.button("👍", key=f"{key}_up", help="Good match", type="primary" if vote == 1 else "secondary"):
        if api.submit_feedback(resume_id, job_uid, 1, request_id=request_id):
            votes[key] = 1
            st.session_state[f"{key}_open"] = False
            st.rerun()
        else:
            c_msg.error("Could not save feedback.")
    if c_down.button("👎", key=f"{key}_down", help="Not a good match", type="primary" if vote == -1 else "secondary"):
        st.session_state[f"{key}_open"] = True
    if vote is not None and not st.session_state.get(f"{key}_open"):
        c_msg.caption("Thanks, saved. Click the other button to change your vote.")
    if st.session_state.get(f"{key}_open"):
        with st.form(key=f"{key}_form"):
            reason = st.selectbox("What's wrong with it?", [None] + list(FEEDBACK_REASONS), key=f"{key}_reason",
                                  format_func=lambda r: "Choose a reason (optional)" if r is None else FEEDBACK_REASONS[r])
            note = st.text_input("Optional note", max_chars=280, key=f"{key}_note",
                                 placeholder="Please don't include personal details")
            send, cancel, _ = st.columns([1, 1, 3])
            if send.form_submit_button("Send", type="primary"):
                if api.submit_feedback(resume_id, job_uid, -1, reason=reason, note=note, request_id=request_id):
                    votes[key] = -1
                    st.session_state[f"{key}_open"] = False
                    st.rerun()
                else:
                    st.error("Could not save feedback.")
            if cancel.form_submit_button("Cancel"):
                st.session_state[f"{key}_open"] = False
                st.rerun()


def render_profile_summary(profile: dict) -> None:
    """Profile overview: experience, skill count, education, summary, all skills, key strengths."""
    st.markdown("## 👤 Your profile")
    skills = profile.get('skills', [])
    years = profile.get('experience_years') or 0
    col1, col2 = st.columns(2)
    col1.metric("Experience", f"{years:g} years" if years else "Not detected")
    col2.metric("Skills found", len(skills))
    if profile.get('education'):
        st.markdown(f'<div class="section-label">Education</div><div class="profile-education">{_esc(profile["education"])}</div>',
                    unsafe_allow_html=True)
    if profile.get('summary'):
        st.markdown('<div class="section-label">Summary</div>', unsafe_allow_html=True)
        st.write(profile['summary'])
    if skills:
        st.markdown(f'<div class="section-label">Skills ({len(skills)})</div>' + render_skill_tags(skills, "matching"),
                    unsafe_allow_html=True)
    if profile.get('key_strengths'):
        st.markdown('<div class="section-label">Key strengths</div>', unsafe_allow_html=True)
        for strength in profile['key_strengths']:
            st.markdown(f"- {strength}")


def render_system_health(health: dict = None) -> None:
    """Sidebar status from GET /health (booleans only) plus which models are used."""
    st.sidebar.markdown("### System status")
    h = health or {}

    def row(label, ok, ok_text="Online", bad_text="Offline"):
        color, text = ("#10b981", ok_text) if ok else ("#ef4444", bad_text)
        st.sidebar.markdown(
            f'<div class="metric-card status-row"><span>{label}</span>'
            f'<span style="color:{color};font-weight:600;">● {text}</span></div>', unsafe_allow_html=True)

    row("Backend API", h.get("status") == "ok", bad_text="Degraded" if h else "Offline")
    row("Database", h.get("db"))
    row("Local LLM", h.get("llm_skill_gap_configured"), ok_text="Configured", bad_text="Not configured")
    st.sidebar.markdown(
        '<div class="metric-card"><div class="muted">Models</div>'
        '<div class="model-line">Resume profile: <b>Ollama llama3.1:8b</b> (local)</div>'
        '<div class="model-line">Skill gap: <b>Ollama</b> (local), or <b>Gemini</b> if you opt in per upload</div>'
        '<div class="model-line">Embeddings: <b>bge-base-en-v1.5</b> (local)</div></div>', unsafe_allow_html=True)


def render_parsing_details(result: dict) -> None:
    """Expander with how the resume was parsed and how much of it the embedding model saw."""
    stats = result.get('parse_stats') or {}
    if not stats:
        return
    with st.expander("Parsing details"):
        st.write(f"**Sections detected:** {', '.join(stats.get('sections_detected', [])) or 'none'}")
        st.write(f"**Skills:** {stats.get('skill_count', 0)} (source: {stats.get('skills_source', 'n/a')})")
        st.write(f"**Profile source:** {stats.get('profile_source', 'n/a')}"
                 f" (parser v{stats.get('parser_version', 'n/a')})")
        g = stats.get('grounding') or {}
        if g:
            st.write(f"**LLM skills kept:** {g.get('llm_skills_kept', 0)}/{g.get('llm_skills_total', 0)}"
                     f", {g.get('llm_skills_dropped', 0)} dropped as not found in resume")
            st.write(f"**Experience/projects kept:** {g.get('entries_kept', 0)}/{g.get('entries_total', 0)}"
                     f" ({stats.get('experience_entries', 0)} jobs, {stats.get('projects', 0)} projects); "
                     f"bullets kept {g.get('bullets_kept', 0)}/{g.get('bullets_total', 0)}")
        gg = stats.get('gap_grounding') or {}
        if gg:
            st.write(f"**Skill-gap skills kept:** missing {gg.get('missing_kept', 0)}/{gg.get('missing_total', 0)}"
                     f", matching {gg.get('matching_kept', 0)}/{gg.get('matching_total', 0)}")
        gc = stats.get('gap_citations') or {}
        if gc:
            st.write(f"**Skill-gap citations valid:** {gc.get('citations_valid', 0)}/{gc.get('citations_total', 0)}"
                     f"; claims kept {gc.get('claims_kept', 0)}/{gc.get('claims_total', 0)}")
        r = {k: v for k, v in (stats.get('redaction') or {}).items() if v}
        providers = sorted({p for p in (stats.get('llm_provider'), stats.get('gap_provider')) if p})
        cloud = bool(set(providers) & {'gemini', 'groq'})
        if stats.get('cloud_opt_in') or providers:
            st.write(f"**Model used:** {', '.join(providers) or 'none (rules only)'}"
                     + (" (cloud, opted in for this upload)" if stats.get('cloud_opt_in') else " (local)"
                        if not cloud else " (cloud)"))
        if stats.get('redaction') is not None and stats.get('profile_source') == 'llm':
            st.write(f"**Redacted before the {'cloud' if cloud else 'local'} LLM:** "
                     + (", ".join(f"{v} {k}" for k, v in r.items()) or "nothing found"))
        share = float(stats.get('share_embedded', 1.0))
        st.write(f"**Share of resume seen by the embedding model:** {share * 100:.0f}%")
        if share < 1.0:
            st.caption("The rest is cut off by the embedding model's 512-token limit (a known limitation; "
                       "section-wise embedding was tested and did not help, see docs/guides/evaluation.md).")
        if result.get('resume_id'):
            st.caption(f"resume_id: {result['resume_id']}")

