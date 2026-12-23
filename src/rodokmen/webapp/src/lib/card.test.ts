import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { FactRow, MediaView, Slot } from '../generated/site-data';
import { byDate, generationName, lineGenerations, mediaGroups, pathToRoot, portraitOf, withMissing } from './card.ts';

const fact = (kind: FactRow['kind']): FactRow =>
  ({ kind, label: kind, date: '', place: '', text: '', sources: [], others: [] });
const slot = (number: number, id: string | null = `os-${number}`): Slot =>
  ({ number, person: { id, name: `N${number}`, years: '', living: false }, certainty: 'documented', line: null });
const picture = (id: string, side: MediaView['side']): MediaView =>
  ({ id, kind: 'photo', url: `/media/${id}`, thumb: null, width: 1, height: 1, caption: '', side });

test('a dead ancestor with facts is told what is not known yet', () => {
  assert.deepEqual(withMissing([fact('occupation')], true).map((row) => [row.kind, row.missing]),
    [['birth', true], ['occupation', false], ['death', true]]);
  assert.deepEqual(withMissing([fact('baptism'), fact('burial')], true).map((row) => row.missing), [false, false]);
});

test('nothing is added for others or to an empty card', () => {
  assert.deepEqual(withMissing([fact('occupation')], false).map((row) => row.kind), ['occupation']);
  assert.deepEqual(withMissing([], true), []);
});

test('generation names', () => {
  assert.equal(generationName(0), 'výchozí osoba');
  assert.equal(generationName(3), 'praprarodiče');
  assert.equal(generationName(5), '5. generace (praprapraprarodiče)');
});

test('the path leads from the root to the nearest place of the person', () => {
  const slots = [1, 2, 4, 5, 9].map((n) => slot(n));
  slots.push({ ...slot(13), person: slot(5).person });
  assert.deepEqual(pathToRoot(slots, 'os-9').map((s) => s.number), [1, 2, 4, 9]);
  assert.deepEqual(pathToRoot(slots, 'os-5').map((s) => s.number), [1, 2, 5]);
  assert.deepEqual(pathToRoot(slots, 'os-77'), []);
});

test('line members go by generation, each person once', () => {
  const twice = { ...slot(13), person: slot(9).person };
  assert.deepEqual(lineGenerations([slot(16), slot(8), slot(9), twice])
    .map((g) => [g.generation, g.members.map((m) => m.number)]), [[3, [8, 9]], [4, [16]]]);
});

test('the back stays with its front, unknown media are left out', () => {
  const all = [picture('a', 'front'), picture('b', 'back'), picture('c', null), picture('d', 'back')];
  assert.deepEqual(mediaGroups(['a', 'b', 'c', 'x', 'd'], all).map((g) => g.map((m) => m.id)),
    [['a', 'b'], ['c'], ['d']]);
});

test('the first portrait of the person stands beside the name, photos and pictures of others do not', () => {
  const portrait = (id: string): MediaView => ({ ...picture(id, null), kind: 'portrait', thumb: `/media/${id}` });
  const all = [portrait('cizi'), picture('foto', null), portrait('a'), portrait('b')];
  assert.equal(portraitOf(['foto', 'a', 'b'], all)?.id, 'a');
  assert.equal(portraitOf(['foto', 'x'], all), undefined);
});

test('dates sort by year, month and day, unknown last', () => {
  const dates = ['', '12. 9. 1916', 'asi 1890', '1888', '4. 10. 1885', '2. 1916'];
  assert.deepEqual([...dates].sort(byDate), ['4. 10. 1885', '1888', 'asi 1890', '2. 1916', '12. 9. 1916', '']);
});
