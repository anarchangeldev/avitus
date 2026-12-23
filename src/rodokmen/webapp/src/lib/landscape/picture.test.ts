import assert from 'node:assert/strict';
import { test } from 'node:test';

import { patches } from './picture.ts';

test('fields of neighbouring squares meet without a seam', () => {
  const [west, east] = [{ x: 1036, y: 4144, size: 4, cells: 60 }, { x: 1040, y: 4144, size: 4, cells: 60 }].map((file) => patches(file, 61, 13));
  const [south, north] = [{ x: -4, y: -8, size: 4, cells: 60 }, { x: -4, y: -4, size: 4, cells: 60 }].map((file) => patches(file, 61, 13));
  for (let i = 0; i < 61; i++) {
    assert.equal(west![i * 61 + 60], east![i * 61]);
    assert.equal(north![60 * 61 + i], south![i]);
  }
  assert.ok(new Set(west).size > 2);
});
