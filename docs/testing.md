# Manual testing

## Scaffold checks

1. Confirm all Python, HTML and CSS files are zero bytes. Confirm that `requirements.txt` lists exactly three dependencies.
2. Confirm that the actual `.env`, virtual environment and local database files are ignored. Review staged paths and diffs before committing.
3. Follow the [database notes](../database/README.md) to confirm the database name and compare the 34 public tables with the [coverage matrix](database_coverage.md). Inspect constraints for the tables you own. Use metadata or read-only inspection for the populated database.

## Feature checks after implementation

Use an approved disposable test database for form writes and test accounts you are allowed to use. Keep screenshots and pull request notes free of private data.

| Area | Try a successful workflow | Try a failure and check the result |
| --- | --- | --- |
| Auth | Register a test student, log in as both roles, view the profile and log out. | Use a bad password, duplicate identifier or missing CSRF token. Verify denied access and no partial identity rows. |
| Courses | Create an offering, pick a seat, appoint an assistant, and add course-wide and module materials. | Repeat the enrollment, submit two requests for the same seat, exceed capacity or link another course's module. Verify the roster and placements stay consistent. |
| Assignments | Create all three question types, add them to a module assignment, reorder them and publish. | Try duplicate ordering, invalid scores, a foreign module and editing published answer keys. Verify the saved assessment stays intact and students cannot see drafts or answer keys. |
| Submissions | Answer each question type, save choices, hand in, reveal an approved hint in practice, and retry. | Send another question's option, replay a hand-in, try an early hint or answer in two tabs. Check option and attempt consistency and the original grade. |
| AI hints | Guide a draft, review it, approve it, and rate it. Check that a student can reveal the stored hint without another provider call. | Simulate a missing key, quota error or timeout. Confirm private drafts, continued manual authoring and manual grading. |
| Grading and analytics | Grade handed-in work, release it, check the student grade, and record snapshots at all four levels. Compare a small known fixture against the SQL results. | Try an out-of-range score, a foreign submission and an empty cohort. Check rollback, access denial and sensible empty metrics. |

## Integration and authorization

1. As a teacher, create an offering, enroll a test student, publish an assessment and approve a hint. As the student, open the correct offering, answer, hand in, then practice when eligible.
2. As the teacher, review the answers and publish final grades. As the student, verify the grades and retry again. Confirm the final grades and the reviewed answers still correspond to hand-in.
3. Sign out and visit protected URLs. Sign in as a different student or teacher and replace a course, assignment or submission ID in the URL or form. Verify denial and check that scoped records were not changed.
4. Repeat a write with a missing or invalid CSRF token. Simulate a failed related write in the disposable database and inspect the affected tables to verify rollback. Check that browser errors reveal no SQL or database details.
5. Use a narrow browser window and navigate with the keyboard. Verify labels, buttons, messages and role-specific navigation. Record expected and actual results in the pull request.
