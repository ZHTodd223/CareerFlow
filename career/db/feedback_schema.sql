-- CareerFlow P6-B1 MySQL schema：投递反馈（可重复执行，不清空数据）。
-- 只新增一张表；不修改 A2 的 applications / application_status_events / materials /
-- job_favorites，也不复制状态历史。反馈与状态事件是两件不同的事实：
-- 反馈可以晚于状态变化补录，也可以发生在终态之后，且从不改变投递状态。

CREATE TABLE IF NOT EXISTS application_feedback (
    -- seq 只用于稳定排序：同一 occurred_at（连续写入常落在同一毫秒）时按写入顺序返回，
    -- 与内存实现的 dict 插入顺序一致。
    seq            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    feedback_id    CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    application_id CHAR(36)      COLLATE utf8mb4_0900_bin NOT NULL,
    user_id        VARCHAR(64)   COLLATE utf8mb4_0900_bin NOT NULL DEFAULT 'local',
    source         VARCHAR(16)   NOT NULL,
    content        VARCHAR(2000) NOT NULL,
    related_status VARCHAR(32)   NULL,
    occurred_at    DATETIME(6)   NOT NULL,
    created_at     DATETIME(6)   NOT NULL,
    PRIMARY KEY (feedback_id),
    UNIQUE KEY uk_feedback_seq (seq),
    KEY idx_feedback_application (application_id, occurred_at, seq),
    CONSTRAINT fk_feedback_application FOREIGN KEY (application_id)
        REFERENCES applications (application_id),
    CONSTRAINT chk_feedback_source CHECK (
        source IN ('recruiter','self_review','unknown')
    ),
    CONSTRAINT chk_feedback_related_status CHECK (
        related_status IS NULL OR related_status IN
            ('draft','submitted','interviewing','offered','rejected','cancelled')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;