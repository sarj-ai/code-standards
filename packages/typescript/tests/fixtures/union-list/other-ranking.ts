export type View = "agent" | "claims" | "overview";
export const TEAMS = ["claims", "agent", "overview"] as const;
export type Team = (typeof TEAMS)[number];
