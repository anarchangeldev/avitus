import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { BookMapView } from '../generated/site-data';
import { axisOf, segments, ticks, villages } from './books.ts';

const map = (over: Partial<BookMapView>): BookMapView => ({
  place: 'Lhotka', kind: 'birth', no_book: [], duplicate_only: [], read: [], glanced: [], unread: [],
  books: [{ source: 'zd-0001', label: 'sign. 1', years: { start: 1812, end: 1890 }, index: false, duplicate: false, url: null, also: [] }], ...over,
});

test('the axis covers all the books in whole half-centuries', () => {
  assert.deepEqual(axisOf([map({})]), { start: 1800, end: 1900 });
  assert.deepEqual(ticks({ start: 1800, end: 1900 }), [1800, 1850, 1900]);
  assert.deepEqual(axisOf([]), { start: 1800, end: 1900 });
});

test('years known only from a copy are apart', () => {
  const found = segments(map({ unread: [{ start: 1800, end: 1849 }], duplicate_only: [{ start: 1810, end: 1819 }] }), { start: 1800, end: 1900 });
  assert.deepEqual(found.map(({ copy, left, width }) => [copy, left, Math.round(width)]), [[false, 0, 10], [true, 10, 10], [false, 20, 30]]);
  assert.match(found[1]!.label, /1810–1819 čeká na přečtení, jen z druhopisu/);
});

test('events of a village are together', () => {
  const [village] = villages([map({ unread: [{ start: 1800, end: 1809 }] }), map({ kind: 'death', glanced: [{ start: 1820, end: 1820 }] })]);
  assert.deepEqual([village!.maps.length, village!.unread, village!.glanced], [2, 10, 1]);
});
