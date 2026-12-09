"""Job matching engine comparing jobs against the parsed resume profile."""

from __future__ import annotations

import json
import re
from typing import List, Set, Tuple

import httpx

from app.config import AutomationSettings, CandidateSettings
from app.models import JobListing, MatchResult, ResumeProfile


STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "will",
    "you", "your", "our", "have", "has", "not", "all", "can", "who", "work",
    "team", "role", "job", "experience", "years", "skills", "looking", "about",
}


def _tokenize(text: str) -> Set[str]:
    tokens = re.findall(r"[a-zA-Z0-9+#.]{2,}", text.lower())
    return {t for t in tokens if t not in STOP_WORDS}


def _score_job_deterministic(
    job: JobListing,
    profile: ResumeProfile,
    candidate: CandidateSettings,
) -> Tuple[float, List[str], str]:
    title_lower = job.title.lower()
    desc_lower = job.description.lower()
    tags_lower = " ".join(job.tags).lower()
    combined = f"{title_lower} {tags_lower} {desc_lower}"

    for banned in candidate.excluded_keywords:
        b = banned.strip().lower()
        if b and b in title_lower:
            return 0.0, [], f"Excluded keyword matched in title: '{banned}'"

    if candidate.remote_only and not job.remote and "remote" not in job.location.lower():
        return 0.0, [], "Skipped: non-remote role while remote_only=True"

    all_skills = list(dict.fromkeys([*profile.skills, *candidate.extra_skills]))
    matched_skills: List[str] = []
    skill_points = 0.0

    for skill in all_skills:
        s_low = skill.lower().strip()
        if not s_low:
            continue
        pattern = rf"(?<![a-z0-9_]){re.escape(s_low)}(?![a-z0-9_])"
        in_title_or_tags = bool(re.search(pattern, f"{title_lower} {tags_lower}"))
        in_desc = bool(re.search(pattern, desc_lower))
        if in_title_or_tags or in_desc:
            matched_skills.append(skill)
            skill_points += 12.0 if in_title_or_tags else 7.0

    skill_score = min(60.0, skill_points)

    # Role / title alignment (up to 30 pts)
    roles = list(dict.fromkeys([*candidate.preferred_roles, *profile.target_roles]))
    role_score = 0.0
    best_role = ""
    for role in roles:
        role_tokens = _tokenize(role)
        title_tokens = _tokenize(job.title)
        if not role_tokens:
            continue
        overlap = len(role_tokens & title_tokens) / len(role_tokens)
        pts = overlap * 30.0
        if pts > role_score:
            role_score = pts
            best_role = role

    # General resume keyword context (up to 10 pts)
    resume_tokens = _tokenize(profile.raw_text[:4000])
    job_tokens = _tokenize(combined[:4000])
    context_score = 0.0
    if resume_tokens and job_tokens:
        jaccard_like = len(resume_tokens & job_tokens) / max(1, min(len(job_tokens), 80))
        context_score = min(10.0, jaccard_like * 22.0)

    # Location / India alignment adjustment
    loc_pref = (candidate.location or "").lower()
    job_loc = (job.location or "").lower()
    loc_bonus = 0.0
    if "india" in loc_pref:
        india_terms = ("india", "pune", "bengaluru", "bangalore", "hyderabad", "mumbai", "delhi", "noida", "gurgaon", "chennai", "worldwide", "anywhere", "apac")
        foreign_only_terms = ("usa only", "us only", "united states only", "uk only", "canada only", "germany only", "europe only", "berlin", "munich")
        if any(t in job_loc for t in india_terms):
            loc_bonus = 10.0
        elif any(t in job_loc for t in foreign_only_terms) and "worldwide" not in job_loc:
            loc_bonus = -30.0

    total = round(max(0.0, min(100.0, skill_score + role_score + context_score + loc_bonus)), 1)
    reasons = []
    if matched_skills:
        reasons.append(f"Skills ({len(matched_skills)}): {', '.join(matched_skills[:6])}")
    if best_role and role_score >= 10:
        reasons.append(f"Role fit: {best_role}")
    if not reasons:
        reasons.append("General profile overlap")

    return total, matched_skills, " | ".join(reasons)


def _refine_with_ollama(
    job: JobListing,
    profile: ResumeProfile,
    base_score: float,
    automation: AutomationSettings,
) -> float:
    """Optionally ask local Ollama for a 0-100 fit score; falls back safely."""
    prompt = (
        "Rate candidate-job fit from 0 to 100 as JSON {\"score\": number}.\n"
        f"Candidate skills: {', '.join(profile.skills[:15])}\n"
        f"Candidate roles: {', '.join(profile.target_roles[:5])}\n"
        f"Job title: {job.title} at {job.company}\n"
        f"Job snippet: {job.description[:700]}"
    )
    try:
        resp = httpx.post(
            f"{automation.ollama_url.rstrip('/')}/api/generate",
            json={"model": automation.ollama_model, "prompt": prompt, "stream": False, "format": "json"},
            timeout=10.0,
        )
        resp.raise_for_status()
        payload = json.loads(resp.json().get("response", "{}"))
        llm_score = float(payload.get("score", base_score))
        llm_score = max(0.0, min(100.0, llm_score))
        return round((base_score * 0.6) + (llm_score * 0.4), 1)
    except Exception:
        return base_score


def match_jobs(
    jobs: List[JobListing],
    profile: ResumeProfile,
    candidate: CandidateSettings,
    automation: AutomationSettings,
) -> List[MatchResult]:
    """Score and sort jobs from best match to lowest match."""
    results: List[MatchResult] = []
    for job in jobs:
        score, matched_skills, reason = _score_job_deterministic(job, profile, candidate)
        if score > 0 and automation.use_ollama_scoring:
            score = _refine_with_ollama(job, profile, score, automation)
        results.append(
            MatchResult(
                job=job,
                score=score,
                matched_skills=matched_skills,
                reason=reason,
            )
        )

    results.sort(key=lambda r: r.score, reverse=True)
    return results
