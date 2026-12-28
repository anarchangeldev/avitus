import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Tree, TreePerson } from '../generated/site-data';
import { linesOf, type River, type RiverLine, riverLayout as layout, ROW_YEARS } from './river.ts';

// Vymyšlené rodiny; zápis: osoba = [id, pohlaví, roky], dítě = [id, rodič, rodič].
type Row = [id: string, sex: 'M' | 'F' | 'U', years?: string, name?: string];
function tree(rows: Row[], children: string[][], couples: string[][] = [], living: string[] = []): Tree {
  const person = ([id, sex, years = '', name = `Osoba ${id}`]: Row): TreePerson => ({
    id, name, sex, years, birth_place: '', death_place: '', living: living.includes(id), relation: 'blood',
    certainty: 'documented',
  });
  return {
    root: rows[0]![0],
    persons: rows.map(person),
    parents: children.flatMap(([child, ...parents]) => parents.map((parent) => (
      { child: child!, parent, certainty: 'documented' as const, preferred: true }))),
    couples: couples.map((partners) => ({ partners })),
  };
}
const riverLayout = (data: Tree, lines: RiverLine[]) => layout(data, lines, 100);
const at = (river: River, id: string) => river.points.find((point) => point.id === id)!;

/** Čtyři generace předků, každý pár má tři další děti a první z nich vlastní rodinu. */
function bigFamily(): Tree {
  const rows: Row[] = [], children: string[][] = [], couples: string[][] = [];
  const year = (n: number) => 1980 - 30 * Math.floor(Math.log2(n));
  for (let n = 1; n < 32; n++) rows.push([`n${n}`, n % 2 ? 'F' : 'M', `* ${year(n)}`]);
  for (let n = 1; n < 16; n++) {
    const parents = [`n${2 * n}`, `n${2 * n + 1}`];
    children.push([`n${n}`, ...parents]);
    couples.push(parents);
    for (let k = 1; k < 4; k++) {
      rows.push([`s${n}-${k}`, 'M', `* ${year(n) + 2 * k}`]);
      children.push([`s${n}-${k}`, ...parents]);
    }
    rows.push([`w${n}`, 'F'], [`wf${n}`, 'M'], [`c${n}`, 'F', `* ${year(n) + 29}`]);
    couples.push([`s${n}-1`, `w${n}`]);
    children.push([`w${n}`, `wf${n}`], [`c${n}`, `s${n}-1`, `w${n}`]);
  }
  return tree(rows, children, couples);
}

test('everybody is there once and nobody covers anybody else', () => {
  const big = bigFamily();
  const { points } = riverLayout(big, []);
  assert.deepEqual(points.map((p) => p.id).sort(), big.persons.map((p) => p.id).sort());
  for (const a of points) {
    for (const b of points) {
      if (a.id < b.id && Math.abs(a.y - b.y) < ROW_YEARS) assert.ok(Math.abs(a.x - b.x) > 0.999, `${a.id} × ${b.id}`);
    }
  }
});

test('the same data always give the same river', () => {
  assert.deepEqual(riverLayout(bigFamily(), []), riverLayout(bigFamily(), []));
});

test('the height is the year of birth; without one it is estimated from the relatives', () => {
  const river = riverLayout(tree(
    [['dite', 'M', '1900–1960'], ['otec', 'M'], ['matka', 'F', '† 1930'], ['ded', 'M', 'asi 1840–1899'], ['vnuk', 'M']],
    [['dite', 'otec', 'matka'], ['otec', 'ded'], ['vnuk', 'dite']], [['otec', 'matka']]), []);
  assert.equal(at(river, 'dite').y, 1900);
  assert.equal(at(river, 'ded').y, 1840);
  assert.ok(at(river, 'otec').y > 1855 && at(river, 'otec').y < 1885);
  assert.ok(Math.abs(at(river, 'matka').y - at(river, 'otec').y) < 12, 'the year of death is not a birth');
  assert.ok(at(river, 'vnuk').y > 1915);
});

test('the height of the living says nothing about their age, only about their generation', () => {
  const family = (years: string) => riverLayout(tree(
    [['ja', 'M', years], ['otec', 'M', '1930–2000']], [['ja', 'otec']], [], ['ja']), []);
  assert.deepEqual(family('* 1988'), family(''));
});

test('parents of one child stand side by side with the child under them', () => {
  const river = riverLayout(tree([['ja', 'F', '* 1900'], ['otec', 'M', '* 1870'], ['matka', 'F', '* 1872']],
    [['ja', 'matka', 'otec']], [['otec', 'matka']]), []);
  assert.ok(at(river, 'otec').x < at(river, 'matka').x, 'the father on the left');
  assert.ok(Math.abs(at(river, 'otec').x - at(river, 'matka').x) < 1.5);
  assert.ok(Math.abs(at(river, 'ja').x - (at(river, 'otec').x + at(river, 'matka').x) / 2) < 0.2);
});

test('close relatives are near each other even in a big family', () => {
  const big = bigFamily();
  const river = riverLayout(big, []);
  const width = Math.max(...river.points.map((p) => p.x)) - Math.min(...river.points.map((p) => p.x));
  const steps = big.parents.map(({ parent, child }) => Math.abs(at(river, parent).x - at(river, child).x));
  // užší být nemůže: tolik lidí se narodilo ve stejné době a stojí vedle sebe
  const crowd = Math.max(...river.points.map((p) => river.points.filter((q) => q.y >= p.y && q.y < p.y + ROW_YEARS).length));
  assert.ok(width < crowd * 1.15, `${width} for ${crowd} in a row`);
  assert.ok(steps.reduce((a, b) => a + b) / steps.length < width / 8);
});

test('cousins who married, a second family and unconnected people do not break it', () => {
  const river = riverLayout(tree(
    [['ja', 'M', '* 1900'], ['o', 'M', '* 1870'], ['m', 'F', '* 1871'], ['po', 'M', '* 1840'], ['pm', 'M', '* 1842'],
      ['pra', 'M', '* 1810'], ['druha', 'F'], ['nevlastni', 'F', '* 1910'], ['sam', 'U', '* 1850'], ['nikdo', 'U']],
    [['ja', 'o', 'm'], ['o', 'po'], ['m', 'pm'], ['po', 'pra'], ['pm', 'pra'], ['nevlastni', 'o', 'druha']],
    [['o', 'm'], ['o', 'druha']]), []);
  assert.equal(river.points.length, 10);
  assert.ok(river.points.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)));
});

test('a stream follows the fathers; a line of the website gives it its name and color', () => {
  const river = riverLayout(tree(
    [['ja', 'F', '* 1900', 'Anna Malá'], ['o', 'M', '* 1870', 'Josef Malý'], ['m', 'F', '* 1872', 'Eva Zelená'],
      ['d', 'M', '* 1840', 'Jan Malý'], ['dm', 'M', '* 1842', 'Petr Zelený'], ['x', 'M', '* 1801', '(?)']],
    [['ja', 'o', 'm'], ['o', 'd'], ['m', 'dm'], ['dm', 'x']], [['o', 'm']]),
  [{ root: 'd', label: 'Malí', color: '#abcdef' }]);
  const stream = (id: string) => river.streams[at(river, id).stream]!;
  assert.deepEqual([stream('ja').label, stream('ja').color, stream('ja').size], ['Malí', '#abcdef', 3]);
  assert.equal(stream('o'), stream('ja'));
  assert.deepEqual([stream('m').label, stream('m').color, stream('m').head], ['Zelený', null, 'x']);
});

test('a parent who is only another possibility does not shape the river', () => {
  const data = tree([['ja', 'M', '* 1900'], ['o', 'M', '* 1870'], ['jiny', 'M', '* 1868']], [['ja', 'o']]);
  data.parents.push({ child: 'ja', parent: 'jiny', certainty: 'disputed', preferred: false });
  const river = riverLayout(data, []);
  assert.equal(at(river, 'ja').stream, at(river, 'o').stream);
  assert.notEqual(at(river, 'jiny').stream, at(river, 'o').stream);
});

test('the families to choose from: the biggest first, one family once, nobody without a name', () => {
  const stream = (label: string | null, size: number) => ({ head: 'os-1', label, color: null, size });
  const main = { ...stream('Malí', 1), color: '#5' };
  const streams = [stream('Vránovi', 3), stream(null, 9), stream('Královi', 4), stream('Vránovi', 2), stream('Jediný', 1), main];
  const lines = linesOf(streams, ['#1', '#2', '#3', '#4', '#0', '#5'], 2);
  assert.deepEqual(lines, [{ label: 'Vránovi', color: '#1', size: 5 }, { label: 'Královi', color: '#3', size: 4 }, { label: 'Malí', color: '#5', size: 1 }]);
});
