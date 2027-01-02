declare function require(id: string): unknown;

export type View = "agent" | "claims" | "overview";
export const load = () => require("./does-not-exist");
