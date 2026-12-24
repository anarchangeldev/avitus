// Zastavení Cesty časem pro všechny zemřelé (při sestavení). Stránka má v sobě jen výchozí cestu, zbytek si prohlížeč
// stáhne ze souboru v /_astro/, až když ho potřebuje (jiná větev, vlastní předci diváka).
import { createHash } from 'node:crypto';

import { site } from './data.ts';
import { stopOf } from './journey.ts';
import { mapBase, mapper, outline, widened } from './journey-map.ts';
import type { JourneyFile } from './journey-view.ts';
import type { ReliefFile } from './relief.ts';

const records = new Map((site.research?.records ?? []).map((record) => [record.id, record]));

const base = Object.values(import.meta.glob<ReliefFile>('../relief/base.json', { import: 'default', eager: true }))[0]!;
const toMap = mapper(base);

export const stops = new Map(
  site.persons.filter((page) => !page.living).map((page) => [page.id, stopOf(page, records, site.media, toMap)]),
);
export const map = mapBase(toMap);
export const land = outline(base, widened(map.frame, [...stops.values()].flatMap(({ places: { born, died } }) => [born, died].filter((place) => place !== null))));
export const lines = site.lines.map(({ id, label, color }) => ({ id, label, color }));

export const journeyJson = JSON.stringify({
  stops: [...stops.values()], slots: site.ancestors, known: site.persons.map((page) => page.id),
} satisfies JourneyFile);
export const journeyHash = createHash('sha256').update(journeyJson).digest('hex').slice(0, 12);
export const journeyUrl = `/_astro/cesta-${journeyHash}.json`;
