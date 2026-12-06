/**********************************************************************************
 * CSC 3326                         Database Systems                    Fall 2026 *
 *                                                                                *
 * PostgreSQL script to create schola database                                    *
 *                                                                                *
 * Team: El Habra, Souiss, Souane, Armel, Ben Touhami , last updated: Nov 28, 2026 *                                          *
 * Usage: psql -v ON_ERROR_STOP=1 -a -f create_database_4nf.sql -U mydb            *
 **********************************************************************************/

-- (Re)create the LMS database
\c postgres
DROP DATABASE IF EXISTS lms;
CREATE DATABASE lms;
\c lms


-- ============================================================================
-- 1. ACCOUNTS AND ROLES
-- ============================================================================

CREATE TABLE login (
    login_id      INT PRIMARY KEY,
    email         VARCHAR(254) NOT NULL UNIQUE,
    username      VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(100) NOT NULL,
    is_active     SMALLINT NOT NULL DEFAULT 1,
    CONSTRAINT chk_login_active CHECK (is_active IN (0, 1))
);

CREATE TABLE person (
    per_id        INT PRIMARY KEY,
    login_id      INT NOT NULL UNIQUE,
    per_fname     VARCHAR(100) NOT NULL,
    per_lname     VARCHAR(100) NOT NULL,
    name_origin   VARCHAR(20) NOT NULL,
    date_of_birth DATE NOT NULL,
    phone         VARCHAR(13) NOT NULL UNIQUE,
    CONSTRAINT chk_name_origin CHECK (
        name_origin IN ('Moroccan', 'Other African', 'International')
    ),
    CONSTRAINT person_login FOREIGN KEY (login_id) REFERENCES login(login_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE student (
    per_id         INT PRIMARY KEY,
    std_major      VARCHAR(100),
    student_number VARCHAR(12) NOT NULL UNIQUE,
    CONSTRAINT is_student FOREIGN KEY (per_id) REFERENCES person(per_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE teacher (
    per_id         INT PRIMARY KEY,
    tch_speciality VARCHAR(100),
    department     VARCHAR(100) NOT NULL,
    hire_date      DATE NOT NULL,
    CONSTRAINT is_teacher FOREIGN KEY (per_id) REFERENCES person(per_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- ============================================================================
-- 2. COURSE CATALOG, OFFERINGS, ENROLLMENTS, MODULES, AND MATERIALS
-- ============================================================================

CREATE TABLE course_catalog (
    code        VARCHAR(12) PRIMARY KEY,
    title       VARCHAR(100) NOT NULL,
    description VARCHAR(500),
    credits     SMALLINT NOT NULL,
    CONSTRAINT chk_catalog_credits CHECK (credits IN (3, 4))
);

-- Each course row is a specific offering. A catalog code can be used in
-- different years, semesters, and sections without repeating title/credits.
CREATE TABLE course (
    course_id   INT PRIMARY KEY,
    code        VARCHAR(12) NOT NULL,
    teacher_id  INT NOT NULL,
    semester    VARCHAR(20) NOT NULL,
    year        SMALLINT NOT NULL,
    section     VARCHAR(10) NOT NULL DEFAULT '01',
    capacity    SMALLINT NOT NULL,
    is_archived SMALLINT NOT NULL DEFAULT 0,
    CONSTRAINT chk_course_archived CHECK (is_archived IN (0, 1)),
    CONSTRAINT chk_course_capacity CHECK (capacity BETWEEN 36 AND 45),
    CONSTRAINT uq_course_offering UNIQUE (code, semester, year, section),
    CONSTRAINT course_catalog_code FOREIGN KEY (code) REFERENCES course_catalog(code)
        ON UPDATE CASCADE,
    CONSTRAINT course_teacher FOREIGN KEY (teacher_id) REFERENCES teacher(per_id)
        ON UPDATE CASCADE
);

CREATE TABLE enrollment (
    enrollment_id   INT PRIMARY KEY,
    student_id      INT NOT NULL,
    course_id       INT NOT NULL,
    enrollment_date DATE NOT NULL,
    seat_number     SMALLINT NOT NULL,
    status          VARCHAR(20) NOT NULL,
    final_grade     DECIMAL(5,2),
    CONSTRAINT chk_final_grade CHECK (final_grade BETWEEN 0 AND 100),
    CONSTRAINT chk_seat_number CHECK (seat_number BETWEEN 1 AND 45),
    CONSTRAINT uq_enrollment UNIQUE (student_id, course_id),
    CONSTRAINT uq_course_seat UNIQUE (course_id, seat_number),
    CONSTRAINT enrolled_student FOREIGN KEY (student_id) REFERENCES student(per_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT enrollment_course FOREIGN KEY (course_id) REFERENCES course(course_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE course_assistant (
    assistant_id INT PRIMARY KEY,
    student_id   INT NOT NULL,
    course_id    INT NOT NULL,
    job_type     VARCHAR(30) NOT NULL,
    start_date   DATE NOT NULL,
    end_date     DATE,
    CONSTRAINT chk_assistant_dates CHECK (end_date IS NULL OR end_date >= start_date),
    CONSTRAINT uq_assistant UNIQUE (student_id, course_id),
    CONSTRAINT assistant_student FOREIGN KEY (student_id) REFERENCES student(per_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT assistant_course FOREIGN KEY (course_id) REFERENCES course(course_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE module (
    module_id INT PRIMARY KEY,
    course_id INT NOT NULL,
    title     VARCHAR(100) NOT NULL,
    CONSTRAINT module_course FOREIGN KEY (course_id) REFERENCES course(course_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE resource (
    resource_id INT PRIMARY KEY,
    course_id   INT NOT NULL,
    title       VARCHAR(100) NOT NULL,
    description VARCHAR(500),
    type        VARCHAR(30) NOT NULL,
    content     VARCHAR(1000) NOT NULL,
    upload_date DATE NOT NULL,
    CONSTRAINT chk_resource_type CHECK (type IN ('pdf', 'video', 'link', 'document')),
    CONSTRAINT resource_course FOREIGN KEY (course_id) REFERENCES course(course_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- Optional module placement has its own table. Using resource_id as PK means
-- a resource may belong to ZERO OR ONE module, as in the original model.
CREATE TABLE module_resource (
    resource_id INT PRIMARY KEY,
    module_id   INT NOT NULL,
    CONSTRAINT module_resource_resource FOREIGN KEY (resource_id) REFERENCES resource(resource_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT module_resource_module FOREIGN KEY (module_id) REFERENCES module(module_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE assignment (
    assign_id     INT PRIMARY KEY,
    course_id     INT NOT NULL,
    title         VARCHAR(100) NOT NULL,
    description   VARCHAR(500),
    due_at        VARCHAR(26) NOT NULL,
    maximum_score DECIMAL(6,2) NOT NULL,
    type          VARCHAR(30) NOT NULL,
    status        VARCHAR(20) NOT NULL,
    CONSTRAINT chk_assignment_due_at CHECK (due_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT chk_assignment_type CHECK (type IN ('Quiz', 'Homework', 'Case', 'Project')),
    CONSTRAINT chk_maximum_score CHECK (maximum_score BETWEEN 0 AND 9999.99),
    CONSTRAINT assignment_course FOREIGN KEY (course_id) REFERENCES course(course_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE module_assignment (
    assign_id INT PRIMARY KEY,
    module_id INT NOT NULL,
    CONSTRAINT module_assignment_assignment FOREIGN KEY (assign_id) REFERENCES assignment(assign_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT module_assignment_module FOREIGN KEY (module_id) REFERENCES module(module_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- ============================================================================
-- 3. QUESTIONS, TYPES, ANSWERS, SUBMISSIONS, AND ATTEMPTS
-- ============================================================================

CREATE TABLE question (
    question_id       INT PRIMARY KEY,
    author_teacher_id INT NOT NULL,
    question_text     VARCHAR(2000) NOT NULL,
    difficulty        VARCHAR(20) NOT NULL,
    points            DECIMAL(6,2) NOT NULL,
    grading_rubric    VARCHAR(1000),
    CONSTRAINT chk_question_difficulty CHECK (difficulty IN ('Easy', 'Medium', 'Hard')),
    CONSTRAINT chk_question_points CHECK (points BETWEEN 0 AND 9999.99),
    CONSTRAINT question_author FOREIGN KEY (author_teacher_id) REFERENCES teacher(per_id)
        ON UPDATE CASCADE
);

CREATE TABLE mcq_question (
    question_id             INT PRIMARY KEY,
    allows_multiple_answers SMALLINT NOT NULL,
    CONSTRAINT chk_multiple_answers CHECK (allows_multiple_answers IN (0, 1)),
    CONSTRAINT is_mcq_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE short_answer_question (
    question_id  INT PRIMARY KEY,
    model_answer VARCHAR(2000) NOT NULL,
    CONSTRAINT is_short_answer_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE essay_question (
    question_id INT PRIMARY KEY,
    min_words   SMALLINT,
    max_words   SMALLINT,
    CONSTRAINT is_essay_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_min_words CHECK (min_words BETWEEN 0 AND 32767),
    CONSTRAINT chk_max_words CHECK (max_words BETWEEN 0 AND 32767),
    CONSTRAINT chk_word_range CHECK (
        min_words IS NULL OR max_words IS NULL OR max_words >= min_words
    )
);

CREATE TABLE question_option (
    option_id    INT PRIMARY KEY,
    question_id  INT NOT NULL,
    option_label VARCHAR(10) NOT NULL,
    option_text  VARCHAR(500) NOT NULL,
    is_correct   SMALLINT NOT NULL,
    CONSTRAINT chk_option_correct CHECK (is_correct IN (0, 1)),
    CONSTRAINT uq_question_option_label UNIQUE (question_id, option_label),
    CONSTRAINT option_for_mcq FOREIGN KEY (question_id) REFERENCES mcq_question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE accepted_answer (
    accepted_answer_id INT PRIMARY KEY,
    question_id        INT NOT NULL,
    answer_text        VARCHAR(500) NOT NULL,
    CONSTRAINT accepted_for_short_answer FOREIGN KEY (question_id)
        REFERENCES short_answer_question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE assignment_question (
    assign_id   INT NOT NULL,
    question_id INT NOT NULL,
    position    SMALLINT NOT NULL,
    PRIMARY KEY (assign_id, question_id),
    CONSTRAINT chk_position CHECK (position BETWEEN 1 AND 32767),
    CONSTRAINT uq_question_position UNIQUE (assign_id, position),
    CONSTRAINT aq_assignment FOREIGN KEY (assign_id) REFERENCES assignment(assign_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT aq_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE submission (
    submission_id INT PRIMARY KEY,
    enrollment_id INT NOT NULL,
    assign_id     INT NOT NULL,
    submitted_at  VARCHAR(26),
    status        VARCHAR(20) NOT NULL,
    ai_score      DECIMAL(6,2),
    final_score   DECIMAL(6,2),
    CONSTRAINT uq_submission UNIQUE (enrollment_id, assign_id),
    CONSTRAINT chk_submission_submitted_at CHECK (submitted_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT chk_submission_ai_score CHECK (ai_score BETWEEN 0 AND 9999.99),
    CONSTRAINT chk_submission_final_score CHECK (final_score BETWEEN 0 AND 9999.99),
    CONSTRAINT chk_submission_status CHECK (status IN ('Graded', 'Submitted')),
    CONSTRAINT chk_final_score_status CHECK (
        (status = 'Graded' AND final_score IS NOT NULL)
        OR (status = 'Submitted' AND final_score IS NULL)
    ),
    CONSTRAINT submission_enrollment FOREIGN KEY (enrollment_id) REFERENCES enrollment(enrollment_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT submission_assignment FOREIGN KEY (assign_id) REFERENCES assignment(assign_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE attempt (
    attempt_id     INT PRIMARY KEY,
    submission_id  INT NOT NULL,
    question_id    INT NOT NULL,
    attempt_number SMALLINT NOT NULL,
    answer_text    VARCHAR(2000),
    is_correct     SMALLINT,
    ai_score       DECIMAL(6,2),
    final_score    DECIMAL(6,2),
    time_spent     INT,
    attempted_at   VARCHAR(26) NOT NULL,
    CONSTRAINT chk_attempt_correct CHECK (is_correct IN (0, 1)),
    CONSTRAINT uq_attempt_number UNIQUE (submission_id, question_id, attempt_number),
    CONSTRAINT chk_attempt_attempted_at CHECK (attempted_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT chk_attempt_number CHECK (attempt_number BETWEEN 1 AND 32767),
    CONSTRAINT chk_attempt_ai_score CHECK (ai_score BETWEEN 0 AND 9999.99),
    CONSTRAINT chk_attempt_final_score CHECK (final_score BETWEEN 0 AND 9999.99),
    CONSTRAINT chk_time_spent CHECK (time_spent BETWEEN 0 AND 2147483647),
    CONSTRAINT attempt_submission FOREIGN KEY (submission_id) REFERENCES submission(submission_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT attempt_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- No repeated question_id: attempt and option each determine their question.
CREATE TABLE attempt_selected_option (
    attempt_id INT NOT NULL,
    option_id  INT NOT NULL,
    PRIMARY KEY (attempt_id, option_id),
    CONSTRAINT selection_attempt FOREIGN KEY (attempt_id) REFERENCES attempt(attempt_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT selection_option FOREIGN KEY (option_id) REFERENCES question_option(option_id)
        ON UPDATE CASCADE
);

-- ============================================================================
-- 4. AI-ASSISTED HINTS AND AUTHORING
-- ============================================================================

CREATE TABLE hint_authoring_session (
    session_id  INT PRIMARY KEY,
    question_id INT NOT NULL,
    teacher_id  INT NOT NULL,
    started_at  VARCHAR(26) NOT NULL,
    status      VARCHAR(20) NOT NULL,
    CONSTRAINT chk_session_started_at CHECK (started_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT session_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT session_teacher FOREIGN KEY (teacher_id) REFERENCES teacher(per_id)
        ON UPDATE CASCADE
);

CREATE TABLE hint (
    hint_id    INT PRIMARY KEY,
    question_id INT NOT NULL,
    hint_level SMALLINT NOT NULL,
    content    VARCHAR(2000) NOT NULL,
    source     VARCHAR(100) NOT NULL,
    CONSTRAINT chk_hint_level CHECK (hint_level BETWEEN 1 AND 3),
    CONSTRAINT hint_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- A hint may optionally be generated by one session, and vice versa.
CREATE TABLE hint_session_output (
    hint_id    INT PRIMARY KEY,
    session_id INT NOT NULL UNIQUE,
    CONSTRAINT output_hint FOREIGN KEY (hint_id) REFERENCES hint(hint_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT output_session FOREIGN KEY (session_id) REFERENCES hint_authoring_session(session_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE hint_authoring_log (
    log_id      INT PRIMARY KEY,
    session_id  INT NOT NULL,
    turn_number SMALLINT NOT NULL,
    speaker     VARCHAR(30) NOT NULL,
    message     VARCHAR(2000) NOT NULL,
    logged_at   VARCHAR(26) NOT NULL,
    CONSTRAINT chk_log_logged_at CHECK (logged_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT chk_turn_number CHECK (turn_number BETWEEN 1 AND 32767),
    CONSTRAINT uq_log_turn UNIQUE (session_id, turn_number),
    CONSTRAINT log_session FOREIGN KEY (session_id) REFERENCES hint_authoring_session(session_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE hint_request (
    request_id    INT PRIMARY KEY,
    submission_id INT NOT NULL,
    hint_id       INT NOT NULL,
    requested_at  VARCHAR(26) NOT NULL,
    CONSTRAINT chk_request_requested_at CHECK (requested_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT request_submission FOREIGN KEY (submission_id) REFERENCES submission(submission_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT request_hint FOREIGN KEY (hint_id) REFERENCES hint(hint_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- Optional attempt context is separated so attempt_id does not redundantly
-- determine submission_id inside HINT_REQUEST.
CREATE TABLE hint_request_attempt (
    request_id INT PRIMARY KEY,
    attempt_id INT NOT NULL,
    CONSTRAINT request_attempt_link FOREIGN KEY (request_id) REFERENCES hint_request(request_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT request_attempt FOREIGN KEY (attempt_id) REFERENCES attempt(attempt_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE hint_feedback (
    feedback_id INT PRIMARY KEY,
    hint_id     INT NOT NULL,
    teacher_id  INT NOT NULL,
    rating      SMALLINT NOT NULL,
    comment     VARCHAR(1000),
    created_at  VARCHAR(26) NOT NULL,
    CONSTRAINT chk_feedback_created_at CHECK (created_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT chk_rating CHECK (rating BETWEEN 1 AND 5),
    CONSTRAINT feedback_hint FOREIGN KEY (hint_id) REFERENCES hint(hint_id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT feedback_teacher FOREIGN KEY (teacher_id) REFERENCES teacher(per_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- ============================================================================
-- 5. FOUR INDEPENDENT, TIME-STAMPED PERFORMANCE SNAPSHOT TYPES
-- ============================================================================

CREATE TABLE course_statistics (
    course_stat_id     INT PRIMARY KEY,
    course_id          INT NOT NULL,
    average_score      DECIMAL(5,2),
    success_rate       DECIMAL(5,2),
    number_of_attempts INT NOT NULL,
    generated_at       VARCHAR(26) NOT NULL,
    CONSTRAINT chk_course_generated_at CHECK (generated_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT uq_course_statistics UNIQUE (course_id, generated_at),
    CONSTRAINT chk_course_avg CHECK (average_score BETWEEN 0 AND 100),
    CONSTRAINT chk_course_success CHECK (success_rate BETWEEN 0 AND 100),
    CONSTRAINT chk_course_attempts CHECK (number_of_attempts BETWEEN 0 AND 2147483647),
    CONSTRAINT course_statistics_course FOREIGN KEY (course_id) REFERENCES course(course_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE assignment_statistics (
    assign_stat_id     INT PRIMARY KEY,
    assign_id          INT NOT NULL,
    average_score      DECIMAL(5,2),
    success_rate       DECIMAL(5,2),
    number_of_attempts INT NOT NULL,
    generated_at       VARCHAR(26) NOT NULL,
    CONSTRAINT chk_assignment_generated_at CHECK (generated_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT uq_assignment_statistics UNIQUE (assign_id, generated_at),
    CONSTRAINT chk_assignment_avg CHECK (average_score BETWEEN 0 AND 100),
    CONSTRAINT chk_assignment_success CHECK (success_rate BETWEEN 0 AND 100),
    CONSTRAINT chk_assignment_attempts CHECK (number_of_attempts BETWEEN 0 AND 2147483647),
    CONSTRAINT assignment_statistics_assignment FOREIGN KEY (assign_id) REFERENCES assignment(assign_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE module_statistics (
    module_stat_id     INT PRIMARY KEY,
    module_id          INT NOT NULL,
    average_score      DECIMAL(5,2),
    success_rate       DECIMAL(5,2),
    number_of_attempts INT NOT NULL,
    generated_at       VARCHAR(26) NOT NULL,
    CONSTRAINT chk_module_generated_at CHECK (generated_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT uq_module_statistics UNIQUE (module_id, generated_at),
    CONSTRAINT chk_module_avg CHECK (average_score BETWEEN 0 AND 100),
    CONSTRAINT chk_module_success CHECK (success_rate BETWEEN 0 AND 100),
    CONSTRAINT chk_module_attempts CHECK (number_of_attempts BETWEEN 0 AND 2147483647),
    CONSTRAINT module_statistics_module FOREIGN KEY (module_id) REFERENCES module(module_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE TABLE question_statistics (
    question_stat_id   INT PRIMARY KEY,
    question_id        INT NOT NULL,
    average_score      DECIMAL(5,2),
    success_rate       DECIMAL(5,2),
    number_of_attempts INT NOT NULL,
    generated_at       VARCHAR(26) NOT NULL,
    CONSTRAINT chk_question_generated_at CHECK (generated_at LIKE '____-__-__ __:__:__.______'),
    CONSTRAINT uq_question_statistics UNIQUE (question_id, generated_at),
    CONSTRAINT chk_question_avg CHECK (average_score BETWEEN 0 AND 100),
    CONSTRAINT chk_question_success CHECK (success_rate BETWEEN 0 AND 100),
    CONSTRAINT chk_question_attempts CHECK (number_of_attempts BETWEEN 0 AND 2147483647),
    CONSTRAINT question_statistics_question FOREIGN KEY (question_id) REFERENCES question(question_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

-- ============================================================================
-- BUSINESS RULES
-- ============================================================================
-- Primary keys, foreign keys, the 13 composite UNIQUE constraints, and
-- the submission score/status rule are enforced in the CREATE TABLE blocks.
--
-- The following cross-table rules still require application validation;
-- the simple foreign keys and row-level CHECKs above do not enforce them:
--   Each person has exactly one role (student or teacher).
--   Each question has exactly one subtype (MCQ, short answer, or essay).
--   A module and its linked resource or assignment belong to the same course.
--   A submission's enrollment and assignment belong to the same course.
--   An attempt's question belongs to the assignment being submitted.
--   A selected option belongs to the question being attempted.
--   A hint and its authoring session target the same question.
--   A hint request and its linked attempt belong to the same submission.
--   A requested hint targets a question in the submitted assignment.
