// vitest: shared-module-graph
import rule from "../../src/rules/require-use-server-in-actions-file.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("require-use-server-in-actions-file", rule, {
  valid: [
    { filename: "/repo/app/orders/actions.ts", code: "export async function save() { 'use server'; await write(); }" },
    { filename: "/repo/app/orders/actions.ts", code: "export const save = async () => { 'use server'; await write(); };" },
    { filename: "/repo/app/orders/actions.ts", code: "export const save = async function () { 'use server'; await write(); }; export const label='Orders';" },
    { filename: "/repo/app/orders/actions.ts", code: "'use server'; export async function save() {}" },
    { filename: "/repo/app/orders/order-actions.ts", code: "'use server'; export const save = async () => {};" },
    { filename: "/repo/lib/actions.ts", code: "export async function save() {}" },
    { filename: "/repo/app/orders/helpers.ts", code: "export async function save() {}" },
    { filename: "/repo/app/orders/actions.ts", code: "export function format() {}" },
    { filename: "/repo/app/orders/actions.ts", code: "async function save() {} export { save };" },
  ],
  invalid: [
    { filename: "/repo/app/orders/actions.ts", code: "export async function save() { 'use server'; } export async function remove() {}", errors: [{messageId: "requireUseServerInActionsFile"}] },
    { filename: "/repo/app/orders/actions.ts", code: "export async function save() { work(); 'use server'; }", errors: [{messageId: "requireUseServerInActionsFile"}] },
    {
      filename: "/repo/app/orders/actions.ts",
      code: "export async function save() {}",
      errors: [{ messageId: "requireUseServerInActionsFile" }],
    },
    {
      filename: "C:\\repo\\app\\orders\\order-actions.ts",
      code: "export const save = async () => {};",
      errors: [{ messageId: "requireUseServerInActionsFile" }],
    },
    {
      filename: "/repo/app/orders/actions.ts",
      code: "export default async function save() {}",
      errors: [{ messageId: "requireUseServerInActionsFile" }],
    },
    {
      filename: "/repo/app/orders/order-actions.ts",
      code: "export default async () => {};",
      errors: [{ messageId: "requireUseServerInActionsFile" }],
    },
    {
      filename: "/repo/app/orders/order-actions.ts",
      code: "export const save = (async () => {}) as () => Promise<void>;",
      errors: [{ messageId: "requireUseServerInActionsFile" }],
    },
    {
      filename: "/repo/app/orders/order-actions.ts",
      code: "export default (async () => {}) satisfies () => Promise<void>;",
      errors: [{ messageId: "requireUseServerInActionsFile" }],
    },
  ],
});
