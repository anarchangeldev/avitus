import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { MapEvent } from '../generated/site-data';
import { type StoryEvent, arrivals, moves, seasonOf, sentence, stories, yearsOf } from './story.ts';

const event = (id: number, kind: MapEvent['kind'], year: number | null, at: number | null, more: Partial<StoryEvent> = {}): StoryEvent => ({
  person: { id: `os-${id}`, name: `Osoba ${id}`, years: '', living: false }, line: 'pj-1', kind, year, order: year,
  partner: null, month: null,
  place: at === null ? 'Kdesi' : `Obec ${at}`, at, certainty: 'documented', sex: 'M', ...more,
});
const lines = [{ id: 'pj-1', label: 'Novákovi', color: '#ff0000' }, { id: 'pj-2', label: 'Kolářovi', color: '#00ff00' }];

test('what follows at one place is one stop', () => {
  const [story] = stories([event(1, 'birth', 1800, 0), event(2, 'birth', 1805, 0), event(1, 'death', 1860, 1)], lines);
  assert.deepEqual(story!.stops.map((stop) => [stop.at, stop.events.length]), [[0, 2], [1, 1]]);
  assert.equal(yearsOf(story!.stops[0]!), '1800–1805');
});

test('a long stop is told in pieces that fit a phone', () => {
  const events = [...Array.from({ length: 7 }, (_, i) => event(i, 'birth', 1800 + i, 0)), event(9, 'death', 1900, 1)];
  const [story] = stories(events, lines);
  assert.ok(story!.stops.every((stop) => stop.events.length <= 3));
  assert.equal(story!.stops.flatMap((stop) => stop.events).length, 8);
});

test('the baptism after the birth and the burial after the death at the same place are not told again', () => {
  const [story] = stories([
    event(1, 'birth', 1800, 0), event(1, 'baptism', 1800, 0), event(1, 'death', 1860, 1), event(1, 'burial', 1860, 1),
    event(2, 'death', 1870, 1), event(2, 'burial', 1870, 0),
  ], lines);
  assert.deepEqual(story!.stops.flatMap((stop) => stop.events).map((e) => e.kind), ['birth', 'death', 'death', 'burial']);
});

test('what nobody can put in order is not in a story', () => {
  const [story] = stories([event(1, 'birth', 1800, 0), event(1, 'occupation', null, 0), event(1, 'death', 1860, 1)], lines);
  assert.ok(!story!.stops.some((stop) => stop.events.some((e) => e.kind === 'occupation')));
});

test('a line at one place only has no story, the whole family comes first', () => {
  const found = stories([
    event(1, 'birth', 1800, 0), event(1, 'death', 1860, 1), event(3, 'birth', 1850, 2, { line: 'pj-2' }),
  ], lines);
  assert.deepEqual(found.map((story) => story.key), ['all', 'pj-1']);
});

test('one line with a story is not offered twice', () => {
  assert.deepEqual(stories([event(1, 'birth', 1800, 0), event(1, 'death', 1860, 1)], lines).map((s) => s.key), ['all']);
});

test('no events, no stories', () => assert.deepEqual(stories([], lines), []));

test('a place nobody has found stays in the story with its name', () => {
  const [story] = stories([event(1, 'birth', 1800, 0), event(1, 'death', 1860, null), event(2, 'birth', 1870, 1)], lines);
  assert.deepEqual([story!.stops[1]!.at, story!.stops[1]!.place], [null, 'Kdesi']);
});

test('sentences know the sex and admit what is not known', () => {
  assert.equal(sentence(event(1, 'birth', 1800, 0)), 'se narodil');
  assert.equal(sentence(event(1, 'birth', 1800, 0, { sex: 'F' })), 'se narodila');
  assert.equal(sentence(event(1, 'death', 1800, 0, { sex: 'U' })), '– úmrtí');
  assert.equal(yearsOf({ at: 0, place: 'Obec', events: [event(1, 'birth', null, 0, { order: 1860 })] }), 'rok neznáme');
});

test('a move joins two places of one life, in the order of the life', () => {
  const found = moves([
    event(1, 'birth', 1800, 0), event(1, 'occupation', null, 1), event(1, 'death', 1860, 2),
    event(2, 'birth', 1830, 0), event(2, 'death', 1890, 0), event(3, 'birth', 1840, 0), event(3, 'death', 1900, null),
  ]);
  assert.deepEqual(found.map((move) => [move.person.id, move.from, move.to]), [['os-1', 0, 1], ['os-1', 1, 2]]);
});

const wedding = (more: Partial<StoryEvent> = {}): StoryEvent => event(1, 'marriage', 1825, 1, {
  partner: { person: { id: 'os-2', name: 'Osoba 2', years: '', living: false }, line: 'pj-2' }, ...more,
});

test('a wedding belongs to both lines and is told of both', () => {
  const found = stories([event(1, 'birth', 1800, 0), event(2, 'birth', 1805, 2, { line: 'pj-2' }), wedding()], lines);
  assert.deepEqual(found.map((story) => [story.key, story.stops.at(-1)!.events[0]!.kind]), [['all', 'marriage'], ['pj-1', 'marriage'], ['pj-2', 'marriage']]);
  assert.equal(sentence(wedding()), 'měli svatbu');
  assert.equal(sentence(wedding({ partner: null, sex: 'F' })), 'se vdala');
});

test('a wedding moves both of them, each in the colour of his line', () => {
  const events = [event(1, 'birth', 1800, 0), event(2, 'birth', 1805, 2, { line: 'pj-2' }), wedding()];
  assert.deepEqual(moves(events).map(({ person, line, from, to }) => [person.id, line, from, to]), [['os-1', 'pj-1', 0, 1], ['os-2', 'pj-2', 2, 1]]);
  assert.deepEqual([...arrivals(stories(events, lines)[0]!.stops)], ['os-1-0', 'os-2-2', 'os-1-1', 'os-2-1']);
});

test('a stop has one season, and none when nobody knows the month', () => {
  const [story] = stories([
    event(1, 'birth', 1800, 0, { month: 12 }), event(2, 'birth', 1801, 0), event(3, 'birth', 1802, 0, { month: 7 }), event(3, 'death', 1860, 1),
  ], lines);
  assert.deepEqual(story!.stops.map((stop) => [stop.events.length, seasonOf(stop)]), [[2, 'winter'], [1, 'summer'], [1, null]]);
});
