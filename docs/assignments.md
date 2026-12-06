#  question bank and assignments module

## Files

- `assignments.py`
- `templates/teacher/questions.html`
- `templates/teacher/assignments.html`

## Shared application contract

Register the blueprint from the Flask application:

```python
from assignments import bp as assignments_bp
app.register_blueprint(assignments_bp)
```

The app should configure a PostgreSQL DSN as `DATABASE_URL`. The shared
authentication flow should set `session["per_id"]` to the signed-in teacher's
`teacher.per_id` and `session["role"]` to `"teacher"`. The pages extend the
shared `base.html` template and expect the app's shared CSS and flash-message
display.

## Routes

- `GET /teacher/questions`: show a teacher's question bank.
- `POST /teacher/questions`: create an MCQ, short-answer or essay question.
- `GET /teacher/assignments`: list assignments and display the builder.
- `POST /teacher/assignments`: create a draft or publish an assignment.
- `GET /teacher/assignments/<id>/edit`: edit a draft owned by that teacher.
- `POST /teacher/assignments/<id>/edit`: save draft changes.

## Schema behavior

Question and assignment IDs are allocated under a PostgreSQL transaction
advisory lock because the approved schema uses manually assigned integer keys.
Question subtypes, MCQ options, accepted answers, module placement, and ordered
assignment membership are stored in their existing normalized tables. A
published assignment must contain at least one teacher-owned question, and its
maximum score must equal the sum of selected question points. Drafts can be
saved without questions. Course and module ownership are checked on the server.

## Integration checks for the team

Before merge, connect the shared auth and base template, then verify teacher
access control, each question type, ordering/reuse, draft editing, and
publication using the current 34-table database. Do not modify the schema.
