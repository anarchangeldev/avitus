import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

import { gridAround, gridSquare, heightAt, type ReliefFile, plane, readRelief, seeded, wanted } from './relief.ts';

const file: ReliefFile = {
  x: 100, y: 200, size: 2, cells: 2, step: 2,
  heights: ['5 1 -2', '1 0 0', '-1 0 10'], cover: ['012', '345', '000'],
};

test('heights are sums of differences, in metres', () => {
  assert.deepEqual([...readRelief(file).heights], [10, 12, 8, 12, 12, 12, 10, 10, 30]);
});

test('height between the points; the first row is the north', () => {
  const relief = readRelief(file);
  assert.equal(heightAt(relief, 100, 202), 10);
  assert.equal(heightAt(relief, 102, 200), 30);
  assert.equal(heightAt(relief, 101.5, 200.5), (12 + 12 + 10 + 30) / 4);
  assert.equal(heightAt(relief, 90, 300), 10); // outside: the nearest edge
});

test('a damaged file is refused', () => {
  assert.throws(() => readRelief({ ...file, heights: ['1 2 3'] }));
  assert.throws(() => readRelief({ ...file, cover: ['01', '34', '00'] }));
  assert.throws(() => readRelief({ ...file, heights: ['5 1 x', '1 0 0', '-1 0 10'] }));
});

test('the plane keeps kilometres at 50° north', () => {
  const [x1, y1] = plane(14, 50);
  const [x2, y2] = plane(15, 50.01);
  assert.ok(Math.abs(x2 - x1 - 71.55) < 0.1, String(x2 - x1));
  assert.ok(Math.abs(y2 - y1 - 1.113) < 0.01, String(y2 - y1));
});

test('the nearest square that holds the point well inside', () => {
  const squares = [{ x: 0, y: 0, size: 10 }, { x: 4, y: 0, size: 10 }];
  assert.equal(wanted(squares, 5.5, 5), 0);
  assert.equal(wanted(squares, 9, 5), 1);
  assert.equal(wanted(squares, 30, 5), -1);
});

test('squares of the grid lie side by side, the one below the view comes first', () => {
  assert.equal(gridSquare('near', 1037, 4148).url, 'near-259-1037');
  assert.equal(gridSquare('mid', -1, 1).url, 'mid--1-0');
  const around = gridAround('near', [1, 1], [1, 2.5], 3, 6);
  assert.equal(around[0]!.url, 'near-0-0');
  assert.equal(around.length, 6);
  assert.equal(new Set(around.map((square) => square.url)).size, 6);
  assert.ok(around.some((square) => square.url === 'near-0-1'));
  assert.deepEqual(gridAround('near', [2, 2], [2, 2], 1, 9).map((square) => square.url), ['near-0-0']);
});

test('chance is the same every time', () => {
  const [a, b] = [seeded(7), seeded(7)];
  assert.deepEqual([a(), a(), a()], [b(), b(), b()]);
});

test('the template has only the base, which names no place and can be read', () => {
  const folder = new URL('../relief/', import.meta.url);
  assert.deepEqual(readdirSync(folder).filter((name) => !name.startsWith('.')), ['base.json']);
  const file = JSON.parse(readFileSync(new URL('base.json', folder), 'utf8')) as ReliefFile;
  assert.deepEqual(Object.keys(file).sort(), ['borders', 'cells', 'cover', 'heights', 'rivers', 'size', 'step', 'x', 'y']);
  readRelief(file);
});
