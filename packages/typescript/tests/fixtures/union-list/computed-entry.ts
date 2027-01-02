export type Filter = "" | "open" | "closed";
const DEFAULT_FILTER: Filter = "open";
export const BAD_LIST: readonly Filter[] = [DEFAULT_FILTER, "open", "closed"];
