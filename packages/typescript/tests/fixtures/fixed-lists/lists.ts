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

export const PRIORITIES = [
  { key: "mandatory", label: "Mandatory" },
  { key: "recommended", label: "Recommended" },
  { key: "optional", label: "Optional" },
] as const;
export const PRIORITY_KEYS: readonly string[] = PRIORITIES.map((priority) => priority.key);
export const FILTERED_KEYS: readonly string[] = PRIORITIES.filter((priority) => priority.key !== "optional").map((priority) => priority.key);
export const LONG_KEYS: readonly string[] = NINE.map((city) => city.id);
export const EXPANDED_KEYS: readonly string[] = CITIES.flatMap((city) => [city.id, city.name]);
export const GROWN_KEYS: readonly string[] = GROWN.map((city) => city.id);
export const MUTATED_KEYS: string[] = CITIES.map((city) => city.id);
export const REASSIGNED_KEYS: readonly string[] = reassigned.map((city) => city.id);

export function add(city: City): void {
  GROWN.push(city);
  MUTATED_KEYS.push(city.id);
  reassigned = [...reassigned, city];
}
