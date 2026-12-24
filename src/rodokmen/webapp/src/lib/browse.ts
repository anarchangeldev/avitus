// Databáze (jen „vše“): data pro prohlížeč, položky, hledání a stav v adrese. Kreslí je browse-view.ts.
import type {
  LeadView, LinePage, MentionView, PersonPage, ReasoningView, RecordView, SearchView, SiteData, SourceView,
} from '../generated/site-data';
import { byDate } from './card.ts';
import { certaintyLabel, fold, href } from './format.ts';
import { LEAD_STATE, REASONING_KIND, RECORD_KIND, SEARCH_RESULT, SOURCE_KIND } from './labels.ts';

/** Den hledání tu není, řekne ho deník. */
export type BrowseSearch = Omit<SearchView, 'started'>;
export type BrowsePerson = Pick<PersonPage, 'id' | 'name' | 'years' | 'line' | 'certainty' | 'living'>;

export interface BrowseData {
  persons: BrowsePerson[];
  lines: Pick<LinePage, 'id' | 'label' | 'color'>[];
  records: (RecordView & { thumb: string | null })[];
  mentions: MentionView[];
  searches: BrowseSearch[]; // od nejnovějšího
  leads: LeadView[];
  reasonings: ReasoningView[];
  sources: SourceView[];
}

/** Adresa pramene; mimo format.ts, aby se skripty „přehledu“ o stránkách výzkumu nezmínily. */
export const sourceUrl = (id: string): string => `/vyzkum/pramen/${id}/`;

export const TABS = {
  vse: 'Všechno', lide: 'Lidé', zapisy: 'Zápisy', zminky: 'Osoby v zápisech', ztotozneni: 'Kdo je kdo',
  kmotri: 'Kmotři a svědci', hledani: 'Hledání', stopy: 'Stopy', uvahy: 'Úvahy', prameny: 'Prameny',
} as const;
export type Tab = keyof typeof TABS;

export const ABOUT: Record<Tab, string> = {
  vse: 'Hledá se ve jménech, místech, povoláních, přepisech, úvahách i pramenech najednou.',
  lide: 'Každý, kdo má v rodokmenu kartu.',
  zapisy: 'Přečtené zápisy s výřezem, přepisem a překladem.',
  zminky: 'Každý, koho zápisy jmenují, tak jak ho napsal písař – i ti, které zatím neumíme zařadit.',
  ztotozneni: 'Proč si myslíme, že člověk v zápisu je právě ten z rodokmenu, a koho jsme vyloučili.',
  kmotri: 'Kdo stál u křtů a svateb. Příjmení, které se vrací, bývá příbuzný nebo soused.',
  hledani: 'Kde jsme hledali a jak to dopadlo, i když se nic nenašlo.',
  stopy: 'Co ještě nevíme jistě a co s tím.',
  uvahy: 'Proč si co myslíme.',
  prameny: 'Matriky a další prameny, ze kterých rodokmen vychází.',
};

type Data =
  | { type: 'person'; item: BrowsePerson } | { type: 'record'; item: BrowseData['records'][number] }
  | { type: 'mention'; item: MentionView } | { type: 'search'; item: BrowseSearch }
  | { type: 'lead'; item: LeadView } | { type: 'reasoning'; item: ReasoningView } | { type: 'source'; item: SourceView };

export type Entry = Data & {
  tabs: Tab[];
  url: string;
  name: string; // k řazení
  date: string;
  filters: string[];
  persons: string[];
  source: string | null;
  surname: string | null;
  texts: string[]; // kde se hledá, tak jak se to čte
};

export interface State {
  tab: Tab;
  query: string;
  filter: string;
  from: number | null;
  to: number | null;
  sort: 'stare' | 'nove' | 'jmeno';
  person: string;
  surname: string;
}

const ENTITIES: Record<string, string> = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&#x27;': "'" };
export const textOf = (html: string): string =>
  html.replace(/<\/?(?:p|li|ul|br)\b[^>]*>/g, ' ').replace(/<[^>]+>/g, '').replace(/&(?:amp|lt|gt|quot|#39|#x27);/g, (one) => ENTITIES[one]!).replace(/\s+/g, ' ').trim();

export function browseData(site: SiteData): BrowseData {
  const research = site.research!;
  const thumbs = new Map(site.media.map((medium) => [medium.id, medium.thumb]));
  return {
    persons: site.persons.map(({ id, name, years, line, certainty, living }) => ({ id, name, years, line, certainty, living })),
    lines: site.lines.map(({ id, label, color }) => ({ id, label, color })),
    records: research.records.map((record) => ({ ...record, thumb: record.media.map((id) => thumbs.get(id)).find(Boolean) ?? null })),
    mentions: research.mentions,
    searches: [...research.searches].sort((a, b) => b.started.localeCompare(a.started)).map(({ started: _, ...search }) => search),
    leads: research.leads, reasonings: research.reasonings, sources: research.sources,
  };
}

/** Kotva osoby na stránce zápisu: kolikátá v něm je. */
export function mentionAnchors(mentions: MentionView[]): Map<MentionView, string> {
  const seen = new Map<string, number>();
  return new Map(mentions.map((mention) => {
    const order = (seen.get(mention.record) ?? 0) + 1;
    seen.set(mention.record, order);
    return [mention, `osoba-${order}`];
  }));
}

const ids = (persons: { id: string | null }[]) => persons.flatMap(({ id }) => (id ? [id] : []));

export function entries(data: BrowseData): Entry[] {
  const lines = new Map(data.lines.map((line) => [line.id, line.label]));
  const sources = new Map(data.sources.map((source) => [source.id, source]));
  const anchors = mentionAnchors(data.mentions);
  const inRecord = new Map<string, MentionView[]>();
  for (const mention of data.mentions) inRecord.set(mention.record, [...(inRecord.get(mention.record) ?? []), mention]);
  const none = { date: '', filters: [], persons: [], source: null, surname: null };
  return [
    ...data.persons.map((item): Entry => ({
      ...none, type: 'person', item, tabs: ['lide'], url: href.person(item.id), name: item.name, date: item.years,
      filters: item.line ? [lines.get(item.line) ?? ''] : [], persons: [item.id],
      texts: [item.name, item.years, item.line ? `rod ${lines.get(item.line) ?? ''}` : ''],
    })),
    ...data.records.map((item): Entry => {
      const people = inRecord.get(item.id) ?? [];
      const source = sources.get(item.source);
      return {
        ...none, type: 'record', item, tabs: ['zapisy'], url: href.record(item.id), name: item.title, date: item.date,
        filters: [RECORD_KIND[item.kind]], persons: ids(item.persons), source: item.source,
        texts: [item.title, item.date, RECORD_KIND[item.kind], source?.title ?? '', source?.archive ?? '', item.where, textOf(item.summary),
          ...new Set(people.flatMap((one) => [one.place, one.name, one.about])), item.original, item.czech],
      };
    }),
    ...data.mentions.map((item): Entry => {
      const known = item.person !== null, open = item.considered.length > 0;
      const state = item.certainty ? certaintyLabel(item.certainty) : 'zatím nezařazení';
      return {
        ...none, type: 'mention', item, url: `${href.record(item.record)}#${anchors.get(item)}`, name: item.name, date: item.date,
        tabs: ['zminky', ...(known || open ? ['ztotozneni' as const] : []), ...(item.sponsor ? ['kmotri' as const] : [])],
        filters: [item.role, state, ...(open ? ['zvažovaní a vyloučení'] : [])],
        persons: ids([...(item.person ? [item.person] : []), ...item.considered.map((one) => one.person)]), surname: item.surname,
        texts: [item.name, item.surname_name, item.role, item.date, item.place, item.about, textOf(item.note), item.person?.name ?? '',
          textOf(item.reason), ...item.considered.flatMap((one) => [one.person.name, textOf(one.reason)])],
      };
    }),
    ...data.searches.map((item): Entry => ({
      ...none, type: 'search', item, tabs: ['hledani'], url: `/vyzkum/denik/#${item.id}`, name: textOf(item.goal), persons: ids(item.persons),
      filters: item.result ? [SEARCH_RESULT[item.result]] : [],
      texts: [textOf(item.goal), textOf(item.finding), textOf(item.next_step), ...item.sources.map((id) => sources.get(id)?.title ?? '')],
    })),
    ...data.leads.map((item): Entry => ({
      ...none, type: 'lead', item, tabs: ['stopy'], url: `/vyzkum/stopy/#${item.id}`, name: textOf(item.title), persons: ids(item.persons),
      filters: [LEAD_STATE[item.state]], texts: [textOf(item.title), textOf(item.text), ...item.paths.map(textOf)],
    })),
    ...data.reasonings.map((item): Entry => ({
      ...none, type: 'reasoning', item, tabs: ['uvahy'], url: `/vyzkum/uvahy/#${item.id}`, name: textOf(item.text), persons: ids(item.persons),
      filters: [REASONING_KIND[item.kind]], texts: [textOf(item.text), ...item.persons.map((person) => person.name)],
    })),
    ...data.sources.map((item): Entry => ({
      ...none, type: 'source', item, tabs: ['prameny'], url: sourceUrl(item.id), name: item.title, date: item.years, source: item.id,
      filters: [SOURCE_KIND[item.kind]], texts: [item.title, item.archive, item.years, ...item.places, SOURCE_KIND[item.kind]],
    })),
  ];
}

/** Které filtry má karta: u kmotrů role, u „kdo je kdo“ jistota. */
export function filterOptions(found: Entry[], tab: Tab): [name: string, count: number][] {
  if (tab === 'vse') return [];
  const counts = new Map<string, number>();
  for (const entry of found) {
    const names = entry.type !== 'mention' ? entry.filters : tab === 'ztotozneni' ? entry.filters.slice(1) : entry.filters.slice(0, 1);
    for (const name of names) counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'cs'));
}

const words = (query: string) => fold(query).split(/\s+/).filter(Boolean);

/** Roky, které text říká: „1865–1908“ je celé období, „12. 5. 1811“ jeden rok. */
export function yearsIn(text: string): [number, number] | null {
  const years = (text.match(/(?<!\d)1\d{3}(?!\d)|(?<!\d)20\d{2}(?!\d)/g) ?? []).map(Number);
  return years.length ? [Math.min(...years), Math.max(...years)] : null;
}

export class Browser {
  private readonly folded = new Map<Entry, string>();

  readonly all: Entry[];

  constructor(all: Entry[]) {
    this.all = all;
  }

  private text(entry: Entry): string {
    let found = this.folded.get(entry);
    if (found === undefined) this.folded.set(entry, (found = fold(entry.texts.join('\n'))));
    return found;
  }

  /** Všechno, co odpovídá hledání, bez ohledu na kartu a její filtr: podle toho se počítají karty. */
  matching({ query, from, to, person, surname }: State): Entry[] {
    const wanted = words(query);
    return this.all.filter((entry) => {
      if (person && !entry.persons.includes(person)) return false;
      if (surname && entry.surname !== surname) return false;
      if (from !== null || to !== null) {
        const years = yearsIn(entry.date);
        if (!years || years[1] < (from ?? 0) || years[0] > (to ?? Infinity)) return false;
      }
      return wanted.every((word) => this.text(entry).includes(word));
    });
  }

  /** Položky karty v pořadí; nejdřív ty, které mají hledané slovo v nadpisu. */
  static shown(found: Entry[], { tab, filter, sort, query }: State): Entry[] {
    const wanted = words(query);
    const rank = new Map(found.map((entry) => [entry, wanted.length && wanted.every((word) => fold(entry.name).includes(word)) ? 0 : 1]));
    const time = (a: Entry, b: Entry) => {
      const [first, second] = [!a.date, !b.date];
      if (first || second) return Number(first) - Number(second); // bez data na konec
      return (sort === 'nove' ? -1 : 1) * byDate(a.date, b.date);
    };
    return found.filter((entry) => (tab === 'vse' || entry.tabs.includes(tab)) && (!filter || entry.filters.includes(filter)))
      .sort((a, b) => rank.get(a)! - rank.get(b)! || (sort === 'jmeno' ? surnameFirst(a).localeCompare(surnameFirst(b), 'cs') : time(a, b)));
  }
}

/** Lidé se řadí podle příjmení, ostatní podle nadpisu. */
function surnameFirst({ type, name }: Entry): string {
  if (type !== 'person' && type !== 'mention') return name;
  const parts = name.split(',')[0]!.trim().split(' ');
  return `${parts.at(-1)} ${name}`;
}

/** Kousek textu kolem prvního hledaného slova, které není v nadpisu: proč se položka našla. */
export function snippet(entry: Entry, query: string): { before: string; hit: string; after: string } | null {
  const title = fold(entry.name);
  for (const word of words(query)) {
    if (title.includes(word)) continue;
    for (const text of entry.texts.slice(1)) {
      const plain = fold(text);
      const at = plain.length === text.length ? plain.indexOf(word) : -1;
      if (at < 0) continue;
      const [start, end] = [Math.max(0, at - 60), Math.min(text.length, at + word.length + 90)];
      return { before: (start ? '…' : '') + text.slice(start, at), hit: text.slice(at, at + word.length), after: text.slice(at + word.length, end) + (end < text.length ? '…' : '') };
    }
  }
  return null;
}

const SORTS = ['stare', 'nove', 'jmeno'] as const;
const year = (text: string | null) => (text && /^\d{4}$/.test(text) ? Number(text) : null);

export function stateFrom(params: URLSearchParams): State {
  const tab = params.get('co') as Tab, sort = params.get('razeni') as State['sort'];
  return {
    tab: Object.hasOwn(TABS, tab) ? tab : 'vse', query: params.get('q') ?? '', filter: params.get('druh') ?? '', from: year(params.get('od')), to: year(params.get('do')),
    sort: SORTS.includes(sort) ? sort : 'stare', person: params.get('osoba') ?? '', surname: params.get('prijmeni') ?? '',
  };
}

export function browseUrl(state: Partial<State>): string {
  const { tab, query, filter, from, to, sort, person, surname } = state;
  const params = new URLSearchParams({
    ...(tab && tab !== 'vse' && { co: tab }), ...(query?.trim() && { q: query.trim() }), ...(filter && { druh: filter }), ...(from && { od: String(from) }),
    ...(to && { do: String(to) }), ...(sort && sort !== 'stare' && { razeni: sort }), ...(person && { osoba: person }), ...(surname && { prijmeni: surname }),
  });
  return `/vyzkum/databaze/${params.size ? `?${params}` : ''}`;
}
