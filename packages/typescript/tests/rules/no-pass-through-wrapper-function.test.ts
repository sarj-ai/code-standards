// vitest: shared-module-graph
import { NO_PASS_THROUGH_WRAPPER_FUNCTION_DOCUMENTATION as DOCS } from "../../src/docs/no-pass-through-wrapper-function.js";
import rule from "../../src/rules/no-pass-through-wrapper-function.js";
import { ruleTester } from "./_tester.js";

const [transformsArgument, pureForwarding] = DOCS.examples;

ruleTester().run("no-pass-through-wrapper-function", rule, {
  valid: [
    transformsArgument.files[0].source,
    "export const getUser = async (id: string) => fetchUser(id);",
    "export const getUser = (id: string) => api.fetchUser(id);",
    "export function parse<T>(raw: string): T { return parseJson(raw); }",
    "export const parseUser = (raw: string) => parseJson<User>(raw);",
    "const checkProperty = (node: Node) => checkPropertyNode(node as unknown as PropertyNode);",
    "export const getUser = (id: string) => fetchUser(id) as User;",
    "export function getUser(id: string) { return fetchUser(id) satisfies User; }",
    "export const getUser = (id: string) => fetchUser!(id);",
    "const again = function retry(id: string) { return retry(id); };",
    "function applyToSelf(run: (value: unknown) => string) { return run(run); }",
    "export function read(id: string): string;\nexport function read(id: string | number): string { return readRaw(id); }",
    "export class Repo { getUser(id: string) { return fetchUser(id); } }",
    "const handlers = { onClick(id: string) { return handleClick(id); } };",
    "const ids = raw.map((value) => parseInt(value));",
    "export function log(message: string) { writeLog(message); }",
    "export const swapped = (a: string, b: number) => combine(b, a);",
    { filename: "src/users.test.ts", code: pureForwarding.files[0].source },
  ],
  invalid: [
    {
      code: pureForwarding.files[0].source,
      errors: [{ messageId: "passThroughFunction" }],
    },
    {
      code: "function formatLabel(a: string, b: number) { return buildLabel(a, b); }",
      errors: [{ messageId: "passThroughFunction" }],
    },
    {
      code: "const forwardAll = (...args: readonly unknown[]) => invoke(...args);",
      errors: [{ messageId: "passThroughFunction" }],
    },
  ],
});
