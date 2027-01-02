export const BASE = ["a", "a\na", "b"] as const;
export type Key = (typeof BASE)[number];
