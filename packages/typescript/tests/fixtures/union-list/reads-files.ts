import { readFileSync } from "node:fs";

export type View = "agent" | "claims" | "overview";
export const load = (): string => readFileSync("views.json", "utf8");
