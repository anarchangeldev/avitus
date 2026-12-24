// Položky databáze jako HTML. Texty z dat jen escapované; Html pole složil a zkontroloval už Python.
import type { Certainty, MentionView, PersonLink } from '../generated/site-data';
import { type BrowseData, browseUrl, type Entry, snippet, sourceUrl } from './browse.ts';
import { unlinked } from './card.ts';
import { certaintyClass, certaintyLabel, escapeHtml as esc, href } from './format.ts';
import { LEAD_KIND, LEAD_STATE, plural, REASONING_KIND, REASONING_STATE, RECORD_KIND, SEARCH_RESULT, SOURCE_KIND, STATE_CLASS } from './labels.ts';

const link = ({ id, name, years }: PersonLink) =>
  (id === null ? esc(name) : `<a href="${esc(href.person(id))}">${esc(name)}</a>`) + (years ? ` <span class="muted">${esc(years)}</span>` : '');
const chip = (certainty: Certainty) => `<span class="chip st-${certaintyClass(certainty)}">${esc(certaintyLabel(certainty))}</span>`;
const thought = (id: string | null) => (id ? ` <a href="/vyzkum/uvahy/#${esc(id)}">Celá úvaha</a>` : '');
const small = (parts: string[]) => { const said = parts.filter(Boolean).join(' · '); return said && `<p class="small muted">${said}</p>`; };

/** Kdo je člověk ze zápisu podle nás a proč; i koho jsme zvažovali. */
export function whoHtml(mention: MentionView): string {
  const { person, certainty, reason, reasoning, considered } = mention;
  const known = person
    ? `<p class="who-is-it">→ <strong>${link(person)}</strong> ${certainty ? chip(certainty) : ''}</p>${reason || reasoning ? `<p class="why">${reason}${thought(reasoning)}</p>` : ''}`
    : considered.some((one) => one.state === 'proposed') ? '' : '<p class="small muted">Do rodokmenu zatím nezařazený člověk.</p>';
  return known + considered.map((one) =>
    `<p class="who-is-it">${one.state === 'rejected' ? 'Není to' : 'Možná'} ${link(one.person)}</p><p class="why">${one.reason}${thought(one.reasoning)}</p>`).join('');
}

/** Co o něm zápis říká. */
export const saidHtml = ({ about, note }: MentionView): string =>
  `${about ? `<p>${esc(about)}</p>` : ''}${note ? `<p class="small muted">${note}</p>` : ''}`;

export interface Context {
  records: Map<string, BrowseData['records'][number]>;
  sources: Map<string, BrowseData['sources'][number]>;
  lines: Map<string, BrowseData['lines'][number]>;
  /** Kolik osob příjmení v zápisech má; podle toho se ukáže, že se vrací. */
  surnames: Map<string, number>;
  seen: Map<string, number>; // zápisů u osoby
  inSource: Map<string, number>;
}

const count = (keys: Iterable<string | null>) => {
  const found = new Map<string, number>();
  for (const key of keys) if (key) found.set(key, (found.get(key) ?? 0) + 1);
  return found;
};

export const contextOf = (data: BrowseData): Context => ({
  records: new Map(data.records.map((one) => [one.id, one])), sources: new Map(data.sources.map((one) => [one.id, one])),
  lines: new Map(data.lines.map((one) => [one.id, one])), surnames: count(data.mentions.map((one) => one.surname)),
  seen: count(data.mentions.map((one) => one.person?.id ?? null)), inSource: count(data.records.map((one) => one.source)),
});

const RECORDS: [string, string, string] = ['zápis', 'zápisy', 'zápisů'];
const about = (persons: PersonLink[]) => (persons.length ? `<p class="small">Týká se: ${persons.slice(0, 8).map((one) => link({ ...one, years: '' })).join(', ')}${persons.length > 8 ? ` a ${persons.length - 8} dalších` : ''}</p>` : '');
const label = (text: string, cls = '') => `<span class="db-kind ${cls}">${esc(text)}</span>`;

export function itemHtml(entry: Entry, context: Context, query: string): string {
  const { head, title, body } = partsOf(entry, context);
  const found = query.trim() ? snippet(entry, query) : null;
  const why = found && entry.type !== 'mention' ? `<p class="db-hit">${esc(found.before)}<mark>${esc(found.hit)}</mark>${esc(found.after)}</p>` : '';
  return `<li class="db-item" data-type="${entry.type}"><p class="db-head">${head}</p><h3><a href="${esc(entry.url)}">${title}</a></h3>${why}${body}</li>`;
}

function partsOf(entry: Entry, { records, sources, lines, surnames, seen, inSource }: Context): { head: string; title: string; body: string } {
  switch (entry.type) {
    case 'person': {
      const { id, name, years, living, certainty, line } = entry.item;
      const own = line ? lines.get(line) : undefined;
      const times = seen.get(id) ?? 0;
      return {
        head: label('člověk') + (living ? '' : esc(years)), title: esc(name),
        body: living ? '<p class="small muted">U žijících uvádíme jen jméno a příbuzenství.</p>' : small([
          own ? `<span class="dot" style="background:${esc(own.color)}"></span> rod ${esc(own.label)}` : '', esc(certaintyLabel(certainty)),
          times ? `<a href="${esc(browseUrl({ person: id }))}">${plural(times, ['zmínka', 'zmínky', 'zmínek'])} v zápisech</a>` : 'v zápisech zatím není',
        ]),
      };
    }
    case 'record': {
      const { id, kind, date, title, source, where, thumb, original, czech, persons, url } = entry.item;
      const from = sources.get(source);
      const text = original || czech ? `<details><summary>Přepis a překlad</summary>
        ${original ? `<h4>Přepis originálu</h4><p class="tr-orig">${esc(original)}</p>` : ''}${czech ? `<h4>Překlad</h4><p class="tr-cs">${esc(czech)}</p>` : ''}</details>` : '';
      return {
        head: label(RECORD_KIND[kind]) + esc(date), title: esc(title),
        body: (thumb ? `<a class="db-thumb" href="${esc(href.record(id))}" tabindex="-1" aria-hidden="true"><img src="${esc(thumb)}" alt="" loading="lazy" /></a>` : '')
          + small([from ? `<a href="${esc(sourceUrl(from.id))}">${esc(from.title)}</a>` : '', esc(where), url ? `<a href="${esc(url)}" target="_blank" rel="noopener">snímek v archivu</a>` : ''])
          + about(persons) + text,
      };
    }
    case 'mention': {
      const { name, role, date, place, record, surname, surname_name } = entry.item;
      const times = surname ? surnames.get(surname) ?? 0 : 0;
      return {
        head: label(role) + esc([date, place].filter(Boolean).join(' · ')), title: esc(name),
        body: saidHtml(entry.item) + (entry.item.person || entry.item.considered.length ? whoHtml(entry.item) : '')
          + small([esc(records.get(record)?.title ?? ''), times > 1 ? `<a href="${esc(browseUrl({ tab: 'zminky', surname: surname! }))}">${esc(surname_name)}: ${times}× v zápisech</a>` : '']),
      };
    }
    case 'search': {
      const { goal, result, finding, sources: where, persons } = entry.item;
      const names = where.flatMap((id) => { const one = sources.get(id); return one ? [`<a href="${esc(sourceUrl(id))}">${esc(one.title)}</a>`] : []; });
      return {
        head: label('hledání') + (result ? `<span class="vz-stitek ${STATE_CLASS[result]}">${SEARCH_RESULT[result]}</span>` : ''), title: unlinked(goal) || '(bez cíle)',
        body: finding + (names.length ? `<p class="small">Kde: ${names.join(', ')}</p>` : '') + about(persons),
      };
    }
    case 'lead': {
      const { kind, state, title, text, persons } = entry.item;
      return { head: label(LEAD_KIND[kind]) + `<span class="vz-stitek ${STATE_CLASS[state]}">${LEAD_STATE[state]}</span>`, title: unlinked(title), body: `<div class="db-long">${text}</div>${about(persons)}` };
    }
    case 'reasoning': {
      const { kind, state, text, persons } = entry.item;
      const who = persons[0]?.name;
      return {
        head: label('úvaha') + (state === 'valid' ? '' : `<span class="vz-stitek">${REASONING_STATE[state]}</span>`),
        title: esc(`${REASONING_KIND[kind][0]!.toUpperCase()}${REASONING_KIND[kind].slice(1)}${who ? `: ${who}` : ''}`), body: `<div class="db-long">${text}</div>${about(persons)}`,
      };
    }
    case 'source': {
      const { id, kind, title, years, archive, coverage, places } = entry.item;
      const held = inSource.get(id) ?? 0;
      return {
        head: label(SOURCE_KIND[kind]) + esc(years), title: esc(title),
        body: small([esc(archive), held ? plural(held, RECORDS) : 'zatím bez zápisu']) + small([esc(places.slice(0, 6).join(', ')) + (places.length > 6 ? ` a ${places.length - 6} dalších` : '')])
          + (coverage.length ? `<p class="small">Prošli jsme: ${esc(coverage.join('; '))}</p>` : ''),
      };
    }
  }
}
