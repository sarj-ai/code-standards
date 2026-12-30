import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-async-reduce.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const accepted = (name: string, code: string) => ({ name, code });
const reported = (name: string, code: string) => ({ name, code, errors: [{ messageId: "loop" }] });

ruleTester().run("no-async-reduce", rule, {
  valid: [
    accepted("a loop with await", "async function f(ids) { for (const id of ids) { const failure = await remove(id); if (failure) return failure; } }"),
    accepted("a plain sum", "const total = prices.reduce((sum, price) => sum + price, 0);"),
    accepted("an async callback elsewhere", "const all = await Promise.all(ids.map(async (id) => load(id)));"),
    accepted("a stream that awaits the accumulator itself", "const size = await stream.reduce(async (total, part) => total + await measure(part), 0);"),
    accepted("a catch that is no promise", "const safe = fallbacks.reduce((schema, fallback) => schema.catch(fallback), base);"),
    accepted("a list that holds the accumulator", "const nested = ids.reduce((inner, id) => [inner, id], []);"),
    accepted("a destructured accumulator", "const size = await stream.reduce(async ([total], part) => [total + part.length], [0]);"),
    accepted("another method on the accumulator", "const names = rows.reduce((found, row) => found.concat(row.name), []);"),
    accepted("another method with an async callback", "ids.forEach(async (previous, id) => { await previous; });"),
    accepted("an unused accumulator in a plain callback", "const last = ids.reduce((_, id) => id);"),
    accepted("the item is a promise, not the accumulator", "const n = jobs.reduce((count, job) => { job.then(log); return count + 1; }, 0);"),
    { ...accepted("a generated file", "ids.reduce(async (previous, id) => { await previous; await remove(id); }, start);"), filename: "src/client.gen.ts" },
    accepted("a plain callback without parameters", "const last = ids.reduce(() => next(), 0);"),
    accepted("a callback from another module", "import { step } from './step'; ids.reduce(step, Promise.resolve());"),
  ],
  invalid: [
    reported("a loop in disguise", "await labels.reduce(async (previous, label) => { await previous; await store(label); }, Promise.resolve());"),
    reported("counted turns", "await Array.from({ length: limit }).reduce<Promise<Progress>>(async (previous) => { const progress = await previous; return progress.idle ? progress : next(progress); }, start);"),
    reported("no early exit", "ids.reduce(async (previous, id) => (await previous) ?? (await remove(id)), Promise.resolve(null));"),
    reported("a then chain", "steps.reduce((chain, step) => chain.then(() => step()), Promise.resolve());"),
    reported("a catch before then", "steps.reduce((chain, step) => chain.catch(log).then(step), Promise.resolve());"),
    reported("a wait through Promise.all", "ids.reduce(async (previous, id) => { const [total, found] = await Promise.all([previous, count(id)]); return total + found; }, Promise.resolve(0));"),
    reported("a cast before then", "steps.reduce((chain, step) => (chain as Promise<void>).then(step), Promise.resolve());"),
    reported("an accumulator nobody waits for", "ids.reduce(async (_, id) => { await remove(id); }, Promise.resolve());"),
    reported("a callback without parameters", "ids.reduce(async () => { await tick(); }, Promise.resolve());"),
    reported("from the right, with a function expression", "ids?.reduceRight(async function (previous, id) { await previous; await remove(id); }, undefined);"),
    reported("a named local function", "async function step(previous, id) { await previous; await remove(id); } await ids.reduce(step, Promise.resolve());"),
    reported("a local constant", "const step = async (previous, id) => { await previous; await remove(id); }; await ids.reduce(step, Promise.resolve());"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-async-reduce"])).resolves.toBeGreaterThan(0);
});
