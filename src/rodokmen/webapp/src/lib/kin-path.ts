// Kdo je s kým jak příbuzný: cesta mezi dvěma lidmi stromu a její slova. Slova pokrevních jsou stejná jako v
// `rodokmen/queries/kinship.py`; pro diváka samotného je má už hotová osobní soubor.
import type { Tree } from '../generated/site-data';

type Sex = 'M' | 'F' | 'U';
interface Kin { sex: Sex; up: string[]; down: string[]; mates: string[] }
export type KinGraph = Map<string, Kin>;

/** `word` říká, kým je `id` pro člověka před ním. */
export interface KinStep { id: string; word: string }
/** `word` je `null`, když nejsou pokrevní; `common` jsou jejich nejbližší společní předci. */
export interface KinPath { steps: KinStep[]; word: string | null; common: string[] }

/** Bez rodičů, kteří jsou jen další možností: ti nikoho nespojují. */
export function kinGraph(tree: Tree): KinGraph {
  const graph: KinGraph = new Map(tree.persons.map(({ id, sex }) => [id, { sex, up: [], down: [], mates: [] }]));
  const pair = (a: string, b: string) => {
    if (graph.get(a)!.mates.includes(b)) return;
    graph.get(a)!.mates.push(b);
    graph.get(b)!.mates.push(a);
  };
  for (const { child, parent, preferred } of tree.parents) {
    if (!preferred) continue;
    graph.get(child)!.up.push(parent);
    graph.get(parent)!.down.push(child);
  }
  for (const { partners } of tree.couples) pair(partners[0]!, partners[1]!);
  for (const { up } of graph.values()) {
    up.sort((a, b) => Number(graph.get(a)!.sex === 'F') - Number(graph.get(b)!.sex === 'F'));
    if (up.length === 2) pair(up[0]!, up[1]!);
  }
  return graph;
}

export function kinPath(graph: KinGraph, from: string, to: string): KinPath | null {
  if (!graph.has(from) || !graph.has(to)) return null;
  if (from === to) return { steps: [], word: null, common: [] };
  return blood(graph, from, to) ?? overPartners(graph, from, to);
}

/** Předci (i člověk sám) se vzdáleností a s tím, přes které dítě se k nim přišlo. */
function climb(graph: KinGraph, from: string): Map<string, { distance: number; child: string | null }> {
  const found = new Map([[from, { distance: 0, child: null as string | null }]]);
  for (const [id, { distance }] of found) { // mapa se při procházení prodlužuje, takže jde po generacích
    for (const parent of graph.get(id)!.up) {
      if (!found.has(parent)) found.set(parent, { distance: distance + 1, child: id });
    }
  }
  return found;
}

function blood(graph: KinGraph, from: string, to: string): KinPath | null {
  const [mine, theirs] = [climb(graph, from), climb(graph, to)];
  const distance = (id: string) => mine.get(id)!.distance + theirs.get(id)!.distance;
  const shared = [...mine.keys()].filter((id) => theirs.has(id)).sort((a, b) => distance(a) - distance(b));
  const top = shared[0];
  if (top === undefined) return null;
  const way = (known: typeof mine) => {
    const ids: string[] = [];
    for (let id = known.get(top)!.child; id !== null; id = known.get(id)!.child) ids.push(id);
    return ids; // od společného předka dolů
  };
  const up = mine.get(top)!.distance, down = theirs.get(top)!.distance;
  const ids = [...way(mine).reverse(), top, ...way(theirs)];
  const steps = ids.slice(1).map((id, i) => ({ id, word: kinWord(i < up ? 1 : 0, i < up ? 0 : 1, graph.get(id)!.sex) }));
  const common = shared.filter((id) => mine.get(id)!.distance === up && theirs.get(id)!.distance === down);
  const half = up === 1 && down === 1 && common.length === 1 && [from, to].every((id) => graph.get(id)!.up.length === 2);
  const word = kinWord(up, down, graph.get(to)!.sex);
  return { steps, word: half ? halfWord(word) : word, common: up && down ? common : [] };
}

const halfWord = (word: string) => `poloviční ${word}`;

/** Nejkratší cesta i přes partnery; krok k partnerovi je o kousek delší, ať má přednost příbuzenství. */
function overPartners(graph: KinGraph, from: string, to: string): KinPath | null {
  const best = new Map<string, { cost: number; step: KinStep; previous: string | null }>(
    [[from, { cost: 0, step: { id: from, word: '' }, previous: null }]]);
  const open = new Set([from]);
  while (open.size) {
    const id = [...open].reduce((a, b) => (best.get(b)!.cost < best.get(a)!.cost ? b : a));
    open.delete(id);
    if (id === to) break;
    const { up, down, mates } = graph.get(id)!;
    const offer = (next: string, price: number, word: string) => {
      const cost = best.get(id)!.cost + price;
      if (cost >= (best.get(next)?.cost ?? Infinity)) return;
      best.set(next, { cost, step: { id: next, word }, previous: id });
      open.add(next);
    };
    for (const next of up) offer(next, 1, kinWord(1, 0, graph.get(next)!.sex));
    for (const next of down) offer(next, 1, kinWord(0, 1, graph.get(next)!.sex));
    for (const next of mates) offer(next, 1.1, graph.get(next)!.sex === 'F' ? 'partnerka' : 'partner');
  }
  if (!best.has(to)) return null;
  const steps: KinStep[] = [];
  for (let id = to; id !== from; id = best.get(id)!.previous!) steps.unshift(best.get(id)!.step);
  return { steps, word: null, common: [] };
}

/** Kým je pokrevní příbuzný: `up` generací nahoru ke společnému předkovi a `down` od něj dolů. */
export function kinWord(up: number, down: number, sex: Sex): string {
  const pick = (man: string, woman: string, unknown: string) => ({ M: man, F: woman, U: unknown })[sex];
  const pra = Math.max(up, down) - 2;
  const near = pra <= 4 && sex !== 'U'; // dál se říká generace
  if (up === 1 && down === 0) return pick('otec', 'matka', 'rodič');
  if (up === 0 && down === 1) return pick('syn', 'dcera', 'dítě');
  if (up === 1 && down === 1) return pick('bratr', 'sestra', 'sourozenec');
  if (up === 2 && down === 2) return pick('bratranec', 'sestřenice', 'příbuzný');
  if (down === 0) return near ? 'pra'.repeat(pra) + pick('dědeček', 'babička', '') : `${pick('předek', 'předkyně', 'předek')} v ${up}. generaci`;
  if (up === 0) return near ? 'pra'.repeat(pra) + pick('vnuk', 'vnučka', '') : `${pick('potomek', 'potomkyně', 'potomek')} v ${down}. generaci`;
  if (down === 1 && near) return 'pra'.repeat(pra) + pick('strýc', 'teta', '');
  if (up === 1 && near) return 'pra'.repeat(pra) + pick('synovec', 'neteř', '');
  return pick('vzdálený příbuzný', 'vzdálená příbuzná', 'vzdálený příbuzný');
}

/** Všichni předci a všichni potomci člověka. */
export function bloodline(graph: KinGraph, id: string): { ancestors: Set<string>; descendants: Set<string> } {
  const walk = (way: 'up' | 'down') => {
    const found = new Set(graph.get(id)?.[way]);
    for (const one of found) graph.get(one)![way].forEach((next) => found.add(next));
    found.delete(id);
    return found;
  };
  return { ancestors: walk('up'), descendants: walk('down') };
}
