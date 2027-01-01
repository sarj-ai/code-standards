export type View = "agent" | "claims" | "overview";
export const ALL = ["overview", "agent", "claims"] as const satisfies readonly View[];
