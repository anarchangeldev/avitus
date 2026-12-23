// Stránka Lidé: stav v adrese a seznam (hledání, filtry, řazení).
import type { Certainty } from '../generated/site-data';
import { fold } from './format.ts';

export const VIEWS = ['strom', 'reka', 'vejir', 'seznam'] as const;
export type View = (typeof VIEWS)[number];

export interface PersonRow {
  id: string;
  name: string;
  years: string;
  line: string | null;
  certainty: Certainty;
}

export interface PeopleFilter {
  query: string;
  line: string;
  certainty: string;
  ancestorsOnly: boolean;
}

export function filterPeople<Row extends PersonRow>(rows: Row[], filter: PeopleFilter, ancestors: ReadonlySet<string>): Row[] {
  const query = fold(filter.query.trim());
  return rows.filter((row) => (!query || fold(row.name).includes(query))
    && (!filter.line || row.line === filter.line)
    && (!filter.certainty || row.certainty === filter.certainty)
    && (!filter.ancestorsOnly || ancestors.has(row.id)));
}

/** Rok narození; kdo ho nemá, patří na konec. */
export function birthYear(years: string): number {
  return /^(†|žil)/.test(years) ? Infinity : Number(/\d{4}/.exec(years)?.[0] ?? Infinity);
}

/** „Anna Nováková, rozená Malá“ se řadí pod příjmení, pak podle celého jména; „(?)“ místo příjmení až na konec. */
const sortName = (name: string) => {
  const surname = name.split(',')[0]!.trim().split(' ').at(-1)!.replace(/[^\p{L}]/gu, '');
  return { surname, name };
};

export function sortPeople<Row extends PersonRow>(rows: Row[], by: 'name' | 'year'): Row[] {
  const byName = (a: Row, b: Row) => {
    const [first, second] = [sortName(a.name), sortName(b.name)];
    return Number(!first.surname) - Number(!second.surname)
      || first.surname.localeCompare(second.surname, 'cs') || first.name.localeCompare(second.name, 'cs');
  };
  return [...rows].sort((a, b) => {
    const [first, second] = [birthYear(a.years), birthYear(b.years)];
    return by === 'year' && first !== second ? (first < second ? -1 : 1) : byName(a, b);
  });
}

export function stateFromUrl(
  params: URLSearchParams, known: ReadonlySet<string>, fallback: string,
): { view: View; id: string } {
  const view = params.get('zobrazeni') as View;
  const id = params.get('id') ?? '';
  return { view: VIEWS.includes(view) ? view : 'strom', id: known.has(id) ? id : fallback };
}

export const urlFor = (view: View, id: string | null) =>
  `/lide/?${new URLSearchParams({ zobrazeni: view, ...(id && { id }) })}`;
