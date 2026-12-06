CREATE DATABASE IF NOT EXISTS falconest_documents
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

USE falconest_documents;

CREATE TABLE IF NOT EXISTS jobs (
  id CHAR(36) NOT NULL,
  tenant_id VARCHAR(64) NOT NULL,
  idempotency_key VARCHAR(128) NOT NULL,
  input_bucket VARCHAR(128) NOT NULL,
  input_key VARCHAR(1024) NOT NULL,
  input_version_id VARCHAR(256) NULL,
  input_etag VARCHAR(128) NULL,
  input_sha256 CHAR(64) NULL,
  input_size_bytes BIGINT UNSIGNED NULL,
  framework VARCHAR(64) NOT NULL DEFAULT 'mineru',
  framework_version VARCHAR(64) NULL,
  mode VARCHAR(64) NOT NULL DEFAULT 'hybrid-high',
  output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1',
  status VARCHAR(32) NOT NULL DEFAULT 'QUEUED',
  priority INT NOT NULL DEFAULT 0,
  available_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  max_attempts SMALLINT UNSIGNED NOT NULL DEFAULT 3,
  attempt_count SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  lease_owner VARCHAR(128) NULL,
  lease_token CHAR(36) NULL,
  lease_expires_at DATETIME(6) NULL,
  progress_stage VARCHAR(32) NULL,
  progress_percent DECIMAL(5,2) NOT NULL DEFAULT 0,
  page_total INT UNSIGNED NULL,
  page_done INT UNSIGNED NULL,
  result_bucket VARCHAR(128) NULL,
  result_manifest_key VARCHAR(1024) NULL,
  error_code VARCHAR(64) NULL,
  error_message TEXT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  finished_at DATETIME(6) NULL,
  row_version BIGINT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uq_jobs_tenant_idempotency (tenant_id, idempotency_key),
  KEY ix_jobs_claim (status, available_at, priority, created_at),
  KEY ix_jobs_lease (status, lease_expires_at),
  KEY ix_jobs_tenant_created (tenant_id, created_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS workers (
  worker_id VARCHAR(128) NOT NULL,
  instance_id CHAR(36) NOT NULL,
  hostname VARCHAR(255) NOT NULL,
  worker_version VARCHAR(64) NOT NULL,
  capabilities JSON NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'ONLINE',
  current_job_id CHAR(36) NULL,
  started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  last_heartbeat_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (worker_id),
  KEY ix_workers_heartbeat (last_heartbeat_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS job_attempts (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  job_id CHAR(36) NOT NULL,
  attempt_no SMALLINT UNSIGNED NOT NULL,
  worker_id VARCHAR(128) NOT NULL,
  worker_instance_id CHAR(36) NOT NULL,
  lease_token CHAR(36) NOT NULL,
  status VARCHAR(32) NOT NULL,
  framework VARCHAR(64) NOT NULL,
  framework_version VARCHAR(64) NULL,
  mode VARCHAR(64) NOT NULL,
  output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1',
  started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  last_heartbeat_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  finished_at DATETIME(6) NULL,
  result_manifest_key VARCHAR(1024) NULL,
  metrics JSON NULL,
  error_code VARCHAR(64) NULL,
  error_message TEXT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_job_attempt (job_id, attempt_no),
  UNIQUE KEY uq_attempt_lease (lease_token),
  KEY ix_attempt_worker (worker_id, started_at),
  CONSTRAINT fk_attempt_job FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS job_events (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  job_id CHAR(36) NOT NULL,
  attempt_no SMALLINT UNSIGNED NULL,
  event_type VARCHAR(64) NOT NULL,
  from_status VARCHAR(32) NULL,
  to_status VARCHAR(32) NULL,
  actor VARCHAR(128) NOT NULL,
  detail JSON NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_events_job_created (job_id, created_at),
  CONSTRAINT fk_event_job FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB;
