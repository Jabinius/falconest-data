-- Compute Protocol 2.0 incremental grant for an existing worker account.
-- Run once as the Falconest migrator or RDS administrative account.

GRANT SELECT
ON falconest_documents.execution_profiles
TO 'falconest_worker'@'%';

FLUSH PRIVILEGES;
