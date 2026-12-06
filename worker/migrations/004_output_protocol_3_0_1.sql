-- Falconest unified output protocol 3.0.1 handshake.
-- Safe for MySQL 8.0.36 and preserves all existing tasks and attempts.

ALTER TABLE execution_profiles
  ADD COLUMN output_protocol_version VARCHAR(16)
  NULL
  AFTER mode;

ALTER TABLE jobs
  ADD COLUMN output_protocol_version VARCHAR(16)
  NULL
  AFTER mode;

ALTER TABLE job_attempts
  ADD COLUMN output_protocol_version VARCHAR(16)
  NULL
  AFTER mode;

-- Existing attempts and terminal jobs remain auditable as legacy protocol 3.0.
UPDATE job_attempts
SET output_protocol_version='3.0'
WHERE output_protocol_version IS NULL OR output_protocol_version='';

UPDATE jobs
SET output_protocol_version='3.0'
WHERE output_protocol_version IS NULL OR output_protocol_version='';

-- Profiles are switched only after the 0.4.0 Worker code is deployed.
UPDATE execution_profiles
SET output_protocol_version='3.0.1'
WHERE output_protocol_version IS NULL
   OR output_protocol_version IN ('', '3.0');

-- Unclaimed work can safely use the new immutable contract. Existing attempts
-- are never rewritten and active or terminal jobs retain their original version.
UPDATE jobs
SET output_protocol_version='3.0.1'
WHERE attempt_count=0
  AND status IN ('QUEUED','RETRY_WAIT');

ALTER TABLE execution_profiles
  MODIFY output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1';

ALTER TABLE jobs
  MODIFY output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1';

ALTER TABLE job_attempts
  MODIFY output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1';
