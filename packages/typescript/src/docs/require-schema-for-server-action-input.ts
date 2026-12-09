/** @fileoverview require-schema-for-server-action-input — document validation before Server Action destructuring. */

import type { RuleDocumentation } from "../documentation.js";

const PATH = "src/app/scenarios/actions.ts";
const REJECT = `"use server";

import { services } from "@/services";

export async function transferScenario({ scenarioId }: { scenarioId: string }) {
  return services.scenarios.transfer(scenarioId);
}
`;
const ACCEPT = `"use server";

import { z } from "zod";

import { services } from "@/services";

const ScenarioIdSchema = z.uuid().brand<"ScenarioId">();
const TransferInputSchema = z.object({ scenarioId: ScenarioIdSchema });

export async function transferScenario(input: unknown) {
  const parsed = TransferInputSchema.safeParse(input);
  if (!parsed.success) return { ok: false };
  const { scenarioId } = parsed.data;
  return services.scenarios.transfer(scenarioId);
}
`;

export const REQUIRE_SCHEMA_FOR_SERVER_ACTION_INPUT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Validate a public Server Action argument with Zod before destructuring it.",
  rationale: "JavaScript destructures parameters before entering the function body. A malformed argument can throw before the action can return its expected validation error.",
  remediation: "Accept the argument whole, parse it with a module-level Zod schema in the function body, and destructure the parsed value.",
  category: "security",
  limitations: [
    "The rule covers destructured parameters of exported async functions in modules with a leading \"use server\" directive.",
    "Validation of whole arguments passed to other modules is outside this syntactic check.",
  ],
  examples: [
    { id: "parsed-action-argument", title: "Validate the argument before destructuring it", outcome: "no-match", files: [{ path: PATH, source: ACCEPT }], focusPath: PATH, expectedCount: 0, public: true },
    { id: "destructured-action-argument", title: "Validate an object before reading its fields", outcome: "match", files: [{ path: PATH, source: REJECT }], focusPath: PATH, expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
