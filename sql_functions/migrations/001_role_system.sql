-- =============================================================================
-- Migration 001: Role System
-- Description: Adds role hierarchy, chatroom types, team assignment,
--              document priority weighting, page citations, AI summaries,
--              and LLM evaluation logging.
-- Run order matters — do not reorder sections.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- STEP 1: Create teams table
-- Must exist before chatrooms references it via team_id.
-- -----------------------------------------------------------------------------
CREATE TABLE teams (
    team_id       UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR     NOT NULL,
    supervisor_id UUID        NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- -----------------------------------------------------------------------------
-- STEP 2: Alter chatrooms — add chatroom_type and team_id
-- Existing chatrooms default to 'TEAM', team_id = NULL.
-- -----------------------------------------------------------------------------
ALTER TABLE chatrooms
    ADD COLUMN chatroom_type VARCHAR NOT NULL DEFAULT 'TEAM'
        CHECK (chatroom_type IN ('GLOBAL_BROADCAST', 'TEAM', 'INDIVIDUAL')),
    ADD COLUMN team_id UUID REFERENCES teams(team_id) ON DELETE SET NULL;


-- -----------------------------------------------------------------------------
-- STEP 3: Alter users — add role
-- Existing users default to 'student'.
-- After running, manually UPDATE coordinator and supervisor accounts.
-- -----------------------------------------------------------------------------
ALTER TABLE users
    ADD COLUMN role VARCHAR NOT NULL DEFAULT 'student'
        CHECK (role IN ('coordinator', 'supervisor', 'student'));


-- -----------------------------------------------------------------------------
-- STEP 4: Alter members — add role_in_room
-- Existing members default to 'member'.
-- Data migration in Step 10 sets chatroom creators to 'owner'.
-- -----------------------------------------------------------------------------
ALTER TABLE members
    ADD COLUMN role_in_room VARCHAR NOT NULL DEFAULT 'member'
        CHECK (role_in_room IN ('owner', 'member', 'readonly'));


-- -----------------------------------------------------------------------------
-- STEP 5: Alter documents — add uploader_role and priority_weight
-- Existing documents default to 'student' / 1.0.
-- Data migration in Step 10 backfills from users.role.
-- -----------------------------------------------------------------------------
ALTER TABLE documents
    ADD COLUMN uploader_role   VARCHAR NOT NULL DEFAULT 'student'
        CHECK (uploader_role IN ('coordinator', 'supervisor', 'student')),
    ADD COLUMN priority_weight FLOAT   NOT NULL DEFAULT 1.0;


-- -----------------------------------------------------------------------------
-- STEP 6: Alter chunks — add page_number for PDF citation support
-- Existing chunks get NULL (old chunks will not produce page citations).
-- New chunks populated by pdf_pipeline.py and image_pipeline.py.
-- -----------------------------------------------------------------------------
ALTER TABLE chunks
    ADD COLUMN page_number INTEGER;


-- -----------------------------------------------------------------------------
-- STEP 7: Create ai_summaries table
-- One summary per chatroom per week (whole team's messages summarised).
-- student_content is the student-edited version; ai_content is immutable.
-- edited_by tracks which user last edited the student version.
-- -----------------------------------------------------------------------------
CREATE TABLE ai_summaries (
    summary_id      UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    chatroom_id     UUID        NOT NULL REFERENCES chatrooms(chatroom_id) ON DELETE CASCADE,
    week_start      DATE        NOT NULL,
    week_end        DATE        NOT NULL,
    ai_content      TEXT        NOT NULL,
    student_content TEXT,
    edited_by       UUID        REFERENCES users(user_id) ON DELETE SET NULL,
    status          VARCHAR     NOT NULL DEFAULT 'generated'
                        CHECK (status IN ('generated', 'edited')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (chatroom_id, week_start)
);


-- -----------------------------------------------------------------------------
-- STEP 8: Create llm_evaluations table
-- Local-only evaluation log. Not exposed via frontend.
-- Stores side-by-side GPT vs Gemini responses and scores.
-- -----------------------------------------------------------------------------
CREATE TABLE llm_evaluations (
    evaluation_id   UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    chatroom_id     UUID        REFERENCES chatrooms(chatroom_id) ON DELETE SET NULL,
    query           TEXT        NOT NULL,
    gpt_response    TEXT,
    gemini_response TEXT,
    gpt_score       FLOAT,
    gemini_score    FLOAT,
    winner          VARCHAR     CHECK (winner IN ('gpt', 'gemini', 'tie')),
    eval_method     VARCHAR     NOT NULL DEFAULT 'llm_judge'
                        CHECK (eval_method IN ('llm_judge', 'heuristic')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- -----------------------------------------------------------------------------
-- STEP 9: Seed global broadcast chatroom
-- Only one GLOBAL_BROADCAST chatroom should ever exist.
-- Dynamically uses the first coordinator as creator.
-- Coordinators → owner, supervisors → member, students → readonly.
-- Run after coordinator and supervisor roles are set in users table.
-- -----------------------------------------------------------------------------

-- Create the chatroom using the first coordinator as creator
INSERT INTO chatrooms (name, chatroom_type, creator_id)
SELECT 'Announcements', 'GLOBAL_BROADCAST', user_id
FROM users WHERE role = 'coordinator' LIMIT 1;

-- Add all coordinators as owners (full write access)
INSERT INTO members (user_id, chatroom_id, role_in_room)
SELECT u.user_id, c.chatroom_id, 'owner'
FROM users u
CROSS JOIN chatrooms c
WHERE c.chatroom_type = 'GLOBAL_BROADCAST'
  AND u.role = 'coordinator';

-- Add all supervisors as members (can write to broadcast)
INSERT INTO members (user_id, chatroom_id, role_in_room)
SELECT u.user_id, c.chatroom_id, 'member'
FROM users u
CROSS JOIN chatrooms c
WHERE c.chatroom_type = 'GLOBAL_BROADCAST'
  AND u.role = 'supervisor';

-- Add all students as readonly (read only)
INSERT INTO members (user_id, chatroom_id, role_in_room)
SELECT u.user_id, c.chatroom_id, 'readonly'
FROM users u
CROSS JOIN chatrooms c
WHERE c.chatroom_type = 'GLOBAL_BROADCAST'
  AND u.role = 'student';


-- -----------------------------------------------------------------------------
-- STEP 10: Data migrations
-- Run after Steps 1-9 are complete and coordinator/supervisor roles are set.
-- -----------------------------------------------------------------------------

-- Set existing chatroom creators to 'owner' in members
UPDATE members m
SET role_in_room = 'owner'
FROM chatrooms c
WHERE m.chatroom_id = c.chatroom_id
  AND m.user_id = c.creator_id;

-- Backfill documents.uploader_role and priority_weight from users.role
-- Run this AFTER manually updating coordinator/supervisor roles in users table
UPDATE documents d
SET uploader_role   = u.role,
    priority_weight = CASE u.role
        WHEN 'coordinator' THEN 2.0
        WHEN 'supervisor'  THEN 2.0
        ELSE 1.0
    END
FROM users u
WHERE d.uploader_id = u.user_id;
