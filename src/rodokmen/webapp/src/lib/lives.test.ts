import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { FactRow, PersonPage } from '../generated/site-data';
import { lifeFrom, lifeSpots, livesOf, spotOf } from './lives.ts';

const fact = (label: string, place: string, spot: FactRow['spot']): FactRow =>
  ({ kind: 'birth', label, date: '1850', place, text: '', sources: [], others: [], spot });
const village = { name: 'Lhotka', lat: 49, lon: 15, exact: false, guess: false };
const facts = [
  fact('Narození', 'Lhotka č. 5', village), fact('Povolání', '', null),
  fact('Bydliště', 'Lhotka č. 7', { ...village, lat: 49.001, exact: true, guess: true }), fact('Úmrtí', 'Lhotka', village),
];

test('what happened in one village is together, the very house is apart', () => {
  const spots = lifeSpots(facts, () => [1, 2]);
  assert.deepEqual(spots.map((spot) => [spot.place, spot.at, spot.events.map((event) => event.label)]),
    [['Lhotka', [1, 2], ['Narození', 'Úmrtí']], ['Lhotka č. 7', [49.001, 15], ['Bydliště']]]);
  assert.deepEqual(spots.map((spot) => spot.guess), [false, true]);
  assert.deepEqual(facts.map((one) => spotOf(facts, one)), [0, undefined, 1, 0]);
});

test('the living are never on the map', () => {
  const person = (id: string, living: boolean) => ({ id, name: id, years: '', line: null, living, facts }) as unknown as PersonPage;
  assert.deepEqual(Object.keys(livesOf([person('os-1', false), person('os-2', true)], (lat, lon) => [lat, lon])), ['os-1']);
});

test('the address names the person and the place', () => {
  const lives = livesOf([{ id: 'os-1', name: 'A', years: '', line: null, living: false, facts } as unknown as PersonPage], (lat, lon) => [lat, lon]);
  assert.equal(lifeFrom(lives, '?k=os-1&misto=2')!.spot, 1);
  assert.equal(lifeFrom(lives, '?k=os-1&misto=9')!.spot, null);
  assert.equal(lifeFrom(lives, '?k=constructor'), null);
});
