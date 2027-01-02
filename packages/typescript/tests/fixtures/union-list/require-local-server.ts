declare function require(id: string): unknown;

export type View = "agent" | "claims" | "overview";
export const load = () => require("./server-helper");
