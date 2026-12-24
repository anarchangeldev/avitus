import type { Certainty } from '../generated/site-data';

export const href = {
  person: (id: string) => `/osoba/${id}/`,
  family: (id: string) => `/rodina/${id}/`,
  line: (id: string) => `/rod/${id}/`,
  record: (id: string) => `/zapis/${id}/`,
  article: (id: string) => `/pribehy/#${id}`,
  journey: (id: string) => `/cesta/?k=${id}`,
  confidential: (id: string) => `/duverne/osoba/${id}/`,
};

const ENTITIES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

export const escapeHtml = (text: string): string => text.replace(/[&<>"']/g, (char) => ENTITIES[char] ?? char);

/** Pro hledání bez diakritiky a velikosti písmen. */
export const fold = (text: string): string => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

const CERTAINTY: Record<Certainty, { label: string; cls: string }> = {
  documented: { label: 'doloženo', cls: 'doc' },
  probable: { label: 'pravděpodobné', cls: 'prob' },
  family: { label: 'z rodiny', cls: 'fam' },
  foreign_tree: { label: 'z cizího stromu', cls: 'mh' },
  disputed: { label: 'sporné', cls: 'prob' },
  disproved: { label: 'vyvrácené', cls: 'unk' },
};

export const certaintyLabel = (certainty: Certainty): string => CERTAINTY[certainty].label;

/** Přípona tříd `st-…`, `stav-…` a `tecka-…` z global.css. */
export const certaintyClass = (certainty: Certainty): string => CERTAINTY[certainty].cls;
