// Život jednoho člověka na mapě: místa, na která vede odkaz z jeho karty. Jen mrtví; o žijících data nic nemají.
import type { FactRow, PersonPage } from '../generated/site-data';

export interface LifeEvent { label: string; date: string }
export interface LifeSpot {
  place: string;
  at: [lat: number, lon: number];
  exact: boolean; // přímo dům nebo hrob, jinak střed obce
  guess: boolean; // dnešní dům téhož čísla
  events: LifeEvent[];
}
export interface Life { name: string; years: string; line: string | null; spots: LifeSpot[] }

export const GUESS = 'Odhad podle dnešního čísla domu. Tehdy mohlo patřit jinému domu.';

export const lifeUrl = (id: string, spot?: number): string => `/mapa/?k=${id}${spot === undefined ? '' : `&misto=${spot + 1}`}`;

const key = ({ spot, place }: FactRow) => spot && `${spot.lat},${spot.lon},${spot.exact},${spot.exact ? place : spot.name}`;

/** Místa v pořadí faktů; co se stalo na jednom místě, je pohromadě. */
export function lifeSpots(facts: FactRow[], middle: (lat: number, lon: number) => [number, number] = (lat, lon) => [lat, lon]): LifeSpot[] {
  const found = new Map<string, LifeSpot>();
  for (const fact of facts) {
    const { spot } = fact;
    if (!spot) continue;
    const one = found.get(key(fact)!) ?? { place: spot.exact ? fact.place : spot.name, at: spot.exact ? [spot.lat, spot.lon] : middle(spot.lat, spot.lon), exact: spot.exact, guess: spot.guess, events: [] };
    one.events.push({ label: fact.label, date: fact.date });
    found.set(key(fact)!, one);
  }
  return [...found.values()];
}

/** Kolikáté místo života fakt je. */
export function spotOf(facts: FactRow[], fact: FactRow): number | undefined {
  const keys = [...new Set(facts.filter((one) => one.spot).map(key))];
  return fact.spot ? keys.indexOf(key(fact)) : undefined;
}

export function livesOf(persons: PersonPage[], middle: (lat: number, lon: number) => [number, number]): Record<string, Life> {
  return Object.fromEntries(persons.filter((person) => !person.living).flatMap((person) => {
    const spots = lifeSpots(person.facts, middle);
    return spots.length ? [[person.id, { name: person.name, years: person.years, line: person.line, spots }]] : [];
  }));
}

/** Kdo má být na mapě podle adresy, a které jeho místo. */
export function lifeFrom(lives: Record<string, Life>, search: string): { id: string; life: Life; spot: number | null } | null {
  const params = new URLSearchParams(search);
  const id = params.get('k') ?? '';
  const life = Object.hasOwn(lives, id) ? lives[id]! : null;
  const spot = Number(params.get('misto')) - 1;
  return life && { id, life, spot: life.spots[spot] ? spot : null };
}
