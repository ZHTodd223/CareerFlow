-- CareerFlow L4-C application approval schema (2026-12-18).
-- Apply once after schema.sql by an operator; every statement is repeatable/non-destructive.
-- Does not alter A2 tables; does not clear existing data.
-- Identifier columns use utf8mb4_0900_bin to match A2 application/material identifiers.

CREATE TABLE IF NOT EXISTS application_approval_tasks (
    task_id              CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    application_id       CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    material_id          CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    material_version     INT UNSIGNED  NOT NULL,
    material_fingerprint CHAR(64)      COLLATE utf8mb4_0900_bin NOT NULL,
    action               VARCHAR(64)   NOT NULL DEFAULT 'submit_application',
    decision             VARCHAR(16)   NULL,
    decided_at           DATETIME(6)   NULL,
    created_at           DATETIME(6)   NOT NULL,
    PRIMARY KEY (task_id),
    KEY idx_approval_task_application (application_id, created_at),
    CONSTRAINT chk_approval_task_decision CHECK (
        decision IS NULL OR decision IN ('approved','rejected')
    ),
    CONSTRAINT chk_approval_task_action CHECK (action = 'submit_application')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS application_approval_receipts (
    task_id              CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    application_id       CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    material_id          CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    material_version     INT UNSIGNED  NOT NULL,
    material_fingerprint CHAR(64)      COLLATE utf8mb4_0900_bin NOT NULL,
    channel              VARCHAR(16)   NOT NULL DEFAULT 'simulated',
    submitted_at         DATETIME(6)   NOT NULL,
    message              VARCHAR(1000) NOT NULL,
    PRIMARY KEY (task_id),
    UNIQUE KEY uk_approval_receipt_application (application_id),
    CONSTRAINT fk_approval_receipt_task FOREIGN KEY (task_id)
        REFERENCES application_approval_tasks (task_id),
    CONSTRAINT chk_approval_receipt_channel CHECK (channel = 'simulated')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
