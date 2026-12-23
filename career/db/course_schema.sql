-- CareerFlow P6-C6 schema: course import drafts and confirmed course tables.
-- Apply after planning_schema.sql on an existing database; all statements are repeatable.
-- Only CREATE TABLE IF NOT EXISTS: no existing schedule row is altered.

CREATE TABLE IF NOT EXISTS course_drafts (
    draft_id              VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    revision              INT UNSIGNED NOT NULL,
    status                VARCHAR(16) NOT NULL,
    draft_json            JSON NOT NULL,
    created_at            DATETIME(6) NOT NULL,
    updated_at            DATETIME(6) NOT NULL,
    expires_at            DATETIME(6) NOT NULL,
    confirmed_table_id    VARCHAR(64) COLLATE utf8mb4_0900_bin NULL,
    PRIMARY KEY (draft_id),
    KEY idx_course_drafts_status (status, expires_at),
    CONSTRAINT chk_course_draft_status CHECK (status IN ('active','confirmed','cancelled'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS course_tables (
    table_id              VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    revision              INT UNSIGNED NOT NULL,
    table_json            JSON NOT NULL,
    schedule_item_count   INT UNSIGNED NOT NULL DEFAULT 0,
    created_at            DATETIME(6) NOT NULL,
    updated_at            DATETIME(6) NOT NULL,
    PRIMARY KEY (table_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS course_table_schedules (
    table_id              VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    item_id               VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    entry_id              VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    occurrence_date       DATE NOT NULL,
    PRIMARY KEY (table_id, item_id),
    UNIQUE KEY uk_course_table_schedule_item (item_id),
    KEY idx_course_table_schedule_entry (table_id, entry_id),
    CONSTRAINT fk_course_schedule_table FOREIGN KEY (table_id)
        REFERENCES course_tables (table_id) ON DELETE CASCADE,
    CONSTRAINT fk_course_schedule_item FOREIGN KEY (item_id)
        REFERENCES schedules (item_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;