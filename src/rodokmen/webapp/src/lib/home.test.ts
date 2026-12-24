import assert from 'node:assert/strict';
import { test } from 'node:test';

import { greeting, longestWord, newsHeading, newsSince, pickQuestion, waitingText, whoState } from './home.ts';
import type { Personal, Viewer } from './viewer.ts';
import { matching } from './who-list.ts';

const viewer = (rest: Partial<Viewer> = {}): Viewer => ({
  name: 'Alena', salutation: null, level: 'vse', admin: false, pending: 0, previous_visit: null,
  has_person: false, person: null, claim: null, ...rest,
});

test('the salutation is used only for a linked account', () => {
  assert.equal(greeting(null), null);
  assert.deepEqual(greeting(viewer({ has_person: true, salutation: 'babi' })), { title: 'Ahoj, babi!', note: null });
  assert.deepEqual(greeting(viewer({ has_person: true })), { title: 'Ahoj!', note: 'Dívá se: Alena' });
  assert.deepEqual(greeting(viewer({ salutation: 'babi' })), { title: 'Ahoj!', note: null });
});

test('who are you: every combination of viewer, link, claim and skipping', () => {
  assert.equal(whoState(null, false), 'none');
  assert.equal(whoState(null, true), 'none');
  for (const skipped of [false, true]) {
    assert.equal(whoState(viewer({ has_person: true }), skipped), 'none');
    assert.equal(whoState(viewer({ has_person: true, claim: 'Jana' }), skipped), 'none');
    assert.equal(whoState(viewer({ claim: 'Jana' }), skipped), 'waiting');
  }
  assert.equal(whoState(viewer(), false), 'ask');
  assert.equal(whoState(viewer(), true), 'line');
});

test('the text of the claim is shown as written, only as text', () => {
  assert.equal(waitingText('Jana, dcera <Petra> $&'), 'Tvoje zpráva: ‚Jana, dcera <Petra> $&‘. Správci webu přišla a propojí tě.');
});

test('news since the last visit include the day of the visit, the first visit gets the newest day', () => {
  const news = ['22', '21', '20', '19', '18', '17', '16'].map((day) => ({ date: `2026-12-${day}` }));
  assert.deepEqual(newsSince(news, '2026-12-20T23:10:00Z'), news.slice(0, 3));
  assert.deepEqual(newsSince(news, '2026-12-23T08:00:00Z'), []);
  assert.deepEqual(newsSince([...news].reverse(), null), [news[0]]);
  assert.deepEqual(newsSince([], null), []);
});

test('a group of news says how many there are, in good Czech', () => {
  assert.equal(newsHeading('person', 1), '1 nová osoba');
  assert.equal(newsHeading('marriage', 3), '3 doložené svatby');
  assert.equal(newsHeading('death', 47), '47 doložených úmrtí');
  assert.equal(newsHeading('house', 2), '2 nové domy na mapě');
  assert.equal(newsHeading('parents', 1), '1 člověk s nově nalezenými rodiči');
  assert.equal(newsHeading('picture', 5), '5 lidí s novými fotkami nebo dokumenty');
});

test('the first open question nobody answered, else none', () => {
  const questions = [{ id: 'ot-1' }, { id: 'ot-2' }, { id: 'ot-3' }];
  const file = (ids: unknown): Personal =>
    ({ format: 1, release: 'r', relations: {}, ancestors: [], questions: ids as string[] });
  assert.deepEqual(pickQuestion(file(['ot-9', 'ot-3', 'ot-1']), questions, new Set()), { id: 'ot-3' });
  assert.deepEqual(pickQuestion(file(['ot-3', 'ot-1']), questions, new Set(['ot-3'])), { id: 'ot-1' });
  assert.equal(pickQuestion(file(['ot-9']), questions, new Set()), null);
  assert.equal(pickQuestion(file([null, 5]), questions, new Set()), null);
  assert.equal(pickQuestion(null, questions, new Set()), null);
});

test('a person is found by name or relation without diacritics', () => {
  const people = [{ id: 'os-1', name: 'Jana Nováková', relation: 'sestra' }, { id: 'os-2', name: 'Petr Malý', relation: 'děda' }];
  assert.deepEqual(matching(people, 'novak'), [people[0]]);
  assert.deepEqual(matching(people, 'deda'), [people[1]]);
  assert.deepEqual(matching(people, ''), people);
});

test('nejdelší slovo určuje, jak velký smí být nadpis', () => {
  assert.equal(longestWord('Rodokmen Nejedlých a Schwarzenbergových'), 18);
  assert.equal(longestWord('Ahoj!'), 5);
  assert.equal(longestWord('Vrána-Nováková  Eva'), 8);
  assert.equal(longestWord(''), 1);
});
