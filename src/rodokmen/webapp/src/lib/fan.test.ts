import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Certainty, Slot } from '../generated/site-data';
import { fanNames } from './fan-view.ts';
import { fanSvg } from './fan.ts';

const slot = (number: number, name = `Osoba ${number}`, certainty: Certainty = 'documented', id?: string | null): Slot => ({
  number, certainty, line: null,
  person: { id: id === undefined ? `os-${String(number).padStart(4, '0')}` : id, name, years: '1900–1980', living: false },
});
const LINES = [{ id: 'pr-0001', color: '#102030', label: 'Nováci' }];
const WEB = { link: true, compact: false };
const count = (svg: string, part: string) => svg.split(part).length - 1;
const EMPTY = 'fill="#ECE8E0"';

test('empty slots are drawn', () => {
  const svg = fanSvg([slot(1), slot(2)], [], WEB);
  // matka i oba rodiče otce
  assert.equal(count(svg, EMPTY), 3);
  assert.equal(count(svg, '<a href='), 2);
});

test('ancestor twice is drawn twice', () => {
  const twice = (number: number) => slot(number, 'Josef Dvořák', 'documented', 'os-0009');
  const svg = fanSvg([slot(1), slot(2), slot(3), twice(4), twice(6)], [], WEB);
  assert.equal(count(svg, '<a href="/osoba/os-0009/">'), 2);
  assert.equal(count(svg, '>Josef Dvořák</textPath>'), 2);
});

test('anonymous person has no link', () => {
  const svg = fanSvg([slot(1, 'žijící osoba', 'documented', null), slot(2)], [], WEB);
  assert.equal(count(svg, '<a href='), 1);
  assert.match(svg, />žijící osoba<\/text>/);
});

test('without links there is no anchor at all', () => {
  assert.equal(count(fanSvg([slot(1), slot(2)], [], { link: false, compact: false }), '<a '), 0);
});

test('names are escaped', () => {
  const svg = fanSvg([slot(1, '<script>"&'), slot(2, 'A<b', 'documented', 'os-"x')], [], WEB);
  assert.doesNotMatch(svg, /<script|A<b|os-"x/);
  assert.match(svg, /&lt;script&gt;&quot;&amp;/);
  assert.match(svg, /A&lt;b/);
});

test('every known generation is drawn, the picture grows with them', () => {
  const chain = Array.from({ length: 14 }, (_, generation) => slot(2 ** generation, `G${generation}`));
  const svg = fanSvg(chain, [], WEB);
  assert.match(svg, />G13</);
  assert.equal(count(svg, '<a href='), 14);
  assert.match(svg, /viewBox="-300 -300 5120 5120"/);
  assert.doesNotMatch(svg, /NaN|undefined/);
});

test('one person only', () => {
  const svg = fanSvg([slot(1)], [], WEB);
  assert.equal(count(svg, EMPTY), 2);
  assert.match(svg, /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" viewBox="0 0 4520 4520"/);
  assert.doesNotMatch(svg, /NaN|undefined/);
});

test('no ancestors at all still gives a picture', () => {
  assert.doesNotMatch(fanSvg([], [], WEB), /NaN|undefined|<a /);
});

test('line colour and label of the great-grandparents', () => {
  const great = { ...slot(8), line: 'pr-0001' };
  const svg = fanSvg([slot(1), slot(2), slot(4), great], LINES, WEB);
  assert.match(svg, />NOVÁCI<\/textPath>/);
  // 3. prstenec: barva rodu bez zesvětlení
  assert.match(svg, /fill="#102030"/);
});

test('probable is paler and in italics, a disputed link dashes the whole branch above it', () => {
  const sure = fanSvg([slot(1), slot(2), slot(4), slot(8)], [], WEB);
  assert.doesNotMatch(sure, /stroke-dasharray/);
  const probable = fanSvg([slot(1), slot(2), slot(4), slot(8, 'P', 'probable')], [], WEB);
  assert.doesNotMatch(probable, /stroke-dasharray/);
  assert.match(probable, /font-style="italic"/);
  const disputed = fanSvg([slot(1), slot(2, 'D', 'disputed'), slot(4), slot(8)], [], WEB);
  assert.equal(count(disputed, 'stroke-dasharray'), 3);
});

test('compact keeps five generations and crops the picture to them', () => {
  const chain = Array.from({ length: 8 }, (_, generation) => slot(2 ** generation, `G${generation}`));
  const svg = fanSvg(chain, [], { link: false, compact: true });
  assert.match(svg, />G4</);
  assert.doesNotMatch(svg, />G5</);
  assert.match(svg, /viewBox="1150 1150 2220 2220"/);
});

test('the home page shows every known generation, cropped to the last one', () => {
  const chain = Array.from({ length: 8 }, (_, generation) => slot(2 ** generation, `G${generation}`));
  const svg = fanSvg(chain, [], { link: true, compact: true, generations: 10 });
  assert.match(svg, />G7</);
  assert.match(svg, /viewBox="240 240 4040 4040"/);
});

test('two fans on one page do not share the ids of their arcs', () => {
  const ids = (compact: boolean) => [...fanSvg([slot(1), slot(2)], [], { link: false, compact }).matchAll(/id="([^"]+)"/g)]
    .map((match) => match[1]);
  assert.deepEqual(ids(false).filter((id) => ids(true).includes(id)), []);
});

test('search suggests each linkable ancestor once, without the root', () => {
  const twice = (number: number) => slot(number, 'Žofie', 'documented', 'os-0009');
  const slots = [slot(1, 'Kořen'), slot(2, 'Zdeněk'), slot(3, 'žijící osoba', 'documented', null), twice(4), twice(6)];
  assert.deepEqual(fanNames(slots).map((one) => one.name), ['Zdeněk', 'Žofie']);
});

test('one line on more places of the third generation is named once', () => {
  const inLine = (number: number): Slot => ({ ...slot(number), line: 'pr-0001' });
  const svg = fanSvg([slot(1), slot(2), slot(3), slot(4), slot(5), inLine(8), inLine(9), inLine(10)], LINES, WEB);
  assert.equal(count(svg, 'NOVÁCI</textPath>'), 1);
});
