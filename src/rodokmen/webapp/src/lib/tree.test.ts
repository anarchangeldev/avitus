import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import type { SiteData, Tree } from '../generated/site-data';
import {
  candidates, chosenParents, defaultState, isAlternative, optionCount, optionText, startPosition, stateFromParams, stateToParams,
  switchCandidate, topolaGraph, treeData, type TreeData, type TreeNode, uncertainPersons,
} from './tree.ts';

const person = (id: string, name: string, sex: 'M' | 'F', rest: Partial<TreeNode> = {}): TreeNode =>
  ({ id, name, sex, living: false, years: '', relation: 'ancestor', certainty: 'documented', ...rest });
const link = (child: string, parent: string, certainty: 'family' | 'disputed' = 'family', preferred = true) =>
  ({ child, parent, certainty, preferred });

// Malá rodina: Jan ← Petr (otec) ← Karel (děd); Karel ← Josef (sporně, hlavní) | Vít + Vlasta (kandidátní pár);
// Adam = rodina partnera (otec Petrovy manželky Marie).
const DATA: TreeData = {
  persons: [
    person('l', 'Jan N', 'M', { living: true, born: 2003, relation: 'root' }),
    person('r', 'Petr N', 'M', { living: true, born: 1974 }),
    person('m', 'Marie H', 'F', { living: true, born: 1976 }),
    person('i', 'Karel N', 'M', { born: 1912, died: 1975 }),
    person('j', 'Josef N', 'M', { born: 1869 }),
    person('jd', 'Johann N', 'M'),
    person('ib', 'Barbora N', 'F'),
    person('jan', 'Vít N', 'M', { relation: 'candidate' }),
    person('jana', 'Vlasta H', 'F', { relation: 'candidate' }),
    person('p', 'Adam H', 'M', { born: 1940, relation: 'partner_family' }),
  ],
  parents: [link('l', 'r'), link('l', 'm'), link('r', 'i'), link('i', 'j', 'disputed'), link('i', 'ib'),
    link('i', 'jan', 'disputed', false), link('i', 'jana', 'disputed', false), link('j', 'jd'), link('m', 'p')],
  couples: [{ partners: ['r', 'm'], children: ['l'] }, { partners: ['jan', 'jana'], children: ['i'] }],
  lines: [{ root: 'jd', label: 'Johann N' }],
  start: { person: 'l', line: 'jd' },
};

test('the preferred candidate is the default choice', () => {
  const chosen = chosenParents(DATA);
  assert.deepEqual(chosen.get('i'), { M: 'j', F: 'ib' });
  assert.deepEqual(chosen.get('l'), { M: 'r', F: 'm' });
});

test('candidates are only the groups of two and more', () => {
  const all = candidates(DATA);
  assert.deepEqual([...all.keys()], ['i']);
  assert.deepEqual(all.get('i')!.M!.map((l) => l.parent), ['j', 'jan']);
  assert.deepEqual(all.get('i')!.F!.map((l) => l.parent), ['ib', 'jana']);
});

test('switching a candidate switches the candidate couple, going back clears it', () => {
  const choice = switchCandidate(DATA, {}, 'i', 'jan');
  assert.deepEqual(choice, { 'i:M': 'jan', 'i:F': 'jana' });
  assert.deepEqual(chosenParents(DATA, choice).get('i'), { M: 'jan', F: 'jana' });
  assert.equal(isAlternative(DATA, choice), true);
  const back = switchCandidate(DATA, choice, 'i', 'j');
  assert.deepEqual(back, {});
  assert.equal(isAlternative(DATA, back), false);
});

test('uncertain: the person above a disputed link and their ancestors, not the child', () => {
  assert.deepEqual([...uncertainPersons(DATA, chosenParents(DATA))].sort(), ['j', 'jd']);
});

test('graph for topola: no families of partners, at most one family of parents for a child', () => {
  const graph = topolaGraph(DATA, defaultState(DATA));
  assert.ok(!graph.indis.some((x) => x.id === 'p'));
  for (const x of graph.indis) assert.ok(typeof x.famc === 'string' || x.famc === undefined);
  assert.equal(graph.fams.find((f) => f.children.includes('i'))!.husb, 'j');
  const switched = topolaGraph(DATA, { ...defaultState(DATA), partners: true, choice: switchCandidate(DATA, {}, 'i', 'jan') });
  assert.ok(switched.indis.some((x) => x.id === 'p'));
  assert.deepEqual(switched.fams.filter((f) => f.children.includes('i')).map((f) => [f.husb, f.wife]), [['jan', 'jana']]);
  const karel = switched.indis.find((x) => x.id === 'i')!;
  assert.deepEqual([karel.birth!.date.year, karel.death!.date.year], [1912, 1975]);
  assert.equal(switched.indis.find((x) => x.id === 'l')!.death, undefined);
});

test('state from the address: an id alone means hourglass', () => {
  const state = stateFromParams(new URLSearchParams('id=r'), DATA);
  assert.equal(state.mode, 'hodiny');
  assert.equal(state.id, 'r');
});

test('state from the address: nonsense falls back to the default', () => {
  const state = stateFromParams(new URLSearchParams('rezim=xyz&hp=-3&hd=abc&id=nikdo&rod=nikdo&kand=x:y,i:nikdo&karta=?'), DATA);
  assert.deepEqual(state, defaultState(DATA));
});

test('state to the address: the default is empty, there and back is the same', () => {
  const base = defaultState(DATA);
  assert.equal(stateToParams(base, DATA).toString(), '');
  const state = { ...base, mode: 'hodiny' as const, id: 'i', up: 3, down: 2, partners: true, card: 'mista' as const,
    colors: 'overeni' as const, choice: switchCandidate(DATA, {}, 'i', 'jan') };
  assert.deepEqual(stateFromParams(stateToParams(state, DATA), DATA), state);
});

test('without parameters the stored state is used, only its valid values', () => {
  const state = stateFromParams(new URLSearchParams(''), DATA, { ...defaultState(DATA), card: 'jmeno', mode: 'nesmysl' });
  assert.equal(state.card, 'jmeno');
  assert.equal(state.mode, 'potomci');
});

test('number of options: the most candidates of one sex', () => {
  assert.equal(optionCount(candidates(DATA).get('i')), 2);
  assert.equal(optionCount({ M: [1, 2, 3], F: [1] }), 3);
  assert.equal(optionText(2), '2 možnosti');
  assert.equal(optionText(4), '4 možnosti');
  assert.equal(optionText(5), '5 možností');
});

test('layout: rows of generations by default, the original one goes to the address and back', () => {
  assert.equal(defaultState(DATA).layout, 'radky');
  const state = stateFromParams(new URLSearchParams('rezim=pribuzni&rozlozeni=puvodni'), DATA);
  assert.equal(state.layout, 'puvodni');
  assert.equal(stateToParams(state, DATA).get('rozlozeni'), 'puvodni');
  assert.equal(stateToParams(defaultState(DATA), DATA).has('rozlozeni'), false);
  assert.equal(stateFromParams(new URLSearchParams('rozlozeni=nesmysl'), DATA).layout, 'radky');
  assert.equal(stateFromParams(new URLSearchParams(), DATA, { layout: 'puvodni' }).layout, 'puvodni');
});

const SITE: Tree = {
  root: 'z1',
  persons: [
    { id: 'z1', name: 'žijící osoba', sex: 'U', years: '', birth_place: '', death_place: '', living: true, relation: 'root', certainty: 'documented' },
    { id: 'os-0004', name: 'Jan Novák', sex: 'M', years: '1920–1995', birth_place: 'Testov', death_place: '', living: false, relation: 'ancestor', certainty: 'documented' },
    { id: 'os-0005', name: 'Anna Nováková', sex: 'F', years: '† 1743', birth_place: '', death_place: '', living: false, relation: 'ancestor', certainty: 'documented' },
  ],
  parents: [{ parent: 'os-0004', child: 'z1', certainty: 'documented', preferred: true }],
  couples: [{ partners: ['os-0004', 'os-0005'] }],
};

test('site data: the start person, years as numbers, lines only with a founder in the tree', () => {
  const lines = [{ root: 'os-0004', label: 'Novákovi' }, { root: 'os-9999', label: 'Cizí' }];
  const data = treeData(SITE, lines, 'os-0005');
  assert.deepEqual(data.start, { person: 'os-0005', line: null });
  assert.equal(defaultState(data).mode, 'hodiny');
  assert.deepEqual(data.lines, [lines[0]]);
  assert.deepEqual([data.persons[1]!.born, data.persons[1]!.died], [1920, 1995]);
  assert.deepEqual([data.persons[2]!.born, data.persons[2]!.died], [undefined, 1743]);
  assert.equal(treeData(SITE, [], 'os-9999').start.person, 'z1');
  assert.equal(treeData(SITE, [], null).start.person, 'z1');
});

// V „přehledu“ data neřeknou pohlaví žijícího (`U`): zařadí se na místo, které mu mezi rodiči zbývá.
const fixture = (edition: string): TreeData => {
  const file = new URL(`../../../../../tests/data/site/${edition}.json`, import.meta.url);
  return treeData((JSON.parse(readFileSync(file, 'utf8')) as SiteData).tree, [], null);
};
const living = (id: string): TreeNode => ({ ...person(id, 'žijící osoba', 'M', { living: true }), sex: 'U' });
const family = (persons: TreeNode[], parents: TreeData['parents']): TreeData =>
  ({ persons, parents, couples: [], lines: [], start: { person: 'dite', line: null } });

test('the living mother beside a dead father leaves him his place', () => {
  const data = fixture('prehled');
  assert.deepEqual(chosenParents(data).get('os-0003'), { M: 'os-0006', F: 'z3' });
  assert.equal(candidates(data).has('os-0003'), false);
  assert.deepEqual([...candidates(data).keys()], [...candidates(fixture('vse')).keys()]);
});

test('two living parents are both parents, the same way round for each child', () => {
  const data = family([person('dite', 'D', 'M'), person('druhe', 'E', 'F'), living('z1'), living('z2')],
    [link('dite', 'z1'), link('dite', 'z2'), link('druhe', 'z2'), link('druhe', 'z1')]);
  assert.equal(candidates(data).size, 0);
  assert.deepEqual(topolaGraph(data, defaultState(data)).fams, [{ id: 'f-z1-z2', husb: 'z1', wife: 'z2', children: ['dite', 'druhe'] }]);
});

test('the order of the links does not matter to a dead father and a living mother', () => {
  const data = family([person('dite', 'D', 'M'), person('otec', 'O', 'M'), living('z1')],
    [link('dite', 'z1'), link('dite', 'otec')]);
  assert.deepEqual(chosenParents(data).get('dite'), { M: 'otec', F: 'z1' });
  assert.deepEqual(switchCandidate(data, {}, 'dite', 'z1'), {});
});

test('a candidate beside a living mother is switched as a father and survives the address', () => {
  const data = family([person('dite', 'D', 'M'), person('otec', 'O', 'M'), person('jiny', 'J', 'M'), living('z1')],
    [link('dite', 'z1'), link('dite', 'otec'), link('dite', 'jiny', 'disputed', false)]);
  const choice = switchCandidate(data, {}, 'dite', 'jiny');
  assert.deepEqual(chosenParents(data, choice).get('dite'), { M: 'jiny', F: 'z1' });
  const state = { ...defaultState(data), choice };
  assert.deepEqual(stateFromParams(stateToParams(state, data), data).choice, choice);
});

test('a living mother who is not the main candidate is found by the address in her place', () => {
  const data = family([person('dite', 'D', 'M'), person('otec', 'O', 'M'), person('matka', 'M', 'F'), living('z1')],
    [link('dite', 'otec'), link('dite', 'matka', 'disputed', false), link('dite', 'z1')]);
  const choice = switchCandidate(data, {}, 'dite', 'matka');
  assert.deepEqual(chosenParents(data, choice).get('dite'), { M: 'otec', F: 'matka' });
  assert.deepEqual(stateFromParams(new URLSearchParams('kand=dite:matka'), data).choice, choice);
});

test('the oldest generation is not cut off when it can be seen together with the start', () => {
  assert.equal(startPosition(240, 100, 480), 240, 'everything is seen already');
  assert.equal(startPosition(240, 290, 480), 306);
  assert.equal(startPosition(240, 900, 480), 240, 'too tall: the start stays in the middle');
  assert.equal(startPosition(72, 20, 480), 72);
});
