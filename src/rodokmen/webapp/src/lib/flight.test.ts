import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FAR, flight, freeLabels, lowest, NEAR, settle, tiltFor, turned, type View } from './flight.ts';

const view = (x: number, y: number, dist: number, more: Partial<View> = {}): View => ({ x, y, dist, turn: 0, tilt: 0.5, ...more });
const bounds = { x: 0, y: 0, size: 100 };

test('a flight begins and ends where it should', () => {
  const [from, to] = [view(0, 0, 5), view(300, 40, 4, { turn: 1, tilt: 1 })];
  const fly = flight(from, to);
  for (const [at, wanted] of [[0, from], [1, to]] as const) {
    const got = fly.at(at);
    for (const key of ['x', 'y', 'dist', 'turn', 'tilt'] as const) assert.ok(Math.abs(got[key] - wanted[key]) < 1e-6, key);
  }
});

test('a long flight climbs, a short one does not', () => {
  const height = (km: number) => Math.max(...Array.from({ length: 21 }, (_, i) => flight(view(0, 0, 5), view(km, 0, 5)).at(i / 20).dist));
  assert.ok(height(300) > 100);
  assert.ok(height(1) < 7);
});

test('a flight never goes back and lasts a bearable time', () => {
  const fly = flight(view(0, 0, 5), view(300, 0, 5));
  const xs = Array.from({ length: 51 }, (_, i) => fly.at(i / 50).x);
  assert.ok(xs.every((x, i) => i === 0 || x >= xs[i - 1]! - 1e-9));
  assert.ok(fly.seconds >= 1 && fly.seconds <= 6);
  assert.ok(flight(view(0, 0, 5), view(0, 0, 5)).seconds < 1);
  assert.ok(Object.values(flight(view(0, 0, 5), view(0, 0, 50)).at(0.5)).every(Number.isFinite));
});

test('it turns the shorter way', () => {
  assert.ok(Math.abs(turned(3, -3)) < 0.3);
  assert.ok(Math.abs(flight(view(0, 0, 5, { turn: 3 }), view(9, 0, 5, { turn: -3 })).at(0.5).turn) > 3);
});

test('the view stays over the map and between the ground and the sky', () => {
  assert.deepEqual([settle(view(-50, 500, 1e9), bounds).x, settle(view(-50, 500, 1e9), bounds).y], [0, 100]);
  assert.equal(settle(view(0, 0, 1e9), bounds).dist, FAR);
  assert.equal(settle(view(0, 0, 0), bounds).dist, NEAR);
});

test('from the height one looks down, in the village around', () => {
  assert.ok(tiltFor(FAR) < tiltFor(50) && tiltFor(50) < tiltFor(NEAR) && tiltFor(NEAR) < Math.PI / 2);
});

test('labels that would cover a more important one are left out', () => {
  const box = (x: number, y: number) => ({ x, y, width: 50, height: 20 });
  assert.deepEqual(freeLabels([box(0, 0), box(30, 5), box(100, 0), box(30, 40)]), [true, false, true, true]);
});

test('the camera comes down only where the landscape has details', () => {
  const near = [{ x: -5, y: -5, size: 10 }], mid = [{ x: -32, y: -32, size: 64 }];
  assert.equal(lowest(near, mid, 0, 0), NEAR);
  assert.equal(lowest(near, mid, 2, -2), NEAR);
  assert.equal(Math.round(lowest(near, mid, 12, 0)), 10);
  assert.equal(Math.round(lowest(near, mid, 200, 0)), 60);
  const steps = Array.from({ length: 80 }, (_, i) => lowest(near, mid, i / 2, 0));
  assert.ok(steps.every((value, i) => !i || (value >= steps[i - 1]! && value < steps[i - 1]! * 2.2)));
});
