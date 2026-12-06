package api

import (
	"testing"

	"github.com/ewolf/dogit/internal/models"
	"github.com/ewolf/dogit/internal/pipeline"
	"github.com/ewolf/dogit/internal/store"
)


// A run started by a push has nobody behind it, and saying so must not read a field out
// of nothing.
//
// This took the process down on the first real push: the author was correctly made nil
// because no person started it, and a line further down still read a name off it.
func TestStageFirstJobsCarryOrderAndErrorPolicies(t *testing.T) {
	config, err := pipeline.Parse([]byte(`
stages:
  - name: prepare
    break_on_error: false
    commands:
      - shell:
          command: echo prepare
          check_exit_status: false
  - name: build
    build:
      image: registry.example/app
      tag: "$CI_COMMIT_SHORT_SHA"
  - name: deploy
    deploy:
      module: deploy:kubernetes
      target: production
      manifests: [k8s/deployment.yaml]
  - name: verify
    commands:
      - shell:
          command: echo verify
`))
	if err != nil {
		t.Fatalf("parse stage-first config: %v", err)
	}
	jobs := jobsFrom(config, pipeline.Ref{Name: "main", SHA: "0123456789abcdef"}, "")
	if len(jobs) != 4 {
		t.Fatalf("jobs = %+v, want prepare, build, deploy and verify", jobs)
	}
	if jobs[0].Name != "prepare" || jobs[0].StageOrder != 0 || jobs[0].BreakOnError || !jobs[0].BreakOnErrorSet {
		t.Fatalf("prepare job did not preserve its error policy: %+v", jobs[0])
	}
	if len(jobs[0].CheckExitStatus) != 1 || jobs[0].CheckExitStatus[0] {
		t.Fatalf("prepare command policy = %v, want [false]", jobs[0].CheckExitStatus)
	}
	if jobs[1].Name != "build" || jobs[1].StageOrder != 1 || len(jobs[1].Build) == 0 {
		t.Fatalf("build job = %+v", jobs[1])
	}
	if jobs[2].Stage != "deploy" || jobs[2].StageOrder != 2 || jobs[2].Deploy == nil {
		t.Fatalf("deploy job = %+v", jobs[2])
	}
	if jobs[3].Stage != "verify" || jobs[3].StageOrder != 3 || jobs[3].Name != "verify" {
		t.Fatalf("post-deploy verify job = %+v, want stage order 3", jobs[3])
	}
}
func TestARunNobodyStartedStillHasSomebodyToBlame(t *testing.T) {
	if got := startedBy(nil); got == "" {
		t.Fatal("a run with no author says nothing about who started it")
	}

	user := &models.User{Username: "alice"}
	if got := startedBy(user); got != "alice" {
		t.Fatalf("startedBy = %q, want alice", got)
	}
}

func TestNamedBuildImageDefaults(t *testing.T) {
	const base = "registry.example/sandbox/demo"
	for _, tc := range []struct {
		build map[string]any
		want string
	}{
		{map[string]any{"dockerfile": "Dockerfile"}, base},
		{map[string]any{"__dogit_output_name": "Web_API"}, base + "/web-api"},
		{map[string]any{"__dogit_output_name": "nginx"}, base + "/nginx"},
		{map[string]any{"__dogit_output_name": "nginx", "image": base + "/custom"}, base + "/custom"},
	} {
		got, err := namedBuildImage(base, &store.Job{Build: tc.build})
		if err != nil || got != tc.want {
			t.Errorf("image = %q, err=%v; want %q", got, err, tc.want)
		}
	}
}

func TestNamedJobImagesRejectResolvedCollisions(t *testing.T) {
	const base = "registry.example/sandbox/demo"
	jobs := []store.Job{
		{Build: map[string]any{"__dogit_output_name": "nginx"}},
		{Build: map[string]any{"__dogit_output_name": "api", "image": base + "/nginx"}},
	}
	if err := validateNamedJobImages(base, jobs); err == nil {
		t.Fatal("automatic and explicit image names collide but were accepted")
	}
	jobs[1].Build["image"] = base + "/api"
	if err := validateNamedJobImages(base, jobs); err != nil {
		t.Fatal(err)
	}
}
