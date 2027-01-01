import first, { type Shown } from "./file";

export type View = "agent" | "claims" | "overview";
export const shown: Shown = first;
