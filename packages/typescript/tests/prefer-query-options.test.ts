import { createRequire } from "node:module";

import { ruleTester, type RuleTester } from "./rules/_tester.js";

const require = createRequire(import.meta.url);
const { default: plugin } = require("../dist/query.js") as {
  default: { rules: Record<string, Parameters<RuleTester["run"]>[1]> };
};
const RULE_NAME = "prefer-query-options";
const rule = plugin.rules[RULE_NAME];
if (!rule) throw new Error(`Missing upstream rule ${RULE_NAME}`);

const typeImport = 'import type { QueryClient } from "@tanstack/react-query";';
const inlineKey = [{ messageId: "preferQueryOptionsQueryKey" }];

ruleTester().run(RULE_NAME, rule, {
  valid: [
    {
      name: "accepts a query function that overrides the one from shared options",
      code: `${typeImport}
import { useQuery } from "@tanstack/react-query";
import { voiceOptions } from "./voice-options";
export const useVoices = () => useQuery({ ...voiceOptions("en"), queryFn: loadVoices });
export const load = (client: QueryClient) => client.prefetchQuery({ ...voiceOptions("en"), queryFn: loadVoices });`,
    },
    {
      name: "accepts a shared key prefix on a typed client",
      code: `${typeImport}
const VOICES_QUERY_KEY = ["voices"] as const;
export const refresh = (client: QueryClient) => client.invalidateQueries({ queryKey: VOICES_QUERY_KEY });`,
    },
    {
      name: "accepts a key read from query options on a typed client",
      code: `${typeImport}
import { voiceOptions } from "./voice-options";
export const seed = (client: QueryClient) => client.setQueryData(voiceOptions("en").queryKey, []);`,
    },
    {
      name: "ignores filters without a key on a typed client",
      code: `${typeImport}
export const refresh = (client: QueryClient) => client.invalidateQueries({ type: "active" });`,
    },
    {
      name: "ignores a QueryClient type from another module",
      code: `import type { QueryClient } from "./query-client";
export const refresh = (client: QueryClient) => client.invalidateQueries({ queryKey: ["voices"] });`,
    },
    {
      name: "ignores a type parameter that shadows the TanStack type",
      code: `${typeImport}
export function refresh<QueryClient extends Cache>(client: QueryClient) {
  return client.invalidateQueries({ queryKey: ["voices"] });
}`,
    },
    {
      name: "ignores an untyped binding that shadows a typed client",
      code: `${typeImport}
export const refresh = (client: QueryClient) => caches.map((client) => client.getQueryData(["voices"]));`,
    },
  ],
  invalid: [
    {
      name: "reports a key typed next to spread defaults",
      code: `import { useQuery } from "@tanstack/react-query";
export const useVoices = () => useQuery({ ...QUERY_DEFAULTS, queryKey: ["voices"], queryFn: fetchVoices });`,
      errors: [{ messageId: "preferQueryOptions" }],
    },
    {
      name: "reports an inline filter key on a client parameter",
      code: `${typeImport}
export const refresh = (client: QueryClient) => client.invalidateQueries({ queryKey: ["voices"] as const });`,
      errors: inlineKey,
    },
    {
      name: "reports an inline key on a client assigned after its declaration",
      code: `import { QueryClient } from "@tanstack/react-query";
let client: QueryClient;
beforeEach(() => { client = new QueryClient(); });
it("seeds", () => client.setQueryData(["voices"], []));`,
      errors: inlineKey,
    },
    {
      name: "reports inline options on an aliased client type",
      code: `import { type QueryClient as Client } from "@tanstack/vue-query";
export const load = (client: Client) => client.prefetchQuery({ queryKey: ["voices"], queryFn: fetchVoices });`,
      errors: [{ messageId: "preferQueryOptions" }],
    },
    {
      name: "reports a typed client that upstream also resolves only once",
      code: `import { QueryClient } from "@tanstack/react-query";
const client: QueryClient = new QueryClient();
client.setQueryData(["voices"], []);`,
      errors: inlineKey,
    },
  ],
});
