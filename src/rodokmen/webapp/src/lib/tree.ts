// Logika stromu (data stromu → stav zobrazení → graf pro knihovnu topola). Čisté funkce bez DOM.
//
// Kandidáti na rodiče: pro (dítě, pohlaví rodiče) platí zvolený kandidát (`choice`), jinak právě jeden preferovaný,
// jinak jediný kandidát vůbec. `choice` obsahuje jen odchylky od výchozí volby: { 'os-0010:M': 'os-0265', … }.
import type { Certainty, Tree, TreeRelation } from '../generated/site-data';

export interface TreeNode {
  id: string;
  name: string;
  sex: 'M' | 'F' | 'U';
  living: boolean;
  years: string;
  born?: number;
  died?: number;
  bornPlace?: string;
  diedPlace?: string;
  relation: TreeRelation;
  certainty: Certainty;
}

export interface TreeData {
  persons: TreeNode[];
  parents: { child: string; parent: string; certainty: Certainty; preferred: boolean }[];
  couples: { partners: string[]; children: string[] }[];
  lines: { root: string; label: string }[];
  start: { person: string; line: string | null };
}

export const MODES = ['potomci', 'hodiny', 'pribuzni'] as const;
const CARDS = ['jmeno', 'roky', 'mista'] as const;
const COLORS = ['vztah', 'overeni'] as const;
const ORIENTS = ['dolu', 'doprava'] as const;
/** Všichni příbuzní: generace v řádcích (align.ts) / jak to skládá topola. */
const LAYOUTS = ['radky', 'puvodni'] as const;
const SEXES = ['M', 'F'] as const;
type ParentSex = (typeof SEXES)[number];

export interface TreeState {
  mode: (typeof MODES)[number];
  line: string | null;
  id: string;
  up: number;
  down: number;
  partners: boolean;
  card: (typeof CARDS)[number];
  colors: (typeof COLORS)[number];
  orient: (typeof ORIENTS)[number];
  layout: (typeof LAYOUTS)[number];
  choice: Record<string, string>;
}

type Parent = TreeData['parents'][number];
export type Candidates = Partial<Record<ParentSex, Parent[]>>;
export type Chosen = Partial<Record<ParentSex, string>>;

/** Narození a úmrtí z hotového řetězce let („1920–1995“, „* 1855“, „† 1743“). */
function yearsOf(text: string, living: boolean): { born?: number; died?: number } {
  const [head = '', tail] = text.split('–');
  const year = (part: string) => Number(/\d{4}/.exec(part)?.[0]) || undefined;
  const bornless = /^(†|žil)/.test(head.trim());
  const born = bornless ? undefined : year(head);
  const died = living ? undefined : head.trim().startsWith('†') ? year(head) : year(tail ?? '');
  return { ...(born && { born }), ...(died && { died }) };
}

/** Data webu → data stromu; `start` je osoba, od které strom začíná, když ji strom zná, jinak jeho kořen. */
export function treeData(tree: Tree, lines: TreeData['lines'], start: string | null): TreeData {
  const known = new Set(tree.persons.map((person) => person.id));
  const parentsOf = new Map<string, Set<string>>();
  for (const { child, parent } of tree.parents) (parentsOf.get(child) ?? parentsOf.set(child, new Set()).get(child)!).add(parent);
  return {
    persons: tree.persons.map((person) => ({
      id: person.id, name: person.name, sex: person.sex, living: person.living, years: person.years,
      relation: person.relation, certainty: person.certainty,
      bornPlace: person.birth_place, diedPlace: person.death_place, ...yearsOf(person.years, person.living),
    })),
    parents: tree.parents.map(({ child, parent, certainty, preferred }) => ({ child, parent, certainty, preferred })),
    couples: tree.couples.map(({ partners }) => ({
      partners,
      children: [...parentsOf].filter(([, parents]) => partners.every((id) => parents.has(id))).map(([child]) => child),
    })),
    lines: lines.filter((line) => known.has(line.root)),
    start: { person: start !== null && known.has(start) ? start : tree.root, line: null },
  };
}

const MAPS = new WeakMap<TreeData, Map<string, TreeNode>>();
export function personMap(data: TreeData): Map<string, TreeNode> {
  let map = MAPS.get(data);
  if (!map) MAPS.set(data, (map = new Map(data.persons.map((person) => [person.id, person]))));
  return map;
}

/**
 * Skupiny kandidátů: dítě → { M: [vazby], F: [vazby] } (všechny vazby z dat). Hlavní rodič neznámého pohlaví (žijící
 * v „přehledu“) dostane místo, které zbývá: nejdřív otce, pak matku – stejně jako `SiteContext.parents`.
 */
function groups(data: TreeData): Map<string, Candidates> {
  const all = new Map<string, Candidates>();
  const unknown: Parent[] = [];
  const add = (link: Parent, sex: ParentSex) => {
    const group = all.get(link.child) ?? {};
    (group[sex] ??= []).push(link);
    all.set(link.child, group);
  };
  for (const link of data.parents) {
    const sex = personMap(data).get(link.parent)?.sex;
    if (sex === 'M' || sex === 'F') add(link, sex);
    else unknown.push(link);
  }
  // podle ID, ať jsou dva žijící rodiče u všech sourozenců ve stejném pořadí, tedy jedna rodina
  for (const link of unknown.sort((a, b) => a.parent.localeCompare(b.parent))) {
    const free = SEXES.find((sex) => !all.get(link.child)?.[sex]?.some((other) => other.preferred));
    add(link, (link.preferred && free) || 'M');
  }
  return all;
}

const placeOf = (group: Candidates | undefined, parent: string): ParentSex | undefined =>
  SEXES.find((sex) => group?.[sex]?.some((link) => link.parent === parent));

/** Výchozí rodič pro skupinu vazeb: právě jeden preferovaný, jinak jediný; jinak nikdo. */
function defaultParent(links: Parent[] = []): string | undefined {
  const preferred = links.filter((link) => link.preferred);
  if (preferred.length === 1) return preferred[0]!.parent;
  if (preferred.length === 0 && links.length === 1) return links[0]!.parent;
  return undefined;
}

/** Děti, které mají u některého pohlaví rodiče aspoň dva kandidáty. */
export function candidates(data: TreeData): Map<string, Candidates> {
  return new Map([...groups(data)].filter(([, group]) => SEXES.some((sex) => (group[sex]?.length ?? 0) >= 2)));
}

/** Vybraní rodiče: dítě → { M?: id, F?: id } (nejvýš jeden na pohlaví). */
export function chosenParents(data: TreeData, choice: Record<string, string> = {}): Map<string, Chosen> {
  const all = new Map<string, Chosen>();
  for (const [child, group] of groups(data)) {
    const chosen: Chosen = {};
    for (const sex of SEXES) {
      const picked = choice[`${child}:${sex}`];
      const parent = group[sex]?.some((link) => link.parent === picked) ? picked : defaultParent(group[sex]);
      if (parent) chosen[sex] = parent;
    }
    if (chosen.M || chosen.F) all.set(child, chosen);
  }
  return all;
}

const areCouple = (data: TreeData, a: string, b: string) =>
  data.couples.some((couple) => couple.partners.includes(a) && couple.partners.includes(b));

/** Přepne kandidáta na rodiče; kandidátní pár se přepíná spolu a výchozí volba se ze stavu odstraní. */
export function switchCandidate(
  data: TreeData, choice: Record<string, string>, child: string, parent: string,
): Record<string, string> {
  const group = groups(data).get(child);
  const sex = placeOf(group, parent);
  if (!group || !sex) return { ...choice };
  const other = sex === 'M' ? 'F' : 'M';
  const before = chosenParents(data, choice).get(child) ?? {};
  const next = { ...choice };
  const set = (of: ParentSex, id: string | undefined) => {
    if (id === undefined || id === defaultParent(group[of])) delete next[`${child}:${of}`];
    else next[`${child}:${of}`] = id;
  };
  set(sex, parent);
  const others = group[other] ?? [];
  const partner = others.find((link) => areCouple(data, parent, link.parent))?.parent;
  if (partner) set(other, partner);
  else if (before[other] && before[sex] && areCouple(data, before[sex], before[other])) set(other, defaultParent(others));
  return next;
}

/** Je zobrazena aspoň jedna nehlavní volba? */
export function isAlternative(data: TreeData, choice: Record<string, string> = {}): boolean {
  const main = chosenParents(data);
  return [...chosenParents(data, choice)].some(([child, chosen]) =>
    SEXES.some((sex) => chosen[sex] !== main.get(child)?.[sex]));
}

/** Nejistí: rodič nad vybranou spornou vazbou a všichni jeho vybraní předci. */
export function uncertainPersons(data: TreeData, chosen: Map<string, Chosen>): Set<string> {
  const disputed = new Set(data.parents.filter((link) => link.certainty === 'disputed')
    .map((link) => `${link.child}>${link.parent}`));
  const all = new Set<string>();
  const up = (id: string | undefined) => {
    if (!id || all.has(id)) return;
    all.add(id);
    SEXES.forEach((sex) => up(chosen.get(id)?.[sex]));
  };
  for (const [child, parents] of chosen) {
    for (const sex of SEXES) if (parents[sex] && disputed.has(`${child}>${parents[sex]}`)) up(parents[sex]);
  }
  return all;
}

interface Family { id: string; husb?: string; wife?: string; children: string[] }
export interface Individual {
  id: string;
  firstName: string;
  lastName: string;
  sex?: 'M' | 'F';
  famc?: string;
  fams?: string[];
  birth?: { date: { year: number } };
  death?: { date: { year: number } };
}

/** Data pro topolu z vybraných rodičů; bez rodin partnerů, když `state.partners` neplatí. */
export function topolaGraph(data: TreeData, state: TreeState): { indis: Individual[]; fams: Family[] } {
  const chosen = chosenParents(data, state.choice);
  const included = new Set(data.persons.filter((p) => state.partners || p.relation !== 'partner_family').map((p) => p.id));
  const families = new Map<string, Family>();
  const key = (husb?: string, wife?: string) => `f-${husb ?? 'x'}-${wife ?? 'x'}`;
  const family = (husb?: string, wife?: string) => {
    const id = key(husb, wife);
    let found = families.get(id);
    if (!found) families.set(id, (found = { id, ...(husb && { husb }), ...(wife && { wife }), children: [] }));
    return found;
  };
  const order = new Map<string, number>();
  data.couples.forEach((couple) => couple.children.forEach((child, i) => order.set(child, i)));
  const childOf = new Map<string, string>();
  const children = [...chosen].filter(([child]) => included.has(child))
    .sort(([a], [b]) => (order.get(a) ?? 1e9) - (order.get(b) ?? 1e9) || a.localeCompare(b));
  for (const [child, parents] of children) {
    const father = parents.M && included.has(parents.M) ? parents.M : undefined;
    const mother = parents.F && included.has(parents.F) ? parents.F : undefined;
    if (!father && !mother) continue;
    const found = family(father, mother);
    found.children.push(child);
    childOf.set(child, found.id);
  }
  for (const couple of data.couples) {
    const [a, b] = couple.partners.filter((id) => included.has(id));
    if (!a) continue;
    const [husb, wife] = personMap(data).get(a)?.sex === 'F' ? [b, a] : [a, b];
    if (!families.has(key(husb, wife)) && !families.has(key(wife, husb))) family(husb, wife);
  }
  const partnerIn = new Map<string, string[]>();
  for (const found of families.values()) {
    for (const id of [found.husb, found.wife]) {
      if (id) (partnerIn.get(id) ?? partnerIn.set(id, []).get(id)!).push(found.id);
    }
  }
  const indis = data.persons.filter((person) => included.has(person.id)).map((person) => {
    const space = person.name.lastIndexOf(' ');
    const individual: Individual = {
      id: person.id,
      firstName: space > 0 ? person.name.slice(0, space) : person.name,
      lastName: space > 0 ? person.name.slice(space + 1) : '',
    };
    if (person.sex !== 'U') individual.sex = person.sex;
    if (childOf.has(person.id)) individual.famc = childOf.get(person.id)!;
    if (partnerIn.has(person.id)) individual.fams = partnerIn.get(person.id)!;
    if (person.born) individual.birth = { date: { year: person.born } };
    if (!person.living && person.died) individual.death = { date: { year: person.died } };
    return individual;
  });
  return { indis, fams: [...families.values()] };
}

// --- stav zobrazení a adresa ------------------------------------------------------

export function defaultState(data: TreeData): TreeState {
  return {
    mode: data.start.line ? 'potomci' : 'hodiny',
    line: data.start.line ?? data.lines[0]?.root ?? null,
    id: data.start.person,
    up: Infinity, down: Infinity, partners: false, card: 'roky', colors: 'vztah', orient: 'dolu', layout: 'radky',
    choice: {},
  };
}

const depthFromUrl = (text: string | null) =>
  (text === 'oo' ? Infinity : /^[1-9]\d?$/.test(text ?? '') ? Number(text) : undefined);
const validDepth = (n: unknown) =>
  (n === Infinity || (Number.isInteger(n) && (n as number) >= 1 && (n as number) <= 99) ? (n as number) : undefined);
const oneOf = <T extends string>(allowed: readonly T[], value: unknown, fallback: T): T =>
  (allowed.includes(value as T) ? (value as T) : fallback);

type Loose = { [Key in keyof TreeState]?: unknown };

/** Ověří a doplní stav: neplatné hodnoty nahradí výchozí. */
function valid(data: TreeData, state: Loose): TreeState {
  const base = defaultState(data);
  const all = groups(data);
  const choice: Record<string, string> = {};
  for (const [key, parent] of Object.entries((state.choice ?? {}) as Record<string, string>)) {
    const [child = '', sex] = key.split(':');
    const links = all.get(child)?.[sex as ParentSex];
    if (links?.some((link) => link.parent === parent) && parent !== defaultParent(links)) choice[key] = parent;
  }
  return {
    mode: oneOf(MODES, state.mode, base.mode),
    line: data.lines.some((line) => line.root === state.line) ? (state.line as string) : base.line,
    id: personMap(data).has(state.id as string) ? (state.id as string) : base.id,
    up: validDepth(state.up) ?? base.up,
    down: validDepth(state.down) ?? base.down,
    partners: typeof state.partners === 'boolean' ? state.partners : base.partners,
    card: oneOf(CARDS, state.card, base.card),
    colors: oneOf(COLORS, state.colors, base.colors),
    orient: oneOf(ORIENTS, state.orient, base.orient),
    layout: oneOf(LAYOUTS, state.layout, base.layout),
    choice,
  };
}

/** Stav z adresy; bez parametrů z uloženého nastavení, jinak výchozí. */
export function stateFromParams(params: URLSearchParams, data: TreeData, stored?: Loose): TreeState {
  if ([...params.keys()].length === 0) return valid(data, stored ?? {});
  const choice: Record<string, string> = {};
  const all = groups(data);
  for (const pair of (params.get('kand') ?? '').split(',').filter(Boolean)) {
    const [child = '', parent = ''] = pair.split(':');
    const sex = placeOf(all.get(child), parent);
    if (sex) choice[`${child}:${sex}`] = parent;
  }
  return valid(data, {
    mode: params.get('rezim') ?? (params.has('id') ? 'hodiny' : undefined),
    line: params.get('rod'),
    id: params.get('id'),
    up: depthFromUrl(params.get('hp')),
    down: depthFromUrl(params.get('hd')),
    partners: params.get('partneri') === '1' ? true : undefined,
    card: params.get('karta'),
    colors: params.get('barvy'),
    orient: params.get('orient'),
    layout: params.get('rozlozeni'),
    choice,
  });
}

const URL_NAMES = [['mode', 'rezim'], ['line', 'rod'], ['id', 'id'], ['up', 'hp'], ['down', 'hd'],
  ['partners', 'partneri'], ['card', 'karta'], ['colors', 'barvy'], ['orient', 'orient'], ['layout', 'rozlozeni']] as const;

/** Adresa ze stavu: jen hodnoty odlišné od výchozích. */
export function stateToParams(state: TreeState, data: TreeData): URLSearchParams {
  const base = defaultState(data);
  const params = new URLSearchParams();
  for (const [key, name] of URL_NAMES) {
    const value = state[key];
    if (value === base[key] || value === null) continue;
    params.set(name, value === Infinity ? 'oo' : typeof value === 'boolean' ? (value ? '1' : '0') : String(value));
  }
  const choice = Object.entries(state.choice).sort().map(([key, parent]) => `${key.split(':')[0]}:${parent}`);
  if (choice.length) params.set('kand', choice.join(','));
  return params;
}

/** Kolik možností rodičů má dítě: nejvíc kandidátů na jedno pohlaví. */
export function optionCount(group: Partial<Record<ParentSex, unknown[]>> = {}): number {
  return Math.max(0, ...SEXES.map((sex) => group[sex]?.length ?? 0));
}

/** „2 možnosti“, „5 možností“. */
export const optionText = (n: number) => `${n} ${n >= 2 && n <= 4 ? 'možnosti' : 'možností'}`;

/** Kam na obrazovce posadit výchozí osobu (px od začátku ve směru generací), aby nejstarší generaci neuřízl okraj.
 *  `wanted` = kde by stála jinak, `ahead` = kolik px stromu je před jejím středem. Nevejde-li se to, zůstane `wanted`. */
export function startPosition(wanted: number, ahead: number, size: number): number {
  const needed = ahead + 16;
  return needed > wanted && needed <= size - 60 ? needed : wanted;
}
