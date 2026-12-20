"""
API client for backend communication.
"""
import os
import requests
from typing import Optional, Dict
import streamlit as st

_DEFAULT_BACKEND = os.getenv("BACKEND_URL", "http://backend:8000")


class BackendAPI:
    """Client for communicating with the backend API."""
    
    def __init__(self, base_url: str = _DEFAULT_BACKEND):
        """
        Initialize API client.
        
        Args:
            base_url: Base URL of the backend API
        """
        self.base_url = base_url
    
    def health_check(self) -> bool:
        """
        Check if backend is healthy.
        
        Returns:
            True if backend is responding, False otherwise
        """
        try:
            response = requests.get(f"{self.base_url}/", timeout=5)
            return response.status_code == 200
        except Exception:
            return False
    
    def match_resume(
        self,
        pdf_file,
        limit: int = 5,
        min_similarity: float = 0.3,
        include_skill_gap: bool = True,
        use_cloud: bool = False
    ) -> Optional[Dict]:
        """
        Upload resume and get job matches.
        
        Args:
            pdf_file: PDF file object
            limit: Maximum number of matches to return
            min_similarity: Minimum similarity threshold
            include_skill_gap: Whether to include skill gap analysis
            use_cloud: Per-upload opt-in: send the redacted resume text to the cloud model
            
        Returns:
            Dictionary with profile and matches, or None if error
        """
        try:
            # Prepare files
            files = {
                'file': (pdf_file.name, pdf_file, 'application/pdf')
            }
            
            # Prepare params
            params = {
                'limit': limit,
                'min_similarity': min_similarity,
                'include_skill_gap': include_skill_gap,
                'use_cloud': use_cloud
            }
            
            # Make request
            response = requests.post(
                f"{self.base_url}/api/resume/match",
                files=files,
                params=params,
                timeout=180  # local LLM profile + skill gap can take 35-90 s (cold model)
            )
            
            if response.status_code == 200:
                return response.json()
            elif response.status_code == 429:
                st.error("⚠️ AI Analysis is busy. Please wait 60 seconds and try again.")
                return None
            else:
                st.error(f"Error: {response.status_code} - {response.text}")
                return None
                
        except requests.exceptions.Timeout:
            st.error("⏱️ Request timed out. The resume might be too large or the server is busy.")
            return None
        except Exception as e:
            st.error(f"❌ Error communicating with backend: {str(e)}")
            return None
    
    def get_system_stats(self) -> Optional[Dict]:
        """
        Get system statistics.
        
        Returns:
            Dictionary with system stats, or None if error
        """
        try:
            response = requests.get(f"{self.base_url}/", timeout=5)
            if response.status_code == 200:
                return response.json()
            return None
        except Exception:
            return None

    def get_ops_summary(self, days: int = 7) -> Optional[Dict]:
        """Request / LLM-call aggregates (numbers only) from /api/ops/summary."""
        try:
            response = requests.get(f"{self.base_url}/api/ops/summary", params={"days": days}, timeout=30)
            return response.json() if response.status_code == 200 else None
        except Exception:
            return None

    def get_health(self) -> Optional[Dict]:
        """GET /health: {"status", "db", "llm_skill_gap_configured"} (booleans only)."""
        try:
            r = requests.get(f"{self.base_url}/health", timeout=5)
            return r.json() if r.status_code in (200, 503) else None
        except Exception:
            return None

    def get_evaluation_summary(self, eval_set: str = "v1") -> Optional[Dict]:
        """Committed eval results (retrieval experiments + skill-gap generation eval)."""
        try:
            r = requests.get(f"{self.base_url}/api/evaluation/summary", params={"eval_set": eval_set}, timeout=15)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    def delete_resume(self, resume_id: str) -> bool:
        """DELETE /api/resume/{id}: removes the stored resume, its traces and its feedback."""
        try:
            return requests.delete(f"{self.base_url}/api/resume/{resume_id}", timeout=30).status_code in (200, 204)
        except Exception:
            return False

    def get_evaluation_latest(self) -> Optional[Dict]:
        """
        Fetch latest retrieval evaluation metrics (from evaluate_retrieval.py output).
        """
        try:
            response = requests.get(
                f"{self.base_url}/api/evaluation/latest",
                timeout=15,
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception:
            return None

    def get_audit_next(self, eval_set: str = "v1", queue: str = "sample") -> Optional[Dict]:
        try:
            r = requests.get(f"{self.base_url}/api/evaluation/audit/next",
                             params={"eval_set": eval_set, "queue": queue}, timeout=30)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    def submit_audit_label(self, query_id: str, job_uid: str, grade: int, eval_set: str = "v1", queue: str = "sample") -> bool:
        try:
            r = requests.post(f"{self.base_url}/api/evaluation/audit/label", timeout=30,
                              json={"eval_set": eval_set, "query_id": query_id, "job_uid": job_uid, "grade": grade, "queue": queue})
            return r.status_code == 200
        except Exception:
            return False

    def get_audit_agreement(self, eval_set: str = "v1") -> Optional[Dict]:
        try:
            r = requests.get(f"{self.base_url}/api/evaluation/audit/agreement", params={"eval_set": eval_set}, timeout=30)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    # ---- match feedback (Phase 5) -------------------------------------------------------------

    def submit_feedback(self, resume_id: str, job_uid: str, rating: int, reason: Optional[str] = None,
                        note: Optional[str] = None, request_id: Optional[str] = None) -> bool:
        body = {"resume_id": resume_id, "job_uid": job_uid, "rating": rating, "reason": reason,
                "note": note or None, "request_id": request_id}
        try:
            r = requests.post(f"{self.base_url}/api/feedback", json=body, timeout=30)
            return r.status_code == 200
        except Exception:
            return False

    def get_feedback_summary(self, days: int = 30) -> Optional[Dict]:
        try:
            r = requests.get(f"{self.base_url}/api/feedback/summary", params={"days": days}, timeout=30)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    def get_feedback_queue(self, limit: int = 50) -> Optional[Dict]:
        try:
            r = requests.get(f"{self.base_url}/api/feedback/queue", params={"limit": limit}, timeout=30)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None

    def review_feedback(self, feedback_id: int, decision: str) -> bool:
        try:
            r = requests.post(f"{self.base_url}/api/feedback/{feedback_id}/review", json={"decision": decision},
                              timeout=30)
            return r.status_code == 200
        except Exception:
            return False
