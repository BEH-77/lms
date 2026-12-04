# Schola

Schola is an AI-assisted learning management system for the CSC 3326 Database Systems project at Al Akhawayn University. Students will study course materials, complete assignments and practice with approved hints. Teachers will manage courses, review work and track progress.

**This initial commit is a scaffold. The application is not runnable yet.** All Python, HTML and CSS files are empty.

## Stack

Python, Flask with Jinja2 and built-in sessions, HTML forms and one CSS file, PostgreSQL with Psycopg 3, bcrypt for passwords, and the Groq API through Python's standard HTTP library. The only direct dependencies are Flask, Psycopg with its binary package and bcrypt.

## Files

| File | Planned responsibility |
| --- | --- |
| `app.py` | Initialize Flask, load configuration and register Blueprints. |
| `db.py` | Open a shared-style PostgreSQL connection for each operation. |
| `auth.py` | Sign-in, logout, student registration, profile and access checks. |
| `courses.py` | Catalog, offerings, enrollments, seats, assistants, modules and resources. |
| `assignments.py` | Question bank, assignment builder, ordering and publication. |
| `submissions.py` | Student assignments, answers, attempts, hand-in and hint requests. |
| `hints.py` | Teacher hint conversations, review, approval and feedback. |
| `ai.py` | Groq requests for hint drafts and optional essay score suggestions. |
| `analytics.py` | Teacher grading, student progress and SQL-based statistics. |

## Local setup

```sh
git clone https://github.com/BEH-77/lms.git
cd lms
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Set the PostgreSQL connection variables in your private `.env` and point them at the existing populated `lms` database. Set `FLASK_SECRET_KEY` to a unique random secret. For optional AI, set `GROQ_API_KEY` and use `GROQ_MODEL=openai/gpt-oss-120b` as the initial preference, subject to model availability and quota. Leave the Groq key blank for manual hints and grading. Keep all secrets out of Git.

Flask does not load this file automatically with the three installed dependencies. After implementation, load your own shell-compatible assignments and start the local server:

```sh
set -a
source ./.env
set +a
flask --app app run
```

Open `http://127.0.0.1:5000`. Follow the [database setup notes](database/README.md) before connecting.

## Contributing

Start from an up-to-date `main`, create your assigned branch and stage only your files. For example:

```sh
git switch main
git pull --ff-only origin main
git switch -c feature/courses
git add courses.py
git commit -m "Implement course management"
git push -u origin feature/courses
```

Open a pull request on GitHub with your branch as the source and `main` as the base. Describe what you changed, which tables you use and which manual tests you ran. Ask a teammate to review before merging.

- [Architecture and routes](docs/architecture.md)
- [Database coverage](docs/database_coverage.md)
- [Team checklists](docs/team_tasks.md)
- [Manual testing](docs/testing.md)
