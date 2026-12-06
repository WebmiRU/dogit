<script setup lang="ts">
/**
 * One run, and its log while it runs.
 *
 * A separate page because watching a build is what people come here to do, and a
 * list that also does that does neither well. The log arrives in pieces from a
 * runner on another machine, so it is followed rather than streamed: there is no
 * connection to hold open, only a growing file to read the new part of.
 *
 * Jobs are grouped by stage, because that is how the pipeline is written and
 * therefore how it is thought about. A job's log opens where the job is rather
 * than on a page of its own, so the whole shape of the run stays visible while
 * one part of it is being read.
 */
import type { DeployProgress, ModulePipeline, PipelineJob, PipelineStage } from '~/types/pipeline'
import type { InstanceEvent } from '~/composables/useEvents'
import { formatDuration, statusClass, statusText } from '~/types/pipeline'

const props = defineProps<{
  /**
   * What the API is asked about.
   *
   * The id rather than the path, because a grouped project's path contains a
   * slash and no single path segment can carry one. The path is still there for
   * everything shown to a person.
   */
  projectId?: string
  projectPath: string
  runIid: number
  /**
   * Which job the address names, or 0 for none.
   *
   * The job is in the address because somebody arrived here by clicking its name:
   * a link that opened some other job's log would be a link that lied, and the
   * back button would go somewhere the reader was not.
   */
  jobIid?: number
  defaultBranch?: string
}>()

const { add: notify } = useNotifyPool()

/** The project as the API is asked about it: its id when there is one. */
const apiRef = computed(() => props.projectId || encodeURIComponent(props.projectPath))


const pipeline = ref<ModulePipeline | null>(null)
const jobs = ref<PipelineJob[]>([])
const lines = ref<Record<number, LogLine[]>>({})
const loading = ref(true)
const error = ref('')
const starting = ref(false)
/** Which job's log is on the right. Null until something is known to exist. */
const selectedIID = ref<number | null>(null)

/**
 * Stages that are folded away.
 *
 * Folding is here for the long pipelines, where the outline of thirty jobs is
 * longer than the log beside it. It starts unfolded: somebody opening a run is
 * looking for a job, and a folded outline hides the one they came for.
 */
const foldedStages = ref<Record<string, boolean>>({})

/** How often a running job is asked for its log. */
const pollInterval = 2000

/** A log line, and which stream it came from. */
interface LogLine {
  stream: 'out' | 'err'
  /** Unix milliseconds, when the line was written after the times were added. */
  at?: number
  text: string
}

/**
 * How much of the log has been shown.
 *
 * The file is read whole and only the new part is added, so the page grows rather
 * than redraws. Redrawing a log from the top on every line makes the reader's
 * position jump, which is worse than not following it at all.
 */
const consumed = ref<Record<number, number>>({})

/** True while the following loop is in flight, so a second one is not started. */
const followLoopRunning = ref(false)

/**
 * What has already been said about this run on this page.
 *
 * 'failed' is seeded because it is the case that was wrong: a run that failed
 * while nobody was looking announced itself the moment somebody opened it, which
 * reads as though opening the page caused the failure.
 */
/** Whether this page has seen the run for itself, rather than reading about it. */
let sawItLive = false

/** What has already been announced on this page, so that it is said once. */
let outcome: 'passed' | 'failed' | '' = '' 

/**
 * Where each deploying job has got to, while it is getting there.
 *
 * Kept here rather than in the job itself because it is not part of the job: it is the
 * last thing the module said, and it changes many times a minute while the job's own
 * status stays "running" the whole time. Drawn as it arrives and dropped when the job
 * stops running — there is no progress after the end, and a stale bar is worse than no
 * bar because it looks current.
 */
const deployProgress = ref<Record<number, DeployProgress>>({})

/**
 * Everything each deployment has said, not just the latest thing.
 *
 * The steps are drawn from the whole run of a deployment rather than from the last
 * message: a later step saying anything would otherwise wipe the ticks of every step
 * before it, which is a list that goes backwards as the work goes on.
 */
const deploySeen = ref<Record<number, DeployProgress[]>>({})

function noteProgress(event: InstanceEvent) {
  const payload = event.payload ?? {}
  const jobID = Number(payload.job_id ?? 0)
  if (!jobID || typeof payload.message !== 'string') return

  const next = deployProgress.value[jobID]
  // Only a deployment says anything about phases; a test job finishing must not
  // leave a progress bar behind on some other row.
  if (!next && !payload.phase) return

  const said: DeployProgress = {
    phase: String(payload.phase ?? next?.phase ?? ''),
    message: payload.message as string,
    ready: Number(payload.ready ?? next?.ready ?? 0),
    desired: Number(payload.desired ?? next?.desired ?? 0),
    step: Number(payload.step ?? next?.step ?? 0),
    of: Number(payload.of ?? next?.of ?? 0),
  }

  const before = deploySeen.value[jobID] ?? []
  // Only appended when it says something new, so a page left open for an hour does not
  // accumulate ten thousand copies of the same line.
  const last = before[before.length - 1]
  if (!last || last.phase !== said.phase || last.message !== said.message) {
    deploySeen.value = { ...deploySeen.value, [jobID]: [...before, said] }
  }
  deployProgress.value = { ...deployProgress.value, [jobID]: said }
}

/** Nothing running means nothing is being reported about. */
const finishedJobs = computed(() =>
  new Set(
    jobs.value
      .filter((job) => job.status !== 'running' && job.status !== 'pending')
      .map((job) => job.id),
  ),
)
const visibleProgress = computed(() => {
  const out: Record<number, DeployProgress> = {}
  for (const [id, progress] of Object.entries(deployProgress.value)) {
    if (!finishedJobs.value.has(Number(id))) out[Number(id)] = progress
  }
  return out
})

const running = computed(() => jobs.value.some((job) => job.status === 'running'))
const pending = computed(() => jobs.value.some((job) => job.status === 'pending'))

const activeTab = ref<'pipeline' | 'jobs' | 'tests'>('pipeline')
const jobCount = computed(() => jobs.value.length)
const submittedBy = computed(() => {
  const actor = pipeline.value?.triggered_by
  return actor?.name || actor?.username || pipeline.value?.author_name || pipeline.value?.source || ''
})
const sourceLabel = computed(() => {
  if (pipeline.value?.source === 'push') return 'ветвь'
  if (pipeline.value?.source === 'tag') return 'тег'
  return pipeline.value?.source || 'пайплайн'
})
const queueDuration = computed(() => {
  if (!pipeline.value?.started_at) return ''
  const created = Date.parse(pipeline.value.created_at)
  const started = Date.parse(pipeline.value.started_at)
  if (!Number.isFinite(created) || !Number.isFinite(started) || started < created) return ''
  return formatDuration(started - created)
})

/** A compact state mark for a job in the stage graph. */
function statusGlyph(status: string): string {
  switch (status) {
    case 'success': return '✓'
    case 'failed': return '×'
    case 'running': return '◌'
    case 'pending': return '○'
    default: return '–'
  }
}

/** The jobs of each stage, in the order the stages appear in the pipeline. */
const stages = computed<PipelineStage[]>(() => {
  // Whether the run is over at all. A stage that never started because an earlier
  // one failed is not "still to come": drawn in blue next to a red stage it reads as
  // a run that is going to carry on, which is the opposite of what happened.
  const over = pipeline.value?.status === 'failed' || pipeline.value?.status === 'canceled'

  // The stages the API sends are used, but not as they are: it calls such a stage
  // pending, because its jobs are — and it does not know that pending here means
  // never, rather than not yet. The jobs are the facts; what they add up to is
  // worked out here.
  if (pipeline.value?.stages?.length) {
    return pipeline.value.stages.map((stage) => ({
      ...stage,
      status: over && stage.status === 'pending' ? 'skipped' : stage.status,
    }))
  }

  // A run read from somewhere without stage grouping still has to be laid out
  // somehow, and the job's own stage name is the truth in that case.
  const order: string[] = []
  const grouped = new Map<string, PipelineJob[]>()
  for (const job of jobs.value) {
    const stage = job.stage || 'test'
    if (!grouped.has(stage)) {
      grouped.set(stage, [])
      order.push(stage)
    }
    grouped.get(stage)!.push(job)
  }

  return order.map((name) => {
    const inside = grouped.get(name) ?? []
    const status = inside[0]?.status ?? 'pending'
    return {
      name,
      status: over && status === 'pending' ? 'skipped' : status,
      job_count: inside.length,
      jobs: inside.map((job) => ({ iid: job.iid, name: job.name, status: job.status })),
    }
  })
})

const jobByIID = computed(() => {
  const map = new Map<number, PipelineJob>()
  for (const job of jobs.value) map.set(job.iid, job)
  return map
})

const selectedJob = computed(() =>
  selectedIID.value === null ? null : (jobByIID.value.get(selectedIID.value) ?? null),
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const answer = await api.get<{ pipeline: ModulePipeline; jobs: PipelineJob[] }>(
      `/projects/${apiRef.value}/pipelines/${props.runIid}`,
    )
    pipeline.value = answer.pipeline
    jobs.value = answer.jobs

    // The job to show is picked by what the run is doing: the one that failed, or
    // the one running, or the last one. Somebody opening a finished run is almost
    // always after a specific job, and the one they want is the one that went
    // wrong.
    // The address wins: it is where the reader asked to be. Without one, the run
    // itself chooses — the job that failed, else the one running, else the last,
    // which is the job somebody opening a run is almost always after.
    const asked = props.jobIid ?? 0
    if (asked && answer.jobs.some((job) => job.iid === asked)) {
      selectedIID.value = asked
    } else if (selectedIID.value === null || !answer.jobs.some((job) => job.iid === selectedIID.value)) {
      const failed = answer.jobs.find((job) => job.status === 'failed')
      const live = answer.jobs.find((job) => job.status === 'running')
      const last = answer.jobs[answer.jobs.length - 1]
      selectedIID.value = (failed ?? live ?? last)?.iid ?? null
    }

    if (selectedIID.value !== null) await fetchLog(jobByIID.value.get(selectedIID.value)!)
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    loading.value = false
  }
}

/** Reads one job's log and appends what is new. */
async function fetchLog(job: PipelineJob) {
  try {
    const response = await fetch(
      rawApiUrl(
        `/projects/${apiRef.value}/pipelines/${props.runIid}/jobs/${job.iid}/log`,
      ),
      { credentials: 'include' },
    )
    if (!response.ok) return

    const text = await response.text()
    const seen = consumed.value[job.iid] ?? 0
    if (text.length <= seen) return

    const added = parseLog(text.slice(seen))
    consumed.value = { ...consumed.value, [job.iid]: text.length }

    const existing = lines.value[job.iid] ?? []
    // Only the tail is kept in the browser. A long build has thousands of lines and
    // the file on the server holds all of them; the reader is watching the end.
    const merged = [...existing, ...added]
    lines.value = { ...lines.value, [job.iid]: merged.length > 2000 ? merged.slice(-2000) : merged }
  } catch {
    // A log that could not be read this time is not worth interrupting a build for;
    // the next poll tries again.
  }
}

/**
 * Follows a run until nothing is running any more.
 *
 * A run that lasts an hour is watched for the last minute of it, and the only
 * thing that has to stay true meanwhile is that the log grows.
 */
async function follow() {
  if (followLoopRunning.value) return
  followLoopRunning.value = true
  try {
    await followLoop()
  } finally {
    followLoopRunning.value = false
  }
}

async function followLoop() {
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, pollInterval))

    const answer = await api
      .get<{ pipeline: ModulePipeline; jobs: PipelineJob[] }>(
        `/projects/${apiRef.value}/pipelines/${props.runIid}`,
      )
      .catch(() => null)
    // A request that failed is not a reason to stop watching: the page is over a
    // network that blips, and the run is not over.
    if (!answer) continue

    pipeline.value = answer.pipeline
    jobs.value = answer.jobs

    // A page opened for a particular job stays on it: somebody who followed a link
    // to one job's output is reading that job, not browsing the run. Only a page
    // with no job named follows the run along.
    if (!props.jobIid && selectedJob.value && selectedJob.value.status === 'pending') {
      const live = answer.jobs.find((job) => job.status === 'running')
      if (live) selectedIID.value = live.iid
    }

    if (selectedJob.value) await fetchLog(selectedJob.value)

    // A run that was already over when this page opened has not been watched, and
    // an outcome nobody watched happen is not news on this page: it was announced
    // where the reader came from, and saying it here repeats it — once per visit.
    if (jobs.value.some((job) => job.status === 'running' || job.status === 'pending')
      || pipeline.value?.status === 'running') {
      sawItLive = true
    }

    if (jobs.value.some((job) => job.status === 'running')) continue

    // Nothing more will be written; one last read so the final lines are shown.
    await load()

    // Only an outcome this page watched happen. A run that was already over when
    // the page was opened was announced on the list the reader came from, and
    // saying it again here means the same fact twice for one visit — and every
    // time the page is opened afresh after that.
    if (sawItLive && !outcome) {
      if (pipeline.value?.status === 'success') {
        notify(`Пайплайн #${props.runIid} завершился успешно`, { type: 'success' })
        outcome = 'passed'
      } else if (pipeline.value?.status === 'failed') {
        notify(`Пайплайн #${props.runIid} завершился неудачей`, { type: 'error' })
        outcome = 'failed'
      }
    }
    return
  }
}

/**
 * Reads the stored log.
 *
 * Each line carries which stream it came from, so the file stays plain text that
 * reads sensibly in a terminal while the page can still colour a line by what it
 * is.
 */
function parseLog(text: string): LogLine[] {
  const result: LogLine[] = []

  for (const line of text.split('\n')) {
    if (!line) continue

    const stamped = /^((?:out|err)\| )(\d+)\| (.*)$/.exec(line)
    if (stamped) {
      // A line with a moment on it. Kept, because it is the only thing that makes a gap in the
      // log visible — a page that joined halfway through can tell from the times that it did.
      result.push({ stream: stamped[1] === 'err|' ? 'err' : 'out', at: Number(stamped[2]), text: stamped[3] ?? '' })
      continue
    }
    // A line without one, which is every line written before the times were added. Shown the
    // same way rather than as an error: it is a fact about when it was written, not about
    // whether it is true.
    if (line.startsWith('err| ')) {
      result.push({ stream: 'err', text: line.slice(5) })
      continue
    }
    if (line.startsWith('out| ')) {
      result.push({ stream: 'out', text: line.slice(5) })
      continue
    }
    // A line with no marker came from somewhere that did not write one. Shown as
    // ordinary output rather than dropped: a missing line is worse than a wrong
    // colour.
    result.push({ stream: 'out', text: line })
  }
  return result
}

/** Folds or unfolds one stage's jobs. */
function toggleStage(name: string) {
  foldedStages.value = { ...foldedStages.value, [name]: !foldedStages.value[name] }
}

/**
 * Shows one job's log.
 *
 * The address changes with it, so this page can be linked to and the browser's
 * back button walks the jobs that were read.
 */
async function select(job: PipelineJob) {
  selectedIID.value = job.iid
  await fetchLog(job)

  if (props.jobIid !== job.iid) {
    await navigateTo(`/p/${props.projectPath}/-/pipelines/${props.runIid}/jobs/${job.iid}`, {
      replace: true,
    })
  }
}

async function rerun() {
  starting.value = true
  error.value = ''
  try {
    // Run this pipeline's ref again, not the project's default branch. A tag can have
    // its own stages and deploy rules, so substituting main silently changes the run.
    const ref = pipeline.value?.ref?.trim()
    if (!ref) throw new Error('Исходный ref пайплайна недоступен; безопасный перезапуск невозможен')

    const answer = await api.post<{ pipeline: ModulePipeline }>(
      `/projects/${apiRef.value}/pipelines`,
      { ref },
    )
    notify(`Пайплайн #${answer.pipeline.iid} запущен для ${ref}`, { type: 'success' })
    await navigateTo(`/p/${props.projectPath}/-/pipelines/${answer.pipeline.iid}`)
  } catch (caught) {
    error.value = caught instanceof ApiError
      ? caught.message
      : caught instanceof Error ? caught.message : 'запрос не удался'
  } finally {
    starting.value = false
  }
}

let stopWatching: (() => void) | undefined

onMounted(async () => {
  await load()
  if (running.value) await follow()

  // The poll above only runs while something is running here. Once it is over this
  // keeps listening, so a job retried from another page — or a run started from the
  // list — is picked up without a reload.
  stopWatching = watchEvents({
    kinds: ['pipeline.created', 'pipeline.updated', 'deploy.operation', 'job.updated'],
    project: () => props.projectPath,
    onEvent: noteProgress,
    onChange: () => {
      if (!followLoopRunning.value && (running.value || pending.value)) void follow()
    },
  })
})

onBeforeUnmount(() => stopWatching?.())

watch(() => props.jobIid, async (asked) => {
  const iid = asked ?? 0
  if (!iid || selectedIID.value === iid) return
  const job = jobByIID.value.get(iid)
  if (!job) return
  selectedIID.value = iid
  await fetchLog(job)
})

watch(() => props.runIid, async () => {
  lines.value = {}
  consumed.value = {}
  selectedIID.value = null
  await load()
  if (running.value) await follow()
})
</script>

<template>
  <div class="pipeline-run-page">
    <div v-if="loading && !pipeline" class="spinner">Загрузка запуска…</div>

    <div v-else-if="error && !pipeline" class="alert alert-error">{{ error }}</div>

    <template v-else-if="pipeline">
      <div class="p2-breadcrumbs pipeline-run-breadcrumbs">
        <NuxtLink :to="'/p/' + projectPath + '/-/pipelines'">Пайплайны</NuxtLink>
        <b>/</b>
        <strong>#{{ pipeline.iid }}</strong>
      </div>

      <section class="p2-run-summary">
        <button class="p2-delete" type="button" :disabled="starting" @click="rerun">
          {{ starting ? 'Запуск…' : 'Запустить снова' }}
        </button>
        <h1>#{{ pipeline.iid }}</h1>
        <div class="p2-summary-status">
          <span class="p2-passed" :class="'is-' + pipeline.status">
            {{ statusText[pipeline.status] }}
          </span>
          <span>
            Создан {{ timeAgo(pipeline.created_at) }}
            <template v-if="submittedBy">пользователем <strong>{{ submittedBy }}</strong></template>
            <template v-if="pipeline.finished_at">, завершён {{ timeAgo(pipeline.finished_at) }}</template>
          </span>
        </div>

        <div class="p2-commit-line">
          <span>Для коммита</span>
          <code>{{ pipeline.sha.slice(0, 8) }}</code>
          <span class="p2-commit-title">{{ pipeline.title || 'Сообщение коммита недоступно' }}</span>
        </div>

        <div class="p2-pipeline-meta">
          <span class="p2-tag p2-tag-green">{{ sourceLabel }}</span>
          <span class="p2-tag p2-tag-blue">{{ pipeline.ref }}</span>
          <span class="p2-meta-item">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <circle cx="5" cy="8" r="3"/><circle cx="11" cy="8" r="3"/>
            </svg>
            {{ jobCount }} {{ jobCount === 1 ? 'задача' : 'задач' }}
          </span>
          <span class="p2-meta-item">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <circle cx="8" cy="8" r="6"/><path d="M8 4v4l3 2"/>
            </svg>
            {{ running ? 'Выполняется' : formatDuration(pipeline.duration_ms) }}
            <template v-if="queueDuration">, в очереди {{ queueDuration }}</template>
          </span>
        </div>
      </section>

      <div v-if="error" class="alert alert-error pipeline-run-error">{{ error }}</div>
      <div v-if="pending && !running" class="alert alert-info pipeline-run-notice">
        Ожидание, когда раннер возьмёт этот пайплайн.
      </div>

      <nav class="p2-content-tabs" aria-label="Вкладки пайплайна" role="tablist">
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'pipeline'"
          :class="{ active: activeTab === 'pipeline' }"
          @click="activeTab = 'pipeline'"
        >Пайплайн</button>
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'jobs'"
          :class="{ active: activeTab === 'jobs' }"
          @click="activeTab = 'jobs'"
        >Задачи <b>{{ jobCount }}</b></button>
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'tests'"
          :class="{ active: activeTab === 'tests' }"
          @click="activeTab = 'tests'"
        >Тесты <b>0</b></button>
      </nav>

      <section
        v-if="activeTab === 'pipeline'"
        class="p2-pipeline-canvas p2-live-canvas"
        aria-label="Граф задач пайплайна"
        role="tabpanel"
      >
        <div v-if="!stages.length" class="p2-live-empty">В этом пайплайне нет этапов для показа.</div>

        <section
          v-for="stage in stages"
          :key="stage.name"
          class="p2-stage p2-live-stage"
          :class="'is-' + stage.status"
        >
          <div class="p2-stage-title">
            <span>{{ stage.name }}</span>
            <span class="p2-stage-count">{{ stage.job_count }}</span>
          </div>
          <div class="p2-jobs">
            <button
              v-for="entry in stage.jobs"
              :key="entry.iid"
              type="button"
              class="p2-job p2-live-job"
              :class="{
                'is-selected': selectedIID === entry.iid,
                'is-success': entry.status === 'success',
                'is-failed': entry.status === 'failed',
                'is-running': entry.status === 'running',
                'is-pending': entry.status === 'pending'
              }"
              :aria-pressed="selectedIID === entry.iid"
              @click="select(jobByIID.get(entry.iid)!)"
            >
              <span class="p2-live-state" :class="'is-' + entry.status" aria-hidden="true">
                {{ statusGlyph(entry.status) }}
              </span>
              <span class="p2-live-job-name">{{ entry.name }}</span>
              <span v-if="entry.duration_ms" class="p2-live-job-duration">
                {{ formatDuration(entry.duration_ms) }}
              </span>
              <span class="p2-job-open" aria-hidden="true">›</span>
            </button>
          </div>
        </section>
      </section>

      <section
        v-else-if="activeTab === 'jobs'"
        class="p2-jobs-table-wrap pipeline-run-jobs"
        aria-label="Задачи пайплайна"
        role="tabpanel"
      >
        <div v-if="!jobs.length" class="p2-live-empty">В этом пайплайне нет задач для показа.</div>
        <div v-else class="p2-jobs-table">
          <div class="p2-jobs-table-head">
            <span>Статус</span>
            <span>Задача</span>
            <span>Этап</span>
            <span>Образ</span>
            <span aria-hidden="true"></span>
          </div>
          <button
            v-for="job in jobs"
            :key="job.id"
            type="button"
            class="p2-job-row"
            :class="{ 'is-selected': selectedIID === job.iid }"
            :aria-pressed="selectedIID === job.iid"
            @click="select(job)"
          >
            <span class="p2-job-status">
              <span class="p2-passed" :class="'is-' + job.status">{{ statusText[job.status] }}</span>
              <span v-if="job.duration_ms !== undefined" class="p2-job-detail">
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <circle cx="10" cy="10" r="7"/><path d="M10 5v5l3 2"/>
                </svg>
                {{ formatDuration(job.duration_ms) }}
              </span>
              <span class="p2-job-detail">{{ timeAgo(job.created_at) }}</span>
            </span>
            <span class="p2-job-name">
              <span class="p2-job-link">#{{ job.iid }}: {{ job.name }}</span>
              <span class="p2-job-tags">
                <span>{{ job.stage }}</span>
                <span>{{ pipeline.sha.slice(0, 8) }}</span>
              </span>
            </span>
            <span class="p2-job-stage">{{ job.stage }}</span>
            <span class="p2-job-coverage p2-live-job-image">{{ job.image || '—' }}</span>
            <span class="p2-job-row-open" aria-hidden="true">›</span>
          </button>
        </div>
      </section>

      <section v-else class="p2-tests-empty pipeline-run-tests" aria-label="Тесты пайплайна" role="tabpanel">
        <div class="p2-tests-message">
          Отчёты о тестах недоступны для этого пайплайна.
        </div>
      </section>

      <section
        v-if="selectedJob && activeTab !== 'tests'"
        class="p2-log-panel"
        aria-label="Вывод выбранной задачи"
      >
        <div class="p2-log-head">
          <span class="p2-passed" :class="'is-' + selectedJob.status">
            {{ statusText[selectedJob.status] }}
          </span>
          <strong>{{ selectedJob.name }}</strong>
          <span class="p2-log-stage">{{ selectedJob.stage }}</span>
          <span class="p2-log-spacer"></span>
          <span v-if="selectedJob.status === 'running'" class="spinner small"></span>
          <span v-if="selectedJob.image" class="p2-log-image">{{ selectedJob.image }}</span>
          <span v-if="selectedJob.duration_ms !== undefined" class="p2-log-duration">
            {{ formatDuration(selectedJob.duration_ms) }}
          </span>
        </div>
        <div class="p2-log-body">
          <DeploySteps
            v-if="visibleProgress[selectedJob.id]"
            :progress="visibleProgress[selectedJob.id] ?? null"
            :seen="deploySeen[selectedJob.id]"
            :live="selectedJob.status === 'running'"
            :status="selectedJob.status"
          />
          <details v-if="selectedJob.script?.length" class="script p2-script">
            <summary class="muted small">Скрипт ({{ selectedJob.script.length }} строк)</summary>
            <pre class="plain">{{ selectedJob.script.join('\n') }}</pre>
          </details>

          <p v-if="selectedJob.status === 'failed' && selectedJob.error" class="job-reason">
            {{ selectedJob.error }}
          </p>

          <div v-if="lines[selectedJob.iid]?.length" class="pipeline-log">
            <div
              v-for="(line, index) in lines[selectedJob.iid]"
              :key="index"
              class="log-line"
              :class="line.stream === 'err' ? 'stderr' : 'stdout'"
            >{{ line.text }}</div>
          </div>
          <p v-else-if="selectedJob.status === 'pending'" class="p2-log-empty">
            Ожидание, когда раннер возьмёт её.
          </p>
          <p v-else-if="selectedJob.status === 'running'" class="p2-log-empty">
            Выполняется — пока ничего не записано.
          </p>
          <p v-else class="p2-log-empty">Эта задача ничего не записала.</p>
        </div>
      </section>
    </template>
  </div>
</template>
