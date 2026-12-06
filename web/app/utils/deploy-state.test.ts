import { test } from 'node:test'
import assert from 'node:assert/strict'
import { phaseState, terminalStatus, operationActivity, mergeOperationState, mergePhaseHistory, newestFirst, phaseEvidenceForStatus } from './deploy-state.ts'

test('superseded build in progress and unstarted deployment never turn green', () => {
  assert.equal(terminalStatus('superseded'), true)
  assert.equal(phaseState({phase: 'build:nginx'}, false, false, true), 'skipped')
  assert.equal(phaseState(undefined, false, false, true), 'skipped')
  assert.equal(phaseState({phase: 'push:api', finished: true}, false, false, true), 'done')
})
test('only actual completion is green, even when the operation succeeded', () => {
  assert.equal(phaseState(undefined, false, false, true), 'skipped')
  assert.equal(phaseState({phase: 'retire'}, false, false, true), 'skipped')
  assert.equal(phaseState({finished: true, failed: true}, false, false, true), 'failed')
  assert.equal(phaseState({finished: true}, false, true, false), 'done')
  assert.equal(phaseState({phase: 'build:nginx'}, true, true, false), 'now')
  assert.equal(phaseState(undefined, false, true, false), 'waiting')
})
const pending: {status: string; running: boolean; queued: boolean; started_at: number | null; finished_at: number | null} = {status: 'pending', running: false, queued: false, started_at: null, finished_at: null}
test('closing one image phase before the next arrives does not return to preparation', () => {
  assert.equal(operationActivity(pending), 'preparing')
  assert.equal(operationActivity(pending, [], ['build:api']), 'working')
  assert.equal(operationActivity(pending, [{phase: 'build:api', finished: true}], []), 'working')
  assert.equal(operationActivity({...pending, queued: true}, [{phase: 'push:api', finished: true}], []), 'preparing')
  assert.equal(operationActivity({...pending, status: 'superseded'}, [{phase: 'build:api'}]), 'terminal')
})
test('stale HTTP response cannot reset an operation after a live event', () => {
  const running = {...pending, status: 'running', running: true, started_at: 123}
  assert.deepEqual(mergeOperationState(pending, running, true), running)
  assert.deepEqual(mergeOperationState(pending, running, false), pending)
  const ended = {...pending, status: 'superseded', finished_at: 234}
  assert.deepEqual(mergeOperationState(ended, running, true), ended)
  const queued = {...pending, queued: true}
  assert.deepEqual(mergeOperationState(queued, running, true), queued)
})

test('snapshot merge preserves completed evidence and accepts a missing closure', () => {
  const begun = {phase: 'build:api', message: 'building'}
  const done = {phase: 'build:api', message: 'finished', finished: true}
  const live = {phase: 'push:nginx', message: 'pushing'}
  assert.deepEqual(mergePhaseHistory([done, live], [begun, done], false), [begun, done, live])
  assert.deepEqual(mergePhaseHistory([begun], [done], false), [begun, done])
  assert.deepEqual(mergePhaseHistory([done, live], [begun, live], true), [begun, done, live])
})
test('newest candidate stays above an older running job and terminal state cannot regress', () => {
  const running = {...pending, status: 'running', running: true, job_id: 4}
  const newer = {...pending, job_id: 5}
  assert.deepEqual(newestFirst([running, newer]).map(one => one.job_id), [5, 4])
  const ended = {...running, status: 'superseded', running: false, finished_at: 234}
  assert.deepEqual(mergeOperationState(running, ended, true), ended)
  assert.deepEqual(mergeOperationState(running, ended, false), running)
})

test('a superseded operation cannot claim Kubernetes phases even in legacy snapshots', () => {
  const falseClosure = {phase: 'apply', finished: true}
  assert.equal(phaseEvidenceForStatus('apply', falseClosure, 'superseded'), undefined)
  assert.equal(phaseEvidenceForStatus('apply', falseClosure, 'success'), falseClosure)
  const built = {phase: 'build:api', finished: true}
  assert.equal(phaseEvidenceForStatus('build:api', built, 'superseded'), built)
})
