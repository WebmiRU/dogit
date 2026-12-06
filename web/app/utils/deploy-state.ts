/** Presentation of observed deployment state. A plan is not evidence of work. */
export type StepState = 'done' | 'now' | 'failed' | 'waiting' | 'skipped'

type PhaseEvidence = {
  phase?: string
  finished?: boolean
  failed?: boolean
}

export function phaseState(
  heard: PhaseEvidence | undefined, active: boolean, live: boolean, terminal: boolean,
): StepState {
  if (heard?.failed) return 'failed'
  if (heard?.finished) return 'done'
  if (live && active) return 'now'
  return terminal ? 'skipped' : 'waiting'
}

const terminalStatuses = new Set([
  'success', 'failed', 'error', 'refused', 'skipped', 'superseded',
  'canceled', 'interrupted', 'abandoned',
])

export function terminalStatus(status?: string): boolean {
  return terminalStatuses.has(status ?? '')
}

type OperationState = {
  status: string
  running: boolean
  queued: boolean
  started_at: number | null
  finished_at: number | null
}

export function operationActivity(
  operation: OperationState, seen: readonly PhaseEvidence[] = [], active: readonly string[] = [],
): 'terminal' | 'preparing' | 'working' {
  if (operation.finished_at != null || terminalStatus(operation.status)) return 'terminal'
  // An actual server-side queue is different from the gap between phase events.
  if (operation.queued) return 'preparing'
  if (operation.running || operation.status === 'running' || operation.started_at != null ||
      active.length > 0 || seen.some((line) => Boolean(line.phase))) return 'working'
  return 'preparing'
}

/** A read begun before the latest event must not undo newer live state.
 * A terminal server record and a real queue always take precedence.
 */
export function mergeOperationState<T extends OperationState>(
  incoming: T, previous: T | undefined, changedDuringFetch: boolean,
): T {
  if (!previous || incoming.finished_at != null || terminalStatus(incoming.status)) return incoming
  // A fresh durable response can report a user-requested retry of the same job.
  if (!changedDuringFetch) return incoming
  if (previous.finished_at != null || terminalStatus(previous.status)) return previous
  if (incoming.queued) return incoming
  return {
    ...incoming,
    status: previous.status,
    running: previous.running,
    queued: previous.queued,
    started_at: incoming.started_at ?? previous.started_at,
  }
}

/** Merge snapshots without allowing an earlier line to erase phase completion. */
export function mergePhaseHistory<T extends PhaseEvidence>(
  current: readonly T[], snapshot: readonly T[], liveChanged: boolean,
): T[] {
  const identity = (line: T) => JSON.stringify(line)
  const known = new Set(current.map(identity))
  const latest = new Map(current.filter(line => line.phase).map(line => [line.phase, line]))
  const missing: T[] = []
  const updates: T[] = []
  for (const line of snapshot) {
    const key = identity(line)
    if (known.has(key)) continue
    known.add(key)
    const previous = latest.get(line.phase)
    if (liveChanged || ((previous?.finished || previous?.failed) && !line.finished && !line.failed)) {
      missing.push(line)
    } else {
      updates.push(line)
      latest.set(line.phase, line)
    }
  }
  return [...missing, ...current, ...updates]
}

export function newestFirst<T extends { job_id: number }>(operations: readonly T[]): T[] {
  return [...operations].sort((a, b) => b.job_id - a.job_id)
}

// A superseded candidate was never claimed by the deployment worker. Older
// snapshots may have fabricated completion of its Kubernetes phases.
export function phaseEvidenceForStatus<T extends PhaseEvidence>(
  phase: string, heard: T | undefined, status?: string,
): T | undefined {
  if (status === 'superseded' && phase !== 'build' && phase !== 'push' &&
      !phase.startsWith('build:') && !phase.startsWith('push:')) return undefined
  return heard
}
