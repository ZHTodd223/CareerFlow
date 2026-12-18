-- CareerFlow A2 MySQL schema (approved 2026-12-18).
-- Identifier columns use utf8mb4_0900_bin so case/space equality matches Python strings
-- and MySQL default case-insensitive collation cannot merge distinct job identities.

CREATE TABLE IF NOT EXISTS applications (
    application_id      CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    user_id             VARCHAR(64)   COLLATE utf8mb4_0900_bin NOT NULL DEFAULT 'local',
    job_source          VARCHAR(64)   COLLATE utf8mb4_0900_bin NOT NULL,
    job_source_job_id   VARCHAR(255)  COLLATE utf8mb4_0900_bin NOT NULL,
    job_title           VARCHAR(255)  NOT NULL,
    job_company         VARCHAR(255)  NOT NULL,
    job_snapshot_json   JSON          NOT NULL,
    status              VARCHAR(32)   NOT NULL,
    source              VARCHAR(32)   NOT NULL,
    resume_confirmed_at DATETIME(6)   NULL,
    note                TEXT          NOT NULL,
    created_at          DATETIME(6)   NOT NULL,
    updated_at          DATETIME(6)   NOT NULL,
    PRIMARY KEY (application_id),
    UNIQUE KEY uk_application_job (user_id, job_source, job_source_job_id),
    KEY idx_application_status (user_id, status, updated_at),
    CONSTRAINT chk_applications_status CHECK (
        status IN ('draft','submitted','interviewing','offered','rejected','cancelled')
    ),
    CONSTRAINT chk_applications_source CHECK (source IN ('manual','simulated','external'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS application_status_events (
    event_id       BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    application_id CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    from_status    VARCHAR(32)   NULL,
    to_status      VARCHAR(32)   NOT NULL,
    reason         VARCHAR(500)  NOT NULL DEFAULT '',
    occurred_at    DATETIME(6)   NOT NULL,
    PRIMARY KEY (event_id),
    KEY idx_event_application (application_id, occurred_at, event_id),
    CONSTRAINT fk_event_application FOREIGN KEY (application_id)
        REFERENCES applications (application_id),
    CONSTRAINT chk_event_from CHECK (
        from_status IS NULL OR from_status IN ('draft','submitted','interviewing','offered','rejected','cancelled')
    ),
    CONSTRAINT chk_event_to CHECK (
        to_status IN ('submitted','interviewing','offered','rejected','cancelled')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS materials (
    material_id    CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    application_id CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    material_type  VARCHAR(32)   NOT NULL,
    version        INT UNSIGNED  NOT NULL,
    status         VARCHAR(16)   NOT NULL,
    record_json    JSON          NOT NULL,
    created_at     DATETIME(6)   NOT NULL,
    updated_at     DATETIME(6)   NOT NULL,
    PRIMARY KEY (material_id),
    KEY idx_material_application (application_id, updated_at),
    CONSTRAINT fk_material_application FOREIGN KEY (application_id)
        REFERENCES applications (application_id),
    CONSTRAINT chk_materials_type CHECK (
        material_type IN ('resume_suggestion','cover_letter','greeting','application_email','self_intro','interview_prep')
    ),
    CONSTRAINT chk_materials_status CHECK (status IN ('draft','confirmed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS job_favorites (
    user_id           VARCHAR(64)  COLLATE utf8mb4_0900_bin NOT NULL DEFAULT 'local',
    job_source        VARCHAR(64)  COLLATE utf8mb4_0900_bin NOT NULL,
    job_source_job_id VARCHAR(255) COLLATE utf8mb4_0900_bin NOT NULL,
    job_snapshot_json JSON         NOT NULL,
    created_at        DATETIME(6)  NOT NULL,
    PRIMARY KEY (user_id, job_source, job_source_job_id),
    KEY idx_favorite_user (user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
