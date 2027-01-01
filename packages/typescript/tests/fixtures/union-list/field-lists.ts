export interface SingleQuoted {
  view: "agent" | "claims" | "overview";
}
export const QUOTED_RANKED: readonly SingleQuoted['view'][] = ["claims", "overview", "agent"];

export interface AliasedField {
  view: "agent" | "claims" | "overview";
}
export type AliasedFieldView = AliasedField["view"];
export const ALIASED_LIST: readonly AliasedFieldView[] = ["overview", "agent", "claims"];

export interface BaseClaim {
  view: "agent" | "claims" | "overview";
}
export interface ExtendedClaim extends BaseClaim {
  id: string;
}
export const BASE_RANKED: readonly BaseClaim["view"][] = ["claims", "overview", "agent"];

export interface Visit {
  kind: "agent" | "claims" | "overview";
}
export interface NestedClaim {
  visit: Visit;
}
export const VISIT_LIST: readonly Visit["kind"][] = ["overview", "agent", "claims"];

export interface Claim {
  view: "agent" | "claims" | "overview";
}
export interface SubClaim {
  view: "agent" | "claims" | "overview";
}
export const SUB_LIST: readonly SubClaim["view"][] = /* Claim */ ["overview", "agent", "claims"];

type LocalAlias = LocalAliased;
export interface LocalAliased {
  view: "agent" | "claims" | "overview";
}
export const LOCAL_ALIAS_RANKED: readonly LocalAlias["view"][] = ["claims", "overview", "agent"];

export interface WidenedList {
  view: "agent" | "claims" | "overview";
}
export const WIDENED_STRINGS: readonly string[] = ["overview", "agent", "claims"] as const satisfies readonly WidenedList["view"][];
export const WIDENED_UNION: readonly (WidenedList["view"] | "archived")[] = ["overview", "agent", "claims"] as const satisfies readonly WidenedList["view"][];

export interface FrozenSatisfies {
  view: "agent" | "claims" | "overview";
}
export const FROZEN_CONST = Object.freeze(["overview", "agent", "claims"] as const) satisfies readonly FrozenSatisfies["view"][];

export interface FrozenPlainSatisfies {
  view: "agent" | "claims" | "overview";
}
export const FROZEN_PLAIN = Object.freeze(["claims", "overview", "agent"]) satisfies readonly FrozenPlainSatisfies["view"][];

export interface FrozenMutableSatisfies {
  view: "agent" | "claims" | "overview";
}
export const FROZEN_MUTABLE_ORDER = Object.freeze(["claims", "overview", "agent"] satisfies FrozenMutableSatisfies["view"][]);
