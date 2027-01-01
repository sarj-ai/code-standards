export type View = "agent" | "claims" | "overview";
export const RANKED: readonly View[] = ["claims", "agent", "overview"];
export const ALL: readonly View[] = ["overview", "agent", "claims"];
