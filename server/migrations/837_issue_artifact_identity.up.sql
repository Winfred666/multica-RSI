CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_issue_artifact_identity
ON attachment (issue_id, filename) WHERE artifact_revision IS NOT NULL;
