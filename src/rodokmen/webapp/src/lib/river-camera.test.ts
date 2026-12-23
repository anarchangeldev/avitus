import assert from 'node:assert/strict';
import { test } from 'node:test';

import { eraOf, fitCamera, flight, moveCamera, nearestPoint, neighbor, placeLabels, stretchFor, toScreen, zoomCamera } from './river-camera.ts';

const VIEW = { width: 400, height: 600 };
const BOUNDS = { left: 0, right: 2000, top: 0, bottom: 1000 };
const close = (a: number, b: number) => assert.ok(Math.abs(a - b) < 1e-6, `${a} ≠ ${b}`);

test('the whole river fits in and stands in the middle', () => {
  const camera = fitCamera(BOUNDS, VIEW, { top: 20, right: 20, bottom: 20, left: 20 }, 2);
  close(camera.k, 360 / 2000);
  const middle = toScreen(camera, 1000, 500);
  close(middle.x, 200);
  close(middle.y, 300);
  assert.equal(fitCamera({ left: 5, right: 5, top: 5, bottom: 5 }, VIEW, { top: 0, right: 0, bottom: 0, left: 0 }, 1.5).k, 1.5);
});

test('on a tall phone the years are stretched in the whole view and not near people', () => {
  const { least, stretch } = stretchFor(BOUNDS, VIEW);
  close(least, 0.2);
  close(stretch(least), 0.52);
  close(stretch(0.6), 0.6);
  close(stretch(1.5), 1.5);
  let previous = 0;
  for (let k = least; k < 1; k *= 1.05) { assert.ok(stretch(k) > previous); previous = stretch(k); }
  const whole = fitCamera(BOUNDS, VIEW, { top: 0, right: 0, bottom: 0, left: 0 }, 2, stretch);
  close(whole.v, 0.52);
  const part = fitCamera({ left: 0, right: 100, top: 0, bottom: 1000 }, VIEW, { top: 0, right: 0, bottom: 0, left: 0 }, 2, stretch);
  assert.ok(Math.abs(part.v * 1000 - 600) < 0.01, 'a high part fits by its height');
});

test('on a wide screen nothing is stretched', () => {
  const { least, stretch } = stretchFor(BOUNDS, { width: 1000, height: 400 });
  close(least, 0.4);
  close(stretch(least), 0.4);
});

test('zooming keeps the place under the finger and its limits', () => {
  const camera = { k: 0.5, v: 0.5, x: 10, y: 20 };
  const before = { x: (150 - 10) / 0.5, y: (80 - 20) / 0.5 };
  const after = toScreen(zoomCamera(camera, 3, 150, 80, [0.1, 2]), before.x, before.y);
  close(after.x, 150);
  close(after.y, 80);
  assert.equal(zoomCamera(camera, 100, 0, 0, [0.1, 2]).k, 2);
});

test('the river cannot be dragged out of sight', () => {
  const camera = moveCamera({ k: 1, v: 1, x: 0, y: 0 }, 99999, -99999, BOUNDS, VIEW);
  assert.ok(toScreen(camera, BOUNDS.left, 0).x <= VIEW.width / 2 + 1e-6);
  assert.ok(toScreen(camera, 0, BOUNDS.bottom).y >= VIEW.height / 2 - 1e-6);
});

test('a flight begins and ends exactly where it should', () => {
  const from = { k: 0.2, v: 0.2, x: 5, y: 6 }, to = { k: 1.4, v: 1.4, x: -700, y: -300 };
  assert.deepEqual(flight(from, to, VIEW, 0), from);
  assert.deepEqual(flight(from, to, VIEW, 1), to);
  const half = flight(from, to, VIEW, 0.5).k;
  assert.ok(half > 0.2 && half < 1.4);
});

test('a tap finds the nearest person, but not one too far away', () => {
  const points = [{ id: 'a', sx: 10, sy: 10 }, { id: 'b', sx: 40, sy: 10 }];
  assert.equal(nearestPoint(points, 30, 12, 22)?.id, 'b');
  assert.equal(nearestPoint(points, 200, 200, 22), null);
});

test('labels in the order of importance, never one over another', () => {
  const box = (id: string, left: number) => ({ id, left, top: 0, right: left + 50, bottom: 10 });
  assert.deepEqual(placeLabels([box('a', 0), box('b', 40), box('c', 60)]).map((l) => l.id), ['a', 'c']);
  const wall = [{ left: 110, right: 120, top: 5, bottom: 8 }];
  assert.deepEqual(placeLabels([{ ...box('a', 0), shy: true }, { ...box('c', 100), shy: true }], wall).map((l) => l.id), ['a']);
  assert.deepEqual(placeLabels([box('c', 100)], wall).map((l) => l.id), ['c'], 'an important one may cover a person');
});

test('arrows go to the parents, to the children and to the next one in the same time', () => {
  const people = new Map([
    ['ja', { x: 5, y: 1900, up: ['matka', 'otec'], down: ['dite'] }],
    ['otec', { x: 4, y: 1870, up: [], down: ['ja'] }], ['matka', { x: 6, y: 1872, up: [], down: ['ja'] }],
    ['dite', { x: 5, y: 1930, up: ['ja'], down: [] }], ['soused', { x: 9, y: 1905, up: [], down: [] }],
    ['daleko', { x: 6, y: 1700, up: [], down: [] }],
  ]);
  assert.equal(neighbor(people, 'ja', 'up'), 'otec');
  assert.equal(neighbor(people, 'ja', 'down'), 'dite');
  assert.equal(neighbor(people, 'ja', 'right'), 'soused');
  assert.equal(neighbor(people, 'ja', 'left'), null);
  assert.equal(neighbor(people, 'dite', 'down'), null);
});

test('in a year somebody is not born yet, lives, or is gone; the living come only today', () => {
  const dead = { living: false, y: 1850, died: 1910 };
  assert.equal(eraOf(dead, 1840), 'before');
  assert.equal(eraOf(dead, 1900), 'alive');
  assert.equal(eraOf(dead, 1911), 'after');
  assert.equal(eraOf({ living: false, y: 1850 }, 1899), 'alive');
  assert.equal(eraOf({ living: false, y: 1850 }, 1935), 'after');
  assert.equal(eraOf({ living: true, y: 1960 }, 1959), 'before');
  assert.equal(eraOf({ living: true, y: 1960 }, 2010), 'alive');
  assert.equal(eraOf({ living: true, y: 1960 }, null), 'alive');
  assert.equal(eraOf({ living: true, y: 1850 }, 1990), 'after');
  assert.equal(eraOf({ living: true, y: 1850 }, null), 'after');
  assert.equal(eraOf(dead, null), 'after');
});
