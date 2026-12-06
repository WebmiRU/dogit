ALTER TABLE jobs ADD COLUMN attempt_no INTEGER NOT NULL DEFAULT 1;
CREATE INDEX jobs_pending_deploy_idx ON jobs (pipeline_id, stage_order, iid) WHERE deploy IS NOT NULL AND status = 'pending';
