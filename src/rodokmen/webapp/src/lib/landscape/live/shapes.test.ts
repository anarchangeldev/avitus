import assert from 'node:assert/strict';
import { test } from 'node:test';

import { plane } from '../../relief.ts';
import { batches, between, boxAround, builtUp, farFrom, fill, inCzechia, type Point, tilesOf } from './shapes.ts';

test('tiles cover the square and the one being looked at comes first', () => {
  const [x, y] = plane(14.4378, 50.0755);
  const tiles = tilesOf({ x: x - 4, y: y - 4, size: 8 }, 14, [x, y]);
  assert.deepEqual([tiles[0]!.x, tiles[0]!.y, farFrom(tiles[0]!, [x, y])], [8849, 5551, 0]);
  for (const corner of [[-4, -4], [3.99, 3.99], [-4, 3.99]] as Point[]) {
    assert.ok(tiles.some((tile) => farFrom(tile, [x + corner[0], y + corner[1]]) === 0), String(corner));
  }
});

test('an area is filled, its hole and what lies outside are not', () => {
  const grid = new Uint8Array(100);
  const square = (a: number, b: number): Point[] => [[a, a], [b, a], [b, b], [a, b]];
  fill(grid, 10, [square(-3.5, 6.5), square(1.5, 4.5)], 7);
  assert.deepEqual([...grid.slice(30, 40)], [7, 7, 0, 0, 0, 7, 7, 0, 0, 0]);
  assert.equal(grid[70], 0);
});

test('a turned house keeps its size and direction', () => {
  const turn = (30 * Math.PI) / 180;
  const at = (u: number, v: number): Point => [5 + u * Math.cos(turn) - v * Math.sin(turn), 7 + u * Math.sin(turn) + v * Math.cos(turn)];
  const box = boxAround([at(-10, -4), at(10, -4), at(10, 4), at(0, 4), at(-10, 4)])!;
  assert.deepEqual([box.x, box.y, box.wide, box.deep, box.angle].map((v) => Math.round(v * 1000) / 1000), [5, 7, 20, 8, 30]);
  assert.equal(boxAround([[0, 0], [1, 1], [2, 2]]), null);
});

test('Czech towns are inside, foreign ones out', () => {
  const inside: Point[] = [[14.44, 50.08], [14.33, 51.02], [18.29, 49.83], [16.61, 49.2], [12.37, 50.08], [16.88, 48.76], [15.59, 49.4]];
  const outside: Point[] = [[13.74, 51.05], [16.37, 48.21], [17.11, 48.15], [17.03, 51.11], [14.51, 46.05]];
  assert.deepEqual([inside.map(inCzechia), outside.map(inCzechia)], [inside.map(() => true), outside.map(() => false)]);
});

test('batches keep every house whole', () => {
  const house = (points: number) => [1, 2, 3, 4, points, ...new Array<number>(points * 5).fill(points)];
  const all = new Float32Array([...house(3), ...house(6), ...house(3)]);
  const parts = batches(all, 8);
  assert.deepEqual(parts.map((part) => part.length), [55, 20]);
  assert.deepEqual(parts.flatMap((part) => [...part]), [...all]);
  assert.deepEqual(batches(new Float32Array(0)), []);
});

test('heights between the points', () => {
  assert.equal(between(new Float32Array([0, 2, 4, 6]), 2, 2, 0.5, 0.5), 3);
});

test('a meadow full of houses is a town, a wood is not', () => {
  const houses = new Uint8Array(400).fill(1);
  const cover = new Uint8Array(400);
  cover[210] = 1;
  builtUp(cover, houses, 20);
  assert.deepEqual([cover[0], cover[209], cover[210]], [3, 3, 1]);
  const empty = new Uint8Array(400);
  builtUp(empty, new Uint8Array(400), 20);
  assert.ok(empty.every((kind) => kind === 0));
});
