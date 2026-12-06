-- Run as an RDS administrative account after replacing passwords and hosts.
-- Never store real passwords in this file.
CREATE USER IF NOT EXISTS 'falconest_worker'@'%' IDENTIFIED BY 'REPLACE_ME';
CREATE USER IF NOT EXISTS 'falconest_website'@'%' IDENTIFIED BY 'REPLACE_ME';
CREATE USER IF NOT EXISTS 'falconest_migrator'@'%' IDENTIFIED BY 'REPLACE_ME';

GRANT SELECT, INSERT, UPDATE ON falconest_documents.jobs TO 'falconest_worker'@'%';
GRANT SELECT, INSERT, UPDATE ON falconest_documents.job_attempts TO 'falconest_worker'@'%';
GRANT SELECT, INSERT, UPDATE ON falconest_documents.workers TO 'falconest_worker'@'%';
GRANT SELECT, INSERT ON falconest_documents.job_events TO 'falconest_worker'@'%';
GRANT SELECT ON falconest_documents.execution_profiles TO 'falconest_worker'@'%';

GRANT SELECT, INSERT, UPDATE ON falconest_documents.jobs TO 'falconest_website'@'%';
GRANT SELECT ON falconest_documents.job_attempts TO 'falconest_website'@'%';
GRANT SELECT ON falconest_documents.workers TO 'falconest_website'@'%';
GRANT SELECT ON falconest_documents.job_events TO 'falconest_website'@'%';

GRANT ALL PRIVILEGES ON falconest_documents.* TO 'falconest_migrator'@'%';
