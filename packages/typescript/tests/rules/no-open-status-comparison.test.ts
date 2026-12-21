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
  await expect(verifyRuleExamples(RULES["no-open-status-comparison"])).resolves.toBe(12);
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
