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
  if (!previous || !changedDuringFetch || incoming.queued ||
      incoming.finished_at != null || terminalStatus(incoming.status) ||
      previous.finished_at != null || terminalStatus(previous.status)) return incoming
  return {
    ...incoming,
    status: previous.status,
    running: previous.running,
    queued: previous.queued,
    started_at: incoming.started_at ?? previous.started_at,
  }
}
