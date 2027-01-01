export type View = "agent" | "claims" | "overview";
export type Rank = "agent" | "claims" | "overview";
export const ALL: ReadonlyArray<View> = ["overview", "agent", "claims"];
export const RANKS: ReadonlyArray<Rank> = ["claims", "agent", "overview"];
