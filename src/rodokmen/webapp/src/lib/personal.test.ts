import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Slot } from '../generated/site-data';
import { ancestorIds, ownAncestors } from './personal.ts';
import type { Personal } from './viewer.ts';

const slot = (number: number, id: string | null): Slot =>
  ({ number, certainty: 'documented', line: null, person: { id, name: 'X', years: '', living: false } });
const file = (ancestors: unknown): Personal =>
  ({ format: 1, release: 'r', relations: {}, questions: [], ancestors: ancestors as Slot[] });
const KNOWN = new Set(['os-1', 'os-2']);

test('own ancestors are taken when the edition knows all of them', () => {
  const slots = [slot(1, null), slot(2, 'os-1')];
  assert.deepEqual(ownAncestors(file(slots), KNOWN), slots);
});

test('no file, nothing in it, an unknown person or a broken slot means the general form', () => {
  assert.equal(ownAncestors(null, KNOWN), null);
  assert.equal(ownAncestors(file([]), KNOWN), null);
  assert.equal(ownAncestors(file([slot(1, 'os-1'), slot(2, 'os-9')]), KNOWN), null);
  for (const broken of [null, 5, {}, { number: 0, person: { name: 'X' } }, { number: 2 }, { number: 2, person: {} }]) {
    assert.equal(ownAncestors(file([slot(1, 'os-1'), broken]), KNOWN), null, JSON.stringify(broken));
  }
});

test('ids of ancestors, the anonymous ones left out', () => {
  assert.deepEqual(ancestorIds([slot(1, null), slot(2, 'os-1'), slot(3, 'os-1')]), new Set(['os-1']));
});
