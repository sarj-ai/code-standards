export type View = "agent" | "claims" | "overview";
export const VIEWS = ["claims", "overview", "agent"] as const;

export function firstView(): (typeof VIEWS)[number] {
  return "claims";
}
