-- CareerFlow L5-C MySQL schema (approved 2026-12-18).
-- Non-destructive and repeatable: only CREATE TABLE IF NOT EXISTS; does not alter A2/L4-C tables.
-- Identifier columns use utf8mb4_0900_bin so case/space equality matches Python strings.

CREATE TABLE IF NOT EXISTS schedules (
    item_id                 VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    title                   VARCHAR(200) NOT NULL,
    kind                    VARCHAR(32) NOT NULL,
    flexibility             VARCHAR(32) NOT NULL,
    start_at                DATETIME(6) NOT NULL,
    end_at                  DATETIME(6) NOT NULL,
    start_tz                VARCHAR(64) NOT NULL DEFAULT 'offset:0',
    end_tz                  VARCHAR(64) NOT NULL DEFAULT 'offset:0',
    location                VARCHAR(200) NOT NULL DEFAULT '',
    note                    VARCHAR(1000) NOT NULL DEFAULT '',
    linked_application_id   VARCHAR(128) COLLATE utf8mb4_0900_bin NULL,
    created_at              DATETIME(6) NOT NULL,
    updated_at              DATETIME(6) NOT NULL,
    PRIMARY KEY (item_id),
    KEY idx_schedule_time (start_at, end_at),
    CONSTRAINT chk_schedules_kind CHECK (kind IN ('course','exam','interview','personal','other')),
    CONSTRAINT chk_schedules_flexibility CHECK (flexibility IN ('fixed','negotiable','preferred'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- Single-row lock table; every schedule write transaction locks the same row.
CREATE TABLE IF NOT EXISTS schedule_write_locks (
    lock_name VARCHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    PRIMARY KEY (lock_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS schedule_mail_sources (
    item_id             VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    source_account_id   VARCHAR(128) COLLATE utf8mb4_0900_bin NOT NULL,
    source_mailbox      VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    source_event_id     VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    source_message_id   VARCHAR(512) NOT NULL DEFAULT '',
    created_at          DATETIME(6) NOT NULL,
    PRIMARY KEY (item_id),
    UNIQUE KEY uk_schedule_mail_source_event (source_account_id, source_mailbox, source_event_id),
    CONSTRAINT fk_schedule_mail_source_item FOREIGN KEY (item_id) REFERENCES schedules (item_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS planning_tasks (
    task_id              VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    task_json            JSON NOT NULL,
    source_account_id    VARCHAR(128) COLLATE utf8mb4_0900_bin NULL,
    source_mailbox       VARCHAR(255) COLLATE utf8mb4_0900_bin NULL,
    source_event_id      VARCHAR(255) COLLATE utf8mb4_0900_bin NULL,
    source_message_id    VARCHAR(512) NULL,
    event_index          INT NOT NULL DEFAULT 0,
    event_type           VARCHAR(32) NOT NULL DEFAULT '',
    created_at           DATETIME(6) NOT NULL,
    updated_at           DATETIME(6) NOT NULL,
    PRIMARY KEY (task_id),
    UNIQUE KEY uk_planning_task_event (source_account_id, source_mailbox, source_event_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS planning_reply_consumptions (
    operation_id          CHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    content_fingerprint   CHAR(64) COLLATE utf8mb4_0900_bin NOT NULL,
    task_id               VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    plan_version          INT UNSIGNED NOT NULL,
    communication_id      VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    source_account_id     VARCHAR(128) COLLATE utf8mb4_0900_bin NOT NULL,
    source_mailbox        VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    source_event_id       VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    source_message_id     VARCHAR(512) NOT NULL DEFAULT '',
    reply_type            VARCHAR(32) NOT NULL,
    proposed_time_json    JSON NULL,
    status                VARCHAR(32) NOT NULL DEFAULT 'pending',
    result_stage          VARCHAR(64) NOT NULL DEFAULT '',
    result_plan_version   INT UNSIGNED NULL,
    result_waiting_type   VARCHAR(64) NOT NULL DEFAULT '',
    result_outcome        VARCHAR(64) NOT NULL DEFAULT '',
    created_at            DATETIME(6) NOT NULL,
    updated_at            DATETIME(6) NOT NULL,
    PRIMARY KEY (operation_id),
    UNIQUE KEY uk_planning_reply_event (source_account_id, source_mailbox, source_event_id),
    KEY idx_planning_reply_task (task_id, status),
    CONSTRAINT chk_planning_reply_type CHECK (reply_type IN ('accept','reject','propose_new_time')),
    CONSTRAINT chk_planning_reply_status CHECK (status IN ('pending','applied','manual_review'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS planning_registrations (
    task_id               VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    schedule_item_id      VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    plan_version          INT UNSIGNED NOT NULL,
    registration_source   VARCHAR(32) NOT NULL,
    slot_json             JSON NOT NULL,
    registered_at         DATETIME(6) NOT NULL,
    created_at            DATETIME(6) NOT NULL,
    PRIMARY KEY (task_id),
    UNIQUE KEY uk_planning_registration_schedule (schedule_item_id),
    CONSTRAINT chk_planning_registration_source CHECK (registration_source IN ('no_conflict','recruiter_accepted'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
