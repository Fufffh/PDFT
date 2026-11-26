// Exercise browser state transitions without a browser or npm dependencies.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const base = new URL('../src/pdf2zh_lite/static/', import.meta.url);
const html = fs.readFileSync(new URL('index.html', base), 'utf8');
const elements = new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(([, id]) => [id, {
  hidden: false, disabled: false, textContent: '', value: '', style: {}, firstChild: {textContent: ''},
  classList: {toggle() {}, add() {}, remove() {}},
  addEventListener() {}, setAttribute() {}, focus() {}, click() {},
}]));
const timers = new Map();
let nextTimer = 0, mode = 'init', pendingFetch;
const task = {id: 'test', name: 'paper.pdf', pages: 1, status: 'done', progress: 100, stage: '完成', warning: '', error: ''};
const response = body => ({ok: true, json: async () => body});
const sandbox = vm.createContext({
  document: {
    getElementById(id) { assert.ok(elements.has(id), `Missing HTML element: ${id}`); return elements.get(id); },
    body: {classList: {toggle() {}}},
  }, AbortController, FormData,
  setTimeout(callback, delay) { const id = ++nextTimer; timers.set(id, {callback, delay}); return id; },
  clearTimeout(id) { timers.delete(id); },
  async fetch(url) {
    if (url === '/api/settings') return response({base_url: 'https://example.com/v1', model: 'test', has_key: true, remember: true});
    if (url === '/api/tasks/latest') return response({task: null});
    if (mode === 'offline') throw new TypeError('Failed to fetch');
    if (mode === 'pending') return new Promise(resolve => { pendingFetch = resolve; });
    return response(task);
  },
});
const source = fs.readFileSync(new URL('app.js', base), 'utf8').replace(/init\(\);\s*$/, 'globalThis.ready = init();');
vm.runInContext(source, sandbox);
await sandbox.ready;

mode = 'offline';
await vm.runInContext("taskId='test'; setBusy(true); poll()", sandbox);
assert.equal(elements.get('translate').disabled, true, 'A disconnect must not allow another upload');
assert.equal(elements.get('error').hidden, false);
const retry = [...timers.values()].find(timer => timer.delay < 10000);
assert.ok(retry, 'A disconnect must schedule reconnect');
mode = 'done';
await retry.callback();
assert.equal(elements.get('download').hidden, false);
assert.equal(elements.get('error').hidden, true, JSON.stringify({error: elements.get('error').textContent, generation:vm.runInContext('pollGeneration', sandbox), reconnects:vm.runInContext('reconnects', sandbox),timers:[...timers.values()].map(t=>t.delay)}));
assert.equal(elements.get('translate').disabled, false);

task.warning = '检测到可能漏译';
sandbox.task = task;
vm.runInContext('renderTask(task)', sandbox);
assert.equal(elements.get('task-note').textContent, task.warning);

mode = 'pending';
const oldPoll = vm.runInContext("pollGeneration++; setBusy(true); poll()", sandbox);
vm.runInContext("pollGeneration++; renderTask({...task, status:'cancelled', stage:'已取消', warning:''})", sandbox);
pendingFetch(response({...task, status: 'running', stage: '翻译中'}));
await oldPoll;
assert.equal(elements.get('task-heading').textContent, '已取消', 'A stale poll must not undo cancellation');
assert.equal(elements.get('translate').disabled, false);
console.log('UI state checks passed: reconnect, completion, warning, stale polling after cancellation');
