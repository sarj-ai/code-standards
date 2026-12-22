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
  defaultLevel: "error",
  summary: "Validate a public Server Action argument with Zod before destructuring it.",
  rationale: "JavaScript destructures parameters before entering the function body. A malformed argument can throw before the action can return its expected validation error.",
  remediation: "Accept the argument whole, parse it with a module-level Zod schema in the function body, and destructure the parsed value.",
  category: "security",
  limitations: [
    "The rule covers parameters of exported async functions in modules with a leading \"use server\" directive: destructured in the signature or in a const declaration, or used as a computed object key, inside the name argument of `cookies().set` or `.delete`, or in `redirect` without passing through a schema `parse` or `safeParse` call.",
    "A const that holds the argument, a property of it or a string built from it is followed. Parsing any part of the argument counts as validating it. Whole arguments passed to other modules, consts set through a conditional, `let` variables, assignment destructuring, function results and inline `\"use server\"` functions are not checked.",
  ],
  examples: [
    { id: "parsed-action-argument", title: "Validate the argument before destructuring it", outcome: "no-match", files: [{ path: PATH, source: ACCEPT }], focusPath: PATH, expectedCount: 0, public: true },
    { id: "destructured-action-argument", title: "Validate an object before reading its fields", outcome: "match", files: [{ path: PATH, source: REJECT }], focusPath: PATH, expectedCount: 1, public: true },
    { id: "unparsed-cookie-name", title: "Validate an argument before naming a cookie with it", outcome: "match", files: [{ path: "src/app/save-panel-open.ts", source: '"use server";\n\nimport { cookies } from "next/headers";\n\nexport async function savePanelOpen(panel: PanelKey, open: boolean) {\n  const cookieStore = await cookies();\n  cookieStore.set(`panel-${panel}`, String(open));\n}\n' }], focusPath: "src/app/save-panel-open.ts", expectedCount: 1, public: false },
  ],
} as const satisfies RuleDocumentation;
