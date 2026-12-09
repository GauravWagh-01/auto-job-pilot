# Module: `app/job_matcher.py`

## Purpose
Scores and ranks `JobListing` objects (`0.0` to `100.0`) against a `ResumeProfile` and `CandidateSettings`, with optional local Ollama LLM refinement.

## Source Path
`app/job_matcher.py`

## Scoring Formula (`_score_job_deterministic`)
1. **Hard Exclusions (returns `0.0` immediately):**
   - Any keyword from `candidate.excluded_keywords` found in `job.title.lower()`.
   - `candidate.remote_only is True` and `not job.remote` and `"remote"` not in `job.location.lower()`.
2. **Skill Overlap (up to `60.0` pts):**
   - Merges `profile.skills` + `candidate.extra_skills` (deduplicated).
   - `+12.0` per skill matched in `title + tags`; `+7.0` per skill matched in `description`.
3. **Role / Title Alignment (up to `30.0` pts):**
   - Compares token overlap between `candidate.preferred_roles + profile.target_roles` and `job.title`, taking best role fit.
4. **General Resume Context (up to `10.0` pts):**
   - Token overlap between `profile.raw_text[:4000]` and job text (`STOP_WORDS` filtered).
5. **India / Location Adjustment:**
   - When `"india"` is in `candidate.location.lower()`:
     - `+10.0` if `job.location` contains India, major Indian cities (`pune`, `bengaluru`, `bangalore`, `hyderabad`, `mumbai`, `delhi`, `noida`, `gurgaon`, `chennai`), `worldwide`, `anywhere`, or `apac`.
     - `-30.0` if `job.location` contains `usa only`, `us only`, `united states only`, `uk only`, `canada only`, `germany only`, `europe only`, `berlin`, `munich` (without `worldwide`).
6. Clamped to `[0.0, 100.0]` and rounded to 1 decimal place.

## Public Function
- **`match_jobs(jobs, profile, candidate, automation) -> List[MatchResult]`**:
  - Scores all jobs, optionally blends `0.6 * base + 0.4 * ollama_score` via `_refine_with_ollama()` when `automation.use_ollama_scoring=True`, and sorts descending by `score`.
