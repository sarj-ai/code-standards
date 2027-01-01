const Object = { freeze: <T>(value: T): T => value };

export interface ShadowedFreezeClaim {
  view: "agent" | "claims" | "overview";
}
export const SHADOWED_FROZEN = Object.freeze(["claims", "overview", "agent"] satisfies ShadowedFreezeClaim["view"][]);
