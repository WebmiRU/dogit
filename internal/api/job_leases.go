package api

import (
	"net/http"
	"strconv"
	"time"
	"strings"
)

// A runner token identifies a runner, not one execution of a retried job.
// Require the assignment timestamp on leased jobs, including log/artifact calls.
func (s *Server) runnerAttempt(next http.HandlerFunc, terminalOK bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		integration := integrationFrom(r.Context())
		if !strings.HasPrefix(integration.Kind, "runner:") {
			s.writeError(w, r, errForbidden("only a runner may report on an execution"))
			return
		}
		id, err := strconv.ParseInt(pathParam(r, "jobID"), 10, 64)
		if err != nil { s.writeError(w, r, errBadRequest("invalid job id")); return }
		var attempt *time.Time
		if raw := r.Header.Get("X-Dogit-Job-Attempt"); raw != "" {
			at, err := time.Parse(time.RFC3339Nano, raw)
			if err != nil { s.writeError(w, r, errBadRequest("invalid job attempt")); return }
			attempt = &at
		}
		ok, err := s.store.Pipelines().AuthorizeRunnerAttempt(r.Context(), id, integration.ID, attempt, terminalOK)
		if err != nil { s.writeError(w, r, err); return }
		if !ok {
			s.writeJSON(w, r, http.StatusConflict, map[string]any{"error": map[string]any{
				"code": "attempt_lost", "message": "job execution is no longer assigned or its lease expired",
			}})
			return
		}
		next(w, r)
	}
}
