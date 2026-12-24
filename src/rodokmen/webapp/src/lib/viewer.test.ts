import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { adminPending, fillRelations, getPersonal, getViewer, mayContributeAbout, showConfidential } from './viewer.ts';

const VIEWER = {
  name: 'Babička', salutation: null, level: 'vse', admin: false, pending: 0, previous_visit: null,
  has_person: false, person: null, claim: null,
};
const PERSONAL = {
  format: 1, release: '20261222T181800Z', relations: { 'os-0010': 'pradědeček' }, ancestors: [], questions: [],
};
const realFetch = globalThis.fetch;
let calls: string[] = [];

function serve(answer: (path: string) => Response | Promise<Response>): void {
  calls = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    calls.push(String(input));
    return answer(String(input));
  }) as typeof fetch;
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

afterEach(() => {
  globalThis.fetch = realFetch;
});

test('no service, 401 or odd answer means no viewer', async () => {
  const answers = [
    () => Promise.reject(new TypeError('offline')),
    () => json({ error: 'unauthorized' }, 401),
    () => json({ error: 'waiting' }, 403),
    () => new Response('<html>nginx</html>'),
    () => json(null),
    () => json({ ...VIEWER, level: 'root' }),
    () => json({ ...VIEWER, name: undefined }),
    () => json({ ...VIEWER, person: 5 }),
  ];
  for (const answer of answers) {
    serve(answer);
    assert.equal(await getViewer(), null);
    assert.equal(await getPersonal(), null);
  }
});

test('a known viewer is read as the service sends it', async () => {
  serve(() => json(VIEWER));
  assert.deepEqual(await getViewer(), VIEWER);
  assert.deepEqual(calls, ['/api/ja']);
});

test('204 for the personal file means null', async () => {
  serve(() => new Response(null, { status: 204 }));
  assert.equal(await getPersonal(), null);
});

test('a personal file of another shape means null', async () => {
  for (const body of [[], { ...PERSONAL, format: 2 }, { ...PERSONAL, relations: null },
    { ...PERSONAL, ancestors: {} }, { ...PERSONAL, questions: 'ot-0001' }]) {
    serve(() => json(body));
    assert.equal(await getPersonal(), null);
  }
});

test('account without a person gets the default file and no "tvůj"', async () => {
  serve((path) => json(path === '/api/ja' ? VIEWER : PERSONAL));
  const element = { dataset: { relation: 'os-0010' }, textContent: '', hidden: true };
  fillRelations([element], await getPersonal(), (await getViewer())?.person ?? null);
  assert.equal(element.textContent, 'pradědeček');
});

test('personal file is read again on every page and never stored', async () => {
  const touched: string[] = [];
  const storage = new Proxy({}, { get: (_, name) => () => touched.push(String(name)) });
  Object.assign(globalThis, { localStorage: storage, sessionStorage: storage });
  serve(() => json(PERSONAL));
  await getPersonal();
  await getPersonal();
  assert.deepEqual(calls, ['/api/ja/osobni', '/api/ja/osobni']);
  assert.deepEqual(touched, []);
});

test('parts of one page share one request', async () => {
  serve(() => json(VIEWER));
  await Promise.all([getViewer(), getViewer()]);
  assert.equal(calls.length, 1);
});

test('relation fills only elements it knows, the rest stays hidden', () => {
  const span = (id: string) => ({ dataset: { relation: id }, textContent: '', hidden: true });
  const known = span('os-0010'), unknown = span('os-0011'), inherited = span('toString'), own = span('os-0012');
  fillRelations([known, unknown, inherited, own], { ...PERSONAL, format: 1 }, 'os-0012');
  assert.deepEqual([known.textContent, known.hidden], ['pradědeček', false]);
  assert.deepEqual([unknown.textContent, unknown.hidden], ['', true]);
  assert.deepEqual([inherited.textContent, inherited.hidden], ['', true]);
  assert.deepEqual([own.textContent, own.hidden], ['To jsi ty', false]);
  const without = span('os-0010');
  fillRelations([without], null, null);
  assert.equal(without.hidden, true);
});

test('pending is shown only to an administrator', () => {
  assert.equal(adminPending(null), null);
  assert.equal(adminPending({ ...VIEWER, level: 'vse', pending: 3 }), null);
  assert.equal(adminPending({ ...VIEWER, level: 'vse', admin: true, pending: 3 }), 3);
  assert.equal(adminPending({ ...VIEWER, level: 'vse', admin: true, pending: 0 }), 0);
});

test('the link to the confidential part is shown only to whom the server lets in', () => {
  const shown = (viewer: Parameters<typeof showConfidential>[1]) => {
    const link = { hidden: true };
    showConfidential([link], viewer);
    return !link.hidden;
  };
  const viewer = { ...VIEWER, level: 'vse' as const };
  assert.equal(shown({ ...viewer, confidential: true }), true);
  assert.equal(shown({ ...viewer, confidential: false }), false);
  assert.equal(shown(viewer), false);
  assert.equal(shown({ ...viewer, level: 'prehled', confidential: true }), false);
  assert.equal(shown(null), false);
});

test('something about the living can be sent only to a service that keeps it confidential', () => {
  const viewer = { ...VIEWER, level: 'vse' as const };
  assert.equal(mayContributeAbout({ ...viewer, contribute_about: true }), true);
  assert.equal(mayContributeAbout(viewer), false);
  assert.equal(mayContributeAbout({ ...viewer, level: 'prehled', contribute_about: true }), false);
  assert.equal(mayContributeAbout(null), false);
});
