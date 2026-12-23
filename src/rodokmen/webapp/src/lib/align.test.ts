import assert from 'node:assert/strict';
import { test } from 'node:test';

import { computeLayout, createFixedTextMeasurer } from 'topola/core';
import { createModelGraph } from 'topola/model';
import { createSimpleNodePlugin } from 'topola/presets';

import { alignGenerations } from './align.ts';
import { defaultState, topolaGraph, type TreeData, type TreeNode } from './tree.ts';

// Vymyšlená rodina: předci ve čtyřech generacích (Ahnentafel 1–31), každý pár má ještě dalšího potomka s partnerem,
// matka výchozí osoby má rodiče z rodiny partnera.
function family(): TreeData {
  const data: TreeData = { persons: [], parents: [], couples: [], lines: [], start: { person: 'n1', line: null } };
  const add = (id: string, sex: 'M' | 'F', relation: TreeNode['relation'] = 'ancestor') =>
    data.persons.push({ id, name: `Osoba ${id}`, sex, living: false, years: '', born: 1900, relation, certainty: 'documented' });
  const parent = (child: string, of: string) =>
    data.parents.push({ child, parent: of, certainty: 'documented', preferred: true });
  for (let n = 1; n < 32; n++) add(`n${n}`, n % 2 ? 'F' : 'M');
  for (let n = 1; n < 16; n++) {
    const couple = [`n${2 * n}`, `n${2 * n + 1}`];
    parent(`n${n}`, couple[0]!);
    parent(`n${n}`, couple[1]!);
    data.couples.push({ partners: couple, children: [`n${n}`] });
    if (n === 1) continue;
    add(`s${n}`, 'M', 'blood');
    add(`w${n}`, 'F', 'partner');
    parent(`s${n}`, couple[0]!);
    parent(`s${n}`, couple[1]!);
    data.couples.push({ partners: [`s${n}`, `w${n}`], children: [] });
  }
  add('po', 'M', 'partner_family');
  parent('w2', 'po');
  return data;
}
const DATA = family();

function layout(align: boolean, startIndi = DATA.start.person, partners = false) {
  const graph = createModelGraph(topolaGraph(DATA, { ...defaultState(DATA), mode: 'pribuzni', partners }));
  const content = ({ personId }: any) =>
    ({ lines: [{ role: 'name', text: personId }, { role: 'details', text: '1900–1990' }] });
  return computeLayout({ startIndi }, {
    graph, chart: 'relatives', direction: 'down',
    nodePlugin: createSimpleNodePlugin({ model: graph, content }),
    textMeasurer: createFixedTextMeasurer(),
    theme: { siblingSpacing: 16, generationSpacing: 48, minWidth: 130 },
    ...(align ? { adjustRelativesPositions: alignGenerations } : {}),
  } as any);
}

const box = (n: any) => ({
  x0: n.x + n.bounds.x, y0: n.y + n.bounds.y,
  x1: n.x + n.bounds.x + n.bounds.width, y1: n.y + n.bounds.y + n.bounds.height,
});

function rows(nodes: any[]): Map<number, Set<number>> {
  const all = new Map<number, Set<number>>();
  for (const n of nodes) (all.get(n.generation) ?? all.set(n.generation, new Set()).get(n.generation)!).add(Math.round(box(n).y0));
  return all;
}

function assertNoOverlap(nodes: any[]): void {
  const boxes = nodes.map(box);
  for (let i = 0; i < boxes.length; i++) {
    for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i]!, b = boxes[j]!;
      const overlap = a.x0 < b.x1 - 0.5 && b.x0 < a.x1 - 0.5 && a.y0 < b.y1 - 0.5 && b.y0 < a.y1 - 0.5;
      assert.ok(!overlap, `překryv ${nodes[i].indiId} × ${nodes[j].indiId}`);
    }
  }
}

test('without alignment one generation has more heights (that is why it exists)', () => {
  assert.ok([...rows(layout(false).nodes).values()].some((heights) => heights.size > 1));
});

test('every generation lies in one row', () => {
  for (const [generation, heights] of rows(layout(true).nodes)) assert.equal(heights.size, 1, `generace ${generation}`);
});

test('older generations are higher than younger ones', () => {
  const top = new Map<number, number>();
  for (const n of layout(true).nodes as any[]) top.set(n.generation, box(n).y0);
  const order = [...top.keys()].sort((a, b) => a - b);
  for (let i = 1; i < order.length; i++) assert.ok(top.get(order[i - 1]!)! < top.get(order[i]!)!);
});

test('no two cards overlap', () => {
  assertNoOverlap(layout(true).nodes);
});

test('nobody gets lost in the layout', () => {
  assert.equal(layout(true).nodes.length, layout(false).nodes.length);
});

test('rows and no overlap also for other start persons and with families of partners', () => {
  for (const partners of [false, true]) {
    for (const start of ['n1', 'n4', 's3', 'n9']) {
      const nodes = layout(true, start, partners).nodes;
      for (const [generation, heights] of rows(nodes)) assert.equal(heights.size, 1, `${start}/${partners}: ${generation}`);
      assertNoOverlap(nodes);
    }
  }
});
