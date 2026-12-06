# Student submissions module (Amine Ben Touhami, feature/submissions)

Files: `submissions.py`, `templates/student/assignments.html`, `templates/student/exercise.html`.

## Setup (app.py)
```python
from submissions import submissions_bp
app.register_blueprint(submissions_bp)
```
Needs from feature/auth-ai: `db.get_connection()` (psycopg 3), `auth.login_required(role)`
(session keys `per_id`, `role`), `base.html` with `{% block content %}`, and a `csrf_token()` Jinja helper.

## Endpoints
| Endpoint | URL | Purpose |
|---|---|---|
| `submissions.student_assignments` | `GET /student/assignments?course_id=` | list, status, grade |
| `submissions.exercise` | `GET/POST /student/assignments/<assign_id>` | answer, check, hint, submit |

POST field `action`: `save`, `submit`, `check:<question_id>`, `hint:<question_id>`, `noop`.

## Database conventions (shared with grading and analytics)
- IDs have no sequence: `COALESCE(MAX(id),0)+1` under `LOCK TABLE ... IN EXCLUSIVE MODE`.
- Timestamps are `YYYY-MM-DD HH:MM:SS.ffffff` strings.
- A submission row with `submitted_at IS NULL` is an **in-progress draft** (status is `'Submitted'`
  only because the CHECK allows nothing else). Grading must filter `submitted_at IS NOT NULL`.
- **An attempt counts toward the grade only if** `submission.submitted_at IS NOT NULL AND attempt.attempted_at <= submission.submitted_at`. All other attempts are practice.
- This module never writes `submission.final_score/ai_score` or `attempt.ai_score/final_score`.
  It stores `attempt.is_correct` (1/0 for MCQ and short answer, NULL for essays).
- `attempt.answer_text` is NULL for MCQ; read `attempt_selected_option`.
- Hints: every `hint` row is treated as approved. Next hint = lowest `hint_level` not yet in
  `hint_request` for the submission. `hint_request_attempt` links the question's latest attempt.

## Modes of the exercise page
| Mode | When | Allowed | Feedback |
|---|---|---|---|
| open | not submitted, before deadline | save, submit, hints | hidden |
| locked | submitted, before deadline | read-only | hidden |
| practice | deadline passed or grade released | check answer, hints | correct/incorrect; solutions only when `status='Graded'` |

Late submissions are not accepted. Draft, past-due and non-enrolled/draft assignments return 404.

## Test checklist
1. Not enrolled or draft assignment: 404. GET creates no rows.
2. Save MCQ (single and multiple), short answer, essay: one `attempt` per changed answer, `attempt_selected_option` rows for MCQ.
3. Saving an unchanged answer creates no new attempt; changing it increments `attempt_number`.
4. Hints return levels 1, 2, 3 in order, then "no more"; `hint_request_attempt` is filled when an attempt exists.
5. Submit blocked if an essay is under `min_words`; success sets `submitted_at`, leaves `final_score` NULL.
6. After submit: no new attempts or hints before the deadline.
7. After the deadline: Check answer shows Correct / Not quite; no model answer until Graded.
8. Practice after `Graded`: `submission.final_score` unchanged.

Useful check: `SELECT s.submission_id, COUNT(*) FROM attempt a JOIN submission s USING (submission_id) WHERE s.submitted_at IS NOT NULL AND a.attempted_at <= s.submitted_at GROUP BY 1;`

Tested end to end on a copy of the 34-table schema (SQLite stand-in, foreign keys on). Please re-run the checklist once on real PostgreSQL.
