"""
Reusable UI components for the frontend.
"""
import html

import streamlit as st


def render_similarity_badge(similarity: float) -> str:
    """
    Render a colored similarity badge based on score.
    
    Args:
        similarity: Similarity score (0-1)
        
    Returns:
        HTML string for the badge
    """
    percentage = int(similarity * 100)
    
    if similarity >= 0.7:
        badge_class = "similarity-high"
        label = "Excellent Match"
    elif similarity >= 0.5:
        badge_class = "similarity-medium"
        label = "Good Match"
    else:
        badge_class = "similarity-low"
        label = "Potential Match"
    
    return f"""
    <div class="similarity-badge {badge_class}">
        {percentage}% {label}
    </div>
    """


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
    """
    Render skill tags with appropriate styling.
    
    Args:
        skills: List of skill names
        tag_type: Type of tag (default, missing, matching)
        
    Returns:
        HTML string for skill tags
    """
    if not skills:
        return ""
    
    tag_class = {
        "default": "skill-tag",
        "missing": "skill-tag skill-tag-missing",
        "matching": "skill-tag skill-tag-matching"
    }.get(tag_type, "skill-tag")
    
    tags_html = "".join([
        f'<span class="{tag_class}">{skill}</span>'
        for skill in skills
    ])
    
    return f'<div style="margin: 10px 0;">{tags_html}</div>'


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


def render_job_card(job: dict, index: int) -> None:
    """
    Render a beautiful job card with glassmorphism effect.
    
    Args:
        job: Job dictionary with all details
        index: Job index for ranking
    """
    similarity = job.get('similarity', 0)
    skill_gap = job.get('skill_gap')
    
    # Card HTML
    card_html = f"""
    <div class="job-card">
        <div style="display: flex; justify-content: space-between; align-items: start; margin-bottom: 15px;">
            <div>
                <h3 style="color: #ffffff; margin: 0; font-size: 1.5rem;">
                    #{index + 1} {job.get('position', 'Unknown Position')}
                </h3>
                <p style="color: #a78bfa; margin: 5px 0; font-size: 1.1rem; font-weight: 500;">
                    {job.get('company', 'Unknown Company')}
                </p>
                <p style="color: #9ca3af; margin: 5px 0;">
                    📍 {job.get('location', 'Location not specified')}
                </p>
            </div>
            <div>
                {render_similarity_badge(similarity)}
            </div>
        </div>
    """
    
    st.markdown(card_html, unsafe_allow_html=True)
    
    # Skills section
    if job.get('skills'):
        st.markdown("**Required Skills:**")
        st.markdown(render_skill_tags(job['skills'][:10], "default"), unsafe_allow_html=True)
    
    # Skill gap analysis
    if skill_gap:
        with st.expander("🎯 Skill Gap Analysis", expanded=False):
            if skill_gap.get('matching_details') or skill_gap.get('missing_details') or skill_gap.get('explanation'):
                _render_cited_gap(skill_gap)
            else:
                col1, col2 = st.columns(2)
            
                with col1:
                    st.markdown("### ✅ Your Strengths")
                    matching = skill_gap.get('matching_skills', [])
                    if matching:
                        st.markdown(render_skill_tags(matching[:8], "matching"), unsafe_allow_html=True)
                    else:
                        st.info("No direct skill matches found")
            
                with col2:
                    st.markdown("### 📚 Skills to Learn")
                    missing = skill_gap.get('missing_skills', [])
                    if missing:
                        st.markdown(render_skill_tags(missing, "missing"), unsafe_allow_html=True)
                    else:
                        st.success("You have all required skills!")
            
                # Recommendations
                recommendations = skill_gap.get('recommendations', [])
                if recommendations:
                    st.markdown("### 💡 Recommendations")
                    for rec in recommendations:
                        st.markdown(f"- {rec}")
    
    # Job link
    if job.get('url'):
        st.markdown(f"[🔗 View Job Posting]({job['url']})", unsafe_allow_html=True)
    
    st.markdown("</div>", unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)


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
    c_up, c_down, c_msg = st.columns([1, 1, 6])
    if c_up.button("\U0001F44D", key=f"{key}_up", help="Good match"):
        if api.submit_feedback(resume_id, job_uid, 1, request_id=request_id):
            votes[key] = 1
            st.session_state[f"{key}_open"] = False
            st.rerun()
        else:
            c_msg.error("Could not save feedback.")
    if c_down.button("\U0001F44E", key=f"{key}_down", help="Not a good match"):
        st.session_state[f"{key}_open"] = True
    if vote is not None:
        c_msg.caption("Thanks. You voted " + ("\U0001F44D" if vote == 1 else "\U0001F44E") + ". Click to change your vote.")
    if st.session_state.get(f"{key}_open"):
        with st.form(key=f"{key}_form"):
            reason = st.selectbox("Why not?", [None] + list(FEEDBACK_REASONS), key=f"{key}_reason",
                                  format_func=lambda r: "Choose a reason (optional)" if r is None else FEEDBACK_REASONS[r])
            note = st.text_input("Optional note", max_chars=280, key=f"{key}_note")
            st.caption("Please don't include personal details.")
            if st.form_submit_button("Send feedback"):
                if api.submit_feedback(resume_id, job_uid, -1, reason=reason, note=note, request_id=request_id):
                    votes[key] = -1
                    st.session_state[f"{key}_open"] = False
                    st.rerun()
                else:
                    st.error("Could not save feedback.")


def render_profile_summary(profile: dict) -> None:
    """
    Render professional profile summary in a glass card.
    
    Args:
        profile: Profile dictionary
    """
    
    st.markdown("## 👤 Your Professional Profile")
    
    col1, col2, col3 = st.columns(3)
    
    with col1:
        st.metric(
            label="Experience",
            value=f"{profile.get('experience_years', 0)} years",
            delta=None
        )
    
    with col2:
        st.metric(
            label="Skills",
            value=len(profile.get('skills', [])),
            delta=None
        )
    
    with col3:
        st.metric(
            label="Education",
            value=profile.get('education', 'N/A')[:20] + "..." if len(profile.get('education', '')) > 20 else profile.get('education', 'N/A'),
            delta=None
        )
    
    # Summary
    st.markdown("### 📝 Summary")
    st.write(profile.get('summary', 'No summary available'))
    
    # Skills
    if profile.get('skills'):
        st.markdown("### 🛠️ Your Skills")
        st.markdown(render_skill_tags(profile['skills'][:15], "matching"), unsafe_allow_html=True)
    
    # Key Strengths
    if profile.get('key_strengths'):
        st.markdown("### 💪 Key Strengths")
        for strength in profile['key_strengths']:
            st.markdown(f"- {strength}")
    


def render_system_health(api_keys_count: int = 3) -> None:
    """
    Render system health status in sidebar.
    
    Args:
        api_keys_count: Number of API keys available
    """
    st.sidebar.markdown("---")
    st.sidebar.markdown("### 🏥 System Health")
    
    # API Status
    status_html = f"""
    <div class="metric-card">
        <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="color: #9ca3af;">API Status</span>
            <span style="color: #10b981; font-weight: 600;">● Online</span>
        </div>
    </div>
    """
    st.sidebar.markdown(status_html, unsafe_allow_html=True)
    
    # Active Keys
    keys_html = f"""
    <div class="metric-card" style="margin-top: 10px;">
        <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="color: #9ca3af;">Active Keys</span>
            <span style="color: #8b5cf6; font-weight: 600;">{api_keys_count}/3</span>
        </div>
    </div>
    """
    st.sidebar.markdown(keys_html, unsafe_allow_html=True)
    
    # Model Info
    model_html = """
    <div class="metric-card" style="margin-top: 10px;">
        <div style="color: #9ca3af; font-size: 0.85rem;">Model</div>
        <div style="color: #ffffff; font-weight: 600; margin-top: 5px;">Ollama (local)</div>
        <div style="color: #10b981; font-size: 0.75rem; margin-top: 3px;">30 RPM per key</div>
    </div>
    """
    st.sidebar.markdown(model_html, unsafe_allow_html=True)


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
            st.caption("The rest of the resume is cut off by the model's 512-token limit. "
                       "This is a known limitation, to be fixed in Phase 2.")
        if result.get('resume_id'):
            st.caption(f"resume_id: {result['resume_id']}")

