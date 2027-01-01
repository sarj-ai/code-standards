import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-required-private-parameters.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const REACT = `
declare global { namespace JSX { interface IntrinsicElements { p: { children?: unknown } } interface Element {} } }
declare const tone: string;
declare const maybeTone: string | undefined;
`;
const checked = mkdtempSync(join(tmpdir(), "private-parameters-checked-"));
afterAll(() => rmSync(checked, { recursive: true, force: true }));
writeFileSync(join(checked, "tsconfig.json"), JSON.stringify({ compilerOptions: { strict: true, noUncheckedIndexedAccess: true, jsx: "preserve", types: [] } }));
const CHECKED = join(checked, "greet.ts");
const error = (messageId: string, name: string) => ({ messageId, data: { name } });
const unusedAbsence = (name: string, absence: string) => ({ messageId: "unusedAbsence", data: { name, absence } });
const component = (name: string, code: string) => ({ name, code: `${REACT}${code}`, filename: join(checked, "badge.tsx") });

ruleTester({ cwd: FIXTURES }).run(
  "prefer-required-private-parameters",
  rule,
  typed({
    valid: [
      {
        filename: CHECKED,
        name: "types are off",
        code: 'function greet(name = "you") { return name; }\nexport const first = greet("Mona");',
        settings: { sarj: { typeAware: false } },
      },
      { filename: CHECKED, name: "one call uses the default", code: 'function greet(name = "you") { return name; }\nexport const both = [greet("Mona"), greet()];' },
      { filename: CHECKED, name: "one call passes the option", code: "function greet(name?: string) { return name; }\nexport const both = [greet(\"Mona\"), greet()];" },
      { filename: CHECKED, name: "a passed value may be undefined", code: 'function greet(name = "you") { return name; }\nexport const hello = (name?: string) => greet(name);' },
      { filename: CHECKED, name: "undefined asks for the default", code: 'function greet(name = "you") { return name; }\nexport const hello = greet(undefined);' },
      { filename: CHECKED, name: "a non-null assertion is not proof", code: 'function greet(name = "you") { return name; }\nexport const hello = (name?: string) => greet(name!);' },
      { filename: CHECKED, name: "an any value may be undefined", code: 'function greet(name = "you") { return name; }\nexport const hello = (name: any) => greet(name);' },
      { filename: CHECKED, name: "a generic value may be undefined", code: "function keep<T>(value: T, other?: T) { return other ?? value; }\nexport function pair<T>(value: T) { return keep(value, value); }" },
      { filename: CHECKED, name: "a void result is undefined", code: "function keep(value?: void) { return value; }\nexport const hello = (log: () => void) => keep(log());" },
      { filename: CHECKED, name: "an exported function has other callers", code: 'export function greet(name = "you") { return name; }\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "a separately exported function has other callers", code: 'function greet(name = "you") { return name; }\nconst hello = greet("Mona");\nexport { greet, hello };' },
      { filename: CHECKED, name: "a function used as a value has unknown callers", code: 'function greet(name = "you") { return name; }\nexport const all = [greet("Mona"), ...["Sara"].map(greet)];' },
      { filename: CHECKED, name: "a spread hides positions", code: 'function greet(name = "you") { return name; }\nexport const hello = (names: [string]) => greet(...names);' },
      { filename: CHECKED, name: "a function that only calls itself has no caller to learn from", code: 'function greet(name = "you"): string { return greet(name); }\nexport {};' },
      { filename: CHECKED, name: "arguments sees what was left out", code: 'function greet(name = "you") { return arguments.length > 0 ? name : ""; }\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "a this parameter shifts positions", code: 'function greet(this: void, name = "you") { return name; }\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "an annotated variable has a second contract", code: 'const greet: (name?: string) => string = (name = "you") => name;\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "the body clears the parameter", code: "function greet(name?: string) { const first = name; name = undefined; return [first, name]; }\nexport const hello = greet(\"Mona\");" },
      { filename: CHECKED, name: "a required parameter can't follow an optional one", code: "function greet(title?: string, name?: string) { return [title, name]; }\nexport const hello = (title?: string) => greet(title, \"Mona\");" },
      { filename: CHECKED, name: "a time limit stays visible", code: "function wait(timeoutMs = 5) { return timeoutMs; }\nexport const hello = wait(10);" },
      { filename: CHECKED, name: "an identity stays visible", code: 'function load(organizationId = "sarj") { return organizationId; }\nexport const hello = load("other");' },
      { filename: CHECKED, name: "another file can call a script's function", code: 'function greet(name = "you") { return name; }\ngreet("Mona");' },
      { filename: CHECKED, name: "generated source", code: '// @generated\nfunction greet(name = "you") { return name; }\nexport const hello = greet("Mona");' },
      { name: "JavaScript has no types", code: 'function greet(name = "you") { return name; }\nexport const hello = greet("Mona");', filename: join(checked, "greet.js") },
      component("one element leaves the prop out", 'function Badge({ tone = "info" }: { tone?: string }) { return <p>{tone}</p>; }\nexport const both = () => [<Badge tone={tone} />, <Badge />];'),
      component("a prop may be undefined", 'function Badge({ tone = "info" }: { tone?: string }) { return <p>{tone}</p>; }\nexport const one = () => <Badge tone={maybeTone} />;'),
      component("a spread hides props", 'function Badge({ tone = "info" }: { tone?: string }) { return <p>{tone}</p>; }\nexport const one = (rest: { tone?: string }) => <Badge tone={tone} {...rest} />;'),
      component("an exported component", 'export function Badge({ tone = "info" }: { tone?: string }) { return <p>{tone}</p>; }\nexport const one = () => <Badge tone={tone} />;'),
      component("a component passed as a value", 'function Badge({ tone = "info" }: { tone?: string }) { return <p>{tone}</p>; }\nexport const one = () => [Badge, <Badge tone={tone} />];'),
      component("a props type with a second use", 'interface Props { tone?: string }\nfunction Badge({ tone = "info" }: Props) { return <p>{tone}</p>; }\nexport const one = (props: Props) => [props, <Badge tone={tone} />];'),
      component("an exported props type", 'export interface Props { tone?: string }\nfunction Badge({ tone = "info" }: Props) { return <p>{tone}</p>; }\nexport const one = () => <Badge tone={tone} />;'),
      component("React owns children, key and ref", "function Badge({ children }: { children?: string; ref?: string }) { return <p>{children}</p>; }\nexport const one = () => <Badge>Hi</Badge>;"),
      { filename: CHECKED, name: "an assertion adds undefined", code: 'function greet(name = "you") { return name; }\nexport const hello = greet("Mona" as string | undefined);' },
      { filename: CHECKED, name: "an unknown value", code: 'function greet(name = "you") { return name; }\nexport const hello = (name: unknown) => greet(name as string);' },
      { filename: CHECKED, name: "a reserved suffix word", code: 'function load(recordId = 1, retryMs = 5) { return recordId + retryMs; }\nexport const one = load(2, 6);' },
      { filename: CHECKED, name: "an optional identity that stays blocks the next parameter", code: 'function load(userId?: string, name?: string) { return [userId, name]; }\nexport const one = load("a", "b");' },
      { filename: CHECKED, name: "an overloaded function", code: 'function greet(): string;\nfunction greet(name: string): string;\nfunction greet(name = "you") { return name; }\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "a function that can be replaced", code: 'let greet = (name = "you") => name;\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "a default export", code: 'export default function greet(name = "you") { return name; }\nexport const hello = greet("Mona");' },
      component("an element that no use gives the prop, since a parent can inject it", 'function Badge({ tone }: { tone?: string }) { return <p>{tone}</p>; }\nexport const one = () => <Badge />;'),
      component("a component that only renders itself", 'function Badge({ tone }: { tone?: string }) { return <Badge tone="x" />; }\nexport {};'),
      component("the body clears a prop", 'function Badge({ tone }: { tone?: string }) { const first = tone; tone = undefined; return <p>{[first, tone]}</p>; }\nexport const one = () => <Badge tone="x" />;'),
      component("the body deletes a prop", 'function Badge(props: { tone?: string }) { delete props.tone; return <p />; }\nexport const one = () => <Badge tone="x" />;'),
      component("the body replaces the props", 'function Badge(props: { tone?: string }) { props = {}; return <p>{props.tone}</p>; }\nexport const one = () => <Badge tone="x" />;'),
      component("a props type that is the default export", 'export default interface Props { tone?: string }\nfunction Badge({ tone }: Props) { return <p>{tone}</p>; }\nexport const one = () => <Badge tone="x" />;'),
      component("a props interface declared twice", 'interface Props { tone?: string }\ninterface Props { size?: number }\nfunction Badge({ tone }: Props) { return <p>{tone}</p>; }\nexport const one = () => <Badge tone="x" />;'),
      { filename: CHECKED, name: "an intersection of generic values", code: 'function keep(value?: unknown) { return value; }\nexport function both<T, U>(value: T & U) { return keep(value); }' },
      { filename: CHECKED, name: "a generic field", code: 'function keep(value?: unknown) { return value; }\nexport function read<T, K extends keyof T>(value: T, key: K) { return keep(value[key]); }' },
      { filename: CHECKED, name: "an unresolved conditional type", code: 'function keep(value?: unknown) { return value; }\nexport function read<T>(value: T extends string ? T : undefined) { return keep(value); }' },
      { filename: CHECKED, name: "reserved words in the plural and after an acronym", code: 'function load(userIds = [1], URLTimeout = 2) { return [userIds, URLTimeout]; }\nexport const one = load([3], 4);' },
      { filename: CHECKED, name: "one call passes null", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const both = [greet("Mona"), greet(null)];' },
      { filename: CHECKED, name: "a passed value may be null", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const hello = (name: string | null) => greet(name);' },
      { filename: CHECKED, name: "a passed value may be the undefined the type names", code: 'function greet(name: string | undefined) { return name ?? "you"; }\nexport const hello = (names: string[]) => greet(names[0]);' },
      { filename: CHECKED, name: "dropping only null would save no branch", code: 'function greet(name: string | null | undefined) { return name ?? "you"; }\nexport const hello = (name?: string) => greet(name);' },
      { filename: CHECKED, name: "a non-null assertion does not prove that null is never passed", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const hello = (name: string | null) => greet(name!);' },
      { filename: CHECKED, name: "an any value may be null", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const hello = (name: any) => greet(name);' },
      { filename: CHECKED, name: "a generic value may be null", code: "function keep<T>(value: T | null) { return value; }\nexport function first<T>(value: T) { return keep(value); }" },
      { filename: CHECKED, name: "an optional parameter that may get undefined keeps its null", code: "function greet(name?: string | null) { return name; }\nexport const hello = (name?: string) => greet(name);" },
      { filename: CHECKED, name: "a named type keeps its null", code: 'type Name = string | null;\nfunction greet(name: Name) { return name ?? "you"; }\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "the body clears a nullable parameter", code: "function greet(name: string | null) { const first = name; name = null; return [first, name]; }\nexport const hello = greet(\"Mona\");" },
      { filename: CHECKED, name: "an exported function may get null elsewhere", code: 'export function greet(name: string | null) { return name ?? "you"; }\nexport const hello = greet("Mona");' },
      { filename: CHECKED, name: "a missing identity stays visible", code: 'function load(organizationId: string | null) { return organizationId; }\nexport const hello = load("sarj");' },
      { filename: CHECKED, name: "a recursive call passes null", code: "function last(name: string | null): string | null { return name === null ? null : last(null); }\nexport const hello = last(\"Mona\");" },
      { filename: CHECKED, name: "an optional parameter that some call leaves out keeps its null", code: "function greet(name?: string | null) { return name; }\nexport const both = [greet(\"Mona\"), greet()];" },
      component("one element passes null", 'function Badge({ tone }: { tone: string | null }) { return <p>{tone}</p>; }\nexport const both = () => [<Badge tone={tone} />, <Badge tone={null} />];'),
      component("a prop may be the undefined its type names", 'function Badge({ tone }: { tone: string | undefined }) { return <p>{tone}</p>; }\nexport const one = () => <Badge tone={maybeTone} />;'),
      { filename: CHECKED, name: "a named function expression has a second name", code: 'const greet = function again(name = "you"): string { return name; };\nexport const hello = greet("Mona");' },
    ],
    invalid: [
      { filename: CHECKED, name: "a default no call uses", code: 'function greet(name = "you") { return name; }\nexport const both = [greet("Mona"), greet("Sara")];', errors: [error("unusedDefault", "name")] },
      { filename: CHECKED, name: "null does not ask for the default", code: 'function greet(name: string | null = "you") { return name; }\nexport const hello = (name: string | null) => greet(name);', errors: [error("unusedDefault", "name")] },
      { filename: CHECKED, name: "a value narrowed before the call", code: 'function greet(name = "you") { return name; }\nexport const hello = (name?: string) => name === undefined ? "" : greet(name);', errors: [error("unusedDefault", "name")] },
      { filename: CHECKED, name: "an optional parameter every call fills", code: "const greet = (name?: string) => name;\nexport const hello = greet(\"Mona\");", errors: [error("unusedOptional", "name")] },
      { filename: CHECKED, name: "a parameter no call passes", code: 'function greet(name: string, mark = "!") { return name + mark; }\nexport const hello = greet("Mona");', errors: [error("neverPassed", "mark")] },
      { filename: CHECKED, name: "a whole object default", code: "function make({ size }: { size: number } = { size: 1 }) { return size; }\nexport const one = make({ size: 2 });", errors: [error("unusedDefault", "options")] },
      { filename: CHECKED, name: "a recursive call passes it too", code: "function depth(node: object[], seen = 0): number { return seen > 3 ? seen : depth(node, seen + 1); }\nexport const one = depth([], 0);", errors: [error("unusedDefault", "seen")] },
      { filename: CHECKED, name: "both optional parameters are filled", code: "function greet(title?: string, name?: string) { return [title, name]; }\nexport const hello = greet(\"Dr\", \"Mona\");", errors: [error("unusedOptional", "title"), error("unusedOptional", "name")] },
      { filename: CHECKED, name: "a default before it does not block", code: 'function greet(title = "Dr", name = "Mona") { return [title, name]; }\nexport const hello = (title?: string) => greet(title, "Sara");', errors: [error("unusedDefault", "name")] },
      { name: "test helpers count", code: 'function greet(name = "you") { return name; }\nexport const hello = greet("Mona");', filename: join(checked, "greet.test.ts"), errors: [error("unusedDefault", "name")] },
      { filename: CHECKED, name: "names that only contain a reserved word's letters", code: "function draw(delimiter = 1, author = 2) { return delimiter + author; }\nexport const one = draw(3, 4);", errors: [error("unusedDefault", "delimiter"), error("unusedDefault", "author")] },
      { filename: CHECKED, name: "null that no call passes", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const both = [greet("Mona"), greet("Sara")];', errors: [unusedAbsence("name", "null")] },
      { filename: CHECKED, name: "undefined that no call passes", code: 'function greet(name: string | undefined) { return name ?? "you"; }\nexport const hello = (name?: string) => name === undefined ? "" : greet(name);', errors: [unusedAbsence("name", "undefined")] },
      { filename: CHECKED, name: "neither null nor undefined is passed", code: 'function greet(name: string | null | undefined) { return name ?? "you"; }\nexport const hello = greet("Mona");', errors: [unusedAbsence("name", "null or undefined")] },
      { filename: CHECKED, name: "an optional parameter in front does not block a narrower type", code: 'function greet(title: string | null, name?: string) { return [title, name]; }\nexport const both = [greet("Dr"), greet("Dr", "Mona")];', errors: [unusedAbsence("title", "null")] },
      { filename: CHECKED, name: "a nullable parameter in front does not block the next one", code: 'function greet(title: string | null, mark = "!") { return [title, mark]; }\nexport const hello = (title: string | null) => greet(title, "?");', errors: [error("unusedDefault", "mark")] },
      { filename: CHECKED, name: "an always passed option is required first", code: 'function greet(name?: string | null) { return name; }\nexport const hello = greet("Mona");', errors: [error("unusedOptional", "name")] },
      { ...component("a prop that is never null", 'interface Props { readonly tone: string | null }\nfunction Badge({ tone }: Props) { return <p>{tone}</p>; }\nexport const both = () => [<Badge tone="ok" />, <Badge tone={tone} />];'), errors: [unusedAbsence("tone", "null")] },
      { ...component("props written in the signature", 'function Badge({ tone = "info", big, loud }: { tone?: string; big?: boolean; loud?: boolean }) { return <p>{[tone, big, loud]}</p>; }\nexport const both = () => [<Badge tone="ok" big></Badge>, <Badge tone={tone} big={false} />];'), errors: [error("unusedDefault", "tone"), error("unusedOptional", "big")] },
      { filename: CHECKED, name: "a reserved default does not block the next parameter", code: 'function load(userId = "a", name?: string) { return [userId, name]; }\nexport const one = load("b", "c");', errors: [error("unusedOptional", "name")] },
      { ...component("a prop after one that stays optional", 'function Badge({ size, tone }: { size?: number; tone?: string }) { return <p>{[size, tone]}</p>; }\nexport const both = () => [<Badge size={1} tone="x" />, <Badge tone="y" />];'), errors: [error("unusedOptional", "tone")] },
      { filename: CHECKED, name: "a branded string", code: 'type Name = string & { readonly brand: "name" };\nfunction greet(name?: string) { return name; }\nexport const hello = (name: Name) => greet(name);', errors: [error("unusedOptional", "name")] },
      { ...component("a private props interface", 'interface Props { readonly tone?: string }\nfunction Badge({ tone: color = "info" }: Readonly<Props>) { return <p>{color}</p>; }\nexport const one = () => <Badge tone={tone} />;'), errors: [error("unusedDefault", "tone")] },
      { ...component("a private props alias read as an object", "type Props = { tone?: string };\nconst Badge = (props: Props) => <p>{props.tone}</p>;\nexport const one = () => <Badge tone={tone} />;"), errors: [error("unusedOptional", "tone")] },
    ],
  }),
);

ruleTester({ cwd: FIXTURES }).run("prefer-required-private-parameters without noUncheckedIndexedAccess", rule, typed({
  valid: [
      { name: "an indexed item may be missing", code: 'function greet(name = "you") { return name; }\nexport const hello = (names: string[]) => greet(names[0]);' },
      { name: "a stored item hides that it may be missing", code: 'function greet(name = "you") { return name; }\nexport const hello = (names: string[]) => { const first = names[0]; return greet(first); };' },
      { name: "a destructured item", code: 'function greet(name = "you") { return name; }\nexport const hello = ([first]: string[]) => greet(first);' },
      { name: "a record field", code: 'function greet(name = "you") { return name; }\nexport const hello = (names: Record<string, string>) => greet(names.first);' },
      { name: "the branch for null also catches a missing item", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const hello = (names: string[]) => greet(names[0]);' },
      { name: "an item behind a written undefined may be missing", code: 'function greet(name: string | undefined) { return name ?? "you"; }\nexport const hello = (names: string[]) => { const first = names[0]; return greet(first); };' },
      { name: "a branch reads an item", code: 'function greet(name = "you") { return name; }\nexport const hello = (names: string[], ok: boolean) => greet(ok ? names[0] : "x");' },
  ],
  invalid: [
    { name: "a literal needs no such option", code: 'function greet(name = "you") { return name; }\nexport const hello = greet("Mona");', errors: [error("unusedDefault", "name")] },
    { name: "a literal is never null", code: 'function greet(name: string | null) { return name ?? "you"; }\nexport const hello = greet("Mona");', errors: [unusedAbsence("name", "null")] },
  ],
}));

const solution = mkdtempSync(join(tmpdir(), "private-parameters-solution-"));
afterAll(() => rmSync(solution, { recursive: true, force: true }));
writeFileSync(join(solution, "tsconfig.json"), JSON.stringify({
  files: [],
  references: [{ path: "./tsconfig.loose.json" }, { path: "./tsconfig.strict.json" }],
}));
const INDEXED = 'function greet(name = "you") { return name; }\nexport const hello = (names: string[]) => [greet("Mona"), names[0] && greet(names[0])];';
for (const [name, strict] of [["loose", false], ["strict", true]] as const) {
  writeFileSync(join(solution, `tsconfig.${name}.json`), JSON.stringify({
    compilerOptions: { composite: true, strict, noUncheckedIndexedAccess: true, types: [] },
    files: [`${name}.ts`],
  }));
  writeFileSync(join(solution, `${name}.ts`), INDEXED);
}

ruleTester({ cwd: FIXTURES }).run("prefer-required-private-parameters in referenced projects", rule, typed({
  valid: [{ name: "without strictNullChecks no type rules out undefined", filename: join(solution, "loose.ts"), code: INDEXED }],
  invalid: [{ name: "a checked item with noUncheckedIndexedAccess", filename: join(solution, "strict.ts"), code: INDEXED, errors: [error("unusedDefault", "name")] }],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-required-private-parameters"])).resolves.toBeGreaterThan(0);
});
