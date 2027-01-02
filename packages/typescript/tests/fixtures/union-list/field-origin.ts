export const DEFAULT_PRIORITY = ["low", "medium", "high"] as const;
export interface Ticket {
  priority: (typeof DEFAULT_PRIORITY)[number];
}
export type Severity = "low" | "medium" | "high";
