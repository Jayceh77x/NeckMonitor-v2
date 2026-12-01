-- NeckMonitor 云端建表脚本（接口契约 v1.4.2 §4），可重复执行
-- 用法：mysql < init_mysql.sql

CREATE DATABASE IF NOT EXISTS neckmon CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE neckmon;

CREATE TABLE IF NOT EXISTS app_user (
  id         BIGINT PRIMARY KEY AUTO_INCREMENT,
  open_id    VARCHAR(64) NOT NULL,
  nickname   VARCHAR(64) NOT NULL DEFAULT '',
  created_at DATETIME,
  UNIQUE KEY ix_app_user_open_id (open_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS device (
  device_id    VARCHAR(64) PRIMARY KEY,
  user_id      BIGINT,
  product_id   VARCHAR(64),
  fw_ver       VARCHAR(32),
  last_seen_at DATETIME,
  created_at   DATETIME,
  KEY ix_device_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS posture_event (
  id             BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id      VARCHAR(64) NOT NULL,
  session_id     VARCHAR(12) NULL,
  ts             INT NOT NULL,
  posture_class  SMALLINT NULL,
  bad_duration_s INT NOT NULL DEFAULT 0,
  pitch          INT NOT NULL DEFAULT 0,
  roll           INT NOT NULL DEFAULT 0,
  motion_var     INT NOT NULL DEFAULT 0,
  battery        SMALLINT NOT NULL DEFAULT 255,
  fw_ver         VARCHAR(32) NULL,
  trigger_type   SMALLINT NOT NULL,
  created_at     DATETIME,
  KEY ix_posture_event_device_ts (device_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS daily_stat (
  id         BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id  VARCHAR(64) NOT NULL,
  stat_date  DATE NOT NULL,
  total_s    INT NOT NULL DEFAULT 0,
  bad_s      INT NOT NULL DEFAULT 0,
  bad_ratio  FLOAT NOT NULL DEFAULT 0,
  avg_pitch  FLOAT NOT NULL DEFAULT 0,
  avg_roll   FLOAT NOT NULL DEFAULT 0,
  updated_at DATETIME,
  UNIQUE KEY uq_daily_stat_device_date (device_id, stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS advice (
  id               BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id        VARCHAR(64) NOT NULL,
  advice_text      VARCHAR(512) NOT NULL,
  level            INT NOT NULL DEFAULT 0,
  effect_pct       INT NULL,
  created_at       DATETIME,
  feedback_helpful SMALLINT NULL,
  feedback_note    VARCHAR(255) NULL,
  feedback_at      DATETIME NULL,
  KEY ix_advice_device (device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- posture_event 唯一约束（幂等：已存在则执行 SELECT 1 占位，不重复 ADD）
SET @idx := (
  SELECT COUNT(*) FROM information_schema.statistics
  WHERE table_schema = 'neckmon'
    AND table_name = 'posture_event'
    AND index_name = 'uq_posture_event_device_ts'
);
SET @ddl := IF(@idx = 0,
  'ALTER TABLE posture_event ADD UNIQUE KEY uq_posture_event_device_ts (device_id, ts)',
  'SELECT 1');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;