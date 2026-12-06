# Schola · Course management and learning resources
Branch `feature/courses` · main Python file: `courses.py` · 7 tables

Teachers manage their courses and academic materials. Students enroll, then reach the
resources and assignments of their courses.

## What's inside
| Path | Purpose |
|---|---|
| `courses.py` | The whole feature: one Flask blueprint (`courses_bp`) |
| `templates/course.html` | Course page for students, assistants and the owning teacher |
| `templates/student/{dashboard,courses}.html` | Student dashboard, course catalog + enroll |
| `templates/teacher/{dashboard,courses,students,assistants,modules,resources}.html` | Teacher pages |
| `templates/base.html`, `templates/_macros.html`, `static/courses.css` | Shared layout, small helpers, styling (swap `base.html` for the team's own layout if one exists) |
| `app.py` | **Stand-in only** - lets you run this feature alone with a dev login |
| `tests/` | 66 pytest tests against a real PostgreSQL test database |
| `db/create_database.sql` | Your schema, unchanged (used by the tests) |

## Plugging it into the main app
1. `from courses import courses_bp` then `app.register_blueprint(courses_bp)`.
2. The login feature must set `session["per_id"]` (the `person.per_id`) and `session["role"]`
   (`"student"` or `"teacher"`). Nothing else is required. Anonymous visitors are sent to
   `app.config["LOGIN_ENDPOINT"]` (default `auth.login`) or get a 401.
3. `get_db()` in `courses.py` reads `DATABASE_URL`. If the team has a shared connection helper,
   replace the body of `get_db()` - it is the only place a connection is opened.
4. Add `SECRET_KEY` (sessions + CSRF). All POST forms carry a CSRF token.

## Run it on its own
```bash
pip install -r requirements.txt
psql -U USER -f db/create_database.sql        # then your populate script
export DATABASE_URL="postgresql://USER:PASS@localhost/lms"
export SCHOLA_DEV_LOGIN=1                      # password-less login, dev only
flask --app app run --port 3000
```

## Run the tests
```bash
export TEST_ADMIN_DSN="host=localhost user=USER password=PASS dbname=postgres"
pytest -q
```
Tests build their own `schola_courses_test` database; your `lms` data is never touched.

## Pages and routes
| Page | URL |
|---|---|
| Student dashboard / catalog | `/student/dashboard`, `/student/courses` (search, semester filter, paging) |
| Enroll | `POST /student/courses/<id>/enroll` |
| Course page | `/courses/<id>` |
| Teacher dashboard / my courses | `/teacher/dashboard`, `/teacher/courses` (create, edit, archive/restore) |
| Student roster | `/teacher/courses/<id>/students` |
| Course assistants | `/teacher/courses/<id>/assistants` |
| Modules | `/teacher/courses/<id>/modules` |
| Resources | `/teacher/courses/<id>/resources` |

## Business rules enforced
- **Capacity**: 36-45 seats (matches `chk_course_capacity`). Capacity can't be lowered below the
  number of enrolled students or the highest seat in use.
- **Seats**: a student gets the lowest free seat number. The course row is locked while enrolling,
  so the last seat can never go to two students (covered by a concurrency test).
- **Enrollment** is refused when the course is archived, full, already joined, or the student is
  an assistant of that course.
- **Archiving** closes a course to new students; enrolled students keep their access.
- **Assistants**: roles Teaching Assistant / Lab Assistant / Grader; end date can't precede start
  date; one appointment per student per course; a student enrolled in the course can't also be its
  assistant (this holds for 100% of your sample data, so it's enforced).
- **Roster**: teachers set status (Enrolled / Completed) and final grade (0-100). A student with
  submissions can't be removed (their work would be erased by the cascade).
- **Modules / resources**: a resource sits in zero or one module of its own course. Deleting a module
  keeps its resources and assignments as "General materials". Resource links must be `http(s)://`.
- Cross-table rules from the schema's "BUSINESS RULES" comment that belong to this feature
  ("a module and its resource belong to the same course") are checked in code.
- Teachers only reach their own courses (403 otherwise); students only reach courses they are
  enrolled in or assist.

## Notes for the team
- IDs: the schema uses plain `INT` primary keys, so new ids are `MAX+1` under an advisory lock
  (`next_id()`). If you later switch to `IDENTITY`, delete that helper.
- Drafts: students never see assignments with status `Draft`; teachers do.
- Assignments are read-only here (listed by module). Creating/grading them belongs to the
  assignments branch.
