import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Tree } from '../generated/site-data';
import { bloodline, kinGraph, kinPath, kinWord } from './kin-path.ts';

// pra + prab → deda, teta; deda + baba → otec, stryc; otec + matka → ja, sestra; stryc + tetka → bratranec
const SEX: Record<string, 'M' | 'F' | 'U'> = {
  pra: 'M', prab: 'F', deda: 'M', prateta: 'F', baba: 'F', otec: 'M', stryc: 'M', matka: 'F', ja: 'M', sestra: 'F',
  tetka: 'F', bratranec: 'M', tchan: 'M', zena: 'F', sam: 'U', mozny: 'M',
};
const CHILDREN = [['deda', 'pra', 'prab'], ['prateta', 'pra', 'prab'], ['otec', 'deda', 'baba'], ['stryc', 'deda', 'baba'],
  ['ja', 'otec', 'matka'], ['sestra', 'otec', 'matka'], ['bratranec', 'stryc', 'tetka'], ['zena', 'tchan']];
const TREE: Tree = {
  root: 'ja',
  persons: Object.entries(SEX).map(([id, sex]) => ({
    id, sex, name: id, years: '', birth_place: '', death_place: '', living: false, relation: 'blood', certainty: 'documented',
  })),
  parents: [
    ...CHILDREN.flatMap(([child, ...parents]) => parents.map((parent) => (
      { child: child!, parent, certainty: 'documented' as const, preferred: true }))),
    { child: 'pra', parent: 'mozny', certainty: 'disputed', preferred: false },
  ],
  couples: [{ partners: ['ja', 'zena'] }],
};
const GRAPH = kinGraph(TREE);
const path = (a: string, b: string) => kinPath(GRAPH, a, b);
const words = (a: string, b: string) => path(a, b)?.steps.map((step) => `${step.word} ${step.id}`);

test('blood relatives are joined over the nearest common ancestors', () => {
  const found = path('ja', 'bratranec')!;
  assert.deepEqual(words('ja', 'bratranec'), ['otec otec', 'otec deda', 'syn stryc', 'syn bratranec']);
  assert.deepEqual(found.common, ['deda', 'baba']);
  assert.equal(found.word, 'bratranec');
});

test('the direction matters for the words', () => {
  assert.equal(path('ja', 'prateta')!.word, 'prateta');
  assert.equal(path('prateta', 'ja')!.word, 'prasynovec');
  assert.equal(path('ja', 'pra')!.word, 'pradědeček');
  assert.deepEqual(words('pra', 'ja'), ['syn deda', 'syn otec', 'syn ja']);
  assert.equal(path('pra', 'ja')!.word, 'pravnuk');
  assert.equal(path('ja', 'sestra')!.word, 'sestra');
});

test('beyond blood the way goes over partners and has no word of its own', () => {
  const found = path('sestra', 'tchan')!;
  assert.deepEqual(found.steps.map((step) => step.word), ['otec', 'syn', 'partnerka', 'otec']);
  assert.deepEqual([found.word, found.common], [null, []]);
  assert.deepEqual(words('otec', 'matka'), ['partnerka matka']);
});

test('nobody to nobody: no way, and nobody is their own relative', () => {
  assert.equal(path('ja', 'sam'), null);
  assert.equal(path('ja', 'neznamy'), null);
  assert.deepEqual(path('ja', 'ja')!.steps, []);
});

test('a parent who is only possible joins nobody', () => {
  assert.equal(path('ja', 'mozny'), null);
});

test('words of kinship: an unknown sex stays neutral, far generations are counted', () => {
  assert.equal(kinWord(1, 0, 'U'), 'rodič');
  assert.equal(kinWord(1, 1, 'U'), 'sourozenec');
  assert.equal(kinWord(3, 0, 'U'), 'předek v 3. generaci');
  assert.equal(kinWord(4, 0, 'F'), 'praprababička');
  assert.equal(kinWord(8, 0, 'M'), 'předek v 8. generaci');
  assert.equal(kinWord(1, 2, 'F'), 'neteř');
  assert.equal(kinWord(3, 2, 'M'), 'vzdálený příbuzný');
});

test('with one common parent out of two it is a half brother', () => {
  const tree = structuredClone(TREE);
  tree.persons.push({ ...tree.persons[0]!, id: 'bratr', sex: 'M' }, { ...tree.persons[0]!, id: 'druha', sex: 'F' });
  for (const parent of ['otec', 'druha']) tree.parents.push({ child: 'bratr', parent, certainty: 'documented', preferred: true });
  assert.equal(kinPath(kinGraph(tree), 'ja', 'bratr')!.word, 'poloviční bratr');
});

test('a bloodline is everybody above and below a person', () => {
  const { ancestors, descendants } = bloodline(GRAPH, 'otec');
  assert.deepEqual([...ancestors].sort(), ['baba', 'deda', 'pra', 'prab']);
  assert.deepEqual([...descendants].sort(), ['ja', 'sestra']);
});
