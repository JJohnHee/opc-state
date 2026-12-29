const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const html = readFileSync(join(__dirname, '..', 'cockpit.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function cockpit() {
  const dom = {};
  const requests = [];
  let refresh;
  vm.runInNewContext(script, {
    document: { getElementById: id => dom[id] ??= {} },
    fetch: () => new Promise(resolve => requests.push(resolve)),
    setInterval(fn, ms) {
      assert.equal(ms, 30000);
      refresh = fn;
    },
  });
  return { dom, requests, refresh };
}

const ok = label => ({
  ok: true,
  json: async () => ({ generated_at: label, seats: [{ seat: label }] }),
});
const unavailable = { ok: false, status: 503 };

// Allow fetch and JSON promises across the VM boundary to settle without timers.
async function respond(resolve, response) {
  resolve(response);
  for (let i = 0; i < 12; i++) await Promise.resolve();
}

function check(dom, label, stale = false) {
  assert.ok(dom.seats.innerHTML.includes('<h3>' + label + ' '), 'expected seat ' + label);
  assert.ok(dom.meta.textContent.includes('采集 ' + label + ' ·'));
  assert.equal(dom.dot.className, stale ? 'dot stale' : 'dot');
  assert.match(dom.healthText.textContent, stale ? /^数据源不可达$/ : /^实时 · /);
  if (stale) assert.match(dom.errs.innerHTML, /HTTP 503/);
  else assert.equal(dom.errs.innerHTML, '');
}

test('late initial success cannot replace a newer refresh', async () => {
  const { dom, requests, refresh } = cockpit();
  refresh();
  await respond(requests[1], ok('B'));
  check(dom, 'B');
  await respond(requests[0], ok('A'));
  check(dom, 'B');
});

test('an obsolete failure stops retrying and cannot mark newer data stale', async () => {
  const { dom, requests, refresh } = cockpit();
  await respond(requests[0], unavailable);
  refresh();
  await respond(requests[2], ok('B'));
  check(dom, 'B');
  await respond(requests[1], unavailable);
  if (requests[3]) await respond(requests[3], unavailable);
  check(dom, 'B');
  assert.equal(requests.length, 3);
});

test('late fallback success cannot clear a newer failure', async () => {
  const { dom, requests, refresh } = cockpit();
  await respond(requests[0], ok('seed'));
  refresh();
  await respond(requests[1], unavailable);
  refresh();
  for (const i of [3, 4, 5]) await respond(requests[i], unavailable);
  check(dom, 'seed', true);
  await respond(requests[2], ok('A'));
  check(dom, 'seed', true);
});

test('a newer pending request invalidates even the last source of an older refresh', async () => {
  for (const response of [ok('A'), unavailable]) {
    const { dom, requests, refresh } = cockpit();
    await respond(requests[0], ok('seed'));
    refresh();
    await respond(requests[1], unavailable);
    await respond(requests[2], unavailable);
    refresh();
    await respond(requests[3], response);
    check(dom, 'seed');
    await respond(requests[4], ok('B'));
    check(dom, 'B');
  }
});

test('sequential refreshes retain the last snapshot on failure and recover', async () => {
  const { dom, requests, refresh } = cockpit();
  await respond(requests[0], ok('A'));
  check(dom, 'A');
  refresh();
  await respond(requests[1], ok('B'));
  check(dom, 'B');
  refresh();
  for (const i of [2, 3, 4]) await respond(requests[i], unavailable);
  check(dom, 'B', true);
  refresh();
  await respond(requests[5], ok('C'));
  check(dom, 'C');
});
