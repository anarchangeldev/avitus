// Mapa knih: roky matrik obce na společné ose. Jen výpočty; kreslí je stránka vyzkum/knihy.
import type { BookMapView } from '../generated/site-data';

type Years = { start: number; end: number };
export type Kind = 'read' | 'glanced' | 'unread' | 'missing';
export interface Segment { kind: Kind; copy: boolean; left: number; width: number; label: string }
export interface Village { place: string; maps: BookMapView[]; unread: number; glanced: number }

export const EVENT: Record<string, string> = { birth: 'Narození', marriage: 'Svatby', death: 'Úmrtí' };
export const KIND: Record<Kind, string> = { read: 'přečteno', glanced: 'jen zběžně', unread: 'čeká na přečtení', missing: 'knihu neznáme' };

export const span = ({ start, end }: Years): string => (start === end ? String(start) : `${start}–${end}`);
export const yearsOf = (ranges: Years[]): number => ranges.reduce((sum, { start, end }) => sum + end - start + 1, 0);

/** Osa přes všechny knihy, na celá padesátiletí. */
export function axisOf(maps: BookMapView[]): Years {
  const books = maps.flatMap((map) => map.books.map((book) => book.years));
  if (!books.length) return { start: 1800, end: 1900 };
  return { start: Math.floor(Math.min(...books.map((one) => one.start)) / 50) * 50, end: Math.ceil((Math.max(...books.map((one) => one.end)) + 1) / 50) * 50 };
}

export const ticks = ({ start, end }: Years): number[] => Array.from({ length: (end - start) / 50 + 1 }, (_, i) => start + i * 50);
/** Kde na ose rok začíná, v procentech. */
export const at = (year: number, axis: Years): number => ((year - axis.start) / (axis.end - axis.start)) * 100;

export function segments(map: BookMapView, axis: Years): Segment[] {
  const parts: [Kind, Years[]][] = [['missing', map.no_book], ['unread', map.unread], ['glanced', map.glanced], ['read', map.read]];
  const place = (kind: Kind, years: Years, copy: boolean): Segment => ({
    kind, copy, left: at(years.start, axis), width: at(years.end + 1, axis) - at(years.start, axis), label: `${span(years)} ${KIND[kind]}${copy ? ', jen z druhopisu' : ''}`,
  });
  return parts.flatMap(([kind, ranges]) => ranges.flatMap((years) => (kind === 'missing' ? [place(kind, years, false)]
    : split(years, map.duplicate_only).map(([part, copy]) => place(kind, part, copy)))));
}

/** Roky rozdělené na ty z původní knihy a ty, které zná jen druhopis. */
function split(years: Years, copies: Years[]): [Years, boolean][] {
  const found: [Years, boolean][] = [];
  let from = years.start;
  for (const copy of [...copies].sort((a, b) => a.start - b.start)) {
    const start = Math.max(copy.start, from), end = Math.min(copy.end, years.end);
    if (start > end) continue;
    if (start > from) found.push([{ start: from, end: start - 1 }, false]);
    found.push([{ start, end }, true]);
    from = end + 1;
  }
  return from <= years.end ? [...found, [{ start: from, end: years.end }, false]] : found;
}

export function villages(maps: BookMapView[]): Village[] {
  const found = new Map<string, BookMapView[]>();
  for (const map of maps) found.set(map.place, [...(found.get(map.place) ?? []), map]);
  return [...found].map(([place, own]) => ({
    place, maps: own, unread: yearsOf(own.flatMap((map) => map.unread)), glanced: yearsOf(own.flatMap((map) => map.glanced)),
  }));
}
