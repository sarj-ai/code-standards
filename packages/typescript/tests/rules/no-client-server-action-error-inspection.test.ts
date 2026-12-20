import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-client-server-action-error-inspection.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const CLIENT = "'use client';\nimport { save } from './actions';\nimport * as api from '@/app/team-actions';\nimport { helper } from './helper';\n";
const error = (messageId = "noServerActionErrorInspection") => [{ messageId }];

ruleTester().run("no-client-server-action-error-inspection", rule, {
  valid: [
    { name: "result-returning action", code: `${CLIENT}async function run() { const result = await save(); if (!result.ok) notify(result.error); }` },
    { name: "catch that ignores the error", code: `${CLIENT}async function run() { try { await save(); } catch { notify('failed'); } }` },
    { name: "catch that passes the error on", code: `${CLIENT}async function run() { try { await save(); } catch (error) { report(error); } }` },
    { name: "call is not an action import", code: `${CLIENT}async function run() { try { await helper(); } catch (error) { notify(error.message); } }` },
    { name: "server module is not a client file", code: "import { save } from './actions';\nasync function run() { try { await save(); } catch (error) { notify(error.message); } }" },
    { name: "action call only in a nested function", code: `${CLIENT}async function run() { try { schedule(async () => { await save(); }); } catch (error) { notify(error.message); } }` },
    { name: "error shadowed inside the catch", code: `${CLIENT}async function run() { try { await save(); } catch (error) { items.map((error) => error.message); } }` },
    { name: "promise catch on a non-action", code: `${CLIENT}helper().catch((error) => notify(error.message));` },
    { name: "module not matching the configured pattern", code: "'use client';\nimport { save } from './mutations';\nasync function run() { try { await save(); } catch (error) { notify(error.message); } }" },
    { name: "destructuring other fields", code: `${CLIENT}async function run() { try { await save(); } catch ({ code }) { notify(code); } }` },
    { name: "action call only in the catch", code: `${CLIENT}async function run() { try { prepare(); } catch (error) { await save(); notify(error.message); } }` },
    { name: "client validation shares the try", code: `${CLIENT}async function run() { try { const data = schema.parse(form); await save(data); } catch (error) { if (error instanceof ZodError) notify('x'); } }` },
    { name: "fetch shares the try", code: `${CLIENT}async function run() { try { await fetch('/x'); await save(); } catch (error) { notify(error.message); } }` },
    { name: "redux style store actions", code: "'use client';\nimport { load } from '../store/actions';\nasync function run() { try { await load(); } catch (error) { notify(error.message); } }" },
    { name: "test file", filename: "form.test.tsx", code: `${CLIENT}async function run() { try { await save(); } catch (error) { notify(error.message); } }` },
  ],
  invalid: [
    { name: "message read", code: `${CLIENT}async function run() { try { await save(); } catch (error) { notify(error.message); } }`, errors: error() },
    { name: "instanceof check", code: `${CLIENT}async function run() { try { await save(); } catch (error) { if (error instanceof Error) notify('x'); } }`, errors: error() },
    { name: "both reads in one catch report once", code: `${CLIENT}async function run() { try { await save(); } catch (e) { notify(e instanceof Error ? e.message : 'x'); } }`, errors: error() },
    { name: "namespace import call", code: `${CLIENT}async function run() { try { await api.remove(1); } catch (error) { notify(error.message); } }`, errors: error() },
    { name: "call without await", code: `${CLIENT}function run() { try { void save(); } catch (error) { notify(error.message); } }`, errors: error() },
    { name: "assertion around the error", code: `${CLIENT}async function run() { try { await save(); } catch (error) { notify((error as Error).message); } }`, errors: error() },
    { name: "optional chain read", code: `${CLIENT}async function run() { try { await save(); } catch (error) { notify(error?.message); } }`, errors: error() },
    { name: "promise catch handler", code: `${CLIENT}save().catch((error) => notify(error.message));`, errors: error() },
    { name: "promise then then catch", code: `${CLIENT}save().then(done).catch((error) => notify(error.message));`, errors: error() },
    { name: "aliased import", code: "'use client';\nimport { save as persist } from './form-actions';\nasync function run() { try { await persist(); } catch (error) { notify(error.message); } }", errors: error() },
    { name: "directive among prologue", code: `'use strict';\n'use client';\nimport { save } from './actions';\nasync function run() { try { await save(); } catch (error) { notify(error.message); } }`, errors: error() },
    { name: "destructured message", code: `${CLIENT}async function run() { try { await save(); } catch ({ message }) { notify(message); } }`, errors: error() },
    { name: "read in a nested callback of the catch", code: `${CLIENT}async function run() { try { await save(); } catch (error) { queue(() => notify(error.message)); } }`, errors: error() },
    { name: "typed catch parameter", code: `${CLIENT}async function run() { try { await save(); } catch (error: unknown) { notify(error.message); } }`, errors: error() },
    { name: "finally does not hide the read", code: `${CLIENT}async function run() { try { await save(); } catch (error) { notify(error.message); } finally { done(); } }`, errors: error() },
    { name: "toast and state setters beside the action", code: `${CLIENT}async function run() { try { await save(); toast.success('ok'); setOpen(false); router.refresh(); } catch (error) { notify(error.message); } }`, errors: error() },
    { name: "app actions alias folder", code: "'use client';\nimport { save } from '@/app/actions/user';\nasync function run() { try { await save(); } catch (error) { notify(error.message); } }", errors: error() },
    { name: "configured module", options: [{ actionModules: ["/mutations$"] }], code: "'use client';\nimport { save } from './mutations';\nasync function run() { try { await save(); } catch (error) { notify(error.message); } }", errors: error() },
    { name: "promise then rejection handler", code: `${CLIENT}save().then(done, (error) => notify(error.message));`, errors: error() },
    { name: "destructured message inside catch body", code: `${CLIENT}async function run() { try { await save(); } catch (error) { const { message } = error as Error; notify(message); } }`, errors: error() },
    { name: "computed destructured message in catch param", code: `${CLIENT}async function run() { try { await save(); } catch ({ ["message"]: msg }) { notify(msg); } }`, errors: error() },
    { name: "computed destructured message inside catch body", code: `${CLIENT}async function run() { try { await save(); } catch (error) { const { ["message"]: msg } = error as Error; notify(msg); } }`, errors: error() },
    { name: "promise finally then catch", code: `${CLIENT}save().finally(done).catch((error) => notify(error.message));`, errors: error() },
    { name: "promise then finally catch", code: `${CLIENT}save().then(done).finally(cleanup).catch((error) => notify(error.message));`, errors: error() },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-client-server-action-error-inspection"])).resolves.toBeGreaterThan(0);
});
