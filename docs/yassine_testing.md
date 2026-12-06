# Yassine module test plan

Use a disposable database created from the uploaded SQL script. Do not test
grading against real student records.

## A. Access control
- Anonymous visitor opening `/teacher/grading` is redirected to login.
- Student opening `/teacher/analytics` is rejected.
- Teacher cannot review a submission from another teacher's course.
- Student `/student/grades` only returns their own enrollment rows.

## B. Question grading
- MCQ single correct option: full points when the selected set matches.
- MCQ multiple correct options: full points only when all and only correct
  options are selected.
- Short answer: exact accepted answer works despite case and repeated spaces.
- Unaccepted short answer is scored zero by the exact-match auto-grader.
- Essay is not auto-graded.
- Manual score below zero or above question points is rejected.
- AI suggestion populates `attempt.ai_score` only; it must not set
  `attempt.final_score`, `submission.final_score`, or `enrollment.final_grade`.

## C. Submission finalization
- One question graded while others remain ungraded: status remains `Submitted`
  and submission final score remains NULL.
- All questions have scored latest attempts: status becomes `Graded` and
  submission score equals the sum of latest attempt scores.
- A new practice attempt does not alter `enrollment.final_grade`.
- Regrading an earlier attempt does not silently change the latest attempt
  selected for the assignment total.

## D. Course grades
- Teacher can set a grade from 0 through 100 for an enrollment in their course.
- Grade above 100, negative grade, or invalid text is rejected.
- Teacher cannot change an enrollment in another teacher's course.
- Student sees "Not published" when `final_grade` is NULL.

## E. Statistics
Generate snapshots for a course containing at least one module, assignment,
MCQ, short-answer and essay question.
- Verify one course snapshot is inserted.
- Verify one snapshot per course assignment.
- Verify module snapshots use assignments linked through `module_assignment`.
- Verify question snapshots include questions used in course assignments.
- Verify attempt count includes ungraded attempts.
- Verify average and success rate use scored attempts only.
- Verify zero-point questions do not divide by zero.
- Generate a second time and confirm earlier snapshots remain.

## F. Database integrity
- Confirm all writes satisfy the original CHECK and FOREIGN KEY constraints.
- Confirm no CREATE, ALTER, DROP or DELETE schema operation is required.
- Confirm transactions roll back if snapshot generation fails.
