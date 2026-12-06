ALTER TABLE jobs
    ADD COLUMN lease_until TIMESTAMPTZ,
    ADD COLUMN attempt_fenced BOOLEAN NOT NULL DEFAULT false;
CREATE INDEX jobs_expired_leases_idx ON jobs (lease_until) WHERE status = 'running';
