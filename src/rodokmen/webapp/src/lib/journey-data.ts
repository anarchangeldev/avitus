// Zastavení Cesty časem pro všechny zemřelé (při sestavení). Stránka má v sobě jen výchozí cestu, zbytek si prohlížeč
// stáhne ze souboru v /_astro/, až když ho potřebuje (jiná větev, vlastní předci diváka).
import { createHash } from 'node:crypto';

import { site } from './data.ts';
import { stopOf } from './journey.ts';
import type { JourneyFile } from './journey-view.ts';

const records = new Map((site.research?.records ?? []).map((record) => [record.id, record]));

export const stops = new Map(
  site.persons.filter((page) => !page.living).map((page) => [page.id, stopOf(page, records, site.media)]),
);
export const lines = site.lines.map(({ id, label, color }) => ({ id, label, color }));

export const journeyJson = JSON.stringify({
  stops: [...stops.values()], slots: site.ancestors, known: site.persons.map((page) => page.id),
} satisfies JourneyFile);
export const journeyHash = createHash('sha256').update(journeyJson).digest('hex').slice(0, 12);
export const journeyUrl = `/_astro/cesta-${journeyHash}.json`;
