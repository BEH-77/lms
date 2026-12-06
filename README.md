# Yassine's Schola Grading & Analytics Module

This package implements the grading and analytics responsibility using the
uploaded `Yassine_Armel_lms_create_112926.sql` schema. It does not create or alter
database tables.

## Included files

- `analytics.py`: Flask Blueprint, grading, objective auto-grading, optional AI
  suggestions, student grade view, and four snapshot types.
- `templates/teacher/grading.html`
- `templates/teacher/analytics.html`
- `templates/student/grades.html`
- `docs/yassine_testing.md`

## 1. Dependencies

The project needs Flask and Psycopg 3:

```bash
pip install flask "psycopg[binary]"
```

## 2. Register the Blueprint

In the main Flask application:

```python
from analytics import analytics_bp
app.register_blueprint(analytics_bp)
```

Copy the three HTML templates into the corresponding existing project template
directories. They extend `base.html`, which must already exist.

## 3. Database connection

The module expects the shared helper documented for Schola:

```python
# db.py
def connect_db():
    # return a psycopg.connect(...) connection
    ...
```

Alternatively, configure `app.config["SCHOLA_DB_CONNECT"]` with a callable that
returns a Psycopg 3 connection.

## 4. Authentication integration

Default session contract:

```python
session["per_id"] = person_per_id
session["role"] = "teacher"  # or "student"
```

The value `per_id` must be the matching `person.per_id` (and teacher/student
specialization ID), not `login_id`.

If your existing auth module uses different session keys, configure:

```python
app.config["SCHOLA_USER_RESOLVER"] = get_current_schola_user
```

The callable must return `{"per_id": 123, "role": "teacher"}` or the equivalent
student object. The project should also keep its existing login-required
decorator on other routes.

The module uses the existing `auth.login` endpoint for unauthorized redirects.
If your login endpoint has a different name, replace `url_for("auth.login")`
in `_role_required`.

## 5. Optional AI integration

Badreddine's AI helper can be connected without coupling the modules:

```python
def suggest_essay_score(question_text, answer_text, rubric, max_points):
    # Call the project's configured AI provider.
    # Return a numeric score between 0 and max_points.
    return 3.5

app.config["SCHOLA_AI_GRADE"] = suggest_essay_score
```

AI output is stored in `attempt.ai_score`. It is only a suggestion. The teacher
must explicitly enter and save `attempt.final_score`. The AI does not publish
grades.

## 6. Routes

| Route | Role | Purpose |
|---|---|---|
| `/teacher/grading` | Teacher | Submission list |
| `/teacher/grading/<submission_id>` | Teacher | Review attempts |
| `/teacher/grading/attempt/<attempt_id>` | Teacher POST | Save question score |
| `/teacher/grading/auto-grade/<submission_id>` | Teacher POST | Auto-grade MCQ and exact short answers |
| `/teacher/grading/ai-suggest/<attempt_id>` | Teacher POST | Optional AI score suggestion |
| `/teacher/grading/enrollment/<enrollment_id>` | Teacher POST | Save final course grade |
| `/student/grades` | Student | Own course and assignment grades |
| `/teacher/analytics` | Teacher | Course snapshots and difficult questions |
| `/teacher/analytics/generate/<course_id>` | Teacher POST | Generate four snapshot types |

## 7. Grading behavior

- MCQ: exact selected-option set comparison against the correct option set.
  This handles both single-answer and multiple-answer questions.
- Short answer: case-insensitive, whitespace-normalized exact match against
  `short_answer_question.model_answer` or any `accepted_answer.answer_text`.
- Essay: teacher manually grades. An optional AI helper can store a suggested
  score in `attempt.ai_score`.
- Question score: stored in `attempt.final_score` and bounded by `question.points`.
- Assignment score: sum of the latest scored attempt per assigned question.
  A submission becomes `Graded` only when every assigned question has a latest
  attempt with a final score. Otherwise it remains `Submitted` with NULL
  `submission.final_score`.
- Course score: entered by the teacher in `enrollment.final_grade` (0–100).
  No weighting rule is invented because the schema does not specify one.
- Practice attempts: do not update a previously published course grade.

The module uses the latest attempt number per question when calculating the
assignment total. If your instructor defines a different attempt policy, change
`_recalculate_submission` before publishing grades.

## 8. Statistics definitions

For each snapshot:

- `number_of_attempts`: count of all attempts in the relevant scope.
- `average_score`: mean of `100 * attempt.final_score / question.points` for
  scored attempts where question points are greater than zero.
- `success_rate`: percentage of scored attempts earning at least 50% of that
  question's points. Zero-point questions are excluded from score rates.

Snapshots are appended with timestamps; old snapshots are retained. The
existing schema uses integer primary keys rather than identity/serial columns,
so the code locks the target snapshot table before allocating `MAX(id) + 1`.

## 9. Important integration checks

Before using the module with real data:
1. Confirm the session contract and login endpoint.
2. Confirm `db.connect_db()` returns a Psycopg 3 connection.
3. Ensure the existing `base.html` provides the normal page layout.
4. Verify your `submission.status` values are exactly `Submitted` and `Graded`.
5. Confirm the instructor's intended rule for selecting among multiple attempts.
6. Connect the optional AI callback only after Badreddine exposes a stable
   function signature.
7. Test with non-production/test records first.

The module uses parameterized SQL for user-provided values, checks teacher
ownership of submissions and courses, and includes a CSRF token for its POST
forms. Keep the main application's session cookie secure in deployment.
