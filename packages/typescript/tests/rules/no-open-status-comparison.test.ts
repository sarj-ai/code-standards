import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-open-status-comparison.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const ERROR = { messageId: "noOpenStatusComparison" } as const;
const OPEN_STATUS = 'declare const row: { status: string }; row.status === "ready";';

ruleTester({ cwd: FIXTURES }).run(
  "no-open-status-comparison",
  rule,
  typed({
    valid: [
      {
        name: "an empty string asks whether a state is set",
        code: `
        declare const row: { status: string };
        const set = row.status !== "" && "" !== row.status;
        switch (row.status) { case "": break; }
      `,
      },
      {
        name: "a boundary check that returns the literal it compared",
        code: `
        declare const row: { status: string; kind: string };
        const status = row.status === "expired" ? "expired" : "active";
        const known = row.status === "live" ? "live" : undefined;
        const kind = "audio" === row.kind ? "audio" : row.kind === "video" ? "video" : null;
      `,
      },
      {
        name: "unavailable type information",
        code: OPEN_STATUS,
        settings: { sarj: { typeAware: false } },
      },
      { name: "test source is out of scope", code: OPEN_STATUS, filename: "status.test.ts" },
      {
        name: "ordinary variable is not a member binding",
        code: 'declare const status: string; status === "ready";',
      },
      {
        name: "only plain string and nullable string qualify",
        code: `
        declare const row: { status: string | number; outcome: unknown; stage: \`stage-\${string}\`; state: string & { readonly brand: unique symbol } };
        row.status === "ready";
        row.outcome === "ready";
        row.stage === "stage-ready";
        row.state === "ready";
      `,
      },
      {
        name: "Clerk verification status is a wire field",
        code: `
        interface ClerkEmailAddressLike {
          emailAddress?: string | null;
          verification?: { status?: string | null } | null;
        }
        declare const email: ClerkEmailAddressLike | null | undefined;
        email?.verification?.status !== "verified";
      `,
      },
      {
        name: "Ashby application status passes through the auto-archive service port",
        code: `
        interface IAshbyClient { changeStage(id: string): void }
        interface Services {
          ashby: Pick<IAshbyClient, "changeStage"> & {
            getApplicationInfo(id: string): Promise<{ archivedAt: string | null; status: string | null } | null>;
          };
        }
        declare const services: Services;
        async function handle(id: string) {
          const app = await services.ashby.getApplicationInfo(id);
          return app && (app.archivedAt !== null || app.status === "Archived" || app.status === "Hired");
        }
      `,
      },
      {
        name: "Ashby application info retains the provider status",
        code: `
        interface IAshbyClient { getApplicationInfo(id: string): Promise<ApplicationInfo | null> }
        interface ApplicationInfo { archivedAt: string | null; status: string | null }
        declare const ashby: IAshbyClient;
        async function archive(id: string) {
          const info = await ashby.getApplicationInfo(id);
          return info && (info.archivedAt !== null || info.status === "Archived" || info.status === "Hired");
        }
      `,
      },
      {
        name: "the Ashby archive read port passes through the provider status",
        code: `
        interface IAshbyClient { getApplicationArchiveState(id: string): Promise<ApplicationArchiveState | null> }
        interface ApplicationArchiveState { status: string | null; terminalAt: string | null }
        declare const deps: { readApplication(id: string): Promise<ApplicationArchiveState | null> };
        async function read(id: string) {
          const application = await deps.readApplication(id);
          return application && (application.status === "Active" || application.status === "Lead");
        }
      `,
      },
      {
        name: "GitHub pull request identity keeps the provider state",
        code: `
          interface PullRequest {
            number: number; baseRefOid: string; headRefOid: string;
            baseRepository: string | undefined; state: string;
          }
          declare const pull: PullRequest;
          pull.state === "open";
        `,
      },
      {
        name: "GitHub REST pull rows keep the provider state",
        code: `
          interface PullRequest {
            number: number; 'created_at': unknown; base: { ref: string };
            head: { ref: string }; labels: string[]; state: string;
          }
          declare const latest: { data: PullRequest };
          latest.data.state !== "open";
        `,
      },
      {
        name: "Slack snippet files retain the payload mode",
        code: `
          function isSlackSnippetFile(file: { mode?: string; filetype?: string }) {
            return file.mode === "snippet" || file.filetype?.toLowerCase() === "snippet";
          }
        `,
      },
      {
        name: "Ashby directory applications retain the payload status",
        code: `
          interface AshbyDirectoryApplication {
            candidateId: string; stageId: string | null; stageTitle: string | null;
            archivedAt: string | null; status: string;
          }
          declare const item: AshbyDirectoryApplication;
          item.stageId && item.status === "Active" && !item.archivedAt;
        `,
      },
    ],
    invalid: [
      {
        name: "a state is still compared after the test for an empty string",
        code: 'declare const row: { status: string }; row.status !== "" && row.status === "live";',
        errors: [{ ...ERROR, column: 61 }],
      },
      ...[
        'row.status === "done" ? "Done" : "Open"',
        'row.status !== "done" ? "done" : "open"',
        'row.status === "done" ? "done" : row.status',
        'row.status === "done" ? "done" : other',
        'row.status === "done" ? "done" : (row.status as "open")',
        'row.status === "done" ? "done" : String(row.status)',
        'row.status === "done" ? "done" : `${row.status}`',
        'row.status === "done" ? "done" : flag ? row.status : "open"',
        'flag ? "done" : row.status === "done"',
        'flag ? row.status === "done" : "done"',
        'row.status === "done" || flag ? "done" : "open"',
      ].map((expression) => ({
        name: `not a boundary check: ${expression}`,
        code: `declare const row: { status: string }; declare const flag: boolean; declare const other: string; ${expression};`,
        errors: [ERROR],
      })),
      {
        name: "preview state stays open when parsed from a string schema",
        code: `
        import { z } from "zod";
        declare const row: unknown;
        const changed = z.object({ state: z.string() }).optional().parse(row);
        changed?.state === "succeeded";
      `,
        errors: [ERROR],
      },
      {
        name: "switch and literal-array includes each detect an open member",
        code: `
        declare const job: { phase: string | null | undefined; buildStage: string };
        switch (job.phase) { case "ready": break; case "failed": break; }
        ["queued", "done"].includes(job.buildStage);
      `,
        errors: [
          { ...ERROR, line: 3 },
          { ...ERROR, line: 4 },
        ],
      },
      {
        name: "aliases and repeated reads report once per declaration",
        code: `
        interface ApplicationInfo { status: string }
        declare const row: ApplicationInfo;
        const { status: rowStatus } = row;
        "ready" !== rowStatus;
        row["status"] === "pending";
        declare const other: { status: string };
        other.status === "done";
      `,
        errors: [
          { ...ERROR, line: 5 },
          { ...ERROR, line: 8 },
        ],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-open-status-comparison"])).resolves.toBe(14);
});

ruleTester().run("closed-string-dispatch", rule, {
  valid: [
    'function label(value: string) { if (value === "busy") return "Busy"; if (value === "failed") return "Failed"; return "Other"; }',
    'function label(value: string) { switch (value) { case "busy": return 1; case "failed": return 2; default: return null; } }',
    'type Reason = "busy" | "failed"; function label(value: Reason) { if (!["busy", "failed"].includes(value)) throw new Error(value); }',
  ],
  invalid: [
    { code: 'function label(value: string) { if (!["busy", "failed"].includes(value)) throw new Error(value); }', errors: [{ messageId: "closedStringDispatch" }] },
    { code: 'function label(value: string) { if (value === "busy") return 1; if (value === "failed") return 2; throw new Error(value); }', errors: [{ messageId: "closedStringDispatch" }] },
    { code: 'function label(value: string) { switch (value) { case "busy": return 1; case "failed": return 2; default: throw new Error(value); } }', settings: { sarj: { typeAware: false } }, errors: [{ messageId: "closedStringDispatch" }] },
  ],
});

const UNION = 'export type Status = "ready" | "processing" | "failed"; declare const status: Status; declare const text: string;\n';
const FAILED = 'function failed(value: string) { return value === "failed"; }\n';
const closedCaller = (type: string, parameter = "value") =>
  ({ messageId: "closedCallerUnion", data: { parameter, type } }) as const;

ruleTester({ cwd: FIXTURES }).run("closed-caller-union", rule, typed({
  valid: [
    { name: "a caller passes plain string", code: `${UNION}${FAILED}failed(status); failed(text);` },
    { name: "a caller passes any", code: `${UNION}${FAILED}declare const raw: any; failed(status); failed(raw);` },
    { name: "a caller passes one literal", code: `${UNION}${FAILED}failed(status); failed("ready");` },
    { name: "a caller passes one literal or null", code: `${UNION}function failed(value: string | null) { return value === "failed"; } declare const one: "ready" | null; failed(one);` },
    { name: "a caller passes an open template union", code: `${UNION}${FAILED}declare const open: "ready" | "failed" | \`x-\${string}\`; failed(open);` },
    { name: "a caller passes an enum", code: `${UNION}${FAILED}enum State { Ready = "ready", Failed = "failed" } declare const state: State; failed(state);` },
    { name: "a spread hides the argument position", code: `${UNION}${FAILED}declare const values: [Status]; failed(status); failed(...values);` },
    { name: "callers with different unions", code: `${UNION}${FAILED}type Phase = "failed" | "queued"; declare const phase: Phase; failed(status); failed(phase);` },
    { name: "callers with null and undefined", code: `${UNION}declare const maybe: Status | null; declare const other: "ready" | "failed" | undefined; function failed(value: string | null | undefined) { return value === "failed"; } failed(maybe); failed(other);` },
    { name: "compared value outside a narrowed union", code: `${UNION}${FAILED}if (status !== "failed") failed(status);` },
    { name: "one compared value outside the union", code: `${UNION}function open(value: string) { return value === "ready" || value !== "legacy"; } open(status);` },
    { name: "case outside the union", code: `${UNION}function label(value: string) { switch (value) { case "failed": return 1; case "legacy": return 2; default: return 0; } } label(status);` },
    { name: "membership value outside the union", code: `${UNION}function done(value: string) { return ["ready", "legacy"].includes(value); } done(status);` },
    { name: "empty string outside the union", code: `${UNION}function failed(value: string) { return value !== "" && value === "failed"; } failed(status);` },
    { name: "only the empty string in the union", code: `${UNION}declare const choice: "" | "ready"; function present(value: string) { return value !== ""; } present(choice);` },
    { name: "typeof argument", code: `${UNION}function article(word: string) { return word === "object" ? "an" : "a"; } article(typeof text);` },
    { name: "conditional argument", code: `${UNION}${FAILED}failed(text ? "ready" : "failed"); failed(status);` },
    { name: "call argument", code: `${UNION}${FAILED}declare function read(): Status; failed(read());` },
    { name: "template argument", code: `${UNION}${FAILED}failed(\`\${status}\` as const);` },
    { name: "without a caller", code: `${UNION}${FAILED}` },
    { name: "passed as a value", code: `${UNION}${FAILED}failed(status); [status].map(failed);` },
    { name: "passed as a value after a union", code: `${UNION}${FAILED}declare function run(input: Status, test: (value: string) => boolean): void; failed(status); run(status, failed);` },
    { name: "constructed", code: `${UNION}${FAILED}failed(status); new failed(status);` },
    { name: "referenced by type", code: `${UNION}${FAILED}failed(status); export type Input = Parameters<typeof failed>[0];` },
    { name: "exported function", code: `${UNION}export ${FAILED}failed(status);` },
    { name: "exported const", code: `${UNION}export const failed = (value: string) => value === "failed"; failed(status);` },
    { name: "exported by name", code: `${UNION}${FAILED}failed(status); export { failed };` },
    { name: "default export", code: `${UNION}export default ${FAILED}failed(status);` },
    { name: "script functions are global", code: `type Phase = "ready" | "failed"; declare const phase: Phase; ${FAILED}failed(phase);` },
    { name: "reassigned parameter", code: `${UNION}function failed(value: string) { value = value.trim(); return value === "failed"; } failed(status);` },
    { name: "rest parameter", code: `${UNION}function failed(...value: string[]) { return value[0] === "failed"; } failed(status);` },
    { name: "default outside the union", code: `${UNION}function failed(value: string = "") { return value === "failed"; } failed(status);` },
    { name: "default without a literal type", code: `${UNION}function failed(value: string = text) { return value === "failed"; } failed(status);` },
    { name: "type predicate", code: `${UNION}function failed(value: string): value is "failed" { return value === "failed"; } failed(status);` },
    { name: "overloads", code: `${UNION}function failed(value: string): boolean; ${FAILED}failed(status);` },
    { name: "this parameter shifts the arguments", code: `${UNION}function failed(this: void, value: string, other: string) { return value === "failed" && other; } failed(text, status);` },
    { name: "annotated variable", code: `${UNION}const failed: (value: string) => boolean = (value: string) => value === "failed"; failed(status);` },
    { name: "replaceable function", code: `${UNION}let failed = (value: string) => value === "failed"; failed(status);` },
    { name: "callback that also calls itself", code: `${UNION}[text].map(function failed(value: string): boolean { return value === "failed" || failed(status); });` },
    { name: "wrapped function", code: `${UNION}declare function wrap<T>(value: T): T; const failed = wrap((value: string) => value === "failed"); failed(status);` },
    { name: "named function expression", code: `${UNION}const failed = function self(value: string): boolean { return value === "failed" || self(text); }; failed(status);` },
    { name: "already closed parameter", code: `${UNION}function failed(value: Status) { return value === "failed"; } failed(status);` },
    { name: "parameter with another type in its union", code: `${UNION}function failed(value: string | number) { return value === "failed"; } failed(status);` },
    { name: "comparison with the empty string", code: `${UNION}function present(value: string) { return value !== ""; } present(status);` },
    { name: "comparison with an open value", code: `${UNION}function same(value: string) { return value === text; } same(status);` },
    { name: "operator other than equality", code: `${UNION}function label(value: string) { return value + "failed"; } label(status);` },
    { name: "array method other than includes", code: `${UNION}function label(value: string) { return ["ready", "failed"].concat(value); } label(status);` },
    { name: "membership from an index", code: `${UNION}function done(value: string) { return ["ready", "failed"].includes(value, 1); } done(status);` },
    { name: "membership in an open array", code: `${UNION}function done(value: string) { return ["ready", text].includes(value); } done(status);` },
    { name: "membership in an empty array", code: 'export {}; declare const row: { status: string }; ([] as string[]).includes(row.status);' },
    { name: "no comparison", code: `${UNION}function show(value: string) { return value.toUpperCase(); } show(status);` },
    { name: "map and set lookups", code: `${UNION}const labels = new Map([["failed", "Failed"]]); const known = new Set(["failed"]); function label(value: string) { return known.has(value) && labels.get(value); } label(status);` },
    { name: "unavailable type information", code: `${UNION}${FAILED}failed(status);`, settings: { sarj: { typeAware: false } } },
  ],
  invalid: [
    { name: "function declaration", code: `${UNION}function notify(name: string, value: string) { if (value === "failed") console.error(name); else console.log(name); } notify(text, status);`, errors: [closedCaller("Status")] },
    { name: "arrow function", code: `${UNION}const failed = (value: string): boolean => "failed" !== value; failed(status);`, errors: [closedCaller("Status")] },
    { name: "function expression", code: `${UNION}const failed = function (value: string) { return value === "failed"; }; failed(status);`, errors: [closedCaller("Status")] },
    { name: "generic function", code: `${UNION}function failed<T>(value: string, other: T) { return value === "failed" && other; } failed(status, 1);`, errors: [closedCaller("Status")] },
    { name: "function inside a function", code: `${UNION}export function run() { ${FAILED} return failed(status); }`, errors: [closedCaller("Status")] },
    { name: "read inside a callback", code: `${UNION}function count(value: string) { return [1].filter(() => value === "failed").length; } count(status);`, errors: [closedCaller("Status")] },
    { name: "nullable parameter", code: `${UNION}declare const maybe: Status | null; function failed(value: string | null | undefined) { return value === "failed"; } failed(maybe);`, errors: [closedCaller("Status | null")] },
    { name: "caller passes an optional union", code: `${UNION}declare const maybe: Status | undefined; ${FAILED.replace("string", "string | undefined")}failed(maybe);`, errors: [closedCaller("Status | undefined")] },
    { name: "comparison through a type assertion", code: `${UNION}function failed(value: string | null) { return value! === "failed"; } failed(status);`, errors: [closedCaller("Status")] },
    { name: "optional parameter left out by one caller", code: `${UNION}function failed(value?: string) { return value === "failed"; } failed(); failed(status);`, errors: [closedCaller("Status")] },
    { name: "default inside the union", code: `${UNION}function failed(value: string = "ready") { return value === "failed"; } failed(status);`, errors: [closedCaller("Status")] },
    { name: "switch", code: `${UNION}function label(value: string) { switch (value) { case "failed": return 1; default: return 0; } } label(status);`, errors: [closedCaller("Status")] },
    { name: "literal array membership", code: `${UNION}function done(value: string) { return ["ready", "failed"].includes(value); } done(status);`, errors: [closedCaller("Status")] },
    { name: "membership in an asserted literal array", code: `${UNION}function done(value: string) { return (["ready", "failed"] as string[]).includes(value); } done(status);`, errors: [closedCaller("Status")] },
    { name: "const comparison", code: `${UNION}const FAILED = "failed"; function failed(value: string) { return value === FAILED; } failed(status);`, errors: [closedCaller("Status")] },
    { name: "two callers with the same union", code: `${UNION}${FAILED}declare const other: Status; failed(status); failed(other);`, errors: [closedCaller("Status")] },
    { name: "a narrowed caller is covered by the named union", code: `${UNION}${FAILED}if (status !== "ready") failed(status); failed(status);`, errors: [closedCaller("Status")] },
    { name: "member argument through a chain and an assertion", code: `${UNION}${FAILED}declare const row: { status: Status } | undefined; failed(row?.status!); failed((row!.status) as Status);`, errors: [closedCaller("Status")] },
    { name: "empty string inside the union", code: `${UNION}type Choice = "" | "failed"; declare const choice: Choice; function failed(value: string) { return value !== "" && value === "failed"; } failed(choice);`, errors: [closedCaller("Choice")] },
    { name: "short union without a name", code: `${UNION}${FAILED}declare const known: "ready" | "failed"; failed(known);`, errors: [closedCaller('"failed" | "ready"')] },
    { name: "long union without a name", code: `${UNION}${FAILED}declare const known: "failed" | ${Array.from({ length: 24 }, (_, index) => `"long_code_name_${index}"`).join(" | ")}; failed(known);`, errors: [closedCaller("the callers' union")] },
    { name: "long union with a name", code: `${UNION}${FAILED}type Code = "failed" | ${Array.from({ length: 24 }, (_, index) => `"long_code_name_${index}"`).join(" | ")}; declare const code: Code; failed(code);`, errors: [closedCaller("Code")] },
    {
      name: "a throwing dispatcher is reported once",
      code: `${UNION}function label(value: string) { switch (value) { case "ready": return 1; case "failed": return 2; default: throw new Error(value); } } label(status);`,
      errors: [{ messageId: "closedStringDispatch" }],
    },
  ],
}));

ruleTester({ cwd: FIXTURES }).run("wrapped membership callees", rule, typed({
  valid: ['export {}; declare const row: { status: "ready" | "failed" }; ["ready", "failed"].includes!(row.status);'],
  invalid: [
    '["ready", "failed"].includes!(row.status)',
    '(["ready", "failed"]?.includes)(row.status)',
    '(["ready", "failed"].includes as (value: string) => boolean)(row.status)',
  ].map((code) => ({ code: `export {}; declare const row: { status: string }; ${code};`, errors: [ERROR] })),
}));
