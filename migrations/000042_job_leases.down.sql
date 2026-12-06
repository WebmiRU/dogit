DROP INDEX IF EXISTS jobs_expired_leases_idx;
ALTER TABLE jobs DROP COLUMN lease_until, DROP COLUMN attempt_fenced;
