// Výběr sebe ze seznamu volných osob; do „přehledu“ se tenhle modul vůbec nedostane.
import { claimPerson, type FreePerson, freePersons } from './claim.ts';
import { fold } from './format.ts';

/** Naplní seznam; `false` = není z čeho vybírat. */
export async function offerPeople(root: HTMLElement, status: HTMLElement, missing: () => void): Promise<boolean> {
  const people = await freePersons();
  if (!people.length) return false;
  const search = root.querySelector('input')!;
  const list = root.querySelector('ul')!;
  const confirm = root.querySelector<HTMLElement>('.who-confirm')!;
  let picked: FreePerson | null = null;

  const item = (person: FreePerson) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.append(person.name, Object.assign(document.createElement('span'), { textContent: person.relation }));
    button.addEventListener('click', () => {
      picked = person;
      confirm.hidden = false;
      confirm.querySelector('p')!.textContent = `Jsi ${person.name}?`;
    });
    const row = document.createElement('li');
    row.append(button);
    return row;
  };
  const show = () => {
    const query = fold(search.value.trim());
    list.replaceChildren(...matching(people, query).map(item));
    confirm.hidden = true;
  };
  search.addEventListener('input', show);
  confirm.querySelector('button')!.addEventListener('click', async () => {
    if (!picked) return;
    const result = await claimPerson(picked.id);
    if (!result.ok) status.textContent = result.message;
  });
  root.querySelector('[data-who-missing]')!.addEventListener('click', missing);
  show();
  root.hidden = false;
  return true;
}

export const matching = (people: FreePerson[], query: string): FreePerson[] =>
  people.filter((person) => fold(`${person.name} ${person.relation}`).includes(fold(query)));
