# Database coverage

All 34 tables in the existing November 28 normalized schema have a planned feature. Primary owners coordinate changes in shared tables with the other feature owners.

| Table | Website feature | Primary owner |
| --- | --- | --- |
| `login` | Institutional sign-in, bcrypt and active-account checks | Badreddine El Habra |
| `person` | Shared registration and profile details | Badreddine El Habra |
| `student` | Student specialization and registration | Badreddine El Habra |
| `teacher` | Teacher specialization and ownership | Badreddine El Habra |
| `hint` | Reusable approved hint levels | Badreddine El Habra |
| `hint_authoring_session` | Teacher-guided authoring and approval state | Badreddine El Habra |
| `hint_authoring_log` | Ordered teacher and assistant messages | Badreddine El Habra |
| `hint_session_output` | Link from a reviewed authoring session to its approved hint | Badreddine El Habra |
| `hint_feedback` | Teacher ratings and comments on approved hints | Badreddine El Habra |
| `course_catalog` | Browse reusable course descriptions and credits | Doae Souiss |
| `course` | Manage term offerings, sections, instructors and capacity | Doae Souiss |
| `enrollment` | My courses, roster, seats and course grades | Doae Souiss |
| `course_assistant` | Manage student assistant appointments and dates | Doae Souiss |
| `module` | Organize course units | Doae Souiss |
| `resource` | Maintain and display course learning materials | Doae Souiss |
| `module_resource` | Place resources in modules or display them course-wide | Doae Souiss |
| `assignment` | Manage assessments, deadlines, visibility and maximum scores | Razane Souane |
| `module_assignment` | Place assessments inside course modules | Razane Souane |
| `question` | Manage reusable prompts, points, difficulty and grading rubrics | Razane Souane |
| `mcq_question` | Choose single or multiple selection | Razane Souane |
| `short_answer_question` | Maintain the short-answer model answer | Razane Souane |
| `essay_question` | Maintain essay word bounds | Razane Souane |
| `question_option` | Edit labeled choices and the teacher-only answer key | Razane Souane |
| `accepted_answer` | Maintain accepted short-answer variants | Razane Souane |
| `assignment_question` | Select and order reusable questions in an assignment | Razane Souane |
| `submission` | Save working submissions and record hand-in | Amine Ben Touhami |
| `attempt` | Save and display numbered answers and practice retries | Amine Ben Touhami |
| `attempt_selected_option` | Save selections for a multiple-choice attempt | Amine Ben Touhami |
| `hint_request` | Record the reveal of an approved hint | Amine Ben Touhami |
| `hint_request_attempt` | Link a reveal to its relevant prior attempt | Amine Ben Touhami |
| `course_statistics` | Record dated offering performance | Yassine Armel |
| `module_statistics` | Record dated module performance | Yassine Armel |
| `assignment_statistics` | Record dated assessment performance | Yassine Armel |
| `question_statistics` | Record dated question difficulty and performance evidence | Yassine Armel |

See [team tasks](team_tasks.md) for shared reads and writes.
