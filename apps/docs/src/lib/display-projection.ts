import { hash } from "node:crypto";

import type { Rule } from "./catalog-validation.ts";
import type { CliReference } from "./cli.ts";

type ProjectedRules = Readonly<Partial<Record<string, { readonly sourceSha256: string }>>>;

export function sha256(source: string): string {
  return hash("sha256", source, "hex");
}

export function ruleSha256(rule: Rule): string {
  return sha256(JSON.stringify(rule));
}

export function cliSha256(cli: CliReference): string {
  return sha256(
    JSON.stringify({
      schemaVersion: cli.schemaVersion,
      program: cli.program,
      epilog: cli.epilog,
      globalOptions: cli.globalOptions,
      commands: cli.commands,
      launcher: cli.launcher,
    }),
  );
}

export function assertCliCurrent(cli: CliReference, projectedSha256: string): void {
  if (projectedSha256 !== cliSha256(cli)) {
    throw new Error("Formatted code projection is stale for the CLI reference.");
  }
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
