package core

import (
	"context"
	"errors"
	"net/http"
	"testing"
	"time"
)

type telemetryTransport func(*http.Request) (*http.Response, error)

func (f telemetryTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	return f(r)
}

func TestTelemetryHasBoundedDeadline(t *testing.T) {
	for _, tc := range []struct {
		name string
		send func(*Client, context.Context) error
	}{
		{"log", func(c *Client, ctx context.Context) error { return c.JobLog(ctx, 143, "stdout", "done") }},
		{"progress", func(c *Client, ctx context.Context) error { return c.JobProgress(ctx, 143, "build", "sleep") }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			c := New("http://core.invalid", "test-token")
			c.http.Transport = telemetryTransport(func(r *http.Request) (*http.Response, error) {
				deadline, ok := r.Context().Deadline()
				if !ok || time.Until(deadline) > telemetryTimeout {
					t.Errorf("request missing short telemetry deadline: %v", deadline)
				}
				<-r.Context().Done()
				return nil, r.Context().Err()
			})
			start := time.Now()
			if err := tc.send(c, context.Background()); !errors.Is(err, context.DeadlineExceeded) {
				t.Fatalf("want deadline exceeded, got %v", err)
			}
			if elapsed := time.Since(start); elapsed > telemetryTimeout+3*time.Second {
				t.Fatalf("telemetry blocked for %s", elapsed)
			}
		})
	}
}

func TestFinishDoesNotUseTelemetryDeadline(t *testing.T) {
	c := New("http://core.invalid", "test-token")
	c.http.Transport = telemetryTransport(func(r *http.Request) (*http.Response, error) {
		deadline, ok := r.Context().Deadline()
		if !ok || time.Until(deadline) <= telemetryTimeout {
			t.Errorf("finish was incorrectly limited to telemetry timeout: %v", deadline)
		}
		return nil, errors.New("simulated failure")
	})
	if err := c.FinishJob(context.Background(), 143, "success", time.Second, ""); err == nil {
		t.Fatal("expected transport error")
	}
}
