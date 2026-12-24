import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { CoupleView, FactRow, MediaView, PersonLink, PersonPage, Slot } from '../generated/site-data';
import { byDate, generationName, lifeline, lineGenerations, mediaGroups, pathToRoot, portraitOf, riverPhotos, rootsOf, textBeyond, withMissing } from './card.ts';

const fact = (kind: FactRow['kind']): FactRow =>
  ({ kind, label: kind, date: '', place: '', text: '', sources: [], others: [], spot: null });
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

const kin = (name: string, years: string, living = false): PersonLink => ({ id: `os-${name}`, name, years, living });
const couple = (marriage: string, children: PersonLink[]): CoupleView =>
  ({ family: null, partner: kin('Žena', '1750–1800'), marriage, children });

test('the lifeline goes by years and tells the age', () => {
  const death = { ...fact('death'), date: '3. 2. 1790' };
  const events = lifeline({ years: '1740–1790', sex: 'M', facts: [death],
    couples: [couple('10. 8. 1770, Lhota', [kin('B', '* 1775'), kin('A', '1771–1772')])] });
  assert.deepEqual(events.map((event) => [event.year, event.label, event.age]), [
    [1740, 'narození', null], [1770, 'svatba', 30], [1771, 'narodilo se dítě', 31], [1775, 'narodilo se dítě', 35], [1790, 'úmrtí', 50],
  ]);
});

test('the lifeline leaves out the living and what is only estimated', () => {
  const death = { ...fact('death'), date: 'před 7. 2. 1820' };
  const events = lifeline({ years: 'asi 1740–před 1820', sex: 'M', facts: [death],
    couples: [couple('1770', [kin('A', '1771'), kin('B', '1990', true), kin('C', '† 1772')])] });
  assert.deepEqual(events.map((event) => [event.year, event.age]), [[1770, null], [1771, null]]);
});

test('no lifeline when it would say nothing new', () => {
  assert.deepEqual(lifeline({ years: '1740–1790', sex: 'M', facts: [], couples: [couple('1770', [])] }), []);
});

test('portraits go to the river only in the full edition and only of the dead', () => {
  const portrait: MediaView = { ...picture('so-1', null), kind: 'portrait', thumb: '/media/a.webp' };
  const persons = [{ id: 'os-1', living: false, media: ['so-1'] }, { id: 'os-2', living: true, media: ['so-1'] }, { id: 'os-3', living: false, media: [] }] as unknown as PersonPage[];
  assert.deepEqual(riverPhotos({ edition: 'vse', persons, media: [portrait] }), { 'os-1': '/media/a.webp' });
  assert.deepEqual(riverPhotos({ edition: 'prehled', persons, media: [portrait] }), {});
});

test('the home village stands under the name, each place once and only a known one', () => {
  const row = (kind: FactRow['kind'], place: string): FactRow => ({ kind, label: '', date: '', place, text: '', sources: [], others: [], spot: null });
  const facts = [row('birth', 'Praha'), row('domicile', 'Lhota'), row('origin', 'Lhota'), row('origin', ''), row('origin', 'Ves')];
  assert.deepEqual(rootsOf(facts).map(({ kind, place }) => [kind, place]), [['domicile', 'Lhota'], ['origin', 'Ves']]);
});

test('a text that only repeats the label and the place is left out', () => {
  const said = (text: string, place = 'Lhota') => textBeyond({ label: 'Domovská obec', place, text });
  assert.equal(said('<p>domovská obec Lhota</p>'), '');
  assert.equal(said('Lhota'), '');
  assert.equal(said('domovská obec Lhota, okres Ves'), 'domovská obec Lhota, okres Ves');
  assert.equal(said('domovská obec Lhota', ''), 'domovská obec Lhota');
});
