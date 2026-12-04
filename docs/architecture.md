# Planned architecture

`app.py` initializes Flask, configures the session secret and registers one Blueprint per feature module with routes. `db.py` and `ai.py` provide shared functions. Feature modules own their routes, form handling and SQL. GET renders Jinja templates, and successful POST actions redirect back to a scoped page with a short message.

## Routes and templates

Paths use descriptive identifiers in angle brackets. Each resource ID must be checked against the signed-in user's scope.

| Module | Planned paths | Template or outcome |
| --- | --- | --- |
| app | GET / | Redirect to login or role dashboard |
| auth | GET/POST /login, /register | `login.html`, `register.html` |
| auth | GET /profile, POST /logout | `profile.html`, redirect to login |
| courses | GET /student, /teacher | `student/dashboard.html`, `teacher/dashboard.html` |
| courses | GET /student/courses, /student/catalog | `student/courses.html` in enrolled or catalog view |
| courses | GET /courses/<course_id> | `course.html` with authorized materials and assignments |
| courses | GET/POST /teacher/courses | `teacher/courses.html` for offering creation and editing |
| courses | GET/POST /teacher/courses/<course_id>/students, /assistants, /modules, /resources (each under the same course prefix) | `teacher/students.html`, `teacher/assistants.html`, `teacher/modules.html`, `teacher/resources.html` |
| assignments | GET/POST /teacher/questions, /teacher/assignments | `teacher/questions.html`, `teacher/assignments.html` |
| submissions | GET /student/assignments | `student/assignments.html` |
| submissions | GET /student/assignments/<assignment_id> | `student/exercise.html` |
| submissions | POST /student/assignments/<assignment_id>/answer, /submit, /hint, /retry (each under the same assignment prefix) | Redirect to the exercise |
| hints | GET/POST /teacher/hints | `teacher/hints.html` for authoring, approval and feedback |
| analytics | GET/POST /teacher/grading | `teacher/grading.html` for review and final release |
| analytics | GET/POST /teacher/analytics | `teacher/analytics.html` for viewing and recording dated snapshots |
| analytics | GET /student/grades | `student/grades.html` |

## Shared interfaces

- `db.connect_db()` returns an open Psycopg connection. Callers own the transaction and cleanup. See [database notes](../database/README.md).
- `auth.current_user()` resolves the signed-in person and role from the Flask session and current database state. `auth.require_role(role)` guards role-specific routes. The feature module then checks resource ownership or enrollment inside its queries and rechecks it for writes. Assistant appointments do not grant teacher authority.
- The institutional identifier uses the username portion of the AUI address, as in the previous project. Verify the stored bcrypt hash and active flag, require exactly one student or teacher specialization, and store only the account identifier and session data needed for access and CSRF. Student registration creates login, person and student records atomically. There is no administrator role.
- A shared CSRF helper in `auth.py` prepares a session token and validates it on every POST, including login, registration and logout. Use Flask's signed session cookie and Python's standard library for token generation and comparison. Rotate session data on login and clear it at logout.
- `ai.suggest_essay_score(prompt, rubric, answer, maximum_score)` returns a validated optional score within the question's bounds. `ai.generate_hint(prompt, guidance, history)` returns optional draft text. Use `urllib.request` with a timeout and handle provider errors or malformed output. Send only the necessary de-identified material. Manual workflows stay available. AI outputs remain suggestions pending teacher review.

## Workflow boundaries

- Courses own seat and roster changes. The database limits capacities to 36–45, seat numbers to 1–45, and enforces unique seats and enrollment per course. Enforce the specific offering capacity and same-course placement in the app.
- Assignments own question types, answer keys, module placement, ordering and publication. Validate maximum scores, unique positions and exactly one subtype. Protect published question content and answer keys where changes could invalidate previous work. Student views omit correct answers and draft correctness during graded work.
- The existing assignment workflow uses `Draft`, `Published` and `Closed`. The populated data contains `Published` and `Closed`; `Draft` is used by the previous app. `Enrolled` is the active enrollment value. A working submission uses `Submitted` with empty `submitted_at`; hand-in sets it. `Graded` requires a final score. Use these existing conventions rather than adding status values.
- Submissions validate membership, timing, answer type and option ownership, then save attempts and options atomically. Use approved hints only during eligible practice and in level order (1–3). Reuse stored hints and log the request once per reveal, linking an existing same-submission attempt when relevant. Protect against duplicate POSTs.
- Hints use the established session flow `In progress`, `Draft ready`, `Completed`. Store ordered teacher/assistant turns, then atomically save an approved hint and link its output to the completed session. Record actual source (`Manual` or `AI-assisted session`) and save teacher ratings and comments. Approval is required before student exposure.
- Grading uses the latest eligible attempt per question at or before the hand-in time. Later practice saves additional attempts without changing reviewed attempts or released grades. Publish teacher-approved attempt and submission scores atomically and scope course grades to the teacher's roster.
- Analytics calculates dated course, module, assignment and question snapshots with SQL. Count valid attempts separately from graded scores, normalize scores to percentages with explicit denominators, and handle absent scores and empty cohorts. Identify difficult questions and hint use from authorized attempt and hint-request data. Show students their own progress and grades; any shared class snapshot follows the previous enrolled cohort rule of at least five students.

## Shared design and security

All pages extend `base.html` for navigation, page structure and messages and use `static/style.css`. Plan dark green as the main color, a light gray page background, white cards and tables, labeled standard forms, responsive layouts and clear buttons. Use simple tables and CSS progress bars.

- Student navigation groups Dashboard, My courses, Course catalog, Assignments, Grades and Profile.
- Teacher navigation groups Dashboard, Courses, Question bank, Assignments, Grading, AI hints, Analytics and Profile.

Keep secrets in environment variables and the actual `.env` out of Git. Use parameterized SQL, CSRF validation, server-side role and ownership checks, and transactions with rollback for related writes. Preserve schema constraints and existing statuses. Show friendly form or database failure messages to users and keep sensitive data out of logs and commits.
