import assert from 'node:assert/strict';
import { test } from 'node:test';

import { areasOf, areaText, besideCard, clipLine, edgeSpot, spreadSpots } from './areas.ts';

const place = (name: string, lat: number, lon: number, count: number) => ({
  name, lat, lon, groups: [{ line: null, persons: Array.from({ length: count }, () => ({ id: null, name: 'X', years: '', living: false })) }],
});
const box = { left: 0, top: 0, right: 200, bottom: 100 };

test('places far away make areas of their own, the one with most people is the first', () => {
  const areas = areasOf([place('Chicago', 41.9, -87.6, 1), place('Horka', 50, 15, 2), place('Dallas', 32.8, -96.8, 2), place('Lhota', 49.5, 16, 5), place('Lublaň', 45.8, 16, 1)]);
  assert.deepEqual(areas, [
    { name: 'Lhota a okolí', people: 7, places: [1, 3] },
    { name: 'Amerika', people: 3, places: [0, 2] },
    { name: 'Lublaň', people: 1, places: [4] },
  ]);
  assert.equal(areaText(areas[1]!), 'Amerika: 3 lidé');
  assert.deepEqual(areasOf([]), []);
});

test('a chain of near places is one area', () => {
  assert.equal(areasOf([place('A', 50, 14, 1), place('B', 50, 21, 1), place('C', 50, 17.5, 1)]).length, 1);
});

test('the arrow stands at the edge and points the way', () => {
  assert.deepEqual(edgeSpot(-5000, 0, box), { x: 0, y: 50, angle: 180 });
  assert.deepEqual(edgeSpot(0, 30, box), { x: 100, y: 100, angle: 90 });
  assert.deepEqual(edgeSpot(100, 100, box), { x: 150, y: 100, angle: 45 });
  assert.deepEqual(edgeSpot(0, 0, box), { x: 100, y: 50, angle: 0 });
});

test('arrows the same way do not cover each other', () => {
  const at = (y: number) => ({ x: 0, y, angle: 180 });
  assert.deepEqual(spreadSpots([at(20), at(25), at(98)], { ...box, bottom: 200 }).map(({ y }) => y), [20, 67, 140]);
  assert.deepEqual(spreadSpots([at(190), at(195)], { ...box, bottom: 200 }).map(({ y }) => y), [190, 111]);
});

test('an arrow does not hide under the card in the corner', () => {
  const [wide, card] = [{ left: 0, top: 0, right: 1000, bottom: 500 }, { right: 300, top: 350 }];
  const at = (x: number, y: number) => ({ x, y, angle: 90 });
  assert.deepEqual(besideCard(at(0, 450), card, wide), at(0, 350));
  assert.deepEqual(besideCard(at(200, 500), card, wide), at(385, 500));
  assert.deepEqual(besideCard(at(600, 500), card, wide), at(600, 500));
});

test('a line over the edge ends at it', () => {
  assert.deepEqual(clipLine([100, 50], [-300, 50], box), [[100, 50], [0, 50]]);
  assert.deepEqual(clipLine([10, 10], [20, 20], box), [[10, 10], [20, 20]]);
  assert.equal(clipLine([-10, 10], [-20, 20], box), null);
});
