export type View = "agent" | "claims" | "overview";
export const TEAMS = ["overview", "agent", "claims"] as const;
export type Team = (typeof TEAMS)[number];
