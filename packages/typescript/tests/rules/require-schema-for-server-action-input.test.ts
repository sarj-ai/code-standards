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
    SERVER + "export async function open(key: Key) { const parsed = KeySchema.parse(key); const store = await cookies(); store.set(cookieName(parsed), '1'); }",
    SERVER + "export async function openSpa(key: Key) { await KeySchema.spa(key); const store = await cookies(); store.set(cookieName(key), '1'); }",
    SERVER + "import { z } from 'zod'; export async function openStandalone(key: Key) { z.parse(KeySchema, key); const store = await cookies(); store.set(cookieName(key), '1'); }",
    SERVER + "import { safeParse } from 'zod'; export async function openNamedSafeParse(key: Key) { if (!safeParse(KeySchema, key).success) return; const store = await cookies(); store.set(cookieName(key), '1'); }",
    SERVER + "export async function refresh(id: string) { revalidatePath(`/items/${id}`); }",
    SERVER + "import * as Nav from 'next/navigation'; export async function goSafe(path: string) { Nav.redirect(PathSchema.parse(path)); }",
    SERVER + "import * as Headers from 'next/headers'; export async function setSafe(key: Key) { const parsed = KeySchema.parse(key); (await Headers.cookies()).set(cookieName(parsed), '1'); }",
  ],
  invalid: [
    { code: SERVER + "export async function save({ id }: Input) { return service.save(id); }", errors: ERROR },
    { code: SERVER + "export const save = async ([id]: string[]) => service.save(id);", errors: ERROR },
    { code: SERVER + "async function save({ id }: Input) { return service.save(id); } export { save as submit };", errors: ERROR },
    { code: SERVER + "export default async ({ id } = defaultInput) => service.save(id);", errors: ERROR },
    { code: SERVER + "export async function open(key: Key, open: boolean) { const store = await cookies(); store.set(cookieName(key), String(open)); }", errors: [{ messageId: "unparsedActionInput" }] },
    { code: SERVER + "export async function check(token: string, provider: Provider) { return checkers[provider]?.check(token); }", errors: [{ messageId: "unparsedActionInput" }] },
    { code: SERVER + "declare function parse(schema: unknown, value: unknown): Key; export async function openUnrelated(key: Key) { parse(KeySchema, key); const store = await cookies(); store.set(cookieName(key), '1'); }", errors: [{ messageId: "unparsedActionInput" }] },
    { code: SERVER + "import * as Nav from 'next/navigation'; export async function go(path: string) { Nav.redirect(path); }", errors: [{ messageId: "unparsedActionInput" }] },
    { code: SERVER + "import * as Nav from 'next/navigation'; export async function goPerm(path: string) { Nav['permanentRedirect'](path); }", errors: [{ messageId: "unparsedActionInput" }] },
    { code: SERVER + "import * as Headers from 'next/headers'; export async function setNs(key: Key) { const store = await Headers.cookies(); store.set(cookieName(key), '1'); }", errors: [{ messageId: "unparsedActionInput" }] },
  ],
}));
