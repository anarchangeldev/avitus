import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { FactRow, MediaView, Mention, PersonPage, RecordView, Slot, SourceLabel } from '../generated/site-data';
import {
  stopsFromSlots, ancestorWord, branches, continueFrom, aliveIn, epochsBetween, oldestOf, pathTo, quoteOf, signs, stopOf, timeline, tradeOf, yearAt,
  type Stop,
} from './journey.ts';

const source: SourceLabel = { certainty: 'documented', label: 'matrika', detail: null, record: null, url: null };
const fact = (kind: FactRow['kind'], date = '', text = '', place = ''): FactRow =>
  ({ kind, label: kind, date, place, text, sources: [source], others: [], spot: null });
const page = (id: string, facts: FactRow[] = [], more: Partial<PersonPage> = {}): PersonPage => ({
  id, name: id, surname_unknown: false, sex: 'M', years: '', living: false, line: null, certainty: 'documented', also: [], uncertain: null, facts,
  notes: [], father: null, mother: null, parents_family: null, couples: [], siblings: [], ancestors: [], articles: [],
  media: [], mentions: [], company: [], times: [], research: null, ...more,
});
const slot = (number: number, more: Partial<Slot> = {}): Slot =>
  ({ number, person: { id: `os-${number}`, name: `N${number}`, years: '', living: false }, certainty: 'documented', line: null, ...more });
const mention = (record: string, role: string, as_written = ''): Mention =>
  ({ record, date: '', title: record, role, as_written, certainty: 'documented', reason: '' });
const record = (id: string, kind: RecordView['kind'], original: string, czech = '', media: string[] = []): RecordView => ({
  id, kind, date: '', title: id, source: 'zd-1', where: '', url: null, summary: '', original, czech, persons: [], media, annotates: null,
});
const picture = (id: string, kind: MediaView['kind']): MediaView =>
  ({ id, kind, url: `/media/${id}`, thumb: null, width: 10, height: 5, caption: id, side: null });
const stopWith = (number: number, facts: FactRow[]): Stop => stopOf(page(`os-${number}`, facts), new Map(), []);
const stops = (list: Stop[]) => new Map(list.map((stop) => [stop.id, stop]));

test('the word for an ancestor says the generation from the fifth „pra“ on, as the application does', () => {
  assert.equal(ancestorWord(1, 'M'), '');
  assert.equal(ancestorWord(2, 'M'), 'otec');
  assert.equal(ancestorWord(3, 'F'), 'matka');
  assert.equal(ancestorWord(5, 'F'), 'babička');
  assert.equal(ancestorWord(8, 'M'), 'pradědeček');
  assert.equal(ancestorWord(64, 'M'), `${'pra'.repeat(4)}dědeček`);
  assert.equal(ancestorWord(129, 'F'), 'předkyně v 7. generaci');
  assert.equal(ancestorWord(8, 'U'), 'předek ve 3. generaci');
});

test('the path leads from the root and stops at a gap', () => {
  assert.deepEqual(pathTo([1, 2, 5, 11].map((n) => slot(n)), 11).map((s) => s.number), [1, 2, 5, 11]);
  assert.deepEqual(pathTo([1, 2, 11].map((n) => slot(n)), 11), []);
});

test('the oldest known is by the year of birth, the living are never a target', () => {
  const slots = [slot(1), slot(2), slot(4), slot(5), slot(8)];
  const known = stops([stopWith(4, [fact('birth', '1. 1. 1800')]), stopWith(5, [fact('birth', '1790')]), stopWith(8, [])]);
  assert.equal(oldestOf(slots, known), 5);
  assert.equal(oldestOf([slot(1), slot(2)], known), null);
  assert.equal(oldestOf([slot(1), slot(2), slot(4), slot(8)], stops([stopWith(4, []), stopWith(8, [])])), 8);
});

test('a chosen person is followed further back to the end of the branch', () => {
  const slots = [1, 2, 3, 4, 5, 10, 11, 20].map((n) => slot(n));
  assert.equal(continueFrom(slots, new Map(), 2), 20);
  assert.equal(continueFrom(slots, new Map(), 11), 11);
  assert.equal(continueFrom(slots, new Map(), 3), 3);
});

test('branches are the lines with somebody to tell about, the oldest first', () => {
  const slots = [slot(1), slot(8, { line: 'a' }), slot(16, { line: 'a' }), slot(9, { line: 'b' }), slot(12, { line: 'c' })];
  const known = stops([stopWith(8, [fact('birth', '1880')]), stopWith(16, [fact('birth', '1850')]), stopWith(9, [fact('birth', '1840')])]);
  assert.deepEqual(branches(slots, known), [{ line: 'b', number: 9, year: 1840 }, { line: 'a', number: 16, year: 1850 }]);
});

test('the year is of birth or baptism, calculated and estimated ones say so', () => {
  const year = (...facts: FactRow[]) => { const { year: value, approx } = stopWith(8, facts); return [value, approx]; };
  assert.deepEqual(year(fact('birth', '7. 11. 1911')), [1911, false]);
  assert.deepEqual(year(fact('birth', 'asi 1846')), [1846, true]);
  assert.deepEqual(year(fact('birth', 'vypočteno mezi 11. 6. 1751 a 10. 6. 1752')), [1751, true]);
  assert.deepEqual(year(fact('birth'), fact('baptism', '6. 2. 1778')), [1778, false]);
  assert.deepEqual(year(fact('death', '1852')), [null, false]);
});

test('who has no known year was born before the child, whoever that is', () => {
  const path = [stopWith(2, [fact('birth', '1855')]), stopWith(4, []), stopWith(8, []), stopWith(16, [fact('birth', '1790')])];
  assert.deepEqual(timeline(path).map(({ value, prefix }) => [value, prefix]),
    [[1855, ''], [1855, 'před'], [1855, 'před'], [1790, '']]);
  assert.deepEqual(timeline([stopWith(4, [])]).map(({ value }) => value), [null]);
});

test('the trade is short, from the first record that is sure', () => {
  assert.equal(tradeOf([fact('occupation', '', 'tkalcovský mistr v Horní Lhotě (1831)')]), 'tkalcovský mistr');
  assert.equal(tradeOf([fact('occupation', '', 'obsluha stavu?'), fact('occupation', '', '<p>holič</p>')]), 'holič');
  assert.equal(tradeOf([fact('occupation', '', 'nádeník (1861), kočí (1863)')]), 'nádeník');
  assert.equal(tradeOf([fact('occupation', '', 'obsluha stavu?')]), 'obsluha stavu?');
  assert.equal(tradeOf([fact('occupation', '', 'strážník na dráze v Lhotě')]), 'strážník na dráze');
  assert.equal(tradeOf([fact('birth', '1800', 'mlynář')]), '');
});

test('what else is known: at most three rows, without names and dates that are shown elsewhere', () => {
  const rows = signs([fact('name'), fact('birth', '1800'), fact('occupation', '', 'a &amp; b'), fact('residence', '', '', 'Lhota'),
    fact('military_service', '1786', 'voják'), fact('rank', '1790', 'desátník')]);
  assert.deepEqual(rows.map((row) => row.text), ['a & b', 'Lhota', '1786 · voják']);
});

test('the quote is the part of the record with the person, the translation only when it has the same parts', () => {
  const text = '9 | 135 || Wenzl Doležel, Weber | 64 || Anna geb. Zelensky';
  const czech = '9. (května) | 135 || Václav Doležel, tkadlec | 64 let || Anna rozená Zelenská';
  const about = page('os-8', [], { mentions: [mention('ci-1', 'otec', 'Wenzl Doležel')] });
  assert.deepEqual(quoteOf(about, new Map([['ci-1', record('ci-1', 'birth', text, czech)]])), {
    record: 'ci-1', title: 'ci-1', date: '', cells: ['Wenzl Doležel, Weber', '64'], czech: 'Václav Doležel, tkadlec, 64 let', written: 'Wenzl Doležel',
    before: true, after: true,
  });
  const other = quoteOf(about, new Map([['ci-1', record('ci-1', 'birth', text, 'zápis je česky')]]));
  assert.equal(other?.czech, '');
});

test('the own birth is quoted before other records; without a transcription nothing is', () => {
  const about = page('os-8', [], { mentions: [mention('ci-1', 'ženich', 'Jan'), mention('ci-2', 'dítě', 'Jan'), mention('ci-3', 'dítě', 'Jan')] });
  const records = [record('ci-1', 'marriage', 'Jan'), record('ci-2', 'birth', ''), record('ci-3', 'birth', '7 | Jan')];
  assert.equal(quoteOf(about, new Map(records.map((r) => [r.id, r])))?.record, 'ci-3');
  assert.equal(quoteOf(about, new Map()), null);
});

test('a photo is shown before a crop, a crop before the whole page', () => {
  const media = [picture('so-1', 'scan'), picture('so-2', 'crop'), picture('so-3', 'photo')];
  const records = new Map([['ci-1', record('ci-1', 'birth', '', '', ['so-1', 'so-2'])]]);
  const mentions = [mention('ci-1', 'dítě')];
  assert.equal(stopOf(page('os-8', [], { mentions, media: ['so-3'] }), records, media).picture?.id, 'so-3');
  assert.equal(stopOf(page('os-8', [], { mentions }), records, media).picture?.id, 'so-2');
  assert.equal(stopOf(page('os-8'), records, media).picture, null);
});

test('nothing but the name is taken from a living person', () => {
  const living = page('os-8', [fact('birth', '1980', 'x')], { living: true, media: ['so-3'], mentions: [mention('ci-1', 'dítě')] });
  const stop = stopOf(living, new Map([['ci-1', record('ci-1', 'birth', 'Jan')]]), [picture('so-3', 'photo')]);
  assert.deepEqual([stop.year, stop.born, stop.trade, stop.signs, stop.quote, stop.picture], [null, null, '', [], null, null]);
});

const history = [1989, 1945, 1918, 1914, 1848, 1781].map((year) => ({ year, text: `rok ${year}`, weight: 2 }));

test('events of the world between two years, at most three, the later first', () => {
  assert.deepEqual(epochsBetween(history, 1922, 1893).map((epoch) => epoch.year), [1918, 1914]);
  assert.ok(epochsBetween(history, 2000, 1700).length === 3);
  assert.deepEqual(epochsBetween(history, 1850, 1850), []);
  assert.deepEqual(epochsBetween(history, null, 1850), []);
});

test('who was alive: an unknown death is not guessed, only a later child proves it', () => {
  const stops = new Map([['os-1', '1900–1970'], ['os-2', '1870–1910'], ['os-3', '* 1872'], ['os-4', '* 1840'], ['os-5', 'asi 1845–1920'], ['os-6', '']]
    .map(([id, years]) => [id!, stopOf(page(id!, [], { years }), new Map(), [])]));
  const slots = [1, 2, 3, 4, 5, 6].map((number) => slot(number));
  const at = (year: number) => aliveIn(year, slots, stops).map(({ stop, age, about }) => `${stop.id} ${about}${age}`);
  assert.deepEqual(at(1914), ['os-1 14', 'os-5 asi 69']);
  assert.deepEqual(at(1866), ['os-5 asi 21', 'os-4 26']);
  assert.deepEqual(at(1700), []);
});

test('who was alive: „před“ and „po“ prove what they can', () => {
  const at = (years: string, year: number) =>
    aliveIn(year, [slot(1)], new Map([['os-1', stopOf(page('os-1', [], { years }), new Map(), [])]])).map(({ age, about }) => `${about}${age}`)[0];
  assert.equal(at('před 1905–1970', 1939), 'nejméně 34');
  assert.equal(at('před 1905–1970', 1905), undefined);
  assert.equal(at('po 1905–1970', 1939), undefined);
  assert.equal(at('1888–po 1945', 1945), '57');
  assert.equal(at('1888–po 1945', 1950), undefined);
  assert.equal(at('1888–před 1945', 1939), undefined);
  assert.equal(at('1888–asi 1945', 1939), '51');
  assert.equal(at('* asi 1888', 1939), undefined);
  assert.equal(at('† 1970', 1939), undefined);
});

test('the counter stands in a scene and runs between two', () => {
  const marks = [{ top: 0, bottom: 100, year: 1900 }, { top: 200, bottom: 300, year: 1800 }];
  assert.deepEqual([-5, 50, 150, 200, 900].map((position) => yearAt(marks, position)), [1900, 1900, 1850, 1800, 1800]);
  assert.equal(yearAt([], 10), null);
  assert.equal(yearAt([marks[0]!, { top: 200, bottom: 300, year: null }], 150), 1900);
});

test('a year known to be calculated says so even when the years of the slot do not', () => {
  const list = [slot(1, { person: { id: 'os-1', name: 'N1', years: '1751–1830', living: false } })];
  assert.deepEqual(timeline([...stopsFromSlots(list, new Set(['os-1'])).values()]), [{ value: 1751, prefix: 'asi' }]);
  assert.deepEqual(timeline([...stopsFromSlots(list).values()]), [{ value: 1751, prefix: '' }]);
});

test('years of a slot are enough for a short list of the path', () => {
  const years = (text: string) => {
    const found = stopsFromSlots([slot(8, { person: { id: 'os-8', name: 'A', years: text, living: false } })]).get('os-8')!;
    return [found.year, found.approx];
  };
  assert.deepEqual(years('1751–1830'), [1751, false]);
  assert.deepEqual(years('asi 1890–1966'), [1890, true]);
  assert.deepEqual(years('* 1865'), [1865, false]);
  assert.deepEqual(years('† před 1889'), [null, false]);
  assert.deepEqual(years('před 1905–1970'), [1905, true]);
  assert.deepEqual(years('* po 1905'), [1905, true]);
  assert.deepEqual(years(''), [null, false]);
  assert.equal(stopsFromSlots([slot(1, { person: { id: 'os-1', name: 'žijící', years: '', living: true } })]).size, 0);
});

test('a record that is only probably about the person is neither quoted nor shown', () => {
  const records = new Map([['ci-1', record('ci-1', 'birth', 'Anton', '', ['so-2'])]]);
  const about = page('os-8', [], { mentions: [{ ...mention('ci-1', 'dítě'), certainty: 'probable' }] });
  const stop = stopOf(about, records, [picture('so-2', 'crop')]);
  assert.deepEqual([stop.quote, stop.picture], [null, null]);
});
