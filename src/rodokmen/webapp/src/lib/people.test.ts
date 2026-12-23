import assert from 'node:assert/strict';
import { test } from 'node:test';

import { birthYear, filterPeople, type PersonRow, sortPeople, stateFromUrl, urlFor } from './people.ts';

const row = (id: string, name: string, years = '', line: string | null = null,
  certainty: PersonRow['certainty'] = 'documented'): PersonRow => ({ id, name, years, line, certainty });
const ROWS = [
  row('os-1', 'Jan Novák', '1920–1995', 'pj-1'),
  row('os-2', 'Anna Nováková, rozená Malá', '† 1743', 'pj-1', 'probable'),
  row('os-3', 'Žofie Adamová'),
];
const ALL = { query: '', line: '', certainty: '', ancestorsOnly: false };
const ids = (rows: PersonRow[]) => rows.map((r) => r.id);

test('search without diacritics finds both Novák and Nováková', () => {
  assert.deepEqual(ids(filterPeople(ROWS, { ...ALL, query: 'novak' }, new Set())), ['os-1', 'os-2']);
  assert.deepEqual(ids(filterPeople(ROWS, { ...ALL, query: ' zofie ' }, new Set())), ['os-3']);
});

test('an empty filter returns everybody, an unknown line nobody', () => {
  assert.deepEqual(filterPeople(ROWS, ALL, new Set()), ROWS);
  assert.deepEqual(filterPeople(ROWS, { ...ALL, line: 'pj-9' }, new Set()), []);
});

test('filters of line, certainty and ancestors combine', () => {
  assert.deepEqual(ids(filterPeople(ROWS, { ...ALL, line: 'pj-1', certainty: 'probable' }, new Set())), ['os-2']);
  assert.deepEqual(ids(filterPeople(ROWS, { ...ALL, ancestorsOnly: true }, new Set(['os-3']))), ['os-3']);
});

test('by name means by surname in the czech order, by year the unknown come last', () => {
  assert.deepEqual(ids(sortPeople(ROWS, 'name')), ['os-3', 'os-1', 'os-2']);
  assert.deepEqual(ids(sortPeople(ROWS, 'year')), ['os-1', 'os-3', 'os-2']);
  assert.equal(birthYear('† 1743'), Infinity);
  assert.equal(birthYear('* 1855'), 1855);
});

test('state from the address: an unknown id means the default person', () => {
  const known = new Set(['os-1', 'os-2']);
  const state = (query: string) => stateFromUrl(new URLSearchParams(query), known, 'os-2');
  assert.deepEqual(state(''), { view: 'strom', id: 'os-2' });
  assert.deepEqual(state('zobrazeni=vejir&id=os-1'), { view: 'vejir', id: 'os-1' });
  assert.deepEqual(state('zobrazeni=reka'), { view: 'reka', id: 'os-2' });
  assert.deepEqual(state('zobrazeni=nic&id=os-9'), { view: 'strom', id: 'os-2' });
});

test('switching keeps the person and writes it into the address', () => {
  assert.equal(urlFor('seznam', 'os-1'), '/lide/?zobrazeni=seznam&id=os-1');
  assert.equal(urlFor('strom', null), '/lide/?zobrazeni=strom');
});

test('names that start with a bracket or a question mark sort by their letters, without letters last', () => {
  const rows = [row('a', 'Anna (?)'), row('b', 'Jan [Zeman]'), row('c', 'Eva Malá'), row('d', 'Petr (Bláha)')];
  assert.deepEqual(ids(sortPeople(rows, 'name')), ['d', 'c', 'b', 'a']);
});
