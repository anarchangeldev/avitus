import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { claimPerson, describeMyself, freePersons } from './claim.ts';

const VIEWER = {
  name: 'Babička', salutation: null, level: 'vse', admin: false, pending: 0, previous_visit: null,
  has_person: false, person: null, claim: null,
};
const realFetch = globalThis.fetch;
let calls: { path: string; init: RequestInit }[] = [];
let reloads = 0;

function serve(answer: (path: string) => Response | Promise<Response>): void {
  calls = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    calls.push({ path: String(input), init });
    return answer(String(input));
  }) as typeof fetch;
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

Object.assign(globalThis, { location: { reload: () => reloads++ } });

afterEach(() => {
  globalThis.fetch = realFetch;
  Reflect.deleteProperty(globalThis, '__EDITION__');
  reloads = 0;
});

test('free persons come from the service', async () => {
  const free = [{ id: 'os-0012', name: 'Jana Nováková', relation: 'sestra' }];
  serve((path) => json(path === '/api/ja' ? VIEWER : free));
  assert.deepEqual(await freePersons(), free);
});

test('an error, 403 or an odd answer means nobody is free', async () => {
  for (const answer of [() => json({ error: 'forbidden' }, 403), () => Promise.reject(new TypeError('offline')),
    () => json({ id: 'os-0012' }), () => json([{ id: 'os-0012' }])]) {
    serve((path) => (path === '/api/ja' ? json(VIEWER) : answer()));
    assert.deepEqual(await freePersons(), []);
  }
});

test('overview never asks for the free persons', async () => {
  serve(() => json({ ...VIEWER, level: 'prehled' }));
  assert.deepEqual(await freePersons(), []);
  assert.deepEqual(calls.map((call) => call.path), ['/api/ja']);
  Object.assign(globalThis, { __EDITION__: 'prehled' });
  serve(() => json(VIEWER));
  assert.deepEqual(await freePersons(), []);
  assert.deepEqual(calls, []);
});

test('claiming posts the person with the header of the service and reloads the page', async () => {
  serve(() => json({ person: 'os-0012' }));
  assert.deepEqual(await claimPerson('os-0012'), { ok: true });
  assert.equal(calls[0]?.path, '/api/ja/osoba');
  assert.equal(calls[0]?.init.method, 'POST');
  assert.equal(new Headers(calls[0]?.init.headers).get('X-Rodokmen'), '1');
  assert.equal(new Headers(calls[0]?.init.headers).get('Content-Type'), 'application/json');
  assert.equal(calls[0]?.init.body, '{"person":"os-0012"}');
  assert.equal(reloads, 1);
});

test('describing myself posts the text, 204 is success', async () => {
  serve(() => new Response(null, { status: 204 }));
  assert.deepEqual(await describeMyself('Jana, dcera Petra'), { ok: true });
  assert.equal(calls[0]?.path, '/api/ja/kdo-jsem');
  assert.equal(calls[0]?.init.body, '{"text":"Jana, dcera Petra"}');
});

test('claiming: 409 returns the message of the service, no answer a plain sentence, double click sends once', async () => {
  const taken = 'Tahle karta už někomu patří. Zavolej správci.';
  serve(() => json({ error: 'person_taken', message: taken }, 409));
  assert.deepEqual(await claimPerson('os-0012'), { ok: false, message: taken });

  for (const answer of [() => Promise.reject(new TypeError('offline')), () => new Response('<html>', { status: 502 })]) {
    serve(answer);
    const result = await claimPerson('os-0012');
    assert.equal(result.ok, false);
    assert.match(result.ok ? '' : result.message, /Zkus to za chvíli znovu\.$/);
  }
  assert.equal(reloads, 0);

  serve(() => json({ person: 'os-0012' }));
  const both = await Promise.all([claimPerson('os-0012'), claimPerson('os-0012')]);
  assert.equal(calls.length, 1);
  assert.deepEqual(both, [{ ok: true }, { ok: true }]);
  assert.equal(reloads, 1);
});
