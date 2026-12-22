import { hash } from "node:crypto";

import type { Rule } from "./catalog-validation.ts";

type ProjectedRules = Readonly<Partial<Record<string, { readonly sourceSha256: string }>>>;

export function sha256(source: string): string {
  return hash("sha256", source, "hex");
}

export function ruleSha256(rule: Rule): string {
  return sha256(JSON.stringify(rule));
}

export function assertRulesCurrent(rules: readonly Rule[], projected: ProjectedRules): void {
  const stale = rules.filter((rule) => projected[rule.key]?.sourceSha256 !== ruleSha256(rule));
  if (stale.length > 0)
    throw new Error(`Formatted code projection is stale for ${stale.map((rule) => rule.key).join(", ")}.`);
  const keys = Object.keys(projected);
  if (keys.length !== rules.length || keys.some((key, index) => key !== rules[index]?.key))
    throw new Error("Formatted code projection does not list the catalog's rules in order.");
}

export function renderProjection(value: unknown): string {
  return `${JSON.stringify(value, null, 2)}\n`;
}
