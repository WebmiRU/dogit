// Package api implements the REST API consumed by the frontend.
package api

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/google/uuid"

	"github.com/ewolf/dogit/internal/auth"
	"github.com/ewolf/dogit/internal/config"
	"github.com/ewolf/dogit/internal/events"
	"github.com/ewolf/dogit/internal/gitx"
	"github.com/ewolf/dogit/internal/models"
	"github.com/ewolf/dogit/internal/objects"
	"github.com/ewolf/dogit/internal/repos"
	"github.com/ewolf/dogit/internal/secrets"
	"github.com/ewolf/dogit/internal/store"
)

// Server holds the dependencies shared by all handlers.
type Server struct {
	cfg    *config.Config
	log    *slog.Logger
	store  *store.Store
	git    *gitx.Git
	repos  *repos.Service
	events *events.Bus
	// objects holds job logs and artifacts. It lives here rather than being read
	// from the database because a runner on another machine streams its output to
	// this process, and the bytes belong somewhere a browser can fetch them from.
	objects objects.Store
	// sealer encrypts a credential on the way in and opens it on the way out. Nil when this
	// instance has no DOGIT_SECRET_KEY, and then a credential is refused rather than
	// written in the clear.
	sealer *secrets.Sealer

	// deploys says which deployment has each place, so that a second one into the same
	// place waits rather than being refused. A value, and ready as it stands: a server
	// assembled by a test never has to know about it, and one that forgot would queue
	// nothing and refuse nothing, which is how this looked before it existed.
	deploys deployQueue

	// channel is the core's half of the connection modules keep open, and channelOnce makes
	// it. Built on first use rather than in New so that a server assembled by a test — which
	// is most of them — does not have to know about a thing it never opens.
	channel     *ModuleChannel
	channelOnce sync.Once

	// lastPhase is the phase each job last reported itself to be in, so that a new phase can
	// close the one before it.
	//
	// The rule is not invented here. A job's phases are its own stages and it moves through
	// them in order, so one beginning is the end of the one before — which is what the deploy
	// module already applies to its own phases. What was missing was that this endpoint never
	// said so: it had no `finished` at all, so a page keeping track of what is happening now
	// kept every phase a job ever named open. Seen as arrows on "Build the image" and "Push the
	// image" on a card whose third step was already finished and fourth already running.
	//
	// A map rather than nothing because a page decides what is current from the lines it has
	// been sent, and without a closing line there is no line to decide from. Keyed by the job
	// that reported, since a pipeline runs several at once and their phases are unrelated.
	lastPhaseMu sync.Mutex
	lastPhase   map[int64]string

	// Multiple image jobs update the same deployment snapshot. A phase transition,
	// durable snapshot write and socket event must be one ordered update.
	phaseUpdateMu sync.Mutex
	// memory is what each reporting job's lines have said so far, kept so the snapshot this
	// endpoint writes can carry the same account a module's own lines carry.
	//
	// Without it a page reloaded while the image was being built was handed a phase and a
	// message and nothing else: no history to mark the earlier steps with, and no list of what
	// is open, so the phase being built carried an arrow with nothing that could take it away.
	// The same two fields a module's lines carry, written by the second road a deployment's
	// lines travel.
	memory map[int64]*phaseMemory
}

// phaseBefore says which phase a new one ends, and forgets it afterwards.
//
// Only for phases a job reports about itself, which move forward and do not overlap: a
// deployment is the exception and is not routed through here, because a rollout and the retiring
// that goes with it really do happen at once.
func (s *Server) phaseBefore(jobID int64, phase string) string {
	if phase == "" {
		return ""
	}
	s.lastPhaseMu.Lock()
	defer s.lastPhaseMu.Unlock()
	if s.lastPhase == nil {
		s.lastPhase = map[int64]string{}
	}
	previous := s.lastPhase[jobID]
	s.lastPhase[jobID] = phase
	if previous == "" || previous == phase {
		return ""
	}
	return previous
}

// phasesOf is what this job's lines have said, and is the first one asked of.
func (s *Server) phasesOf(jobID int64) *phaseMemory {
	s.lastPhaseMu.Lock()
	defer s.lastPhaseMu.Unlock()
	if s.memory == nil {
		s.memory = map[int64]*phaseMemory{}
	}
	if s.memory[jobID] == nil {
		s.memory[jobID] = newPhaseMemory()
	}
	return s.memory[jobID]
}

// closePhases says which phase a finished job was in, and forgets it.
//
// Forgets as it reads: the only reason the phase was remembered is that a job which has ended
// has nothing left to be in the middle of, and a map keyed by a job id that is never reused grows
// to be everything this instance has ever run.
func (s *Server) closePhases(jobID int64) string {
	s.lastPhaseMu.Lock()
	defer s.lastPhaseMu.Unlock()
	phase := s.lastPhase[jobID]
	delete(s.lastPhase, jobID)
	delete(s.memory, jobID)
	return phase
}

// New creates the API server.
// New makes the API. It fails rather than starting when the secret key is present and
// unusable: the credentials already stored would be unreadable, and finding that out by
// watching a module fail to reach its own database is the worst way to find out.
func New(
	cfg *config.Config, log *slog.Logger, st *store.Store,
	git *gitx.Git, repoSvc *repos.Service, bus *events.Bus, objectStore objects.Store,
) (*Server, error) {
	sealer, err := secrets.New(cfg.SecretKey)
	if err != nil && !errors.Is(err, secrets.ErrNoKey) {
		return nil, fmt.Errorf("the secret key cannot be used, so this instance cannot read "+
			"what it has already sealed: %w", err)
	}
	return &Server{
		cfg: cfg, log: log, store: st, git: git,
		repos: repoSvc, events: bus, objects: objectStore,
		sealer: sealer,
	}, nil
}

// contextUserKey and contextIntegrationKey hold the authenticated caller on the
// request context: a user for browser and API requests, a module for requests a
// module makes about itself.
type (
	contextUserKey        struct{}
	contextIntegrationKey struct{}
)

// Routes registers every API route on a new router. It is mounted at /api/v1 by
// the web server.
func (s *Server) Routes() chi.Router {
	r := chi.NewRouter()
	s.Register(r)
	return r
}

// Register adds the API routes to an existing router.
//
// Nesting chi wildcard mounts is unreliable for routes that carry path
// parameters, so the web server hands its /api/v1 router in directly instead of
// mounting one router inside another.
func (s *Server) Register(r chi.Router) {
	// Authentication is open: a fresh instance has no users, so registration
	// must be possible before anyone can log in.
	r.Route("/auth", func(auth chi.Router) {
		auth.Get("/config", s.handleAuthConfig)
		auth.Post("/register", s.handleRegister)
		auth.Post("/login", s.handleLogin)
		auth.Post("/logout", s.handleAuthenticated(s.handleLogout))
		auth.Get("/me", s.handleAuthenticated(s.handleCurrentUser))

		// Introspection is how a module asks who a caller is. It carries no
		// credentials of its own: the bearer token in the request is the user's
		// token, and the answer decides whether the request is allowed.
		auth.Post("/introspect", s.handleIntrospect)
	})

	// Registration is the way in, so it authenticates with an instance token
	// rather than a module token, and validates it inside the handler.
	r.Post("/modules/register", s.handleModuleRegister)

	// Everything else a module calls authenticates as a module, not as a user: it
	// sits outside the session-protected group on purpose, because no module has
	// a browser session and none of them may act as a user.
	//
	// The prefix is singular on purpose. "/modules/{id}" is an administrator's
	// resource, while "/module/..." is what the module itself calls, and mixing
	// the two in one namespace makes a literal path such as /modules/me
	// indistinguishable from a module id.
	moduleRoutes := chi.NewRouter()
	moduleRoutes.Use(s.authenticateModule)
	moduleRoutes.Post("/heartbeat", s.handleModuleHeartbeat)
	moduleRoutes.Get("/me", s.handleModuleSelf)
	moduleRoutes.Get("/settings", s.handleModuleSelfSettings)
	moduleRoutes.Get("/targets", s.handleModuleSelfTargets)
	// A module saying it changed something of its own. The core cannot watch for
	// this: the browser asks the module directly, with a credential the core minted
	// and cannot present.
	moduleRoutes.Post("/report", s.handleModuleReport)
	moduleRoutes.Put("/settings", s.handleModuleSelfSettingsWrite)
	// What a runner module is for: taking work, and saying what happened to it.
	moduleRoutes.Post("/runner/claim", s.handleClaimJob)
	moduleRoutes.Post("/runner/jobs/{jobID}/key", s.runnerAttempt(s.handleJobKey, false))
	moduleRoutes.Post("/runner/jobs/{jobID}/log", s.runnerAttempt(s.handleAppendJobLog, false))
	moduleRoutes.Post("/runner/jobs/{jobID}/finish", s.runnerAttempt(s.handleFinishJob, true))
	// Where a runner says which part of the work it is on. The log says what was
	// printed; this says what it meant, which is the difference between a page that
	// shows a build happening and one that shows a wall of layer output.
	moduleRoutes.Post("/runner/jobs/{jobID}/progress", s.runnerAttempt(s.handleJobProgress, false))
	moduleRoutes.Post("/runner/jobs/{jobID}/artifact", s.runnerAttempt(s.handleReportBuildArtifact, false))
	moduleRoutes.Post("/runner/jobs/{jobID}/lease", s.runnerAttempt(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}, false))

	// What happened, for the modules that were asked to be told.
	moduleRoutes.Post("/notifications", s.handleModuleNotifications)
	moduleRoutes.Post("/notifications/ack", s.handleAcknowledgeNotifications)
	// A module recording the destination its deployment named for it.
	moduleRoutes.Put("/targets", s.handleModuleOwnTarget)

	moduleRoutes.Post("/registry/access", s.handleRegistryAccess)
	moduleRoutes.Post("/registry/resolve", s.handleRegistryResolve)
	moduleRoutes.Post("/registry/authenticate", s.handleRegistryAuthenticate)
	r.Route("/module", func(m chi.Router) {
		m.Mount("/", moduleRoutes)
	})

	// Personal access tokens let the CLI and other clients authenticate with
	// the same endpoints.
	r.Group(func(authenticated chi.Router) {
		authenticated.Use(s.authenticate)

		authenticated.Get("/user", s.handleCurrentUser)
		authenticated.Patch("/user", s.handleUpdateProfile)
		authenticated.Get("/user/keys", s.handleListSSHKeys)
		authenticated.Post("/user/keys", s.handleCreateSSHKey)
		authenticated.Delete("/user/keys/{keyID}", s.handleDeleteSSHKey)
		authenticated.Get("/user/tokens", s.handleListTokens)
		authenticated.Post("/user/tokens", s.handleCreateToken)
		authenticated.Delete("/user/tokens/{tokenID}", s.handleRevokeToken)

		authenticated.Get("/dashboard", s.handleDashboard)

		// The event feed the frontend follows. A WebSocket will replace the polling
		// without changing what a page has to do.
		// Both shapes of the same feed: a stream to follow, and a cursor read for
		// anything that would rather ask. See internal/api/events.go.
		authenticated.Get("/events", s.handleEventStream)
		authenticated.Get("/events/stream", s.handleEventLive)
		authenticated.Get("/events/socket", s.handleEventSocket)

		// A module's channel. Outside the module routes on purpose, because those authenticate a
		// request and this authenticates a connection — and a connection is not a request: the
		// token is checked on every message, not once for the socket, and there is no user here
		// to put in a context.
		//
		// The bearer header is still honoured at the upgrade, so the handshake is a real
		// authenticated request rather than an anonymous one that becomes trusted a moment later.
		// A module that does not send one is refused at the first message instead, with the same
		// reasons it would have been refused by any other route.
		//
		// Deliberately on the root router rather than beside the other module routes: those sit
		// behind a middleware that answers "which module" once per request and puts the answer in
		// the request's context, which is the wrong shape for a thing whose whole point is that
		// the answer is not decided once.
		r.Get("/module/channel", s.handleModuleChannel)

		// Module administration: an administrator sees and configures modules,
		// and a user mints the tokens they present to them.
		// By id, like every other module route here. Addressing it by kind asked for "the" module
		// of a kind, which is one module while a kind has one and a guess once it has several — and
		// a token minted for the wrong module is a credential the registry that holds the image will
		// refuse. Nothing outside this file called it by kind, so there was nothing to keep working.
		authenticated.Post("/modules/{integrationID}/token", s.handleMintModuleToken)
		authenticated.Get("/modules", s.handleListModules)
		authenticated.Get("/modules/routes", s.handleModuleRoutes)
		// Asks for one message to be sent, so settings can be checked before anything
		// is relied on.
		authenticated.Post("/modules/{integrationID}/notify-test", s.handleTestNotification)

		// Where a module may act: the rows behind a notification module's recipients
		// and behind a deployment module's clusters. One list at three levels, because
		// both are settings and settings are inherited.
		//
		// `kind` says which modules the rows are wanted for, as a prefix, and it
		// matters: without it every row of every kind comes back, and a page showing
		// the places a project may deploy to would be listing its chat channels.
		authenticated.Get("/module-targets", s.handleListModuleTargets)
		authenticated.Post("/module-targets", s.handleCreateModuleTarget)
		authenticated.Patch("/module-targets/{targetID}", s.handleUpdateModuleTarget)
		authenticated.Delete("/module-targets/{targetID}", s.handleDeleteModuleTarget)
		authenticated.Post("/module-targets/{targetID}/test", s.handleTestModuleTarget)
		// Every image on the instance, for the registry module's own page. Only an
		// administrator may ask: the answer spans every project, and a member of one
		// project has no business knowing what another project's images are called.
		authenticated.Get("/registry/catalog", s.handleRegistryCatalog)
		// A module saying it changed something of its own. The core cannot watch for
		// this: the browser asked the module directly, with a credential the core
		// minted and cannot present.

		// The two lists an administrator needs to answer "who is on here" and "which
		// machine is doing the work". Both are admin-only: one enumerates accounts,
		// the other says what every machine is occupied with.
		authenticated.Get("/admin/users", s.handleListUsers)
		authenticated.Get("/admin/runners", s.handleListRunners)
		authenticated.Get("/modules/{integrationID}", s.handleGetModule)
		authenticated.Put("/modules/{integrationID}/state", s.handleSetModuleState)
		authenticated.Delete("/modules/{integrationID}", s.handleDeleteModule)
		authenticated.Post("/modules/{integrationID}/uninstall", s.handleStartModuleUninstall)
		authenticated.Get("/modules/{integrationID}/uninstall", s.handleGetModuleUninstall)
		authenticated.Get("/modules/{integrationID}/uninstall/log", s.handleModuleUninstallLog)
		authenticated.Get("/modules/{integrationID}/stats", s.handleGetModuleStats)
		authenticated.Get("/modules/{integrationID}/settings", s.handleGetModuleSettings)
		authenticated.Put("/modules/{integrationID}/settings", s.handleSetModuleSettings)
		authenticated.Put("/modules/{integrationID}/settings/bulk", s.handleSetModuleSettingsBulk)
		authenticated.Delete("/modules/{integrationID}/settings", s.handleResetModuleSetting)

		authenticated.Get("/admin/overview", s.handleAdminOverview)

		// The registries an administrator has written down. One path per kind, because
		// the three kinds are not one thing wearing three labels: a Docker registry is a
		// host reached with a login and a password, a Composer or npm repository is a
		// token under a path. Sharing one endpoint would mean every kind's fields being
		// optional for the other two, and a field nobody may leave out is a field
		// somebody will leave out.
		//
		// Under /registry rather than /admin: an address is not a thing only the
		// administration looks after, and this path sits beside the module's own
		// /registry/access, which asks about the same word from the other direction.
		authenticated.Route("/registry", func(registries chi.Router) {
			registries.Get("/docker", s.handleListDockerRegistries)
			registries.Get("/docker/{registryID}", s.handleGetDockerRegistry)
			registries.Post("/docker", s.handleCreateDockerRegistry)
			registries.Patch("/docker/{registryID}", s.handleUpdateDockerRegistry)
			registries.Delete("/docker/{registryID}", s.handleDeleteDockerRegistry)
			// Who pushes to a written-down registry, at the scope this request names:
			// the instance, a group, or one project. Scoped like module settings, and
			// for the same reason.
			registries.Put("/docker/{registryID}/credentials", s.handleRegistryCredentials)
			registries.Get("/docker/{registryID}/credentials", s.handleRegistryCredentialsRead)
		})

		authenticated.Get("/groups", s.handleListGroups)
		authenticated.Post("/groups", s.handleCreateGroup)
		authenticated.Get("/groups/{groupID}", s.handleGetGroup)
		authenticated.Get("/groups/{groupID}/projects", s.handleListGroupProjects)

		// Every merge request the caller may read, across projects.
		authenticated.Get("/merge_requests", s.handleListMergeRequests)

		s.mountProjectRoutes(authenticated)
	})
}

// mountProjectRoutes registers every route scoped to a single project.
//
// The routes live on a sub-router mounted at /projects, and a project inside a
// group — "group/project" — is picked up by that router's NotFound handler. Two
// other arrangements were tried and both break something invisible:
//
//   - A chi.Route block mounts at the pattern plus "/*", so it claims every path
//     underneath "/projects/{projectID}", including a grouped project's own
//     address. Grouped projects answered 404 while their id-addressed twins
//     worked.
//   - A "/projects/*" wildcard registered next to the parameter routes wins over
//     them, and then "/projects/{id}/compare" stops resolving — a route that has
//     existed all along stops being reachable.
//
// NotFound is the one place that is only consulted when nothing else matched, so
// the two can no longer compete.
func (s *Server) mountProjectRoutes(r chi.Router) {
	r.Mount("/projects", s.projectRoutes())
}

// projectRoutes builds the per-project router. It is built per call rather than
// cached because it holds nothing but closures over the server, and the cost is a
// few map insertions on a path that is walked once per request.
func (s *Server) projectRoutes() chi.Router {
	projects := chi.NewRouter()
	// Paths here are relative to the mount point.
	const base = "/{projectID}"

	// The collection sits next to the individual projects so that "/" and
	// "/{projectID}" are resolved by one router: registering the collection on the
	// outer router while mounting a sub-router on the same prefix let the mount
	// shadow it.
	projects.Get("/", s.handleListProjects)
	projects.Post("/", s.handleCreateProject)
	// Where to work, as one list: projects and groups are rows of the same table,
	// with a search, filters and a page.
	projects.Get("/places", s.handleListPlaces)

	projects.Get(base, s.handleGetProject)
	projects.Patch(base, s.handleUpdateProject)
	projects.Delete(base, s.handleDeleteProject)
	projects.Get(base+"/members", s.handleListProjectMembers)

	// Images. The core does not store them: it decides whether the caller may see
	// them and hands out a short credential the registry module recognises, and the
	// page then asks the module at the address it published.
	projects.Get(base+"/packages", s.handleProjectImages)
	projects.Get(base+"/artifacts", s.handleListBuildArtifacts)
	projects.Get(base+"/artifacts/{jobID}/deploy-options", s.handleArtifactDeployOptions)
	projects.Post(base+"/artifacts/{jobID}/deploy", s.handleDeployArtifact)

	// Pipelines. A run is a run whether it came from a push or from a person, and
	// both end up here.
	// What a project has running, and the one action that changes it. Both go to the
	// deploy module, which is where those facts live; the core only decides who may
	// ask and refuses an undo to anybody but an administrator.
	projects.Get(base+"/deployments", s.handleProjectDeployments)
	// What is being deployed and what has just been, as one list, for the page that draws one
	// card per operation. Read from the core's own record rather than asked of the module: it
	// is a question about what this core knows it started, and a core that has to ask a module
	// whether it is mid-deploy is a core that cannot answer while the module is busy deploying.
	projects.Get(base+"/deploy-operations", s.handleProjectDeployOperations)
	// One deployment's log, addressed by the deployment. The other log route is addressed by
	// pipeline and job because a pipeline page is looking at a pipeline; a page whose unit is the
	// operation names the operation.
	projects.Get(base+"/deploy-operations/{jobID}/log", s.handleDeployOperationLog)
	projects.Post(base+"/deployments/revert", s.handleRevertDeployment)
	projects.Post(base+"/deploy-clusters/test", s.handleTestDeployCluster)
	projects.Get(base+"/deploy-images", s.handleProjectDeployImages)
	projects.Post(base+"/deploy-images-availability", s.handleProjectDeployImagesAvailability)
	projects.Get(base+"/deploy-current", s.handleProjectDeployCurrent)
	projects.Get(base+"/deploy-places", s.handleProjectDeployPlaces)
	projects.Get(base+"/deploy-plan", s.handleProjectDeployPlan)

	projects.Post(base+"/pipelines", s.handleCreatePipeline)
	projects.Get(base+"/pipelines", s.handleListPipelines)
	projects.Get(base+"/pipelines/{pipelineIID}", s.handleGetPipeline)
	projects.Post(base+"/pipelines/{pipelineIID}/cancel-pending", s.handleCancelPendingPipeline)
	projects.Get(base+"/pipelines/{pipelineIID}/jobs/{jobIID}/log", s.handleJobLog)
	projects.Post(base+"/pipelines/{pipelineIID}/jobs/{jobIID}/retry", s.handleRetryJob)

	projects.Get(base+"/repository/tree", s.handleTree)
	projects.Get(base+"/repository/file", s.handleFile)
	// Writing from the browser: a file becomes a blob, a tree, a commit and a
	// conditional ref update, without checking anything out.
	projects.Post(base+"/repository/files", s.handleCommitFile)
	projects.Get(base+"/repository/raw", s.handleRawFile)
	projects.Get(base+"/repository/blame", s.handleBlame)
	projects.Get(base+"/repository/refs", s.handleRefs)
	projects.Get(base+"/repository/branches", s.handleBranches)
	projects.Post(base+"/repository/branches", s.handleCreateBranch)
	projects.Delete(base+"/repository/branches/{name}", s.handleDeleteBranch)
	projects.Get(base+"/repository/tags", s.handleTags)
	projects.Post(base+"/repository/tags", s.handleCreateTag)
	projects.Delete(base+"/repository/tags/{name}", s.handleDeleteTag)
	projects.Get(base+"/repository/commits", s.handleCommits)
	projects.Get(base+"/repository/commits/{sha}", s.handleCommit)
	projects.Get(base+"/repository/commits/{sha}/diff", s.handleCommitDiff)
	projects.Get(base+"/repository/compare", s.handleCompare)
	projects.Get(base+"/repository/commits_feed", s.handleCommitFeed)

	// Merge requests. A global listing lives outside this router, because it spans
	// every project the caller may read.
	projects.Post(base+"/move", s.handleMoveProject)

	projects.Get(base+"/merge_requests", s.handleListProjectMergeRequests)
	projects.Post(base+"/merge_requests", s.handleCreateMergeRequest)
	projects.Get(base+"/merge_requests/{iid}", s.handleGetMergeRequest)
	projects.Put(base+"/merge_requests/{iid}", s.handleUpdateMergeRequest)
	projects.Put(base+"/merge_requests/{iid}/state", s.handleCloseMergeRequest)
	projects.Post(base+"/merge_requests/{iid}/merge", s.handleMergeMergeRequest)
	projects.Get(base+"/merge_requests/{iid}/conflicts", s.handleMergeRequestConflicts)
	projects.Post(base+"/merge_requests/{iid}/notes", s.handleAddMergeRequestNote)

	// Anything unmatched is a project whose path contains a slash.
	projects.NotFound(s.handleNestedProjectPath)

	return projects
}

// userFrom returns the authenticated user stored by the authenticate middleware.
func userFrom(ctx context.Context) *models.User {
	u, _ := ctx.Value(contextUserKey{}).(*models.User)
	return u
}

// sessionCookieName identifies the browser session.
const sessionCookieName = "dogit_session"

// authenticate resolves the caller from either a session cookie or a personal
// access token, and rejects anonymous access to everything that needs an
// identity.
func (s *Server) authenticate(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		user, err := s.identify(r)
		if err != nil || user == nil {
			s.writeError(w, r, errUnauthorized("authentication is required"))
			return
		}
		next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), contextUserKey{}, user)))
	})
}

// authenticateModule authenticates a request coming from a module rather than a
// user: the module presents the token it received at registration.
func (s *Server) authenticateModule(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		integration, err := s.integrationFromRequest(r)
		if err != nil {
			// The reason this module was refused, not a flat "authentication is required".
			// Working out which module is which is where all the interesting failures are — a
			// token that ended, a token that has not authenticated anything yet, a module that
			// has been removed — and replacing those with one sentence takes away the only
			// thing the module could have acted on. A module refused every request with the
			// same message looks like a broken core, and an operator reading the log has
			// nothing to work with until somebody reads the code.
			s.writeError(w, r, err)
			return
		}
		if !integration.Enabled {
			s.writeError(w, r, errForbiddenf("module %q is disabled", integration.Kind))
			return
		}
		next.ServeHTTP(w, r.WithContext(
			context.WithValue(r.Context(), contextIntegrationKey{}, integration)))
	})
}

// integrationFrom returns the module that made the request.
func integrationFrom(ctx context.Context) *models.Integration {
	integration, _ := ctx.Value(contextIntegrationKey{}).(*models.Integration)
	return integration
}

// identify reads the credentials from a request. A cookie session is only
// honoured for a same-origin request: browsers attach cookies automatically, so
// accepting one on a cross-site request would let any page act as the signed-in
// user. API clients authenticate with a bearer token instead, which browsers
// never attach on their own.
func (s *Server) identify(r *http.Request) (*models.User, error) {
	if token := bearerToken(r); token != "" {
		return s.userFromToken(r, token)
	}

	cookie, err := r.Cookie(sessionCookieName)
	if err != nil || cookie.Value == "" {
		return nil, nil
	}
	if !s.cookieAllowedFor(r) {
		return nil, errCrossSiteRequest
	}
	return s.userFromSession(r, cookie.Value)
}

// errCrossSiteRequest is returned when a cookie arrives on a request another
// site could have caused.
var errCrossSiteRequest = errors.New("cookie session rejected for a cross-site request")

// safeMethods never change state, so they need no origin check.
func safeMethod(method string) bool {
	switch method {
	case http.MethodGet, http.MethodHead, http.MethodOptions, http.MethodTrace:
		return true
	}
	return false
}

// cookieAllowedFor decides whether a request carrying our session cookie may be
// trusted.
//
// Two signals are combined, because each alone is incomplete:
//
//   - Sec-Fetch-Site is set by every current browser and cannot be forged by a
//     page, but is absent from curl and older clients.
//   - Origin, or Referer when Origin is missing, covers those clients and must
//     match a configured origin exactly.
//
// When neither signal is present the request is treated as non-browser and
// refused. Trusting it silently would reintroduce CSRF for any client that
// strips headers.
func (s *Server) cookieAllowedFor(r *http.Request) bool {
	if safeMethod(r.Method) {
		return true
	}

	switch r.Header.Get("Sec-Fetch-Site") {
	case "same-origin":
		return true
	case "cross-site":
		return false
	default:
		// "same-site" is a different site on the same registrable domain, which a
		// sibling subdomain may control; only an exact Origin match may allow it.
		// The empty case falls through to the Origin check as well.
	}

	return s.originAllowed(r)
}

// originAllowed compares Origin, or Referer when Origin is absent, with the
// configured list. An empty list means no cross-origin browser access is
// accepted, which is the safe default for a self-hosted instance.
func (s *Server) originAllowed(r *http.Request) bool {
	if origin := r.Header.Get("Origin"); origin != "" {
		return s.matchesOrigin(origin)
	}

	// Referer carries a full URL, so only its scheme and authority are
	// compared; the path identifies a page, not an origin.
	referer := r.Header.Get("Referer")
	if referer == "" {
		return false
	}
	parsed, err := url.Parse(referer)
	if err != nil || parsed.Scheme == "" || parsed.Host == "" {
		return false
	}
	return s.matchesOrigin(parsed.Scheme + "://" + parsed.Host)
}

// matchesOrigin compares an origin exactly. A prefix comparison would accept
// "https://dogit.example.evil.com" for an allowed "https://dogit.example".
func (s *Server) matchesOrigin(source string) bool {
	for _, allowed := range s.cfg.AllowedOrigins {
		if strings.EqualFold(source, allowed) {
			return true
		}
	}
	return false
}

func (s *Server) userFromSession(r *http.Request, sessionID string) (*models.User, error) {
	id, err := uuid.Parse(sessionID)
	if err != nil {
		return nil, errors.New("malformed session cookie")
	}

	sess, err := s.store.Sessions().ByID(r.Context(), id)
	if err != nil {
		return nil, err
	}
	user, err := s.store.Users().ByID(r.Context(), sess.UserID)
	if err != nil {
		return nil, err
	}
	return user, nil
}

func (s *Server) userFromToken(r *http.Request, token string) (*models.User, error) {
	hash := auth.HashToken(token)
	tok, err := s.store.Tokens().ByHash(r.Context(), hash)
	if err != nil {
		return nil, errors.New("invalid or revoked token")
	}
	if err := s.store.Tokens().TouchUsed(r.Context(), tok.ID); err != nil {
		// A failed bookkeeping write must not block the request.
		s.log.Warn("record token usage", "token_id", tok.ID, "error", err)
	}
	return s.store.Users().ByID(r.Context(), tok.UserID)
}

func bearerToken(r *http.Request) string {
	header := r.Header.Get("Authorization")
	const prefix = "Bearer "
	if len(header) > len(prefix) && header[:len(prefix)] == prefix {
		return header[len(prefix):]
	}
	// Git over HTTP sends the token in this header; harmless to accept here
	// because password authentication is not offered.
	return r.Header.Get("PRIVATE-TOKEN")
}

// expiryFrom builds a cookie lifetime from the configured token TTL.
func (s *Server) sessionTTL() time.Duration { return s.cfg.AuthTokenTTL }
