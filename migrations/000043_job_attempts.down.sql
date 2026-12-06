DROP INDEX IF EXISTS jobs_pending_deploy_idx;
ALTER TABLE jobs DROP COLUMN attempt_no;
