package store

import (
	"context"
	"time"

	"github.com/google/uuid"
)

// AuthorizeRunnerAttempt renews an active execution lease, never a lost or
// reassigned attempt. Legacy callers may finish legacy jobs during upgrades.
func (r *PipelineRepo) AuthorizeRunnerAttempt(ctx context.Context, id int64, runner uuid.UUID, attempt *time.Time, terminalOK bool) (bool, error) {
	tag, err := r.s.pool.Exec(ctx, `
		UPDATE jobs SET lease_until = CASE WHEN status = 'running' AND attempt_fenced
		    THEN now() + interval '2 minutes' ELSE lease_until END
		WHERE id = $1 AND runner_id = $2
		  AND (NOT attempt_fenced OR started_at = $3::timestamptz)
		  AND (status = 'running' AND (lease_until IS NULL OR lease_until > now())
		       OR ($4 AND status NOT IN ('running','pending')))`, id, runner, attempt, terminalOK)
	return tag.RowsAffected() == 1, err
}

// RenewDeployLease is used only while the core holds the physical target lock.
func (r *PipelineRepo) RenewDeployLease(ctx context.Context, id int64) (bool, error) {
	tag, err := r.s.pool.Exec(ctx, `
		UPDATE jobs SET lease_until = now() + interval '2 minutes'
		WHERE id=$1 AND deploy IS NOT NULL AND status='running'
		  AND (lease_until IS NULL OR lease_until > now())`, id)
	return tag.RowsAffected() == 1, err
}
