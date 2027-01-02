export type View = "agent" | "claims" | "overview";
export const VIEWS: Readonly<Record<View, string>> = {
  agent: "Agent",
  claims: "Claims",
  overview: "Overview",
};
