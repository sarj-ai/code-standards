// vitest: shared-module-graph
import rule from "../../src/rules/require-schema-for-server-action-input.js";
import { ruleTester, withDefaults } from "./_tester.js";

const SERVER = '"use server";\n';
const ERROR = [{ messageId: "destructuredActionInput" }] as const;

ruleTester().run("require-schema-for-server-action-input", rule, withDefaults({ filename: "src/app/actions.ts" }, {
  valid: [
    "export async function save({ id }: Input) { return service.save(id); }",
    SERVER + "async function save({ id }: Input) { return service.save(id); }",
    SERVER + "export async function submit(state: State, formData: FormData) { return submitForm(state, formData); }",
    SERVER + "export async function save(input: unknown) { const { id } = InputSchema.parse(input); return service.save(id); }",
    SERVER + "export async function save(id: string) { return service.save(id); }",
  ],
  invalid: [
    { code: SERVER + "export async function save({ id }: Input) { return service.save(id); }", errors: ERROR },
    { code: SERVER + "export const save = async ([id]: string[]) => service.save(id);", errors: ERROR },
    { code: SERVER + "async function save({ id }: Input) { return service.save(id); } export { save as submit };", errors: ERROR },
    { code: SERVER + "export default async ({ id } = defaultInput) => service.save(id);", errors: ERROR },
  ],
}));
