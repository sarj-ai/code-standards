export interface City { readonly id: string; readonly name: string }

const A: City = { id: "a", name: "A" };

export const CITIES: City[] = [A, { id: "b", name: "B" }];
export const WRAPPED = [A, { id: "b", name: "B" }] as readonly City[] satisfies readonly City[];
export const EIGHT: readonly City[] = [A, A, A, A, A, A, A, A];
export const NINE: readonly City[] = [A, A, A, A, A, A, A, A, A];
export const SPREAD: readonly City[] = [A, ...NINE];
export const GROWN: City[] = [A];
export const EMPTY: City[] = [];
export const LOADED: readonly City[] = JSON.parse("[]");
export let reassigned: readonly City[] = [A];

export function add(city: City): void {
  GROWN.push(city);
  reassigned = [...reassigned, city];
}
