# Team tasks

Each member owns Python routes, parameterized SQL, HTML forms and manual testing for their area. Work on the assigned branch and open a pull request to `main`. Review shared interfaces before merging dependent work. The [coverage matrix](database_coverage.md) lists every primary table by owner.

## Badreddine El Habra · Authentication and AI

Branch `feature/auth-ai`. Owns `app.py`, `db.py`, `auth.py`, `ai.py`, `hints.py`, `static/style.css`, shared `base.html`, `login.html`, `register.html`, `profile.html` and `teacher/hints.html`.

- [ ] Set up Blueprint registration, configuration, connection lifecycle, sessions and CSRF.
- [ ] Verify institutional identifiers with bcrypt, load one role, and enforce active-account checks.
- [ ] Add transactional registration, profile display and logout, with forms and shared layout.
- [ ] Add Groq draft and score helpers, teacher-guided sessions, approval, manual hints and ratings.
- [ ] Test duplicate registration rollback, invalid login and CSRF, role checks, private drafts, approval and provider failure.

## Doae Souiss · Course management

Branch `feature/courses`. Owns `courses.py`, `course.html`, both dashboards, both `courses.html` templates and teacher `students.html`, `assistants.html`, `modules.html` and `resources.html`.

- [ ] Build catalog, enrolled courses, offering forms and role dashboards.
- [ ] Manage rosters, seats, capacity and assistant appointments.
- [ ] Build module and resource forms and course-wide or module-specific materials views.
- [ ] Test full capacity, concurrent seat allocation, duplicate enrollment, invalid resource placement and cross-course access.

## Razane Souane · Assignments and questions

Branch `feature/assignments`. Owns `assignments.py`, `teacher/questions.html` and `teacher/assignments.html`.

- [ ] Build the reusable bank with MCQ options, short answers and accepted alternatives, and essay limits and rubrics.
- [ ] Build assignment and module forms with question selection and ordering.
- [ ] Validate scores and publication, and protect question content used in published work.
- [ ] Test subtype writes and rollback, invalid module links, duplicate positions, publication and draft privacy.

## Amine Ben Touhami · Student submissions

Branch `feature/submissions`. Owns `submissions.py`, `student/assignments.html` and `student/exercise.html`.

- [ ] List available assignments and render scoped answer forms without answer keys.
- [ ] Save validated attempts and chosen options, and implement transactional hand-in.
- [ ] Record approved hint use and related attempts in eligible practice.
- [ ] Support retries that leave released grades intact.
- [ ] Test bad answers, unrelated choices, concurrent attempt numbering, duplicate hand-in, hint eligibility and retries.

## Yassine Armel · Grading and analytics

Branch `feature/analytics`. Owns `analytics.py`, `student/grades.html`, `teacher/grading.html` and `teacher/analytics.html`.

- [ ] Build scoped review with optional AI essay scores and manual grade approval.
- [ ] Publish final scores and course grades and show student progress.
- [ ] Calculate and store dated course, assignment, module and question snapshots in SQL.
- [ ] Show difficult questions and hint usage in tables and simple progress bars.
- [ ] Test invalid scores, unauthorized access, atomic release, empty statistics and frozen grades after retries.

## Shared tables and handoffs

- Badreddine provides shared auth, CSRF, database and AI functions. Other features read role and profile data through auth.
- Doae owns enrollment status and seats. Yassine updates only authorized grading data in enrollment. Razane uses Doae's module and course scope when placing assignments, and Amine uses enrollment to scope student work.
- Razane owns assignment and answer-key writes. Amine and Yassine read the assessment data for answers and grading. Badreddine checks question ownership before authoring hints.
- Amine owns hand-in, attempt creation and hint request writes. Yassine reads assessment and attempt data and writes only authorized grading fields in submission, attempt and enrollment. Amine and Yassine agree on the hand-in cutoff and shared locking before merging.
- Badreddine owns approved hint content and feedback. Amine reads approved hints and records usage. Yassine reads usage and feedback for analysis.
- Agree on lock order, routes and shared template changes before parallel edits. Test cross-feature handoffs together after the relevant branches are merged.
