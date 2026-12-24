import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { FactRow } from '../generated/site-data';
import { journeyMapHtml, mapBase, mapper, NOWHERE, outline, placesOf, type Place, type Places, widened } from './journey-map.ts';
import { plane } from './relief.ts';

const [west, south] = plane(11, 47);
const file = { x: west, y: south, size: 850, cells: 100 };
const toMap = mapper(file);
const place = (name: string, x: number, y: number): Place => ({ name, at: [x, y] });
const places = (born: Place | null, died: Place | null = null): Places => ({ born, died });
const fact = (kind: FactRow['kind'], name: string | null): FactRow => ({
  kind, label: kind, date: '', place: name ?? '', text: '', sources: [], others: [], spot: name === null ? null : { name, lat: 50, lon: 15, exact: false, guess: false },
});
const base = { frame: [0, 0, 400, 300] as [number, number, number, number], prague: [150, 100] as [number, number] };
const html = (here: Places, before: Place[] = []) => journeyMapHtml('os-8', true, here, before, base);

test('north is up and kilometres are kilometres', () => {
  const [[x, y], [east], [, north]] = [toMap(50, 15), toMap(50, 16), toMap(50.5, 15)];
  assert.ok(Math.abs(east - x - 71.6) < 1 && north < y && Math.abs(y - north - 55.8) < 1);
});

test('baptism stands for an unknown birth, a fact without a position for nothing', () => {
  assert.equal(placesOf([fact('birth', null), fact('baptism', 'Lhota'), fact('residence', 'Jinde')], toMap).born?.name, 'Lhota');
  assert.deepEqual(placesOf([fact('birth', null), fact('residence', 'Lhota')], toMap), NOWHERE);
});

test('the frame holds the whole country and grows only for a place outside', () => {
  const { frame } = mapBase(toMap);
  assert.deepEqual(widened(frame, [place('Doma', frame[0] + 50, frame[1] + 50)]), frame);
  const [left, top, width, height] = widened(frame, [place('Daleko', 800, 700)]);
  const [x, y] = toMap(49.2, 16.6);
  assert.ok(left < x && left + width > 800 && top < y && top + height > 700);
});

test('only lines that reach the frame are drawn, without doubled points', () => {
  const { borders, rivers } = outline({ size: 100, cells: 100, borders: [[0, 0, 1000, 1000, 1010, 1010], [9000, 9000, 9500, 9500]], rivers: [[0, 0, 100, 100]] }, [0, 0, 50, 50]);
  assert.equal(borders, 'M0 0L10 10');
  assert.equal(rivers, '');
});

test('without a position there is no map', () => assert.equal(html(NOWHERE, [place('Lhota', 1, 1)]), ''));

test('the map says how far the family came from', () => {
  assert.match(html(places(place('Lhota', 100, 100)), [place('Testov', 130, 140)]), /Od místa Testov je to vzdušnou čarou asi 50 km\./);
  assert.match(html(places(place('Lhota', 100, 100)), [place('Lhota', 100, 100)]), /^<p class="j-stay">Narození na stejném místě/, 'the same map again would say nothing');
  assert.doesNotMatch(html(places(place('Lhota', 100, 100))), /figcaption/);
  assert.match(html(places(null, place('Lhota', 100, 100)), [place('Testov', 1, 1)]), /class="end"/);
});

test('names are escaped and the map leads to the life on the big one', () => {
  const made = html(places(place('<b>', 100, 100)));
  assert.ok(!made.includes('<b>') && made.includes('/mapa/?k=os-8'));
});
