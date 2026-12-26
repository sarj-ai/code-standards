import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/agree-noun-with-count.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/app/rules.tsx";

const accepted = (name: string, code: string, path = filename) => ({ name, filename: path, code });
const fixedPlural = (name: string, code: string, ...found: readonly { count: string; plural: string }[]) => ({
  name,
  filename,
  code,
  errors: found.map((data) => ({ messageId: "fixedPlural", data })),
});
const builtPlural = (name: string, code: string, suffix: string) => ({
  name,
  filename,
  code,
  errors: [{ messageId: "builtPlural", data: { suffix } }],
});

ruleTester().run("agree-noun-with-count", rule, {
  valid: [
    accepted("a helper that chooses the noun", "const text = <p>{counted(rules.length, \"rule\")}</p>;"),
    accepted("whole words chosen from the count", "const text = `${rules.length} ${rules.length === 1 ? \"rule\" : \"rules\"}`;"),
    accepted("a branch that owns the singular", "const text = count === 1 ? \"1 rule\" : `${count} rules`;"),
    accepted("an early return that owns the singular", "function label(count: number) { if (count < 2) return \"\"; return `${count} rules`; }"),
    accepted("a count that is larger than another", "const text = found.length > shown.length ? `${found.length} rules` : null;"),
    accepted("a verb behind the count", "const text = <p>{rules.length} is the limit, {total} was the old one</p>;"),
    accepted("a noun behind a connective", "const text = `${done.length} of these rules`;"),
    accepted("a singular that ends in s", "const text = `${total} access, ${total} status, ${total} analysis`;"),
    accepted("a noun without a singular", "const text = `${total} news`;"),
    accepted("a value that is no count", "const text = `${provider} models`;"),
    accepted("a value from an unknown call", "const text = `${describe(rules.length)} rules`;"),
    accepted("a limit from a constant", "const text = `At most ${MAX_RULES} rules, ${LIMITS.maxRules} rules, ${RULES.length} rules`;"),
    accepted("a database interval", "const params = [`-${maxAgeDays} days`];"),
    accepted("a tagged template", "const query = sql`${ids.length} rows`;"),
    accepted("log lines and error messages", "log.info(`${rows.length} rows`); console.warn(`${rows.length} rows`); throw new RangeError(`${rows.length} rows`);"),
    accepted("elements that JSX joins without a space", "const text = <p>{rules.length}\n  rules</p>;"),
    accepted("class names", "const style = `${total} items-center`;"),
    accepted("a suffix that depends on something else", "const text = `rule${isPlural ? \"s\" : \"\"}`;"),
    accepted("the plural helper itself", "const counted = (count: number, noun: string) => `${count} ${noun}${count === 1 ? \"\" : \"s\"}`; function suffix(n: number) { return n === 1 ? \"\" : \"s\"; }"),
    accepted("a verb that agrees with the count", "const text = `${names.join()} need${names.length === 1 ? \"s\" : \"\"} attention, ${total} exceeds it`;"),
    accepted("a comparison that writes the count differently", "const text = page.rows?.length === 1 ? \"1 row\" : `${page.rows!.length} rows, ${page.rows?.length ?? 0} rows`;"),
    accepted("a switch case for one", "switch (rules.length) { case 1: show(\"1 rule\"); break; default: show(`${rules.length} rules`); }"),
    accepted("nested error text", "throw new HTTPException(400, { message: \"Got \" + `${rows.length} rows` });"),
    accepted("a text whose name starts like a count", "const text = `${countLabel} results`;"),
    accepted("a mean", "const text = `${kpis[\"avg_messages\"]} messages`;"),
    accepted("an interval with a counted name", "const query = `now() - interval '${dayCount} days'`;"),
    accepted("elements passed as children", "const text = <p>{props.children} children</p>;"),
    accepted("a test file", "const text = `${rules.length} rules`;", "src/app/rules.test.tsx"),
    accepted("a script", "const text = `${rules.length} rules`;", "scripts/report.ts"),
  ],
  invalid: [
    fixedPlural("a length in a template", "const text = `${rules.length} rules`;", { count: "rules.length", plural: "rules" }),
    fixedPlural("a size with describing words", "const text = `${ids.size} live phone numbers left`;", { count: "ids.size", plural: "live phone numbers" }),
    fixedPlural("a formatted count", "const text = `${formatCount(page.totalCount ?? 0)} clients, ${String(row_count)} rows, ${total.toLocaleString(\"en-US\")} calls`;",
      { count: "page.totalCount", plural: "clients" }, { count: "row_count", plural: "rows" }, { count: "total", plural: "calls" }),
    fixedPlural("a value named after the noun", "const text = <p>{usage.failedCalls} calls</p>;", { count: "usage.failedCalls", plural: "calls" }),
    fixedPlural("a value whose name contains the noun", "const text = `${live[\"messages_last_hour\"]} messages`;", { count: "live[\"messages_last_hour\"]", plural: "messages" }),
    fixedPlural("arithmetic and a loop on the same count", "for (let i = 0; i < rules.length; i += 1) { show(rules.length - 1); show(`${rules.length} rules`); }", { count: "rules.length", plural: "rules" }),
    fixedPlural("a count of days", "const text = <p>{buckets.length} days</p>;", { count: "buckets.length", plural: "days" }),
    fixedPlural("text on the next line", "const text = <p>{rules.length}{\" \"}\n  rules</p>;", { count: "rules.length", plural: "rules" }),
    fixedPlural("a count in its own element", "const text = <><b>{rules.length}</b> rules</>;", { count: "rules.length", plural: "rules" }),
    fixedPlural("an irregular plural", "const text = `${total} people`;", { count: "total", plural: "people" }),
    fixedPlural("a check for zero", "const text = count > 0 ? `${count} rules` : \"None\";", { count: "count", plural: "rules" }),
    builtPlural("an added s", "const text = `${count} rule${count === 1 ? \"\" : \"s\"}`;", "s"),
    builtPlural("an added es", "const text = <p>{count} match{count !== 1 ? \"es\" : \"\"}</p>;", "es"),
    builtPlural("an s for more than one, which is wrong for zero", "const text = `${count} rule${count > 1 ? \"s\" : \"\"}`;", "s"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["agree-noun-with-count"])).resolves.toBeGreaterThan(0);
});
