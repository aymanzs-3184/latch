import { test } from 'node:test';
import assert from 'node:assert/strict';
import { watchJob } from '../src/lib/poll.ts';
const tick = () => new Promise(resolve => setImmediate(resolve));
const job = (status = 'running', poll_after_ms = 2345) => ({ job_id: 'j', document_id: 'd', stage: 'extract', status, poll_after_ms, error_code: null, determination_id: null });
function harness(load, initiallyVisible = true) {
  let visible = initiallyVisible, subscribed, nextId = 0;
  const timers = new Map(), received = [], errors = [];
  const stop = watchJob({ load, onJob: value => received.push(value), onError: error => errors.push(error),
    visible: () => visible, subscribe: callback => { subscribed = callback; return () => { subscribed = undefined; }; },
    setTimer: (callback, ms) => { const id = ++nextId; timers.set(id, { callback, ms }); return id; }, clearTimer: id => timers.delete(id),
  });
  return { received, errors, timers, stop, visibility: value => { visible = value; subscribed?.(); },
    advance: async () => { const [id, value] = timers.entries().next().value; timers.delete(id); value.callback(); await tick(); },
  };
}
test('poll honours server delay and stops at every terminal state', async () => {
  for (const status of ['succeeded', 'failed', 'needs_input']) {
    let calls = 0;
    const h = harness(async () => ++calls === 1 ? job() : job(status));
    await tick(); assert.equal([...h.timers.values()][0].ms, 2345);
    await h.advance(); assert.equal(h.received.at(-1).status, status); assert.equal(h.timers.size, 0); h.stop();
  }
});
test('network failures back off to 10 seconds; not_found stops retrying', async () => {
  let calls = 0;
  const h = harness(async () => { throw new Error(++calls === 7 ? 'not_found' : 'network'); });
  await tick();
  for (const ms of [1000, 2000, 4000, 8000, 10000, 10000]) { assert.equal([...h.timers.values()][0].ms, ms); await h.advance(); }
  assert.equal(h.errors.at(-1).message, 'not_found'); assert.equal(h.timers.size, 0); h.stop();
});
test('hidden tabs do not poll; resume polls once; cleanup ignores late replies', async () => {
  let signal, resolve, calls = 0;
  const h = harness(abort => { calls++; signal = abort; return new Promise(done => { resolve = done; }); }, false);
  assert.equal(calls, 0); h.visibility(true); await h.advance(); assert.equal(calls, 1);
  h.stop(); assert.equal(signal.aborted, true); resolve(job()); await tick();
  assert.equal(h.received.length, 0); assert.equal(h.timers.size, 0);
});
test('visibility changes abort in-flight polling and wait before resuming', async () => {
  let calls = 0, signal, resolve;
  const h = harness(abort => { calls++; signal = abort; return new Promise(done => { resolve = done; }); });
  h.visibility(false); assert.equal(signal.aborted, true); h.visibility(true); assert.equal(calls, 1);
  resolve(job()); await tick(); assert.equal(h.received.length, 0); assert.equal(h.timers.size, 1);
  await h.advance(); assert.equal(calls, 2); h.stop(); resolve(job()); await tick();
});
