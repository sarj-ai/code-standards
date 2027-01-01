import { SECOND } from "./cycle-b";

export const FIRST: readonly ["overview", "agent", "claims"] = SECOND;
export type Cycled = (typeof FIRST)[number];
