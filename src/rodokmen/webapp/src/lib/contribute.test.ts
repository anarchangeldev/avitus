import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import {
  answeredQuestions, deliver, fileProblem, myContributions, questionOrder, sendAnswer, sendFile, sendFiles, sendMessage,
} from './contribute.ts';

interface Call {
  url: string;
  init: RequestInit;
}

let calls: Call[] = [];
let reply: () => Response | Promise<Response>;

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const header = (call: Call, name: string) => new Headers(call.init.headers).get(name);
const photo = (name: string, size = 3) => {
  const file = new File(['abc'], name, { type: 'image/jpeg' });
  if (size !== 3) Object.defineProperty(file, 'size', { value: size });
  return file;
};

beforeEach(() => {
  calls = [];
  reply = () => json(201, { id: 'a1' });
  globalThis.fetch = (async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    return reply();
  }) as typeof fetch;
});

test('every post carries the header of the site', async () => {
  await sendAnswer('ot-0001', ' Byl to Josef. ', false);
  await sendMessage('Ahoj');
  await sendFile(photo('a.jpg'), { question: '', caption: '' });
  assert.deepEqual(calls.map((call) => call.url), ['/api/odpoved', '/api/zprava', '/api/soubor']);
  for (const call of calls) {
    assert.equal(call.init.method, 'POST');
    assert.equal(header(call, 'X-Rodokmen'), '1');
  }
  assert.deepEqual(JSON.parse(calls[0]!.init.body as string),
    { question: 'ot-0001', text: 'Byl to Josef.', not_relevant: false });
  assert.deepEqual(JSON.parse(calls[1]!.init.body as string), { text: 'Ahoj' });
});

test('an empty answer or message is not sent, "netýká se mě" needs no text', async () => {
  assert.equal((await sendAnswer('ot-0001', '  ', false)).ok, false);
  assert.equal((await sendMessage('')).ok, false);
  assert.equal(calls.length, 0);
  assert.equal((await sendAnswer('ot-0001', '', true)).ok, true);
});

test('an error keeps the text and shows the message of the service', async () => {
  const field = { value: 'Dlouhé vyprávění' };
  reply = () => json(507, { error: 'storage_full', message: 'Úložiště je plné.' });
  assert.deepEqual(await deliver(field, () => sendMessage(field.value)),
    { ok: false, message: 'Úložiště je plné.', login: false });
  assert.equal(field.value, 'Dlouhé vyprávění');
  reply = () => json(201, { id: 'a1' });
  assert.equal((await deliver(field, () => sendMessage(field.value))).ok, true);
  assert.equal(field.value, '');
});

test('401 asks to log in, no answer or an odd one is a plain sentence', async () => {
  reply = () => json(401, { error: 'not_logged_in', message: 'Nejdřív se prosím přihlas.' });
  assert.deepEqual(await sendMessage('a'), { ok: false, message: 'Nejdřív se prosím přihlas.', login: true });
  const plain = { ok: false, message: 'Nepodařilo se odeslat, zkus to za chvíli.', login: false };
  reply = () => { throw new TypeError('offline'); };
  assert.deepEqual(await sendMessage('a'), plain);
  reply = () => new Response('<html>502</html>', { status: 502 });
  assert.deepEqual(await sendMessage('a'), plain);
});

test('a double click sends once', async () => {
  let release!: (response: Response) => void;
  reply = () => new Promise<Response>((resolve) => { release = resolve; });
  const first = sendMessage('a');
  const second = sendMessage('a');
  release(json(201, { id: 'a1' }));
  assert.deepEqual(await first, await second);
  assert.equal(calls.length, 1);
  const again = sendMessage('a');
  release(json(201, { id: 'a2' }));
  await again;
  assert.equal(calls.length, 2);
});

test('caption and name with diacritics go in encoded headers, never in the address', async () => {
  const file = photo('rodný list dědy.jpg');
  await sendFile(file, { question: 'ot-0001', caption: ' Dědův křestní list ' });
  const call = calls[0]!;
  assert.equal(call.url, '/api/soubor');
  assert.equal(header(call, 'X-Rodokmen-Caption'), encodeURIComponent('Dědův křestní list'));
  assert.equal(header(call, 'X-Rodokmen-Name'), encodeURIComponent('rodný list dědy.jpg'));
  assert.equal(header(call, 'X-Rodokmen-Question'), 'ot-0001');
  assert.equal(header(call, 'Content-Type'), 'image/jpeg');
  assert.equal(call.init.body, file);
});

test('empty values leave their headers out', async () => {
  await sendFile(photo(''), { question: '', caption: '  ' });
  for (const name of ['X-Rodokmen-Question', 'X-Rodokmen-Caption', 'X-Rodokmen-Name']) {
    assert.equal(header(calls[0]!, name), null, name);
  }
});

test('too long caption or name and a too big or empty file are refused with a reason', async () => {
  const cases: [File, string, RegExp][] = [
    [photo('a.jpg'), 'ř'.repeat(501), /500/],
    [photo(`${'ř'.repeat(197)}.jpg`), '', /200/],
    [photo('a.jpg', 30 * 1024 * 1024 + 1), '', /30 MB/],
    [photo('a.jpg', 0), '', /prázdný/],
  ];
  for (const [file, caption, reason] of cases) {
    const result = await sendFile(file, { question: '', caption });
    assert.equal(result.ok, false);
    assert.match(result.ok ? '' : result.message, reason);
  }
  assert.equal(calls.length, 0);
  assert.equal(fileProblem(photo(`${'ř'.repeat(196)}.jpg`, 30 * 1024 * 1024), '🌳'.repeat(500)), null);
});

test('my contributions and answered questions are read, anything odd is nothing', async () => {
  const mine = { id: 'a', at: '2026-12-22T10:00:00+00:00', kind: 'file', question: null, text: '', caption: 'x', name: 'y' };
  reply = () => json(200, [mine]);
  assert.deepEqual(await myContributions(), [mine]);
  reply = () => json(200, { answered: ['ot-0003'] });
  assert.deepEqual([...await answeredQuestions()], ['ot-0003']);
  reply = () => json(401, {});
  assert.equal(await myContributions(), null);
  assert.equal((await answeredQuestions()).size, 0);
});

test('my nearest questions come first, the rest keeps its order', () => {
  assert.deepEqual(questionOrder(['a', 'b', 'c', 'd'], ['c', 'x', 'b']), ['c', 'b', 'a', 'd']);
  assert.deepEqual(questionOrder(['a', 'b'], []), ['a', 'b']);
});

test('files go one by one, a failure keeps the unsent ones', async () => {
  const [a, b, c] = [photo('a.jpg'), photo('b.jpg'), photo('c.jpg')];
  reply = () => (calls.length === 2 ? json(415, { message: 'Tenhle typ neumíme.' }) : json(201, { id: 'x' }));
  const first = await sendFiles([a, b, c], { question: '', caption: '' });
  assert.deepEqual(first.rest, [b, c]);
  assert.equal(first.result.ok, false);
  assert.equal(calls.length, 2);
});

test('one unfit file stops the whole batch before anything is sent', async () => {
  const good = photo('a.jpg'), big = photo('b.jpg', 31 * 1024 * 1024);
  const outcome = await sendFiles([good, big], { question: '', caption: '' });
  assert.deepEqual(outcome.rest, [good, big]);
  assert.equal(calls.length, 0);
});

test('whom it is about goes with the message and in a header of the file', async () => {
  await sendMessage('Ahoj', 'os-0020');
  await sendFile(photo('a.jpg'), { question: '', caption: '', about: 'os-0020' });
  await sendFile(photo('b.jpg'), { question: '', caption: '' });
  assert.deepEqual(JSON.parse(calls[0]!.init.body as string), { text: 'Ahoj', about: 'os-0020' });
  assert.equal(header(calls[1]!, 'X-Rodokmen-About'), 'os-0020');
  assert.equal(header(calls[2]!, 'X-Rodokmen-About'), null);
});
