// Řeka rodu: všichni lidé stromu na jedné časové ose. Výška = rok narození, vodorovně jsou příbuzní co nejblíž sobě.
// Počítá se jednou při sestavení webu (astro.config.mjs), takže je řeka pro všechny stejná a telefon nic nepočítá.
import type { Tree } from '../generated/site-data';

/** Kolik let na výšku zabere jeden člověk; kdo je k jinému blíž, stojí vedle něj, ne pod ním. */
export const ROW_YEARS = 10;
const GENERATION = 29;
const TODAY = 2025;
const BUCKET = 2;
/** Kolik přehození se zkusí; na skutečném stromě je to asi pět vteřin sestavení. */
const TRIES = 3000;
/** Půl šířky čáry mezi lidmi. */
const LINE = 0.1;

export interface RiverPoint { id: string; x: number; y: number; stream: number }
/** Rod po otcích; `head` je nejstarší známý. `label` a `color` jen když je zná web nebo je z čeho je vzít. */
export interface RiverStream { head: string; label: string | null; color: string | null; size: number }
export interface River { points: RiverPoint[]; streams: RiverStream[] }
export interface RiverLine { root: string; label: string; color: string }

/** Rody do výběru nad řekou, největší první; dva proudy téhož jména jsou jeden rod. Rod menší než `least` jen s vlastní barvou. */
export function linesOf(streams: RiverStream[], colors: string[], least: number): { label: string; color: string; size: number }[] {
  const lines = new Map<string, { label: string; color: string; size: number }>();
  streams.forEach(({ label, size, color }, index) => {
    if (label === null || (color === null && size < least)) return;
    const line = lines.get(label);
    if (line) line.size += size; else lines.set(label, { label, color: colors[index]!, size });
  });
  return [...lines.values()].sort((a, b) => b.size - a.size);
}

interface Node {
  id: string; name: string; sex: 'M' | 'F' | 'U'; living: boolean;
  born: number | null; year: number; x: number;
  up: Node[]; down: Node[]; mates: Node[];
}

export function riverLayout(tree: Tree, lines: RiverLine[], tries = TRIES): River {
  const nodes = graph(tree);
  const all = [...nodes.values()];
  estimateYears(all);
  const parts = bestArrangement(all, nodes.get(tree.root)!, tries);
  parts.forEach(settle);
  const placed = pack(parts);
  const { streams, of } = findStreams(all, lines);
  const left = Math.min(...placed.map((node) => node.x));
  return {
    points: all.map((node) => ({
      id: node.id, x: round(node.x - left), y: Math.round(node.year), stream: of.get(node)!,
    })),
    streams,
  };
}

const round = (value: number) => Math.round(value * 1000) / 1000;
const byYear = (a: Node, b: Node) => a.year - b.year || a.id.localeCompare(b.id);

/** Rok narození z hotového řetězce let; samotné úmrtí ani žijící ho nemá. */
const birthOf = (years: string): number | null => (/^(†|žil)/.test(years) ? null : Number(/\d{4}/.exec(years)?.[0]) || null);

function graph(tree: Tree): Map<string, Node> {
  const nodes = new Map<string, Node>(tree.persons.map(({ id, name, sex, living, years }) => [id, {
    id, name, sex, living, born: living ? null : birthOf(years), year: NaN, x: 0, up: [], down: [], mates: [],
  }]));
  const pair = (a: Node, b: Node) => {
    if (!a.mates.includes(b)) { a.mates.push(b); b.mates.push(a); }
  };
  for (const { parent, child, preferred } of tree.parents) {
    if (!preferred) continue;
    nodes.get(child)!.up.push(nodes.get(parent)!);
    nodes.get(parent)!.down.push(nodes.get(child)!);
  }
  for (const { partners } of tree.couples) pair(nodes.get(partners[0]!)!, nodes.get(partners[1]!)!);
  for (const { up } of nodes.values()) {
    up.sort((a, b) => Number(a.sex === 'F') - Number(b.sex === 'F') || a.id.localeCompare(b.id));
    if (up.length === 2) pair(up[0]!, up[1]!);
  }
  return nodes;
}

/**
 * Kdo nemá rok narození, dostane ho podle příbuzných (generace = 29 let). U žijících se rok nikdy nečte: jejich výška
 * říká jen generaci.
 */
function estimateYears(all: Node[]): void {
  const unknown = all.filter((node) => node.born === null);
  for (const node of all) node.year = node.born ?? NaN;
  for (let round = 0; round < 400; round++) {
    for (const node of unknown) {
      let sum = 0, weight = 0;
      const pull = (relatives: Node[], shift: number, w: number) => relatives.forEach(({ year }) => {
        if (Number.isNaN(year)) return;
        sum += (year + shift) * w;
        weight += w;
      });
      pull(node.up, GENERATION, 0.5);
      pull(node.mates, 0, 0.5);
      pull(node.down, -GENERATION, 1 / node.down.length);
      if (weight) node.year = sum / weight;
    }
  }
  const known = all.filter((node) => node.born !== null).map((node) => node.born!);
  const middle = known.length ? known.reduce((a, b) => a + b) / known.length : TODAY;
  for (const node of unknown) {
    if (Number.isNaN(node.year)) node.year = node.living ? TODAY - GENERATION : middle;
    node.year = Math.min(TODAY, node.year);
  }
}

// --- rozmístění ---------------------------------------------------------------------------------------------------
// Rodina se skládá od středu ven: rodiče nad dítě, sourozenci a další manželství na vnější stranu. Každý kus si drží
// obrys (nejlevější a nejpravější místo v každém období), takže se kusy dají přirazit těsně a čáry se nekříží.

type Side = -1 | 0 | 1;

class Shape {
  readonly places: [Node, number][] = [];
  private readonly left = new Map<number, number>();
  private readonly right = new Map<number, number>();

  /** Obsadí období od–do v šířce kolem `x0` → `x1`. */
  cover(from: number, to: number, x0: number, x1: number, half: number): void {
    if (from > to) return this.cover(to, from, x1, x0, half);
    const first = Math.round(from / BUCKET), last = Math.round(to / BUCKET);
    for (let i = first; i <= last; i++) {
      const x = x0 + (x1 - x0) * ((i - first) / Math.max(1, last - first));
      this.widen(i, x - half, x + half);
    }
  }

  private widen(i: number, left: number, right: number): void {
    this.left.set(i, Math.min(this.left.get(i) ?? Infinity, left));
    this.right.set(i, Math.max(this.right.get(i) ?? -Infinity, right));
  }

  add(node: Node, x: number): void {
    this.places.push([node, x]);
    this.cover(node.year - ROW_YEARS / 2, node.year + ROW_YEARS / 2, x, x, 0.5);
  }

  merge(other: Shape, dx: number): void {
    for (const [node, x] of other.places) this.places.push([node, x + dx]);
    for (const [i, left] of other.left) this.widen(i, left + dx, other.right.get(i)! + dx);
  }

  /** O kolik posunout `other`, aby na dané straně těsně sousedil; bez společného období `null`. */
  beside(other: Shape, side: Side): number | null {
    let shift: number | null = null;
    for (const [i, left] of other.left) {
      if (!this.left.has(i)) continue;
      const needed = side < 0 ? this.left.get(i)! - other.right.get(i)! : this.right.get(i)! - left;
      shift = shift === null ? needed : side < 0 ? Math.min(shift, needed) : Math.max(shift, needed);
    }
    return shift;
  }

  placeOf(node: Node): number { return this.places.find(([other]) => other === node)![1]; }
}

/** Odchylky od obvyklého pořadí: jak moc patří člověk na kraj mezi sourozenci a jestli roste na druhou stranu. */
interface Taste { bias: Map<Node, number>; flipped: Set<Node> }

/** Zkouší přehazovat sourozence a strany a nechá si, co příbuzné sblíží a čáry rozplete. */
function bestArrangement(all: Node[], root: Node, tries: number): Node[][] {
  const taste: Taste = { bias: new Map(), flipped: new Set() };
  const random = seeded(167);
  const pick = () => all[Math.floor(random() * all.length)]!;
  arrange(all, root, taste);
  let best = tangle(all);
  for (let i = 0; i < tries; i++) {
    const node = pick(), bias = taste.bias.get(node) ?? 1, flip = random() < 0.4;
    const toggle = () => { if (!taste.flipped.delete(node)) taste.flipped.add(node); };
    if (flip) toggle(); else taste.bias.set(node, bias * 10 ** (random() * 3 - 1.5));
    arrange(all, root, taste);
    const price = tangle(all);
    if (price <= best) best = price;
    else if (flip) toggle();
    else taste.bias.set(node, bias);
  }
  return arrange(all, root, taste);
}

/** Náhoda, která je při každém sestavení stejná. */
function seeded(state: number): () => number {
  return () => {
    state = (Math.imul(state, 1103515245) + 12345) >>> 0;
    return (state >>> 8) / 2 ** 24;
  };
}

/** Jak zamotané rozmístění je: vzdálenosti příbuzných, křížení čar a celková šířka. */
function tangle(all: Node[]): number {
  let price = 0;
  const lines: { from: Node[]; x: number; year: number; child: Node }[] = [];
  for (const node of all) {
    for (const mate of node.mates) price += 3 * Math.abs(node.x - mate.x);
    if (!node.up.length) continue;
    const x = middle(node.up);
    price += Math.abs(x - node.x);
    lines.push({ from: node.up, x, year: Math.max(...node.up.map((parent) => parent.year)) + 1, child: node });
  }
  type P = readonly [number, number];
  const turn = (a: P, b: P, c: P) => Math.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]));
  lines.forEach((one, i) => {
    const a: P = [one.x, one.year], b: P = [one.child.x, one.child.year];
    for (let j = i + 1; j < lines.length; j++) {
      const other = lines[j]!;
      if (one.from[0] === other.from[0] || one.from.includes(other.child) || other.from.includes(one.child)) continue;
      const c: P = [other.x, other.year], d: P = [other.child.x, other.child.year];
      if (turn(a, b, c) * turn(a, b, d) < 0 && turn(c, d, a) * turn(c, d, b) < 0) price += 3;
    }
  });
  const xs = all.map((node) => node.x);
  return price + 2 * (Math.max(...xs) - Math.min(...xs));
}

/** Souvislé části stromu, od té s výchozí osobou; v každé mají všichni předběžné místo. */
function arrange(all: Node[], root: Node, { bias, flipped }: Taste): Node[][] {
  const turned = (node: Node, side: Side): Side => (flipped.has(node) ? -side as Side : side);
  const used = new Set<Node>();
  const free = (nodes: Node[]) => nodes.filter((node) => !used.has(node));
  const beside = (base: Shape, other: Shape, side: Side, least: number) => {
    const shift = base.beside(other, side) ?? (Number.isFinite(least) ? least : 0);
    return side < 0 ? Math.min(shift, least) : Math.max(shift, least);
  };

  /** Kolik lidí by s ním přišlo; sourozenci s velkou rodinou partnera patří na kraj, jinak by ležela přes ostatní. */
  function weight(node: Node, from: Node[]): number {
    const found = new Set([node]);
    for (const one of found) {
      for (const next of [...(one === node ? [] : one.up), ...one.down, ...one.mates]) {
        if (!used.has(next) && !from.includes(next)) found.add(next);
      }
    }
    return found.size;
  }
  function outwards(nodes: Node[], from: Node[]): Node[] {
    const weights = new Map(nodes.map((node) => [node, weight(node, from) * (bias.get(node) ?? 1)]));
    return [...nodes].sort((a, b) => weights.get(a)! - weights.get(b)! || byYear(a, b));
  }

  function start(node: Node): Shape {
    used.add(node);
    const shape = new Shape();
    shape.add(node, 0);
    return shape;
  }
  /** Člověk se vším, co na něm visí směrem ven; `below` = přišlo se k němu od rodičů. */
  function person(node: Node, side: Side, below: boolean): Shape {
    const shape = start(node);
    if (!below) parents(shape, node, side);
    families(shape, node, turned(node, side || 1));
    return shape;
  }
  function families(shape: Shape, node: Node, side: Side): void {
    for (const mate of free(node.mates).sort(byYear)) {
      if (used.has(mate)) continue;
      const other = person(mate, side, false);
      const x = beside(shape, other, side, side);
      shape.merge(other, x);
      children(shape, free(node.down).filter((child) => mate.down.includes(child)), x / 2, node.year, side);
    }
    children(shape, free(node.down), 0, node.year, side);
  }
  function children(shape: Shape, list: Node[], center: number, year: number, side: Side): void {
    const row = new Shape();
    const placed: Node[] = [];
    for (const child of outwards(list, [])) {
      if (used.has(child)) continue;
      const other = person(child, side, true);
      row.merge(other, placed.length ? beside(row, other, side, side * -Infinity) : 0);
      placed.push(child);
    }
    if (!placed.length) return;
    const xs = placed.map((child) => row.placeOf(child));
    const x = beside(shape, row, side, center - (Math.min(...xs) + Math.max(...xs)) / 2);
    placed.forEach((child, i) => row.cover(year + 3, child.year, center - x, xs[i]!, LINE));
    shape.merge(row, x);
  }
  function parents(shape: Shape, node: Node, side: Side): void {
    const up = free(node.up);
    if (!up.length) return;
    up.forEach((parent) => used.add(parent));
    const siblings = free([...new Set(up.flatMap((parent) => parent.down))])
      .filter((other) => other !== node && other.up.every((parent) => node.up.includes(parent)));
    siblings.forEach((sibling) => used.add(sibling));

    const above = new Shape();
    if (up.length === 2) {
      const [father, mother] = [person(up[0]!, -1, false), person(up[1]!, 1, false)];
      const gap = beside(father, mother, 1, 1);
      above.merge(father, -gap / 2);
      above.merge(mother, gap / 2);
    } else above.merge(person(up[0]!, side || -1, false), 0);
    const x = side ? beside(shape, above, side, 0) : 0;
    const from = Math.max(...up.map((parent) => parent.year)) + 3;
    shape.merge(above, x);
    shape.cover(from, node.year, x, 0, LINE);
    for (const sibling of outwards(siblings, up)) {
      const out = turned(sibling, side || (sibling.year <= node.year ? -1 : 1));
      const other = person(sibling, out, true);
      const place = beside(shape, other, out, out);
      other.cover(from, sibling.year, x - place, 0, LINE);
      shape.merge(other, place);
    }
  }

  const ties = (node: Node) => node.up.length + node.down.length + node.mates.length;
  const parts: Node[][] = [];
  for (const node of [root, ...[...all].sort((a, b) => ties(b) - ties(a) || byYear(a, b))]) {
    if (used.has(node)) continue;
    const shape = person(node, 0, false);
    for (const [one, x] of shape.places) one.x = x;
    parts.push(shape.places.map(([one]) => one));
  }
  return parts;
}

/**
 * Stáhne příbuzné k sobě: každý se blíží středu svých nejbližších, pořadí vedle sebe a rozestupy zůstanou. Dlouhé čáry
 * mají po cestě pomocné body, které svoje místo v pořadí drží taky, takže se čáry nezačnou křížit.
 */
function settle(part: Node[]): void {
  interface Bead { x: number; year: number; half: number; node?: Node }
  const beads = new Map<Node, Bead>(part.map((node) => [node, { x: node.x, year: node.year, half: 0.5, node }]));
  const all: Bead[] = [...beads.values()];
  const links: [Bead, Bead][] = [];
  for (const node of part) {
    if (!node.up.length) continue;
    const child = beads.get(node)!;
    const x = middle(node.up), year = Math.max(...node.up.map((parent) => parent.year));
    const count = Math.floor((node.year - year) / ROW_YEARS) - 1;
    let previous = beads.get(node.up[0]!)!;
    for (let i = 1; i <= count; i++) {
      const t = i / (count + 1);
      const bead: Bead = { x: x + (node.x - x) * t, year: year + (node.year - year) * t, half: 0.02 };
      all.push(bead);
      if (i > 1) links.push([previous, bead]);
      previous = bead;
    }
    if (count > 0) links.push([previous, child]);
  }
  const order = all.sort((a, b) => a.x - b.x || a.year - b.year);
  const near = new Map<Bead, Bead[]>();
  for (const [a, b] of links) for (const [one, other] of [[a, b], [b, a]] as const) near.set(one, [...(near.get(one) ?? []), other]);
  const pairs = order.flatMap((a, i) => order.slice(i + 1)
    .filter((b) => Math.abs(a.year - b.year) < ((a.node ? 1 : 0.1) + (b.node ? 1 : 0.1)) * (ROW_YEARS + 1) / 2)
    .map((b) => ({ a, b, gap: a.half + b.half })));
  for (let round = 0; round < 600; round++) {
    const wanted = order.map((bead) => {
      let sum = 0, weight = 0;
      const pull = (x: number, w: number) => { sum += x * w; weight += w; };
      const { node } = bead;
      for (const other of near.get(bead) ?? []) pull(other.x, node ? 0.5 : 2);
      if (node) {
        for (const mate of node.mates) if (beads.has(mate)) pull(mate.x + (Math.sign(node.x - mate.x) || 1), 3);
        for (const child of node.down) pull(child.x + (child.up.length === 2 ? node.x - middle(child.up) : 0), 1);
        if (node.up.length) pull(middle(node.up), 2);
      }
      if (node) pull(0, 0.05); // celé trochu ke středu, ať řeka není zbytečně široká
      return weight ? sum / weight : bead.x;
    });
    order.forEach((bead, i) => { bead.x += (wanted[i]! - bead.x) * 0.3; });
    for (let pass = 0; pass < 10; pass++) {
      for (let i = 0; i < pairs.length; i++) {
        const { a, b, gap } = pairs[pass % 2 ? pairs.length - 1 - i : i]!;
        const missing = gap - (b.x - a.x);
        if (missing > 0) { a.x -= missing / 2; b.x += missing / 2; }
      }
    }
    for (const { node, x } of order) if (node) node.x = x;
  }
  for (const { a, b, gap } of pairs) b.x = Math.max(b.x, a.x + gap); // odleva; `pairs` jdou podle pořadí, stačí jednou
  for (const { node, x } of order) if (node) node.x = x;
}

const middle = (nodes: Node[]) => nodes.reduce((sum, node) => sum + node.x, 0) / nodes.length;

/** Samostatné části vedle sebe, každá na tu stranu, kde řeka vyjde užší. */
function pack(parts: Node[][]): Node[] {
  const shapeOf = (part: Node[]) => {
    const shape = new Shape();
    for (const node of part) shape.add(node, node.x);
    for (const node of part) for (const child of node.down) shape.cover(node.year, child.year, node.x, child.x, LINE);
    return shape;
  };
  const river = shapeOf(parts[0]!);
  for (const part of parts.slice(1)) {
    const shape = shapeOf(part);
    const xs = (of: Shape) => of.places.map(([, x]) => x);
    const width = (side: Side) => {
      const dx = (river.beside(shape, side) ?? 0) + side;
      const all = [...xs(river), ...xs(shape).map((x) => x + dx)];
      return { dx, width: Math.max(...all) - Math.min(...all) };
    };
    const [left, right] = [width(-1), width(1)];
    river.merge(shape, left.width < right.width ? left.dx : right.dx);
  }
  for (const [node, x] of river.places) node.x = x;
  return river.places.map(([node]) => node);
}

// --- proudy (rody) ------------------------------------------------------------------------------------------------

/** Příjmení ze jména („Anna Nováková, rozená Malá“ → Nováková); bez písmen (?) a u nejmenovaného nic. */
function surname({ name }: Node): string | null {
  const words = name.split(',')[0]!.trim().split(' ');
  const last = words.at(-1)!;
  return words.length < 2 || !/^\p{Lu}\p{L}+$/u.test(last) ? null : last;
}

function mostCommon(names: string[]): string | null {
  const counts = new Map<string, number>();
  for (const name of names) counts.set(name, (counts.get(name) ?? 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
}

function findStreams(all: Node[], lines: RiverLine[]): { streams: RiverStream[]; of: Map<Node, number> } {
  const heads = new Map<Node, Node>();
  const headOf = (node: Node): Node => {
    const known = heads.get(node);
    if (known) return known;
    heads.set(node, node); // kdyby se data zacyklila
    // Žijící rodiče v „přehledu“ pohlaví nemají: proud jde přes prvního.
    const father = node.up.find((parent) => parent.sex === 'M') ?? node.up.find((parent) => parent.sex === 'U');
    const head = father ? headOf(father) : node;
    heads.set(node, head);
    return head;
  };
  const members = new Map<Node, Node[]>();
  for (const node of all) members.set(headOf(node), [...(members.get(headOf(node)) ?? []), node]);
  const ordered = [...members].sort((a, b) => b[1].length - a[1].length || a[0].id.localeCompare(b[0].id));
  const byId = new Map(all.map((node) => [node.id, node]));
  const lineOf = new Map(lines.flatMap((line) => {
    const root = byId.get(line.root);
    return root ? [[headOf(root), line] as const] : [];
  }));
  const of = new Map<Node, number>();
  const streams = ordered.map(([head, nodes], i) => {
    nodes.forEach((node) => of.set(node, i));
    const line = lineOf.get(head);
    const named = (sex: string) => nodes.filter((node) => node.sex === sex).map(surname).filter((name) => name !== null);
    return {
      head: head.id, label: line?.label ?? mostCommon(named('M')) ?? mostCommon(named('F')),
      color: line?.color ?? null, size: nodes.length,
    };
  });
  return { streams, of };
}
