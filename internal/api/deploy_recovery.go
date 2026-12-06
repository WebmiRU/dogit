package api

import (
	"context"
	"time"

	"github.com/ewolf/dogit/internal/store"
)

// WatchDeployRecovery repairs missed wakeups and stale queue records, including
// deploy-only pipelines and work committed just before a core restart.
func (s *Server) WatchDeployRecovery(ctx context.Context) {
	ticker := time.NewTicker(5*time.Second)
	defer ticker.Stop()
	for {
		scan, cancel := context.WithTimeout(ctx, 30*time.Second)
		s.recoverDeploys(scan)
		cancel()
		select { case <-ctx.Done(): return; case <-ticker.C: }
	}
}

func (s *Server) recoverDeploys(ctx context.Context) {
	ids, err := s.store.Pipelines().ObsoleteDeployJobs(ctx)
	if err != nil { s.log.Warn("recover superseded deployments", "error",err) }
	for _, id := range ids {
		job,err:=s.store.Pipelines().JobByID(ctx,id)
		if err!=nil || job.Status!=store.JobPending {continue}
		s.supersedeDeploy(ctx,queuedDeploy{jobID:id,pipelineID:job.PipelineID},deployPlace{cluster:asString(job.Deploy["Target"])})
		if _,err:=s.store.Pipelines().DeprioritizeObsoleteBuilds(ctx,job.PipelineID);err!=nil { s.log.Warn("deprioritize recovered obsolete builds","error",err) }
	}
	var cursor int64
	for ctx.Err()==nil {
		ids,err:=s.store.Pipelines().ReadyDeployPipelines(ctx,cursor,100)
		if err!=nil{s.log.Warn("scan durable deploy queue","error",err);return}
		if len(ids)==0{return}
		for _,id:=range ids { if ctx.Err()!=nil{return};s.startDeployIfReady(ctx,id) }
		cursor=ids[len(ids)-1]
		if len(ids)<100{return}
	}
}
