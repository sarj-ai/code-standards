import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-router-refresh-after-revalidating-action.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-router-refresh-after-revalidating-action-"));
writeFileSync(join(root, "actions.ts"), `"use server";
import * as nextCache from "next/cache";
import { revalidatePath, revalidateTag as expire, updateTag } from "next/cache";
import { revalidatePath as rp } from "next/cache";
import { after } from "next/server";
export async function remove(id: string): Promise<void> { await api.remove(id); revalidatePath("/items"); }
export async function removeViaNamespace(id: string): Promise<void> { await api.remove(id); nextCache.revalidatePath("/items"); }
export async function removeWithDetail(id: string, parent?: string) { await api.remove(id); revalidatePath("/items"); if (parent) { revalidatePath(\`/items/\${parent}\`); } }
export const create = async (name: string) => { const created = await api.create(name); rp("/items"); return created; };
export async function tagged() { await api.touch(); expire("items"); }
export async function updated() { await api.touch(); updateTag("items"); }
export async function profiled() { await api.touch(); expire("items", "max"); }
export async function early(value: string) { try { await api.save(value); } catch { return { error: "invalid" }; } revalidatePath("/items"); return { data: undefined }; }
export async function optionalError(error?: string) { if (!allowed) return { error }; revalidatePath("/items"); return { data: "saved" }; }
export async function statusAction(value: string) { try { await api.save(value); revalidatePath("/items"); return { status: "saved" }; } catch { return { message: "no", status: "refused" }; } }
export async function multiError(value: string) { if (!value) return { status: "empty" }; try { await api.save(value); revalidatePath("/items"); return { status: "saved" }; } catch { return { status: "refused" }; } }
export async function okAction(value: string) { try { await api.save(value); revalidatePath("/items"); return { ok: true }; } catch { return { error: "bad", ok: false }; } }
export async function conditionalReturn(apply: boolean) { try { if (apply) revalidatePath("/items"); return { status: "done" }; } catch { return { status: "refused" }; } }
export async function cleanupBefore() { try { await api.save(); } finally { close(); } revalidatePath("/items"); }
export async function cleanupAfter() { revalidatePath("/items"); try { await api.log(); } finally { close(); } }
export async function cleanupExit() { try { await api.save(); } finally { if (cancelled) return; } revalidatePath("/items"); }
export async function tryRethrow(value: string) { try { await api.save(value); revalidatePath("/items"); } catch (error) { throw error; } }
function revalidateItems() { revalidatePath("/items"); }
export async function viaHelper(value: string) { try { await api.save(value); } catch { return { error: "bad" }; } revalidateItems(); return { data: undefined }; }
function refusedResult(error: string) { return { error, status: "refused" }; }
export async function viaRefusedHelper(value: string) { if (!value) return refusedResult("empty"); try { await api.save(value); revalidatePath("/items"); return { status: "updated" }; } catch { revalidatePath("/items"); return { status: "uncertain" }; } }
export async function duplicateKeyReturn(flag: boolean, dynamicOk: boolean) { if (!flag) return { ok: false, ok: dynamicOk }; revalidatePath("/items"); return { ok: true }; }
export async function protoReturn(flag: boolean) { if (!flag) return { __proto__: { status: "saved" }, error: "bad" }; revalidatePath("/items"); return { status: "saved" }; }
export async function conditional(value: string) { if (value) { revalidatePath("/items"); } }
export async function inTry() { try { revalidatePath("/items"); } catch {} }
export async function deferred() { after(() => revalidatePath("/items")); }
export async function none() { await api.touch(); }
export async function shadowed() { const revalidatePath = (path: string) => path; revalidatePath("/items"); }
export function sync() { revalidatePath("/items"); }
async function local() { await api.touch(); revalidatePath("/items"); }
export { local as renamed };
`);
writeFileSync(join(root, "other.ts"), `"use server";\nimport { revalidatePath } from "./paths";\nexport async function lookalike() { revalidatePath("/items"); }\n`);
writeFileSync(join(root, "plain.ts"), `import { revalidatePath } from "next/cache";\nexport async function plain() { revalidatePath("/items"); }\n`);
writeFileSync(join(root, "client.ts"), `"use client";\nimport { revalidatePath } from "next/cache";\nexport async function clientSide() { "use server"; revalidatePath("/items"); }\n`);
writeFileSync(join(root, "broken.ts"), `"use server";\nimport { revalidatePath } from "next/cache";\nexport async function broken( { revalidatePath("/items");\n`);
mkdirSync(join(root, "reexport"));
writeFileSync(join(root, "reexport", "index.ts"), `export { remove } from "../actions";\n`);

const filename = join(root, "component.tsx");
const component = (imports: string, body: string, router = "const router = useRouter();") =>
  `"use client";\nimport { useRouter } from "next/navigation";\n${imports}\nexport function Item() { ${router} const run = async () => { ${body} }; return run; }\n`;
const actions = 'import { remove, removeWithDetail, create, tagged, updated, renamed, profiled, early, optionalError, statusAction, multiError, okAction, conditionalReturn, cleanupBefore, cleanupAfter, cleanupExit, tryRethrow, viaHelper, viaRefusedHelper, duplicateKeyReturn, protoReturn, conditional, inTry, deferred, none, shadowed, sync } from "./actions";';
const errors = [{ messageId: "noRouterRefreshAfterRevalidatingAction" as const }];
const guardedErrors = [{ messageId: "noRouterRefreshAfterGuardedRevalidation" as const }];

ruleTester().run("no-router-refresh-after-revalidating-action", rule, {
  valid: [
    ...([
      ["refresh before error guard on guarded action", 'const result = await early("x"); router.refresh(); if ("error" in result) return;'],
      ["refresh inside error branch of guarded action", 'const result = await early("x"); if ("error" in result) { router.refresh(); return; }'],
      ["refresh inside refused branch of status action", 'const result = await statusAction("x"); if (result.status === "refused") { router.refresh(); return; }'],
      ["refresh after conditional revalidation inside try", 'const result = await conditionalReturn(false); if (result.status === "refused") return; router.refresh();'],
      ["refresh when one unvalidated return remains unguarded", 'const result = await multiError("x"); if (result.status === "refused") return; router.refresh();'],
      ["refresh when result binding was reassigned", 'let result = await early("x"); result = fallback; if ("error" in result) return; router.refresh();'],
      ["refresh when result was bound via compound assignment", 'let result: any; result += await statusAction("x"); if (result.status === "refused") return; router.refresh();'],
      ["return from finally can skip revalidation", "await cleanupExit(); router.refresh();"],
      ["undefined error can disappear in transit", 'const result = await optionalError(); if ("error" in result) return; router.refresh();'],
      ["method exposes result to mutation", 'const result = await statusAction("x"); Object.assign(result.valueOf(), { status: "saved" }); if (result.status === "saved") router.refresh();'],
      ["result passed to Object.assign", 'const result = await statusAction("x"); Object.assign(result, { status: "saved" }); if (result.status === "saved") router.refresh();'],
      ["result mutated through an alias", 'const result = await statusAction("x"); const alias = result; alias.status = "saved"; if (result.status === "saved") router.refresh();'],
      ["assigned result passed to another function", 'let result; try { result = await statusAction("x"); } catch { return; } normalize(result); if (result.status === "saved") router.refresh();'],
      ["refresh when result property was mutated before guard", 'const result = await statusAction("x"); result.status = "saved"; if (result.status === "refused") return; router.refresh();'],
      ["refresh inside prototype property in-guard", 'const result = await early("x"); if ("toString" in result) { router.refresh(); }'],
      ["refresh after action returning duplicate literal key", 'const result = await duplicateKeyReturn(false, true); if (result.ok) { router.refresh(); }'],
      ["refresh after action returning object with __proto__", 'const result = await protoReturn(false); if (result.status === "saved") { router.refresh(); }'],
      ["refresh after guarded action with async finally callback", 'const result = await early("x").finally(async () => { await done(); }); if ("error" in result) return; router.refresh();'],
      ["refresh after guarded action with returning finally callback", 'const result = await early("x").finally(() => done()); if ("error" in result) return; router.refresh();'],
      ["refresh after guarded action with intervening await", 'const result = await early("x"); if ("error" in result) return; await invalidate(); router.refresh();'],
      ["conditional revalidation", 'await conditional("x"); router.refresh();'],
      ["revalidation inside try", "await inTry(); router.refresh();"],
      ["revalidation in a callback", "await deferred(); router.refresh();"],
      ["no revalidation", "await none(); router.refresh();"],
      ["stale-while-revalidate profile", "await profiled(); router.refresh();"],
      ["shadowed revalidatePath", "await shadowed(); router.refresh();"],
      ["synchronous export", "await sync(); router.refresh();"],
      ["refresh inside a later if", 'await remove("1"); if (ok) { router.refresh(); }'],
      ["refresh in a timer", 'await remove("1"); setTimeout(() => router.refresh(), 0);'],
      ["short-circuit nullish action assignment", 'state.value ??= await create("a"); router.refresh();'],
      ["short-circuit and action assignment", 'state.value &&= await create("a"); router.refresh();'],
      ["short-circuit or action assignment", 'state.value ||= await create("a"); router.refresh();'],
      ["conditional action assignment in a try", 'try { state.value ??= await create("a"); } catch { return; } router.refresh();'],
      ["a conditional await still blocks the earlier action", 'await remove("1"); state.value ??= await none(); router.refresh();'],
      ["an await in the destructured result", 'const { field = await load() } = await create("a"); router.refresh();'],
      ["an await in a destructuring assignment target", 'let field; ({ field = await load() } = await create("a")); router.refresh();'],
      ["another await in between", 'await remove("1"); await load(); router.refresh();'],
      ["refresh before the action", 'router.refresh(); await remove("1");'],
      ["refresh with arguments", 'await remove("1"); router.refresh(options);'],
      ["catch that falls through", 'try { await remove("1"); } catch { toast(); } router.refresh();'],
      ["try with finally", 'try { await remove("1"); } catch { return; } finally { done(); } router.refresh();'],
      ["catch that awaits", 'try { await remove("1"); } catch { await report(); return; } router.refresh();'],
    ] satisfies [string, string][]).map(([name, body]) => ({ name, filename, code: component(actions, body) })),
    { name: "awaited prop", filename, code: component('import { type remove } from "./actions";', "await save(); router.refresh();") },
    { name: "type-only import", filename, code: component('import { type remove } from "./actions";', 'await remove("1"); router.refresh();') },
    { name: "router from another hook", filename, code: component(actions, 'await remove("1"); router.refresh();', "const router = useOtherRouter();") },
    { name: "refresh member was overwritten", filename, code: component(actions, 'router.refresh = fallback; await remove("1"); router.refresh();') },
    { name: "a computed write could replace refresh", filename, code: component(actions, 'router[method] = fallback; await remove("1"); router.refresh();') },
    { name: "destructured refresh was reassigned", filename, code: component(actions, 'reload = fallback; await remove("1"); reload();', "let { refresh: reload } = useRouter();") },
    { name: "awaited action parameter shadows the import", filename, code: component(actions, 'const submit = async (remove) => { await remove("1"); router.refresh(); }; submit(fallback);') },
    { name: "mutable router", filename, code: component(actions, 'await remove("1"); router.refresh();', "let router = useRouter();") },
    { name: "alias import is out of scope", filename, code: component('import { remove } from "@/actions";', 'await remove("1"); router.refresh();') },
    { name: "missing module", filename, code: component('import { remove } from "./missing";', 'await remove("1"); router.refresh();') },
    { name: "unparsable module", filename, code: component('import { broken } from "./broken";', "await broken(); router.refresh();") },
    { name: "client module", filename, code: component('import { clientSide } from "./client";', "await clientSide(); router.refresh();") },
    { name: "module without use server", filename, code: component('import { plain } from "./plain";', "await plain(); router.refresh();") },
    { name: "revalidatePath from another module", filename, code: component('import { lookalike } from "./other";', "await lookalike(); router.refresh();") },
    { name: "re-export through index is a known false negative", filename, code: component('import { remove } from "./reexport";', 'await remove("1"); router.refresh();') },
  ],
  invalid: [
    ...([
      ["expression statement", 'await remove("1"); toast("Deleted"); router.refresh();'],
      ["unconditional and conditional revalidation inside try", 'try { await removeWithDetail("1", "2"); toast(); router.refresh(); } catch { toast.error("failed"); }'],
      ["after a try whose catch returns", 'try { await remove("1"); } catch { toast.error("failed"); return; } reset(); router.refresh();'],
      ["aliased revalidatePath in a const arrow", 'const created = await create("a"); toast(created); router.refresh(); close();'],
      ["await before the action in a member assignment target", 'entries[await index()] = await create("a"); router.refresh();'],
      ["await with ordinary destructuring", 'const { field = 0 } = await create("a"); router.refresh();'],
      ["writing another router member keeps refresh", 'const method = "back"; router[method] = fallback; await remove("1"); router.refresh();'],
      ["assignment", 'let created; created = await create("a"); router.refresh();'],
      ["one-argument revalidateTag", "await tagged(); router.refresh();"],
      ["updateTag", "await updated(); router.refresh();"],
      ["export specifier", "await renamed(); router.refresh();"],
      ["unconditional revalidation after cleanup", "await cleanupBefore(); router.refresh();"],
      ["unconditional revalidation before cleanup", "await cleanupAfter(); router.refresh();"],
      ["try block whose catch rethrows", 'await tryRethrow("x"); router.refresh();'],
    ] satisfies [string, string][]).map(([name, body]) => ({ name, filename, code: component(actions, body), errors })),
    ...([
      ["refresh after guarding out error key", 'const result = await early("x"); if ("error" in result) return; router.refresh();'],
      ["refresh inside negated error-key branch", 'const result = await early("x"); if (!("error" in result)) { toast(); router.refresh(); }'],
      ["refresh after guarding out refused status", 'const result = await statusAction("x"); if (result.status === "refused") return; router.refresh();'],
      ["refresh inside saved status branch", 'const result = await statusAction("x"); if (result.status === "saved") { router.refresh(); }'],
      ["refresh after guarding out all error statuses", 'const result = await multiError("x"); if (result.status === "empty" || result.status === "refused") return; router.refresh();'],
      ["refresh after guarding out ok: false", 'const result = await okAction("x"); if (!result.ok) return; router.refresh();'],
      ["refresh inside ok: true branch", 'const result = await okAction("x"); if (result.ok) { toast(); router.refresh(); }'],
      ["refresh after local revalidation helper and error guard", 'const result = await viaHelper("x"); if ("error" in result) return; router.refresh();'],
      ["refresh after try-assigned guarded action", 'let result; try { result = await statusAction("x"); } catch { return; } if (result.status === "refused") return; router.refresh();'],
      ["refresh after try block that guards error internally", 'try { const result = await early("x"); if ("error" in result) return; } catch { return; } router.refresh();'],
      ["refresh after void sync finally on guarded action", 'const result = await early("x").finally(() => { setBusy(false); }); if ("error" in result) return; router.refresh();'],
      ["refresh inside uncertain branch of action with refused helper", 'const result = await viaRefusedHelper("x"); if (result.status === "uncertain") { router.refresh(); return; }'],
      ["refresh after guarding out refused helper return", 'const result = await viaRefusedHelper("x"); if (result.status === "refused") return; router.refresh();'],
    ] satisfies [string, string][]).map(([name, body]) => ({ name, filename, code: component(actions, body), errors: guardedErrors })),
    {
      name: "inside startTransition",
      filename,
      code: component(actions, 'startTransition(async () => { await remove("1"); toast("Deleted"); router.refresh(); });'),
      errors,
    },
    {
      name: "destructured refresh after revalidating action",
      filename,
      code: component(actions, 'await remove("1"); refresh();', "const { refresh } = useRouter();"),
      errors,
    },
    {
      name: "aliased destructured refresh after revalidating action",
      filename,
      code: component(actions, 'await remove("1"); reload();', "const { refresh: reload } = useRouter();"),
      errors,
    },
    {
      name: "namespace next/cache revalidation",
      filename,
      code: component('import { removeViaNamespace } from "./actions";', 'await removeViaNamespace("1"); router.refresh();'),
      errors,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-router-refresh-after-revalidating-action"])).resolves.toBeGreaterThan(0);
});
