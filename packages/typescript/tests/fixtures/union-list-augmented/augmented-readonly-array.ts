declare global {
  interface ReadonlyArray<T> {
    readonly __sarjTestBrand?: T;
  }
}

export interface AugmentedClaim {
  view: "agent" | "claims" | "overview";
}
export const AUGMENTED_LIST: ReadonlyArray<AugmentedClaim["view"]> = ["overview", "agent", "claims"];
export const AUGMENTED_RANKED: ReadonlyArray<AugmentedClaim["view"]> = ["claims", "overview", "agent"];
