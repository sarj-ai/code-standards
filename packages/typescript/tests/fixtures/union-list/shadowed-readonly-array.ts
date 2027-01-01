type ReadonlyArray<T> = T[];

export interface ShadowedClaim {
  view: "agent" | "claims" | "overview";
}
export const SHADOWED_LIST: ReadonlyArray<ShadowedClaim["view"]> = ["overview", "agent", "claims"];
