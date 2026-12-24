import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Tree } from '../generated/site-data';
import { type PosterPerson, posterSvg, treeOf } from './river-poster.ts';

const one = (id: string, x: number, year: number, more: Partial<PosterPerson> = {}): PosterPerson => ({
  id, sex: 'M', years: `* ${year}`, living: false, short: [id, 'Vzorový'], x, year, color: '#4fa79b', line: 'Vzoroví', flow: 1, photo: null, ...more,
});
const treePerson = (id: string): Tree['persons'][number] =>
  ({ id, name: id, sex: 'M', years: '', birth_place: '', death_place: '', living: false, relation: 'ancestor', certainty: 'documented' });
const link = (parent: string, child: string, preferred = true): Tree['parents'][number] => ({ parent, child, certainty: 'documented', preferred });
const tree: Tree = {
  root: 'ja', persons: ['ja', 'otec', 'matka', 'strýc'].map(treePerson),
  parents: [link('otec', 'ja'), link('matka', 'ja'), link('strýc', 'ja', false)], couples: [{ partners: ['otec', 'matka'] }],
};
const people = [one('ja', 1, 1900), one('otec', 0, 1870), one('matka', 2, 1872, { sex: 'F' }), one('strýc', 3, 1865)];

test('everybody is on the poster with the name and years', () => {
  const { svg } = posterSvg(people, tree, 'Řeka', 'poznámka');
  for (const { id, years } of people) assert.ok(svg.includes(`>${id}</tspan>`) && svg.includes(years));
  assert.equal(svg.match(/<path /g)!.length, 4, 'two parents, one child and the possible father');
  assert.equal(svg.match(/stroke-dasharray/g)!.length, 1);
  assert.doesNotMatch(svg, /NaN|undefined|null|<image/);
});

test('the sheet has the shape of the paper, lying or standing', () => {
  const shape = (list: PosterPerson[]) => {
    const { svg, wide } = posterSvg(list, { ...tree, parents: [], couples: [] }, '', '');
    const [, width, height] = /viewBox="0 0 ([\d.]+) ([\d.]+)"/.exec(svg)!;
    return [wide, Math.round((Number(width) / Number(height)) * 100) / 100];
  };
  assert.deepEqual(shape(Array.from({ length: 60 }, (_, i) => one(`a${i}`, i, 1700 + i * 4))), [true, 1.47]);
  assert.deepEqual(shape([one('a', 0, 1600), one('b', 1, 1990)]), [false, 0.71]);
  assert.ok(shape([one('a', 0, 1900)]).every((value) => !Number.isNaN(value)));
});

test('names are escaped and a long one is made to fit', () => {
  const { svg } = posterSvg([one('a', 0, 1900, { short: ['<b>', 'Nejnekonečnějšíková'] })], { ...tree, parents: [], couples: [] }, '<i>', '');
  assert.ok(!svg.includes('<b>') && !svg.includes('<i>'));
  assert.ok(Number(/font-size="([\d.]+)">Nejne/.exec(svg)![1]) < 8);
});

test('only the chosen people and the ties between them stay', () => {
  const part = treeOf(tree, new Set(['ja', 'otec']), 'ja');
  assert.deepEqual([part.persons.length, part.parents.length, part.couples.length], [2, 1, 0]);
});
