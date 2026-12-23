// Česká slova k hodnotám z dat (karta a Výzkum).
import type { LeadKind, LeadState, ReasoningKind, ReasoningState, RecordKind, SearchResult, SourceKind } from '../generated/site-data';

export const RECORD_KIND: Record<RecordKind, string> = {
  birth: 'narození', marriage: 'sňatek', banns: 'ohlášky', death: 'úmrtí', index: 'rejstřík', census: 'sčítání',
  casualty_list: 'seznam ztrát', land_record: 'pozemková kniha', family_tree_person: 'rodinný strom',
  family_tree_family: 'rodinný strom', family_story: 'vyprávění', document: 'dokument', photo: 'fotografie',
  gravestone: 'náhrobek', obituary: 'parte', newspaper: 'noviny', marriage_contract: 'svatební smlouva',
  orphan_record: 'sirotčí zápis', domicile_certificate: 'domovský list', other: 'jiný pramen',
};
export const SOURCE_KIND: Record<SourceKind, string> = {
  parish_register: 'matriky', parish_register_duplicate: 'opisy matrik', index: 'rejstříky', census: 'sčítání lidu',
  land_record: 'pozemkové knihy', family_tree: 'rodinné stromy', family_story: 'vyprávění rodiny',
  document: 'rodinné dokumenty', photo: 'fotografie', newspaper: 'noviny', casualty_list: 'seznamy ztrát',
  gravestone: 'náhrobky', web: 'weby', archival_fond: 'archivní fondy', book: 'knihy', orphan_book: 'sirotčí knihy',
  military_record: 'vojenské záznamy', police_registration: 'policejní přihlášky', domicile_record: 'domovské záznamy',
  conscription: 'konskripce', other: 'ostatní',
};
export const LEAD_KIND: Record<LeadKind, string> = {
  clue: 'vodítko', hypothesis: 'hypotéza', research_question: 'otázka', possible_match: 'možná táž osoba',
};
export const LEAD_STATE: Record<LeadState, string> = {
  new: 'nová', in_progress: 'prověřuje se', confirmed: 'potvrzená', rejected: 'zamítnutá', parked: 'odložená',
};
export const SEARCH_RESULT: Record<SearchResult, string> = {
  found: 'nalezeno', not_found: 'nenalezeno', partial: 'nalezeno jen něco', unavailable: 'není dostupné',
};
export const REASONING_KIND: Record<ReasoningKind, string> = {
  conclusion: 'závěr', identification: 'ztotožnění', dead_end: 'slepá ulička', decision: 'rozhodnutí',
  observation: 'postřeh',
};
export const REASONING_STATE: Record<ReasoningState, string> = {
  valid: 'platí', superseded: 'nahrazená novější', withdrawn: 'vyvrácená',
};

/** Třídy štítků z global.css. */
export const STATE_CLASS: Record<LeadState | SearchResult, string> = {
  new: 'vz-nova', in_progress: 'vz-proveruje_se', confirmed: 'vz-potvrzena', rejected: 'vz-zamitnuta', parked: '',
  found: 'vz-nalezeno', not_found: 'vz-neni_s_dokladem', partial: 'vz-rozpracovano', unavailable: 'vz-nedostupne',
};

/** „2026-03-01“ → „1. 3. 2026“. */
export const czechDate = (iso: string): string => iso.split('-').reverse().map(Number).join('. ');

/** „1 zápis“, „3 zápisy“, „5 zápisů“. */
export const plural = (count: number, [one, few, many]: [string, string, string]): string =>
  `${count} ${count === 1 ? one : count >= 2 && count <= 4 ? few : many}`;
