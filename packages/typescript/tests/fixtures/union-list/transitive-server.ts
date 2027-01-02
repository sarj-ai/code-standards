import { query } from "./server-helper";

export type View = "agent" | "claims" | "overview";
export const load = () => query();
