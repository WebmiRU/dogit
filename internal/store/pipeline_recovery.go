package store

import "context"

// ReadyDeployPipelines is a durable work scan, not a notification subscription.
// A missed completion event or a restart cannot strand a ready deploy.
func (r *PipelineRepo) ReadyDeployPipelines(ctx context.Context, after int64, limit int) ([]int64,error) {
	rows, err := r.s.pool.Query(ctx, `
		SELECT DISTINCT j.pipeline_id FROM jobs j
		WHERE j.pipeline_id>$1 AND j.deploy IS NOT NULL AND j.status='pending'
		  AND NOT EXISTS (SELECT 1 FROM jobs prior WHERE prior.pipeline_id=j.pipeline_id
		    AND (prior.stage_order<j.stage_order OR (prior.stage_order=j.stage_order AND prior.deploy IS NOT NULL AND prior.iid<j.iid))
		    AND (prior.status IN ('pending','running','canceled','interrupted','abandoned')
		      OR (prior.status='failed' AND (prior.stage='build' OR (NOT prior.allow_failure AND prior.break_on_error)))))
		ORDER BY j.pipeline_id LIMIT $2`, after,limit)
	if err != nil { return nil,err }
	defer rows.Close()
	var ids []int64
	for rows.Next() { var id int64; if err:=rows.Scan(&id); err!=nil{return nil,err}; ids=append(ids,id) }
	return ids,rows.Err()
}

// ObsoleteDeployJobs recovers candidate replacement committed before the core
// could publish its supersede events. The conditional FinishJob still decides
// whether a concurrent claimant won.
func (r *PipelineRepo) ObsoleteDeployJobs(ctx context.Context) ([]int64,error) {
	rows,err:=r.s.pool.Query(ctx,`
		SELECT j.id FROM jobs j JOIN pipelines p ON p.id=j.pipeline_id
		JOIN deploy_candidates c ON c.target_key='logical:'||p.project_id::text||':'||
		  lower(trim(COALESCE(j.deploy->>'Module','')))||':'||lower(trim(COALESCE(j.deploy->>'Target','')))
		WHERE j.status='pending' AND j.deploy IS NOT NULL AND c.latest_pipeline_id>p.id
		ORDER BY j.id LIMIT 200`)
	if err!=nil{return nil,err}; defer rows.Close()
	var ids []int64
	for rows.Next(){var id int64;if err:=rows.Scan(&id);err!=nil{return nil,err};ids=append(ids,id)}
	return ids,rows.Err()
}
