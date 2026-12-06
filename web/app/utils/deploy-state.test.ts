import { test } from 'node:test'
import assert from 'node:assert/strict'
import { phaseState, terminalStatus, operationActivity, mergeOperationState } from './deploy-state.ts'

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
