import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-one-sided-normalized-comparison.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "oneSidedNormalization" }];

ruleTester().run("no-one-sided-normalized-comparison", rule, {
  valid: [
    { name: "changed-from-input test", code: "const key = f(k);\nconst renamed = normalizeName(k) !== k;" },
    { name: "binding of the normalized input", code: "const next = existing ? key : normalizeName(key);\nconst renamed = key !== next;" },
    { name: "ref holding earlier output", code: "const text = serializeState(s);\nconst same = text === last.current;" },
    { name: "both normalized", code: "const same = normalize(a) === normalize(b);" },
    { name: "neither normalized", code: "const same = a === b;" },
    { name: "against a literal", code: "const empty = normalize(a) === '';" },
    { name: "against null", code: "const none = normalize(a) === null;" },
    { name: "against undefined", code: "const none = normalize(a) !== undefined;" },
    { name: "against a number", code: "const n = normalizeCount(a) == 0;" },
    { name: "const initialised from the normalizer", code: "const wanted = normalize(draft);\nconst same = wanted === normalize(saved);\nconst again = wanted === normalize(other);" },
    { name: "other side bound to a normalizer", code: "function f(draft, saved) { const description = normalize(draft); return description === normalize(saved); }" },
    { name: "other side is a normalized const", code: "const normalizedSaved = load();\nconst same = normalize(a) === normalizedSaved;" },
    { name: "canonical name", code: "const same = canonicalSaved === normalize(a);" },
    { name: "member named normalized", code: "const same = props.normalizedSaved === normalize(a);" },
    { name: "canonical resolver is not a string normalizer", code: "const same = canonicalSymbol(a) === other;" },
    { name: "variable named like a normalizer", code: "const canonical = pick(group);\nconst same = candidate === canonical;" },
    { name: "different normalizers both sides", code: "const same = normalizeA(a) === serializeB(b);" },
    { name: "normalizer inside the other operand", code: "const same = normalize(a) === items.map((x) => normalize(x)).join(',');" },
    { name: "relational operator", code: "const less = normalize(a) < b;" },
    { name: "unrelated call", code: "const same = trim(a) === b;" },
    { name: "JSON.stringify is not a normalizer", code: "const same = JSON.stringify(a) === b;" },
    { name: "test file", filename: "src/a.test.ts", code: "const same = normalize(a) === b;" },
    { name: "custom normalizer pattern", options: [{ normalizers: "^clean$" }], code: "const same = normalize(a) === b;" },
    { name: "member of a normalized value", code: "const same = normalize(a).length === b.length;" },
    { name: "enum member", code: "const admin = normalizeRole(r) === Role.Admin;" },
    { name: "constant name", code: "const ACTIVE = 'active';\nconst on = normalizeStatus(s) === ACTIVE;" },
    { name: "uppercase imported constant", code: "import { ACTIVE } from './status';\nconst on = normalizeStatus(s) === ACTIVE;" },
    { name: "imported lowercase name", code: "import { kind } from './kinds';\nconst on = normalizeStatus(s) === kind;" },
    { name: "const string binding", code: "const kind = 'a';\nconst on = normalizeStatus(s) === kind;" },
    { name: "typeof a normalized value", code: "const ok = typeof normalize(a) === kind;" },
    { name: "length of a filtered match list", code: "const matches = items.filter((i) => normalize(i) === normalize(q));\nconst full = matches.length === count;" },
    { name: "normalizer wrapped in another call", code: "const same = fmt(normalize(a)) === b;" },
    { name: "helper with both normalized", code: "const same = isEqual(normalize(a), normalize(b));" },
    { name: "helper with neither normalized", code: "const same = isEqual(a, b);" },
    { name: "helper against a constant", code: "const same = isEqual(normalize(a), Mode.Light);" },
  ],
  invalid: [
    { name: "optional call", code: "const same = normalize?.(a) === b;", errors: flagged },
    { name: "awaited normalizer", code: "async function f() { return (await normalize(a)) === b; }", errors: flagged },
    { name: "normalized left", code: "const same = normalize(a) === b;", errors: flagged },
    { name: "normalized right", code: "const same = a === normalize(b);", errors: flagged },
    { name: "not equal", code: "const dirty = normalize(draft) !== saved;", errors: flagged },
    { name: "loose equality", code: "const same = normalize(a) == b;", errors: flagged },
    { name: "member comparand", code: "const same = normalize(a) === props.saved;", errors: flagged },
    { name: "member normalizer", code: "const same = utils.normalizeName(a) === b;", errors: flagged },
    { name: "serialize", code: "const same = serializeFilters(a) === saved;", errors: flagged },
    { name: "british spelling", code: "const same = normalise(a) === b;", errors: flagged },
    { name: "assertion wrapper", code: "const same = (normalize(a) as string) === b;", errors: flagged },
    { name: "method call", code: "const same = a.normalize() === b;", errors: flagged },
    { name: "const bound to a plain value", code: "const saved = load();\nconst same = normalize(a) === saved;", errors: flagged },
    { name: "const bound to a normalizer on the other side only", code: "const draft = normalize(a);\nconst same = draft === saved;", errors: flagged },
    { name: "inside a condition", code: "if (!isPending && normalize(draft) !== saved) save();", errors: flagged },
    { name: "template operand", code: "const same = normalize(a) === `${b}`;", errors: flagged },
    { name: "custom normalizer pattern", options: [{ normalizers: "^clean$" }], code: "const same = clean(a) === b;", errors: flagged },
    { name: "isEqual helper", code: "const same = isEqual(normalize(a), b);", errors: flagged },
    { name: "member deepEqual helper", code: "const same = _.deepEqual(a, normalizeName(b));", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-one-sided-normalized-comparison"])).resolves.toBeGreaterThan(0);
});
