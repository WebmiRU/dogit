<script setup lang="ts">
/**
 * This project's places, one row each, and under each row the card about that place.
 *
 * A row is a place and the card under it is that place and nothing else: which pods came
 * up, what the module said, what has been deployed there and which images have ever been
 * there are four questions with four answers for a project that deploys to two
 * clusters. Drawn for the project as a whole they are merged into one, and a rollout on
 * one of them is shown next to a version of the other that has been running for a month
 * — which reads as one deployment that has been going for a month.
 *
 * What a row may change is what is this project's own answer about that place, and two
 * things: whether a push may deploy there by itself, and whether this project may deploy
 * there at all. Everything else about a cluster — where it is, what it is called, which
 * namespace, how long to wait — belongs to whoever installed the module and is on its
 * Options tab. A kubeconfig is a credential and this page is not the place for it: the
 * page is open to everybody who may read the project, and a cluster's address is not
 * theirs to read.
 *
 * Each row saves itself, because a row is what somebody decided: two clusters are two
 * credentials, and a Save that took both would make switching one switch a chance to
 * rewrite the other's answer.
 */
import type { ModuleRow } from '~/types/module'
import { formatDuration, shortDigest, timeAgo } from '~/utils/format'
import {
  podsOn,
  primaryImage,
  replacing,
  replacingPods,
  servedBy,
  wantedPods,
  wantedTags,
  type CurrentAnswer,
} from '~/utils/place-images'
import { onRewake } from '~/lib/eventSocket'

const props = defineProps<{
  projectId: string
  projectPath: string
  module: ModuleRow
  canManage: boolean
}>()

/** One row of the clusters list, as this project sees it. */
interface Place {
  /** The cluster, under the name the module has it by. The place's name is both of these. */
  name: string
  namespace: string
  /**
   * Whether this project has said anything of its own about this place.
   *
   * The core is what knows: a place it has decided nothing about is somebody else's, and
   * the only thing this project may say about it is whether it is in use here.
   */
  ours: boolean
  /**
   * What this project has written down about this place, as the core sent it: the name,
   * the row's identity, and every field this project has decided. Kept whole because a
   * save replaces the level's whole list: a row sent with one switch in it takes every
   * other decision of this project with it.
   */
  own: Record<string, unknown>
  /** The core's own identity of this row, carried on save so that a row keeps the row it is. */
  id?: string
  /** Whether this project may deploy here at all. Nobody having said means yes. */
  inUse: boolean
  /** Whether a push may do it by itself. Nobody having said means yes. */
  autodeploy: boolean
  /**
   * Where this place's images come from, and whether anybody has said.
   *
   * Text rather than a control: a project's page may say a place is in use here or not,
   * but choosing where a cluster pulls from is a decision about the instance, and the
   * only page that makes it is the module's own. An empty string means nobody has chosen,
   * which is not the same as the instance's own registry and is said as such — a
   * deployment is refused over it.
   */
  registry: string
  /** Whether the registry is the one the level above chose rather than this project. */
  registryFromAbove: boolean
  registryOrigin?: string
  /**
   * Whether the run under way has a deployment for this place that has not started.
   *
   * From the run rather than from this page's own reading of the last deployment: the
   * last deployment is about an older commit, and a row showing it green beside a run
   * that is plainly still working through its other places is answering a question
   * nobody asked.
   */
  queued: boolean
}

const places = ref<Place[]>([])

/**
 * Which places the run under way has not reached yet, by name.
 *
 * A name rather than a row, because a name is what the repository's file says and the
 * file is where the deployment names its place. Two rows of one name are one entry in
 * it, and both of them are due: a deployment to a name goes to every place written
 * under it.
 */
const due = ref<Record<string, boolean>>({})
/** Places with work actually under way: a started job or an open phase. */
const workingPlaces = ref<Record<string, boolean>>({})
/** Places whose deploy job exists but has not started any phase yet. */
const preparingPlaces = ref<Record<string, boolean>>({})

function isPlaceWorking(name: string): boolean {
  return workingPlaces.value[name] === true
}

function isPlacePreparing(name: string): boolean {
  return preparingPlaces.value[name] === true && !isPlaceWorking(name)
}

/**
 * What last ran in each place, as the module reports it.
 *
 * Asked for per place rather than once for the project: a page of places shows one
 * card, and a card for one place cannot answer for the others. One small request per
 * place is the price of every row on the page carrying its own answer, and the answer
 * comes from the same place the card would have asked — so the row and the card beside
 * it cannot disagree about the same deployment.
 */
const runs = ref<Record<string, { state: string; started_at?: string; finished_at?: string; duration_ms?: number }>>({})
/** What each place is running now, by the module's own answer. */
const current = ref<Record<string, CurrentAnswer>>({})
/** The same rows as they are stored at the levels above, keyed by name. */
const inherited = ref<Record<string, Record<string, unknown>>>({})
const { add: notify } = useNotifyPool()

const loading = ref(true)
const saving = ref('')
const error = ref('')

/** One deployment, as the module's history reports it. */
interface Run {
  state: string
  started_at?: string
  finished_at?: string
  duration_ms?: number
}

/** The name of the place being added, and whether the form for it is open. */
const adding = ref(false)
const newName = ref('')

/**
 * The address a row names for its registry, and where it came from.
 *
 * The registry a place pulls from is decided by the level — the image_registry
 * setting, inherited from the instance or group down to this project — and the
 * per-place "registry" field on the row is the older spelling of the same idea,
 * still read so a level that was never migrated keeps its answer. What this
 * project wrote wins over what the level above wrote, and an empty string means
 * nobody wrote anything — which is drawn as "not chosen" rather than as a
 * blank, because a blank reads as a fact about a registry that does not exist.
 */
function registryOf(row: Record<string, unknown>, above?: string): string {
  const own = typeof row.registry === 'string' ? row.registry.trim() : ''
  if (own !== '') return own
  return above ?? ''
}

/** What each row's two switches said when it was loaded, so a row knows whether it has changed. */
const loaded = ref<Record<string, { inUse: boolean; autodeploy: boolean }>>({})

/**
 * Where this level's places pull from, and where the level above pulls from.
 *
 * The registry a place deploys from is a decision of the level rather than of
 * the row: image_registry on the module's settings, inherited instance → group
 * → project. A place that says nothing about a registry can still be a place
 * that deploys perfectly well, because the level above said which registry
 * every place of that level uses. Without these the card would read "not
 * chosen" about a deployment that is not refused at all.
 */
const levelRegistry = ref('')
const inheritedLevelRegistry = ref('')

/** A settings value read as a trimmed address, or nothing when it is not one. */
function registryText(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

async function load() {
  // Only the first load blanks the page. A save is followed by a re-read, and a page that
  // goes back to "Loading…" in between takes the place somebody is standing in — the
  // fold closes, the tab returns to Now, and the fields they had just filled in are not
  // there any more. The list is the answer; it is re-read under the eyes of whoever is
  // reading it rather than in place of it.
  if (places.value.length === 0) loading.value = true
  error.value = ''
  try {
    // "own" and not "effective", with the section the levels above published added: a
    // registry this project has decided nothing about is still the registry its images
    // come from, and a card that could only show this project's own answers would say
    // "not chosen" about a place that pulls perfectly well. What the levels above
    // published is only what the module declared safe to publish, so a credential is not
    // in here to be shown in the first place.
    const answer = await api.get<{
      own?: Record<string, unknown>
      inherited?: Record<string, unknown>
      deploy_registries?: Record<string, string>
      origins?: Record<string, string>
    }>(
      `/modules/${props.module.id}/settings?scope=project&projectID=${encodeURIComponent(props.projectId)}`,
    )
    const rows = Array.isArray(answer.own?.clusters)
      ? (answer.own!.clusters as Record<string, unknown>[])
      : []
    levelRegistry.value = registryText(answer.own?.image_registry)
    inheritedLevelRegistry.value = registryText(answer.inherited?.image_registry)
    const aboveRows = Array.isArray(answer.inherited?.clusters)
      ? answer.inherited.clusters as Record<string, unknown>[]
      : []
    const fromAbove = new Map<string, string>()
    for (const row of aboveRows) {
      const name = typeof row?.name === 'string' ? row.name.trim() : ''
      const registry = typeof row?.registry === 'string' ? row.registry.trim() : ''
      if (name !== '' && registry !== '') fromAbove.set(name, registry)
    }

    // A row with no name is a row somebody started filling in, and it is not a place.
    // The name a row is called comes from the core when this project has not named it
    // itself: a place exists here whether this project has an opinion about it or not,
    // and a project that has no name for a cluster still has to be able to say which
    // cluster it is not deploying to.
    const seen: Place[] = []
    for (const row of rows) {
      const name = typeof row?.name === 'string' && row.name.trim()
        ? row.name.trim()
        : (typeof row?.dogit_row_name === 'string' ? row.dogit_row_name.trim() : '')
      if (!name) continue
      // A row may carry its own legacy registry field; the level's image_registry
      // answers for every place that does not; and the level above answers for a
      // project that has not decided. Read in that order, the way the core does.
      const legacy = registryOf(row, fromAbove.get(name))
      const fromLevel = registryText(levelRegistry.value || inheritedLevelRegistry.value)
      const registry = answer.deploy_registries?.[name] ?? (fromLevel || legacy)
      const above = aboveRows.find((candidate) =>
        (typeof row.dogit_row_id === 'string' && candidate.dogit_row_id === row.dogit_row_id)
        || (candidate.name === name && candidate.default_namespace === row.default_namespace),
      )
      seen.push({
        name,
        ours: row.dogit_row_own === true,
        own: { ...row },
        id: typeof row.dogit_row_id === 'string' ? row.dogit_row_id : undefined,
        namespace: typeof row.default_namespace === 'string' ? row.default_namespace : '',
        inUse: (row.enabled ?? above?.enabled) !== false,
        autodeploy: (row.auto_deploy ?? above?.auto_deploy) !== false,
        queued: due.value[name] === true,
        registry,
        registryFromAbove: !!registry && (answer.origins?.image_registry ? answer.origins.image_registry !== 'project' : !levelRegistry.value && !!inheritedLevelRegistry.value),
        registryOrigin: answer.origins?.image_registry,
      })
    }
    places.value = seen

    const baseline: Record<string, { inUse: boolean; autodeploy: boolean }> = {}
    for (const one of seen) baseline[one.name] = { inUse: one.inUse, autodeploy: one.autodeploy }
    loaded.value = baseline
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'the request failed'
  } finally {
    loading.value = false
  }
}

async function loadQueued() {
  try {
    const answer = await api.get<{ places?: { target?: string; queued?: boolean }[] }>(
      `/projects/${props.projectId}/deploy-places`,
    )
    const next: Record<string, boolean> = {}
    for (const one of answer.places ?? []) {
      if (one?.queued && typeof one.target === 'string') next[one.target] = true
    }
    due.value = next
  } catch {
    // A page that cannot tell what the run has not reached yet claims nothing about it:
    // every row falls back to its own last deployment, which is true of the past.
    due.value = {}
  }

  // Read the same durable operation state as the project-wide lamp. The place-queue
  // endpoint can call an operation waiting while its image is building or pushing.
  try {
    const answer = await api.get<{
      active?: {
        place?: string
        status?: string
        running?: boolean
        queued?: boolean
        finished_at?: number | null
        progress?: { phase?: string; finished?: boolean; active_phases?: string[] }
      }[]
    }>(`/projects/${props.projectId}/deploy-operations?finished=0`)
    const working: Record<string, boolean> = {}
    const preparing: Record<string, boolean> = {}
    for (const operation of answer.active ?? []) {
      if (!operation.place || operation.finished_at != null) continue
      // A queued operation is pre-work, even if an older snapshot contains stale phases.
      if (operation.queued === true) {
        preparing[operation.place] = true
        continue
      }
      const phases = operation.progress?.active_phases ??
        (operation.progress?.phase && !operation.progress.finished
          ? [operation.progress.phase]
          : [])
      if (operation.running === true || operation.status === 'running' || phases.length > 0) {
        working[operation.place] = true
        delete preparing[operation.place]
      } else if (operation.status === 'pending' && !working[operation.place]) {
        preparing[operation.place] = true
      }
    }
    workingPlaces.value = working
    preparingPlaces.value = preparing
  } catch {
    workingPlaces.value = {}
    preparingPlaces.value = {}
  }

  for (const place of places.value) place.queued = due.value[place.name] === true
}

/**
 * Reads what last ran in each place on this page.
 *
 * One request per place, and only for the places on the page. A place with no
 * deployment at all is left with no entry rather than an empty one, so that its row
 * shows nothing rather than a claim about a deployment that never happened.
 */
async function loadRuns() {
  const target = props.module.kind.split(':')[1] ?? ''
  const answers = await Promise.all(places.value.map(async (place) => {
    const query = new URLSearchParams({
      target,
      page: '1',
      per_page: '1',
      cluster: place.name,
      namespace: place.namespace,
    })
    const answer = await api.get<{ deployments?: Run[] }>(
      `/projects/${props.projectId}/deployments?${query}`,
    )
    return [place.name, answer.deployments?.[0]] as const
  }))
  const found: Record<string, Run> = {}
  for (const [name, run] of answers) if (run) found[name] = run
  runs.value = found
}

/**
 * What the card under a row says about that place, kept as it says it.
 *
 * The card is the thing that watches the deployment as it happens, so it is the thing
 * that knows; this row only draws its verdict as a dot. Recorded per place rather than
 * as one answer for the page, because two places in one project are two rollouts with
 * two verdicts, and a page of one dot colour for both is a page about neither.
 */
const cardStates = ref<Record<string, { tone: string; word: string }>>({})

function onCardState(name: string, said: { tone: string; word: string }) {
  cardStates.value = { ...cardStates.value, [name]: said }
}

/**
 * What each place is running right now, as its own module says.
 *
 * Asked of the module because only it knows how to ask: a cluster can be asked which
 * image its workload runs, and anything this module deploys to later will have its own
 * answer — or say plainly that it cannot tell you. Reading it out of the history instead
 * would answer a different question, the one about what was last done here, and the two
 * come apart the moment anybody changes a thing by hand.
 *
 * One request per place, and only for the places on the page. A place with no answer
 * left out rather than filled with an empty one, so the row says nothing where it knows
 * nothing.
 */
async function loadCurrent() {
  const target = props.module.kind.split(':')[1] ?? ''
  const answers = await Promise.all(places.value.map(async (place) => {
    const query = new URLSearchParams({
      target,
      cluster: place.name,
      namespace: place.namespace,
    })
    try {
      const answer = await api.get<CurrentAnswer>(
        `/projects/${props.projectId}/deploy-current?${query}`,
      )
      return [place.name, answer] as const
    } catch {
      // A place whose module cannot be reached has no answer, which is a different
      // thing from an answer that says it does not know — and the row shows nothing
      // rather than a claim it cannot support.
      return [place.name, null] as const
    }
  }))
  const found: Record<string, CurrentAnswer> = {}
  for (const [name, answer] of answers) if (answer) found[name] = answer
  current.value = found
}

/**
 * What a module says is running in a place.
 *
 * `asked` is kept because it is the difference between "this is what is there" and
 * "this is the last thing that was written down", and a page that shows both without
 * saying which is which has made two claims out of one line.
 *
 * The answer to what is running, what is coming on and what is on its way out is
 * arithmetic over this, and it lives in ~/utils/place-images: it has to be right about a
 * pod with more than one container, which is a question a person reading a page cannot
 * check and a test can.
 */

/**
 * The image this place is on right now, and how many pods are on it.
 *
 * From the pods and not from what the workload is set to: the setting names the image
 * the rollout is heading for from the moment it is accepted, so a place mid-rollout
 * would be reported as running the new image while every pod is still on the old one.
 */
function onPods(place: Place) {
  return podsOn(current.value[place.name])
}

/** What this place is running, in one line: see ~/utils/place-images. */
function servedByHere(place: Place): string {
  return servedBy(current.value[place.name])
}

/** What this place is being taken off, if a rollout is taking something off. */
function replacingHere(place: Place): string {
  return replacing(current.value[place.name])
}

/** How many pods are on the image this place is being taken off. */
function replacingPodsHere(place: Place): number {
  return replacingPods(current.value[place.name])
}

/**
 * What this place is running, as far as it is known: the names, if it has any, and the
 * digest either way.
 *
 * Both, and never one instead of the other: the names are what a person compares
 * against a release, and the digest is the only thing that says which image it is — a
 * tag can be moved after the fact, and two tags can point at one image. Every image of a
 * workload with several containers, since the names of one container are not the names
 * of the place.
 */
function runningTags(place: Place): string[] {
  const answer = current.value[place.name]
  if (!answer?.known) return []
  return wantedTags(answer)
}

function runningDigest(place: Place): string {
  const answer = current.value[place.name]
  if (!answer?.known) return ''
  return shortDigest(servedByHere(place))
}

/** What the module says is running in this place, in the shape the card takes. */
function nowRunning(place: Place): { image: string; tags?: string[]; pods: number; desired: number } | null {
  const answer = current.value[place.name]
  if (!answer?.known) return null
  const image = primaryImage(answer)
  if (!image) return null
  return {
    image,
    tags: wantedTags(answer),
    // How many pods are on it, of how many this place runs. In the badge rather than in
    // a tooltip: "running" is a claim about pods, and "1 of 3" is the whole of what it
    // means while a rollout is going. Counted across every image the workload is set to,
    // because a pod is on all of them at once and counting one container was counting
    // a fraction of the place.
    pods: wantedPods(answer),
    desired: answer.desired ?? 0,
  }
}

function runningNow(place: Place): boolean {
  const answer = current.value[place.name]
  return Boolean(answer?.known && servedByHere(place))
}

/**
 * How the pods stand, while a rollout is going.
 *
 * "2 on it · 1 still on [75b0eb9ad0e2]" — the split, in the line everybody reads. A row
 * that says one image is running while a third of the place serves another is the same
 * lie as the one this whole line was added to stop, said more quietly.
 */
function podsWording(place: Place): string {
  const answer = current.value[place.name]
  if (!answer?.known) return ''
  const leaving = replacingHere(place)
  const pods = onPods(place)
  if (!leaving || pods.length < 2) return ''
  const on = pods.filter((one) => one.image !== leaving).reduce((sum, one) => sum + one.pods, 0)
  const off = pods.filter((one) => one.image === leaving).reduce((sum, one) => sum + one.pods, 0)
  return `${on} на нём · ${off} ещё на ${shortDigest(leaving)}`
}

/** What this line is a claim about, in full — the digest, where it came from, and how many of its pods. */
function runningTitle(place: Place): string {
  const answer = current.value[place.name]
  if (!answer?.known) return ''
  const parts: string[] = []
  // What the workload is set to, and what the pods are on, said as two different facts
  // because during a rollout they are two different facts.
  if (answer.image) parts.push(`задано: ${answer.image}`)
  for (const one of onPods(place)) {
    const names = one.tags?.length ? `${one.tags.join(' ')} ` : ''
    parts.push(`${one.pods} под(ов) на ${names}${one.image}`)
  }
  if (answer.workload) parts.push(`${answer.workload} в ${place.namespace}`)
  parts.push(answer.asked ? `спрошено: ${answer.asked}` : 'спрошено: этот модуль')
  return parts.join(' · ')
}

/**
 * What one line of a deployment says about a place, taken into this page's answer.
 *
 * The module's own fields, read as the module wrote them: which image it is putting on,
 * how many pods are on it, which image it is taking off and how many are left there. A
 * line that says none of that — a build, a push, a phase of a deployment — is not about
 * what is on the place's pods and changes nothing here.
 */
function noteEvent(payload: Record<string, unknown>) {
  const record = payload.deployment as
    | { cluster?: string; image?: string; workload?: string; tags?: string[] }
    | undefined
  const place = record?.cluster
  if (!place || !record?.image) return

  const ready = Number(payload.ready ?? 0)
  const desired = Number(payload.desired ?? 0)
  const previous = typeof payload.previous === 'string' ? payload.previous : ''

  // A line that says nothing about the pods leaves the last numbers standing.
  //
  // The last line of every deployment is one of those — "finished", with no counts —
  // and writing its zeroes over what came before turned a place that had just been
  // deployed to three pods into one running "0 of 0", which is a claim about a place
  // with no pods.
  const before = current.value[place]
  const on = desired > 0 ? ready : (before?.ready ?? 0)
  const of = desired > 0 ? desired : (before?.desired ?? 0)

  // Never more being taken off than the place has pods.
  //
  // A pod of the new set is counted among the old for a few seconds, until the cluster
  // has named its revision — and "4 of 3 retiring" is a figure about a workload that
  // cannot exist.
  const leaving = typeof payload.retiring === 'number'
    ? (of > 0 ? Math.min(payload.retiring, of) : payload.retiring)
    : Math.max(0, of - on)

  const pods: { image: string; pods: number; tags?: string[] }[] = []
  if (of > 0) pods.push({ image: record.image, pods: on, tags: record.tags })
  if (previous) pods.push({ image: previous, pods: leaving })

  current.value = {
    ...current.value,
    [place]: {
      known: true,
      image: record.image,
      tags: record.tags,
      workload: record.workload,
      ready: on,
      desired: of,
      settled: of > 0 && leaving === 0 && on >= of,
      pods,
      asked: 'модуль, как он сообщает',
    },
  }
}

/** The clock, read every half minute so that "3 minutes ago" does not stand still. */
const tick = ref(Date.now())
let ticker: ReturnType<typeof setInterval> | undefined
onMounted(() => { ticker = setInterval(() => { tick.value = Date.now() }, 30_000) })
onUnmounted(() => clearInterval(ticker))

/**
 * The one line a row carries about its last deployment.
 *
 * The same words the card under it uses, because it is the same fact: when the last run
 * was and how long it took. A row that said it more briefly than the card would be two
 * answers to one question, and the row is the one read first.
 */
function ranAt(place: Place): string {
  void tick.value
  const run = runs.value[place.name]
  if (!run?.started_at) return ''
  const when = timeAgo(run.started_at)
  if (!when) return ''
  if (!run.finished_at) return `начато ${when}, ещё выполняется`
  const took = formatDuration(run.duration_ms ?? spanOf(run))
  return took ? `выполнялось ${when}, заняло ${took}` : `выполнялось ${when}`
}

/** How long it took, from its own two ends when it did not say. */
function spanOf(run: Run): number | undefined {
  if (!run.started_at || !run.finished_at) return undefined
  const from = new Date(run.started_at).getTime()
  const to = new Date(run.finished_at).getTime()
  return Number.isNaN(from) || Number.isNaN(to) ? undefined : Math.max(0, to - from)
}

/**
 * The row's own colour, and what it says.
 *
 * The same three words and the same three colours as the edge of the card below it,
 * from the same run: green for one that ended well, yellow for one going on, red for
 * one that did not, and grey for a place nothing has been deployed to yet. It repeats
 * what the edge says on purpose — the edge is inside a fold, and a list of places has
 * to be readable without opening any of them.
 */
function stateTone(place: Place): { tone: string; word: string } {
  // What the card under it says, when the card has said anything.
  //
  // One answer drawn twice rather than two answers about the same thing. Read apart —
  // a dot from this page's own fetch of the history, an edge from the card's — they
  // disagree the moment either is a moment older than the other, and a row with a grey
  // dot beside a green frame leaves the reader deciding which of the two to believe.
  // A current operation outranks a child dot emitted before its first progress event.
  if (isPlaceWorking(place.name)) return { tone: 'working', word: 'выполняется' }
  if (isPlacePreparing(place.name)) return { tone: 'preparing', word: 'подготовка' }
  const said = cardStates.value[place.name]
  if (said) return said

  const run = runs.value[place.name]
  // This run has not got here yet, which is not the same answer as "the last one went
  // well". The last one was a different commit, and a green dot beside a run that is
  // still working through the places before this one says the run is finished with this
  // place when it has not started it.
  if (place.queued && run?.state !== 'running') {
    return { tone: 'unknown', word: 'этот запуск ещё не дошёл до этого места' }
  }
  if (!run) return { tone: 'unknown', word: 'здесь ещё ничего не разворачивалось' }
  const word = run.state || 'unknown'
  if (word === 'running') return { tone: 'working', word: 'развёртывается' }
  if (word === 'succeeded') return { tone: 'ok', word: 'последнее развёртывание завершилось успешно' }
  if (word === 'failed' || word === 'abandoned') return { tone: 'bad', word: `последнее развёртывание: ${word}` }
  return { tone: 'unknown', word: `последнее развёртывание: ${word}` }
}

/**
 * Flips one switch and saves it there and then.
 *
 * No Save button and no pending state: a switch is a thing you do, not a thing you fill
 * in and confirm, and a switch that has to be saved is a switch somebody leaves in the
 * wrong position because they assumed it had taken. The row's text fields, which do have
 * to be typed and checked, are saved from the row's own Save on the Settings tab.
 *
 * The word beside the switch is the state, so the answer to "did that work" is on the
 * page and not only in a notification that has already gone.
 */
async function flip(place: Place, key: 'inUse' | 'autodeploy') {
  const was = loaded.value[place.name]
  if (!was) return
  const before = { inUse: place.inUse, autodeploy: place.autodeploy }
  place[key] = !place[key]
  saving.value = place.name
  error.value = ''
  try {
    await save(places.value)
    await load()
    const now = place[key]
    const what = key === 'inUse'
      ? `${place.name} теперь ${now ? 'используется' : 'не используется'}`
      : `${place.name} теперь разворачивается ${now ? 'по push' : 'только вручную'}`
    // Seconds, not milliseconds: a number five thousand here is a notice that
    // stays for an hour and a half, and everybody's screen fills with them.
    notify(what, { type: 'success', timer: 5 })
  } catch (caught) {
    place.inUse = before.inUse
    place.autodeploy = before.autodeploy
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
    notify(error.value, { type: 'error', timer: 0 })
  } finally {
    saving.value = ''
  }
}

/**
 * Writes this project's list of places, as it now stands.
 *
 * The whole list, every time. A save replaces what this level holds for the module, so a
 * save of one row is a save of one row: every other place's answers would be gone, and
 * gone without a word, from a page where the only thing that was touched was one switch.
 * Two rows are two answers, and writing one of them must not decide the other.
 */
async function save(rows: Place[]) {
  return api.put(
    `/modules/${props.module.id}/settings/bulk?scope=project&projectID=${encodeURIComponent(props.projectId)}`,
    { values: { clusters: rows.map((one) => own(one)) } },
  )
}

/**
 * What to send about one place.
 *
 * The whole of what this project has written down about it, with its two switches as they
 * now stand — and not just the switch. A row sent with nothing but `enabled` says that
 * this project has decided nothing else about this place either: turn In use off and the
 * project's own Autodeploy off with it, which is two answers changed by one click, one
 * of them not even on screen.
 */
/** Closes the form for adding a place without adding one. */
function cancelAdd() {
  adding.value = false
  newName.value = ''
}

function own(place: Place): Record<string, unknown> {
  // A name is sent only when this project has one of its own: the name on the page is
  // usually the module's, and writing it here would say this project named this place.
  const row: Record<string, unknown> = {}
  // Preserve the project's other declared settings when changing/removing a
  // different place. The server still owns validation and masked secrets.
  const fields = props.module.manifest.settings.find((spec) => spec.key === 'clusters')?.items?.fields ?? []
  for (const field of fields) {
    if (Object.prototype.hasOwnProperty.call(place.own, field.key)) row[field.key] = place.own[field.key]
  }
  if (typeof place.own.name === 'string' && place.own.name.trim()) row.name = place.own.name
  // The identity goes back with the row: without it the core gives a new one on every
  // save, and a row whose identity changes each time is a row nothing can be recognised as.
  if (place.id) row.dogit_row_id = place.id
  row.enabled = place.inUse
  row.auto_deploy = place.autodeploy
  return row
}

/**
 * Removes a place this project added.
 *
 * Only a place that is this project's own row: an inherited place is the
 * module's or the instance's, and the only thing this project may say about it
 * is that it is not in use here — a switch, not a deletion. Removed at once
 * rather than waiting for a Save, the same bargain the switches make: a thing
 * you do is something you can see happen.
 */
async function removePlace(place: Place) {
  if (saving.value || !props.canManage || place.queued || isPlaceWorking(place.name) || isPlacePreparing(place.name)) return
  if (!place.ours && !place.inUse) return
  const message = place.ours
    ? `Удалить ${place.name} из этого проекта? История развёртываний и запущенные ресурсы будут сохранены.`
    : `Исключить унаследованное место ${place.name} из этого проекта? Другие проекты и запущенные ресурсы будут сохранены. Его можно включить снова.`
  if (!window.confirm(message)) return
  const before = places.value
  saving.value = place.name
  error.value = ''
  try {
    const next = place.ours
      ? before.filter((one) => one !== place)
      : before.map((one) => one === place ? { ...one, inUse: false } : one)
    await save(next)
    await load()
    notify(place.ours ? `${place.name} удалено из этого проекта` : `${place.name} отключено для этого проекта`, { type: 'success', timer: 5 })
  } catch (caught) {
    places.value = before
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
    notify(error.value, { type: 'error', timer: 0 })
  } finally {
    saving.value = ''
  }
}

/**
 * Adds a place of this project's own.
 *
 * Below the list rather than inside one place's settings: a place is a row of the list,
 * and a button that adds a row belongs where the rows are, not inside one of them. What it
 * writes is a name and nothing else — where a cluster is, and what it is called at the top
 * of the chain, is the module's to say, and this project's row is only that it uses it
 * and under what name.
 */
async function addPlace() {  const name = newName.value.trim()
  if (!name || saving.value) return
  saving.value = 'adding'
  error.value = ''
  try {
    await save([...places.value, {
      name, namespace: '', ours: true, own: { name }, inUse: true, autodeploy: true,
      // Nothing is deploying to a place that did not exist a moment ago, whatever the
      // run under way was doing.
      queued: false,
      // And nothing says where a place that is only a name pulls from: the row above is
      // where that is written down, and until it is, a deployment to this name is refused.
      // This is the state between adding a name here and the module having a row for it.
      registry: '', registryFromAbove: false,
    }])
    adding.value = false
    newName.value = ''
    await load()
    notify(`${name} теперь одно из мест этого проекта`, { type: 'success', timer: 5 })
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
    notify(error.value, { type: 'error', timer: 0 })
  } finally {
    saving.value = ''
  }
}

/**
 * What each place last ran is part of what this list is: a row that cannot say how its
 * last deployment went is a row somebody has to open to find out. Read with the places,
 * and again whenever the socket comes back — a page that was blind while a deployment
 * ran must not go on showing what was true before it.
 */
async function loadEverything() {
  await loadQueued()
  await load()
  // What is running comes last: it is asked about each place, which is only known once
  // the places are, and it is the answer most likely to be slow — it goes to the module
  // and sometimes to the cluster itself. The row is drawn from the other two first, so
  // a place that takes a moment to answer still shows its name, its switches and its
  // dot.
  await Promise.all([
    loadRuns().catch(() => {
      // A row without its state is a row without a dot; it is not a page that has failed.
    }),
    loadCurrent().catch(() => {}),
  ])
}

onMounted(loadEverything)
watch(() => props.module.id, loadEverything)
onRewake(() => {
  void loadEverything()
})

// A dot that only changes when the page is opened is a dot about the past. Read again
// when something happens to a place, and not on every line of it: a rollout says where
// it has got several times a second, and the answer does not change that often.
let runsSoon: ReturnType<typeof setTimeout> | undefined
watchEvents({
  // `pipeline.updated` as well: a run beginning is the moment every row stops being
  // current, and a page that only re-read on a deployment's own lines says nothing for
  // the whole build — which on a slow build is most of a run.
  kinds: ['deploy.history', 'deploy.operation', 'pipeline.created', 'pipeline.updated'],
  project: () => props.projectPath,
  // What is running is NOT asked again here, and that is the point of the rule this
  // project works by: a request is for a one-off read — the list of images, the list of
  // operations — and everything that happens while somebody watches arrives over the
  // socket. The module's own lines carry which pods are on which image as the rollout
  // goes, and a row that asked the module on every line would be a request behind the
  // thing it is drawing: it is how "running 3/3" showed up once the rollout had already
  // finished, on a card that had been saying nothing for forty seconds.
  onEvent: (event) => {
    // A newly created pipeline already has its deploy jobs in the durable list. Read them
    // now so its place gets a Preparing state before any build or module phase is emitted.
    if (event.kind === 'pipeline.created') {
      void loadQueued()
      return
    }
    // What the module just said, taken as it said it. The row is about one place, and
    // the line says which place and what is on its pods: applied here, the row's line
    // moves with the rollout and keeps the answer the module gave when it ends. Asked
    // for instead, the row is a request behind the thing it is drawing — it says the
    // image from before for as long as the rollout takes, which is the whole minute
    // somebody is watching it.
    noteEvent(event.payload ?? {})

    clearTimeout(runsSoon)
    runsSoon = setTimeout(() => {
      void loadQueued().catch(() => {})
      void loadRuns().catch(() => {})
    }, 800)
  },
})
</script>

<template>
  <section class="project-places">
    <h2 class="places-title">Места {{ module.name }}</h2>
    <p class="muted small">
      Одна строка на каждое место, куда {{ props.projectPath }} может разворачиваться,
      и под ней всё об этом месте: что там происходит, что там было развёрнуто, какие
      образы там были, и его собственные настройки.
    </p>

    <p v-if="error" class="alert alert-error">{{ error }}</p>
    <p v-if="loading" class="spinner">Загрузка…</p>

    <p v-else-if="places.length === 0" class="muted small">
      У этого модуля нет ни одного места, которое этот проект мог бы назвать. Они
      записываются на его вкладке «Опции».
    </p>

    <!-- One place, folded away. The name is the whole of what is shown until somebody
         asks for it, the same way the repository's own configuration folds: a page of
         places that is a page of open cards is a page where nothing stands out. -->
    <!-- Keyed by the core's identity of the row rather than by its name: a place that is
         renamed is the same place, and a page that tore it down and built it again over a
         name would close the fold and lose the tab somebody was on. -->
    <details
      v-for="(place, index) in places"
      :key="place.id ?? place.name"
      class="place"
      :class="{ 'place-off': !place.inUse }"
    >
      <summary class="place-head">
        <!-- Three things on one line, and three places for them: what this place is
             called and whose decision it is, the two answers this project has about it,
             and how its last deployment went. The switches sit in the middle because
             they are what the row is for, and the row's name and its last run are the
             two facts either side of them. -->
        <span class="place-leading">
          <span class="place-name mono">{{ place.name }}</span>

          <!-- Whose place this is, said once, where the place is named. A page that cannot
               answer "whose setting is this" is a page nobody will trust enough to switch
               anything off in. -->
          <span class="badge place-origin" :class="{ ours: place.ours }">
            {{ place.ours ? 'изменено здесь' : 'унаследовано' }}
          </span>

          <!-- Where the images come from, as a fact rather than as a control: a project
               may read where a place pulls from and may not decide it here. Said even
               when nobody has chosen anything, because "nobody has chosen" is the thing
               that stops a deployment and a list of places is where somebody looks first. -->
          <span
            class="muted small place-registry mono"
            :class="{ unchosen: !place.registry }"
          >
            реестр: {{ place.registry || 'не выбран — развёртывание заблокировано' }}
            <span v-if="place.registryFromAbove" class="place-registry-from">({{ place.registryOrigin === 'instance' ? 'инстанс' : place.registryOrigin === 'group' ? 'группа' : 'решено выше' }})</span>
          </span>
        </span>

        <!-- The two answers this project has about this place, in the row that names the
             place, so that a list of places can be read without opening any of them.
             Clicking one saves it at once; clicking the row itself only opens or closes. -->
        <span class="place-switches">
          <label
            class="project-switch-pair"
            @click.stop
            title="Автодеплой: может ли push или тег сами развернуть в это место. Выключено означает, что запуск всё равно происходит, а образ всё равно собирается — только развёртывание здесь ждёт, пока кто-нибудь запустит его вручную."
          >
            <button
              class="switch"
              :class="{ on: place.autodeploy }"
              type="button"
              role="switch"
              aria-label="Автодеплой здесь"
              :aria-checked="place.autodeploy"
              :disabled="saving === place.name || !props.canManage || !place.inUse"
              @click.stop="flip(place, 'autodeploy')"
            >
              <span class="knob" />
            </button>
            <span class="switch-name">Автодеплой</span>
          </label>

          <!-- This one's label is its state, ON or OFF, and it sits where the other
               labels sit: a switch with a name on its left and a switch with a name on
               its right is two rows that read as one, and every switch on the page
               should be found by looking in the same place for its name. What the switch
               answers — may this project deploy here at all — is in its tooltip. -->
          <label
            class="project-switch-pair"
            @click.stop
            title="Используется: может ли этот проект вообще разворачивать сюда. Выключено оставляет место настроенным на собственной странице модуля и нетронутым здесь — выключено для этого проекта, а не удалено."
          >
            <button
              class="switch"
              :class="{ on: place.inUse }"
              type="button"
              role="switch"
              aria-label="Используется здесь"
              :aria-checked="place.inUse"
              :disabled="saving === place.name || !props.canManage"
              @click.stop="flip(place, 'inUse')"
            >
              <span class="knob" />
            </button>
            <span class="switch-state">{{ place.inUse ? 'Вкл' : 'Выкл' }}</span>
          </label>
        </span>

        <!-- A place this project added is this project's to remove. An inherited
             place is not: the switch beside it is the whole of what this level may
             say about it, and a Remove on it would promise a deletion that cannot
             happen. -->
        <button
          v-if="props.canManage && (place.ours || place.inUse)"
          class="link-button place-remove"
          type="button"
          :disabled="!!saving || place.queued || isPlaceWorking(place.name) || isPlacePreparing(place.name)"
          :title="place.ours ? 'Удалить это место, добавленное проектом' : 'Отключить это унаследованное место только для этого проекта'"
          @click.stop.prevent="removePlace(place)"
        >
          {{ place.ours ? 'Удалить' : 'Исключить' }}
        </button>

        <!-- What is running here right now, how the last deployment went, and one dot. The
             dot repeats the colour of the card's edge on purpose: the edge is inside a
             fold, and a list of places has to be read without opening any of them. -->
        <span class="place-trailing">
          <!-- What is there, before how it got there: the version is the answer to "what
               is deployed", and the one below it answers a different question. Written
               from the module's own answer rather than from the history, because the
               history says what was done and this says what is.

               Drawn as the Images tab draws them — the name as a tag chip, the digest as
               a badge — because a row that names a version two ways from the table
               underneath it is two facts to match up before either can be read. -->
          <span
            v-if="runningNow(place)"
            class="small place-running"
            :title="runningTitle(place)"
          >
            выполняется
            <span
              v-for="tag in runningTags(place)"
              :key="tag"
              class="tag mono"
            >{{ tag }}</span>
            <span class="badge badge-neutral place-running-digest mono">{{ runningDigest(place) }}</span>
            <span v-if="podsWording(place)" class="muted place-running-split">
              {{ podsWording(place) }}
            </span>
          </span>
          <span v-else-if="current[place.name]?.reason" class="muted small place-running">
            {{ current[place.name]?.reason }}
          </span>
          <!-- Said before the last run rather than instead of it: both are true, and the
               order is what keeps them from being read as one. -->
          <span v-if="place.queued && !isPlaceWorking(place.name)" class="muted small place-queued">ждёт своей очереди</span>
          <span v-if="ranAt(place)" class="muted small place-ran">последнее развёртывание: {{ ranAt(place) }}</span>
          <span
            class="place-state"
            :class="stateTone(place).tone"
            :title="stateTone(place).word"
            :aria-label="stateTone(place).word"
            role="img"
          />
        </span>
      </summary>

      <div class="place-body">
        <!-- The card about this place and no other. -->
        <ModuleDeployments
          :project-id="props.projectId"
          :project-path="props.projectPath"
          :module="module"
          :can-manage="props.canManage"
          :place="{ cluster: place.name, namespace: place.namespace }"
          :queued="place.queued && !isPlaceWorking(place.name)"
          :preparing="isPlacePreparing(place.name)"
          :now-running="nowRunning(place)"
          :replacing="replacingHere(place)"
          :replacing-pods="replacingPodsHere(place)"
          :show-repository="index === 0"
          @state="onCardState(place.name, $event)"
          @settings-changed="load"
        />
      </div>
    </details>

    <!-- Adding a place: below the rows, because that is what it does to the list. -->
    <div v-if="props.canManage" class="places-add">
      <form v-if="adding" class="places-add-form" @submit.prevent="addPlace">
        <input
          v-model="newName"
          class="add-name"
          type="text"
          placeholder="место, например production-eu"
          aria-label="Название добавляемого места"
          spellcheck="false"
        >
        <button
          class="btn btn-small btn-primary"
          type="submit"
          :disabled="saving === 'adding' || !newName.trim()"
        >
          {{ saving === 'adding' ? 'Добавление…' : 'Добавить' }}
        </button>
        <button class="btn btn-small" type="button" @click="cancelAdd">
          Отмена
        </button>
      </form>
      <button v-else class="btn btn-small" type="button" @click="adding = true">
        Добавить место
      </button>
    </div>
  </section>
</template>

