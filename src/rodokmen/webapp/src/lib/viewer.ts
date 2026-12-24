// Kdo se dívá a jeho osobní soubor (rozhraní se službou, plán 6, bod 2). Bez služby je všechno `null` a stránka
// funguje dál; nic se neukládá, takže změna propojení platí hned na další stránce.
import type { Slot } from '../generated/site-data';

export interface Viewer {
  name: string;
  salutation: string | null;
  level: 'prehled' | 'vse';
  admin: boolean;
  /** Smí do důvěrné části; starší služba to neposílá. */
  confidential?: boolean;
  /** Služba umí uložit příspěvek k žijící osobě jako důvěrný. */
  contribute_about?: boolean;
  pending: number;
  previous_visit: string | null;
  has_person: boolean;
  person: string | null;
  claim: string | null;
}

export interface Personal {
  format: 1;
  release: string;
  relations: Record<string, string>;
  ancestors: Slot[];
  questions: string[];
}

export interface RelationElement {
  dataset: { relation?: string };
  textContent: string | null;
  hidden: boolean | string;
}

type Json = Record<string, unknown>;

const isObject = (value: unknown): value is Json => typeof value === 'object' && value !== null && !Array.isArray(value);
const isTextOrNull = (value: unknown) => value === null || typeof value === 'string';

function isViewer(value: unknown): value is Viewer {
  return isObject(value) && typeof value.name === 'string' && (value.level === 'prehled' || value.level === 'vse')
    && typeof value.admin === 'boolean' && typeof value.pending === 'number' && typeof value.has_person === 'boolean'
    && [value.salutation, value.previous_visit, value.person, value.claim].every(isTextOrNull);
}

function isPersonal(value: unknown): value is Personal {
  return isObject(value) && value.format === 1 && typeof value.release === 'string' && isObject(value.relations)
    && Array.isArray(value.ancestors) && Array.isArray(value.questions);
}

/** Části jedné stránky sdílejí běžící dotaz; po odpovědi se zapomene. */
function reader<T>(path: string, accepts: (value: unknown) => value is T): () => Promise<T | null> {
  let running: Promise<T | null> | null = null;
  async function read(): Promise<T | null> {
    try {
      const response = await fetch(path);
      if (response.status !== 200) return null;
      const body: unknown = await response.json();
      return accepts(body) ? body : null;
    } catch {
      return null;
    }
  }
  return () => (running ??= read().finally(() => { running = null; }));
}

export const getViewer: () => Promise<Viewer | null> = reader('/api/ja', isViewer);
export const getPersonal: () => Promise<Personal | null> = reader('/api/ja/osobni', isPersonal);

/** Do `<span data-relation="os-…" hidden>` doplní vztah a odkryje ho, jen když ho zná. */
export function fillRelations(
  elements: Iterable<RelationElement>, personal: Personal | null, self: string | null,
): void {
  for (const element of elements) {
    const id = element.dataset.relation;
    if (!id) continue;
    const known = personal && Object.hasOwn(personal.relations, id) ? personal.relations[id] : null;
    const text = id === self ? 'To jsi ty' : known;
    if (typeof text !== 'string' || !text) continue;
    element.textContent = text;
    element.hidden = false;
  }
}

/** Odkazy „Důvěrné“ odkryje jen tomu, koho tam server pustí. Vedou u všech žijících stejně. */
export function showConfidential(links: Iterable<{ hidden: boolean | string }>, viewer: Viewer | null): void {
  if (viewer?.level !== 'vse' || viewer.confidential !== true) return;
  for (const link of links) link.hidden = false;
}

/** Starší služba by údaj, ke komu příspěvek patří, zahodila a uložila ho jako obyčejný. */
export const mayContributeAbout = (viewer: Viewer | null): boolean =>
  viewer?.level === 'vse' && viewer.contribute_about === true;

/** Počet čekajících pro odkaz Správa; `null` = divák není správce. */
export const adminPending = (viewer: Viewer | null): number | null => (viewer?.admin ? viewer.pending : null);
