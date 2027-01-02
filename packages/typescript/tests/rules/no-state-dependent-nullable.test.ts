import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-state-dependent-nullable.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-state-dependent-nullable", rule, {
  valid: [
    {
      name: "already discriminated union narrows payload to non-nullish",
      code: `
        type Config =
          | { authorizationSource: "policy" }
          | { authorizationSource: "postgres"; database: { host: string } };
        export function run(config: Config): string {
          if (config.authorizationSource === "postgres") {
            return config.database.host;
          }
          return "policy";
        }
      `,
    },
    {
      name: "already discriminated union with legitimately optional per-variant fields abstains",
      code: `
        type Action =
          | { type: "create"; name: string; description?: string }
          | { type: "update"; id: string; reason?: string };
        export function logDetail(action: Action): string {
          switch (action.type) {
            case "create":
              if (action.description !== undefined) return action.description;
              break;
            case "update":
              if (action.reason !== undefined) return action.reason;
              break;
          }
          return "";
        }
      `,
    },
    {
      name: "already discriminated union with optional field checked in throw guard abstains",
      code: `
        type Action =
          | { type: "create"; description?: string }
          | { type: "delete"; id: string };
        export function requireDescription(action: Action): string {
          if (action.type === "create" && action.description === undefined) {
            throw new Error("description required for this caller");
          }
          return action.type === "create" ? (action.description ?? "") : "";
        }
      `,
    },
    {
      name: "non-nullable string emptiness check after discriminated tag narrowing",
      code: `
        type Item =
          | { sourceKind: "flag"; flagId: string }
          | { sourceKind: "curated" };
        export function readFlag(item: Item): string {
          if (item.sourceKind !== "flag" || !item.flagId) {
            throw new Error("Missing flag id");
          }
          return item.flagId;
        }
      `,
    },
    {
      name: "open string tag is not a finite literal union",
      code: `
        interface Row {
          kind: string;
          payload: string | null;
        }
        export function read(row: Row): string {
          if (row.kind === "ready" && row.payload === null) {
            throw new Error("missing");
          }
          return row.payload ?? "";
        }
      `,
    },
    {
      name: "plain boolean flag is not treated as a discriminated-union tag",
      code: `
        interface Opts {
          strict: boolean;
          token: string | null;
        }
        export function check(opts: Opts): void {
          if (opts.strict === true && opts.token === null) {
            throw new Error("missing token");
          }
        }
      `,
    },
    {
      name: "nullable boolean falsy check is not treated as an absence check",
      code: `
        interface Task {
          status: "active" | "paused";
          confirmed?: boolean;
        }
        export function check(task: Task): void {
          if (task.status === "active" && !task.confirmed) {
            throw new Error("unconfirmed");
          }
        }
      `,
    },
    {
      name: "nullable number zero check with bare negation is silent",
      code: `
        interface Batch {
          mode: "fixed" | "range";
          count?: number;
        }
        export function check(batch: Batch): void {
          if (batch.mode === "fixed" && !batch.count) {
            throw new Error("count must be non-zero");
          }
        }
      `,
    },
    {
      name: "same single optional field guarded across two tags is not a distinct-payload dispatch",
      code: `
        interface Run {
          status: "ok" | "warn" | "fail";
          note?: string;
        }
        export function summarize(run: Run): string {
          if (run.status === "ok" && run.note !== undefined) return run.note;
          if (run.status === "warn" && run.note !== undefined) return run.note;
          return "";
        }
      `,
    },
    {
      name: "same pair of optional fields guarded in opposite order across tags is not distinct-payload dispatch",
      code: `
        interface Packet {
          type: "a" | "b";
          first?: string;
          second?: string;
        }
        export function read(ev: Packet): string {
          if (ev.type === "a" && ev.first !== undefined && ev.second !== undefined) return ev.first;
          if (ev.type === "b" && ev.second !== undefined && ev.first !== undefined) return ev.second;
          return "";
        }
      `,
    },
    {
      name: "single tag branch checking an optional field without throwing is silent",
      code: `
        interface Run {
          status: "opened" | "closed";
          prUrl: string | null;
        }
        export function link(run: Run): string {
          if (run.status === "opened" && run.prUrl !== null) return run.prUrl;
          return "";
        }
      `,
    },
    {
      name: "extra unrelated conjunct in throw guard abstains",
      code: `
        interface Job {
          status: "ready" | "pending";
          url: string | null;
        }
        export function check(job: Job, strict: boolean): void {
          if (job.status === "ready" && strict && job.url === null) {
            throw new Error("missing url");
          }
        }
      `,
    },
    {
      name: "mutation between tag check and null throw stops scanning",
      code: `
        interface State {
          status: "ready" | "idle";
          token: string | null;
        }
        export function check(state: State): void {
          if (state.status === "ready") {
            state.token = null;
            if (state.token === null) throw new Error("cleared");
          }
        }
      `,
    },
    {
      name: "first-branch reassignment separates sibling dispatch checks",
      code: `
        interface State {
          status: "step1" | "step2";
          a?: string;
          b?: string;
        }
        export function run(s: State, next: () => State): string {
          if (s.status === "step1" && s.a !== undefined) {
            s = next();
          }
          if (s.status === "step2" && s.b !== undefined) {
            return s.b;
          }
          return "";
        }
      `,
    },
    {
      name: "destructuring reassignment stops scanning",
      code: `
        interface State {
          status: "ready" | "idle";
          token: string | null;
        }
        export function check(state: State, next: { state: State }): void {
          if (state.status === "ready") {
            ({ state } = next);
            if (state.token === null) throw new Error("cleared");
          }
        }
      `,
    },
    {
      name: "shadowed local variable inside tag branch does not cross-match outer tag",
      code: `
        interface Outer { status: "ready" | "idle"; }
        interface Inner { token: string | null; }
        export function run(x: Outer, getInner: () => Inner): string {
          if (x.status === "ready") {
            const x = getInner();
            if (x.token === null) throw new Error("missing");
            return x.token;
          }
          return "";
        }
      `,
    },
    {
      name: "try block with recovery return before throw is not an unconditional throw",
      code: `
        interface Job {
          status: "ready" | "idle";
          url: string | null;
        }
        export function load(job: Job, recover: () => string): string {
          if (job.status === "ready" && job.url === null) {
            try {
              return recover();
            } catch {
              // fall through to throw
            }
            throw new Error("recovery failed");
          }
          return job.url ?? "";
        }
      `,
    },
    {
      name: "switch stacked fallthrough cases abstain",
      code: `
        interface Job {
          status: "queued" | "running" | "done";
          result: string | null;
        }
        export function check(job: Job): void {
          switch (job.status) {
            case "queued":
            case "running":
              if (job.result === null) throw new Error("missing");
              break;
          }
        }
      `,
    },
    {
      name: "inside Zod superRefine and refine is left to no-zod-state-dependent-nullable",
      code: `
        const schema = {
          superRefine(fn: (v: { status: "ready" | "idle"; url: string | null }) => void) { return fn; },
          refine(fn: (v: { status: "ready" | "idle"; url: string | null }) => boolean) { return fn; },
        };
        schema.superRefine((v) => {
          if (v.status === "ready" && v.url === null) throw new Error("bad");
        });
        schema.refine((v) => {
          if (v.status === "ready" && v.url === null) throw new Error("bad");
          return true;
        });
      `,
    },
    {
      name: "test files are ignored",
      filename: "src/config.test.ts",
      code: `
        interface Config {
          source: "policy" | "postgres";
          db?: string;
        }
        export function run(config: Config): string {
          if (config.source === "postgres" && !config.db) throw new Error("missing");
          return config.db ?? "";
        }
      `,
    },
    {
      name: "unknown payload type abstains",
      code: `
        interface Packet {
          kind: "a" | "b";
          data: unknown;
        }
        export function read(p: Packet): unknown {
          if (p.kind === "a" && p.data === undefined) throw new Error("missing");
          return p.data;
        }
      `,
    },
    {
      name: "nullable tag union abstains",
      code: `
        interface Signal {
          attribution: "partner" | "internal" | null;
          corroboratedBy: string | null;
        }
        export function confirm(row: Signal): void {
          if (row.attribution === "partner" && row.corroboratedBy === null) {
            throw new Error("needs corroboration");
          }
        }
      `,
    },
    {
      name: "custom domain error class abstains consistently across direct and nested guards",
      code: `
        class DomainRuleError extends Error {}
        interface Signal {
          attribution: "partner" | "internal";
          corroboratedBy: string | null;
        }
        export function confirm(row: Signal): void {
          if (row.attribution === "partner" && row.corroboratedBy === null) {
            throw new DomainRuleError("needs corroboration before confirmation");
          }
          if (row.attribution === "partner") {
            if (row.corroboratedBy === null) {
              throw new DomainRuleError("needs corroboration");
            }
          }
        }
      `,
    },
    {
      name: "optional chaining on tag or field abstains",
      code: `
        interface Item {
          kind: "a" | "b";
          value?: string;
        }
        export function check(item?: Item): void {
          if (item?.kind === "a" && item?.value === undefined) {
            throw new Error("missing");
          }
        }
      `,
    },
    {
      name: "already discriminated union with nullish coalescing and optional chaining on optional per-variant fields abstains",
      code: `
        type Screen =
          | { kind: "home"; banner?: string }
          | { kind: "detail"; item?: { title: string } };
        export function render(screen: Screen): string {
          switch (screen.kind) {
            case "home":
              return screen.banner ?? "Welcome";
            case "detail":
              return screen.item?.title ?? "Untitled";
          }
        }
      `,
    },
    {
      name: "nullish coalescing on same field across multiple tag branches abstains",
      code: `
        interface Event {
          type: "info" | "warn" | "error";
          detail?: string;
        }
        export function format(ev: Event): string {
          switch (ev.type) {
            case "info":
              return ev.detail ?? "ok";
            case "warn":
              return ev.detail ?? "warning";
            case "error":
              return ev.detail ?? "failed";
          }
        }
      `,
    },
    {
      name: "nullish coalescing inside nested closure does not attribute to outer tag branch",
      code: `
        interface State {
          screen: "list" | "detail";
          query?: string;
          itemId?: string;
        }
        export function handlers(state: State): (() => string) {
          switch (state.screen) {
            case "list":
              return () => state.query ?? "";
            case "detail":
              return () => state.itemId ?? "";
          }
        }
      `,
    },
    {
      name: "labeled block shadowing root before nullish coalescing abstains",
      code: `
        interface Outer {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        export function read(x: Outer, other: () => Outer): string {
          switch (x.kind) {
            case "a":
              block: {
                const x = other();
                return x.first ?? "";
              }
            case "b":
              return x.second ?? "";
          }
        }
      `,
    },
    {
      name: "mutation before nullish coalescing stops scanning the branch",
      code: `
        interface State {
          phase: "live" | "failed";
          phone?: string;
          reason?: string;
        }
        export function label(s: State, reset: () => State): string {
          switch (s.phase) {
            case "live":
              s = reset();
              return s.phone ?? "";
            case "failed":
              return s.reason ?? "failed";
          }
        }
      `,
    },
    {
      name: "loop mutating root abstains from nullish coalescing inside loop",
      code: `
        interface Step {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        export function walk(step: Step, next: () => Step): string {
          switch (step.kind) {
            case "a": {
              let out = "";
              for (let i = 0; i < 2; i += 1) {
                out += step.first ?? "";
                step = next();
              }
              return out;
            }
            case "b":
              return step.second ?? "";
          }
        }
      `,
    },
    {
      name: "nullish coalescing on non-nullable field after narrowing abstains",
      code: `
        interface Entry {
          kind: "a" | "b";
          first: string;
          second: number;
        }
        export function read(entry: Entry): string {
          switch (entry.kind) {
            case "a":
              return (entry.first as string) ?? "";
            case "b":
              return String(entry.second ?? 0);
          }
        }
      `,
    },
    {
      name: "chained RHS assignment inside loop mutating root abstains",
      code: `
        interface Step {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        export function walk(step: Step, next: () => Step): string {
          switch (step.kind) {
            case "a": {
              let out = "";
              let last: Step | null = null;
              for (let i = 0; i < 2; i += 1) {
                out += step.first ?? "";
                last = step = next();
              }
              return last ? out : "";
            }
            case "b":
              return step.second ?? "";
          }
        }
      `,
    },
    {
      name: "catch parameter shadowing root inside loop abstains",
      code: `
        interface Outer {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        interface Err {
          first?: string;
        }
        export function run(s: Outer, work: () => void): string {
          switch (s.kind) {
            case "a":
              for (let i = 0; i < 1; i += 1) {
                try {
                  work();
                } catch (s) {
                  return (s as Err).first ?? "";
                }
              }
              return "";
            case "b":
              return s.second ?? "";
          }
        }
      `,
    },
    {
      name: "destructuring assignment into member property of root stops scanning",
      code: `
        interface Step {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        export function walk(step: Step, next: Step): string {
          switch (step.kind) {
            case "a":
              ({ kind: step.kind, first: step.first } = next);
              return step.first ?? "";
            case "b":
              return step.second ?? "";
          }
        }
      `,
    },
    {
      name: "already discriminated boolean union with optional variant fields abstains",
      code: `
        type CallResponse =
          | { ok: true; callId?: string }
          | { ok: false; error?: string };
        export function handle(res: CallResponse): string {
          if (!res.ok) {
            return res.error ?? "failed";
          }
          return res.callId ?? "none";
        }
      `,
    },
    {
      name: "nullable boolean flag in two-polarity dispatch abstains",
      code: `
        interface MaybeResult {
          ok: boolean | null;
          error?: string;
          data?: string;
        }
        export function handle(res: MaybeResult): string {
          if (!res.ok) return res.error ?? "failed";
          return res.data ?? "";
        }
      `,
    },
    {
      name: "non-boolean truthy property in early-exit continuation abstains",
      code: `
        interface Body {
          sessionId?: string;
          end?: string;
          clientNumber?: string;
        }
        export function handle(body: Body): string {
          if (body.sessionId) return body.end ?? "";
          return body.clientNumber ?? "";
        }
      `,
    },
    {
      name: "two-polarity boolean dispatch touching the same nullable field on both sides abstains",
      code: `
        interface HttpResponse {
          ok: boolean;
          body: { text: () => string } | null;
        }
        export function read(response: HttpResponse): string {
          if (!response.ok) return response.body?.text() ?? "error";
          return response.body?.text() ?? "";
        }
      `,
    },
    {
      name: "conjunction guard else branch is not treated as complementary tag branch",
      code: `
        interface Result {
          ok: boolean;
          data?: string;
          error?: string;
        }
        export function read(res: Result): string {
          if (res.ok && res.data !== undefined) {
            return res.data;
          } else {
            return res.error ?? "missing";
          }
        }
      `,
    },
    {
      name: "non-exiting tag guard does not treat following statements as complementary continuation",
      code: `
        interface Card {
          kind: "debit" | "credit";
          account?: string;
          limit?: number;
        }
        export function inspect(card: Card, log: (s: string) => void): number {
          if (card.kind === "debit") {
            log(card.account ?? "");
          }
          return card.limit ?? 0;
        }
      `,
    },
    {
      name: "mutation between early-exit boolean guard and continuation abstains",
      code: `
        interface SendResult {
          ok: boolean;
          error?: string;
          messageId?: string;
        }
        export function settle(res: SendResult, retry: () => SendResult): string {
          if (!res.ok) return res.error ?? "failed";
          res = retry();
          return res.messageId ?? "";
        }
      `,
    },
    {
      name: "two non-exiting negated-tag siblings abstain",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          first?: string;
          second?: string;
        }
        export function inspect(item: Item, log: (s: string) => void): void {
          if (item.kind !== "a") log(item.first ?? "");
          if (item.kind !== "b") log(item.second ?? "");
        }
      `,
    },
    {
      name: "intermediate unrelated else-if breaks complementary else branch",
      code: `
        interface Item {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        export function read(item: Item, override: boolean): string {
          if (item.kind === "a") {
            return item.first ?? "";
          } else if (override) {
            return "override";
          } else {
            return item.second ?? "";
          }
        }
      `,
    },
    {
      name: "already-narrowed true boolean tag abstains",
      code: `
        interface Result {
          ok: true;
          error?: string;
          data?: string;
        }
        export function read(res: Result): string {
          if (!res.ok) return res.error ?? "failed";
          return res.data ?? "";
        }
      `,
    },
    {
      name: "conjunction if branch followed by negated literal-tag else-if abstains",
      code: `
        interface Order {
          status: "draft" | "paid" | "cancelled";
          discountCode?: string;
          fallbackNote?: string;
        }
        export function describe(order: Order): string {
          if (order.status === "draft" && order.discountCode !== undefined) {
            return order.discountCode;
          } else if (order.status !== "cancelled") {
            return order.fallbackNote ?? "";
          }
          return "cancelled";
        }
      `,
    },
    {
      name: "void mutation inside ternary nullish test abstains",
      code: `
        interface Item {
          kind: "a" | "b";
          first?: string;
          second?: string;
        }
        export function read(item: Item, next: () => Item): string {
          if (item.kind === "a") {
            return item.first === void (item = next()) ? "" : (item.first ?? "");
          }
          return item.second ?? "";
        }
      `,
    },
  ],
  invalid: [
    {
      name: "nested null throw inside tag equality branch",
      code: `
        interface RuntimeConfig {
          authorizationSource: "policy" | "postgres";
          modelAccessDatabase?: { host: string };
        }
        export function connect(config: RuntimeConfig): string {
          if (config.authorizationSource === "postgres") {
            if (!config.modelAccessDatabase) throw new Error("Database is not configured");
            return config.modelAccessDatabase.host;
          }
          return "policy";
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "direct conjunction throw with explicit null check",
      code: `
        interface ReviewInput {
          action: "approve" | "correct" | "reject";
          correctedValue: string | null;
        }
        export function save(input: ReviewInput): void {
          if (input.action === "correct" && input.correctedValue === null) {
            throw new Error("correctedValue required");
          }
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "disjunction guard-clause throw on tag inequality or absent field",
      code: `
        interface SourceItem {
          sourceKind: "curated" | "flag";
          flagId: string | null;
        }
        export function loadFlag(item: SourceItem): string {
          if (item.sourceKind !== "flag" || !item.flagId) {
            throw new Error("Flag source unavailable");
          }
          return item.flagId;
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "disjunction guard-clause throw with compound null or undefined check",
      code: `
        interface Entry {
          kind: "edit" | "delete";
          before?: string | null;
        }
        export function check(entry: Entry): string {
          if (entry.kind !== "edit" || entry.before === null || entry.before === undefined) {
            throw new Error("missing before");
          }
          return entry.before;
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "early-return tag guard followed by absence throw",
      code: `
        interface SourceItem {
          sourceKind: "curated" | "flag";
          flagId: string | null;
        }
        export function loadFlag(item: SourceItem): string | null {
          if (item.sourceKind !== "flag") return null;
          if (item.flagId === null) throw new Error("Missing flag id");
          return item.flagId;
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "switch case throwing on absent state-coupled field reports only throw diagnostics without double-reporting dispatch",
      code: `
        interface Job {
          status: "queued" | "done" | "failed";
          result: string | null;
          error: string | null;
        }
        export function readOutcome(job: Job): string {
          switch (job.status) {
            case "done":
              if (job.result === null) throw new Error("Done job has no result");
              return job.result;
            case "failed":
              if (job.error === null) throw new Error("Failed job has no error");
              return job.error;
            default:
              return "";
          }
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }, { messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "explicit nullish checks via == null, typeof undefined, and void 0 report",
      code: `
        interface Setting {
          mode: "auto" | "manual";
          override: boolean | null | undefined;
        }
        export function read(s: Setting): boolean {
          if (s.mode === "manual" && s.override == null) {
            throw new TypeError("manual mode needs override");
          }
          if (s.mode === "auto" && typeof s.override === "undefined") {
            throw new RangeError("auto mode needs override");
          }
          return s.override ?? false;
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }, { messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "if/else-if chain dispatching distinct literal tags to distinct optional payloads",
      code: `
        interface LiveEvent {
          type: "navigate" | "fill" | "card";
          navigate?: { path: string };
          fill?: { value: string };
          card?: { id: string };
        }
        export function apply(event: LiveEvent): string {
          if (event.type === "navigate" && event.navigate !== undefined) {
            return event.navigate.path;
          } else if (event.type === "fill" && event.fill !== undefined) {
            return event.fill.value;
          } else if (event.type === "card" && event.card !== undefined) {
            return event.card.id;
          }
          return "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "consecutive sibling if statements dispatching distinct tags to distinct payloads",
      code: `
        interface LiveEvent {
          type: "navigate" | "sms";
          navigate?: { path: string };
          sms?: { body: string };
        }
        export function apply(event: LiveEvent): string {
          if (event.type === "navigate" && event.navigate) return event.navigate.path;
          if (event.type === "sms" && event.sms) return event.sms.body;
          return "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "switch statement guarding distinct optional payloads per case",
      code: `
        interface LiveEvent {
          type: "navigate" | "sms" | "status";
          navigate?: { path: string };
          sms?: { body: string };
          labelAr?: string;
        }
        export function handle(ev: LiveEvent): string {
          switch (ev.type) {
            case "navigate":
              if (ev.navigate) return ev.navigate.path;
              break;
            case "sms":
              if (ev.sms) return ev.sms.body;
              break;
            case "status":
              if (ev.labelAr) return ev.labelAr;
              break;
          }
          return "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "compound null-or-undefined absence check in conjunction",
      code: `
        interface Entry {
          kind: "edit" | "delete";
          before?: string | null;
        }
        export function check(entry: Entry): string {
          if (entry.kind === "edit" && (entry.before === null || entry.before === undefined)) {
            throw new Error("missing before");
          }
          return entry.before ?? "";
        }
      `,
      errors: [{ messageId: "tagGuardedNullThrow" }],
    },
    {
      name: "switch statement unwrapping distinct nullable payloads via nullish coalescing",
      code: `
        interface CallSession {
          phase: "idle" | "live" | "failed";
          mode: "phone" | "chat";
          phone: string | null;
          reason: string | null;
        }
        export function describe(session: CallSession): string {
          switch (session.phase) {
            case "live":
              if (session.mode === "phone") return session.phone ?? "";
              return "live";
            case "failed":
              return session.reason ?? "failed";
            case "idle":
              return "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "switch statement unwrapping distinct optional payloads via optional chaining",
      code: `
        interface ViewState {
          kind: "er" | "care" | "idle";
          er?: { saved: boolean };
          care?: { saved: boolean };
        }
        export function isSaved(view: ViewState): boolean {
          switch (view.kind) {
            case "er":
              return view.er?.saved === true;
            case "care":
              return view.care?.saved === true;
            case "idle":
              return false;
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "switch statement mixing nullish coalescing and optional chaining across cases",
      code: `
        interface AppState {
          screen: "unit" | "report" | "home";
          unit?: string;
          draft?: { covered: boolean };
        }
        export function title(state: AppState): string {
          switch (state.screen) {
            case "unit":
              return state.unit ?? "Home";
            case "report":
              return state.draft?.covered === true ? "Covered" : "Report";
            case "home":
              return "Home";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "sibling and if/else-if branches unwrapping distinct nullable fields with nullish coalescing",
      code: `
        interface RecordItem {
          kind: "refill" | "missed_call" | "other";
          refillItem?: string;
          missedCallAt?: string;
        }
        export function summary(record: RecordItem): string {
          if (record.kind === "refill") return record.refillItem ?? "";
          if (record.kind === "missed_call") return record.missedCallAt ?? "";
          return "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "switch unwrapping nullable numeric payloads via nullish coalescing",
      code: `
        interface Finding {
          kind: "expiring" | "violations";
          days?: number;
          count?: number;
        }
        export function metric(finding: Finding): number {
          switch (finding.kind) {
            case "expiring":
              return finding.days ?? 0;
            case "violations":
              return finding.count ?? 0;
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "leading presence guard followed by narrowed nullish coalescing still reports",
      code: `
        interface Item {
          kind: "a" | "b";
          a?: string;
          b?: string;
        }
        export function read(item: Item): string {
          switch (item.kind) {
            case "a":
              if (!item.a) return "";
              return item.a ?? "";
            case "b":
              if (!item.b) return "";
              return item.b;
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "unnarrowed optional chaining after earlier narrowed unwrap still reports",
      code: `
        interface View {
          kind: "a" | "b";
          a?: { label?: string };
          b?: { label: string };
        }
        export function read(v: View, verbose: boolean): string {
          switch (v.kind) {
            case "a":
              if (verbose && v.a) return v.a?.label ?? "";
              return v.a?.label ?? "";
            case "b":
              return v.b?.label ?? "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "early-exit literal tag guard with complementary continuation unwrapping distinct fields",
      code: `
        interface PaymentCard {
          kind: "debit" | "credit";
          accountLast4?: string;
          creditLimit?: number;
        }
        export function describe(card: PaymentCard): string {
          if (card.kind === "debit") return card.accountLast4 ?? "";
          return String(card.creditLimit ?? 0);
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "if/else literal tag dispatch unwrapping distinct nullable fields across branches",
      code: `
        interface SlotRequest {
          purpose: "book" | "reschedule";
          appointmentRef?: string;
          specialty?: string;
        }
        export function lookup(input: SlotRequest): string {
          if (input.purpose === "reschedule") {
            return input.appointmentRef === undefined ? "" : input.appointmentRef;
          } else {
            return input.specialty ?? "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "if/else-if/else chain where final else unwraps a distinct nullable field",
      code: `
        interface Channel {
          mode: "observe" | "sandbox" | "live";
          sourceOfTruth?: string;
          displayNumber?: string;
        }
        export function describe(ch: Channel): string {
          if (ch.mode === "observe") return ch.sourceOfTruth ?? "external";
          else if (ch.mode === "sandbox") return "sandbox";
          else return ch.displayNumber ?? "unknown";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "two-polarity boolean outcome early-exit dispatch unwrapping error vs payload",
      code: `
        interface SendResult {
          ok: boolean;
          error?: string;
          messageId?: string;
        }
        export function settle(res: SendResult): string {
          if (!res.ok) {
            return res.error ?? "failed";
          }
          return res.messageId ?? "none";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "two-polarity boolean outcome conjunction with negated else-if branch",
      code: `
        interface NotifyResponse {
          ok: boolean;
          serverUrl?: string;
          token?: string;
          error?: string;
        }
        export function connect(r: NotifyResponse): string {
          if (r.ok && r.serverUrl && r.token) {
            return r.serverUrl;
          } else if (!r.ok) {
            return r.error ?? "unconfigured";
          }
          return "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "two-polarity boolean early-exit followed by explicit nullish presence guard",
      code: `
        interface StreamReading {
          refused: boolean;
          errorText: string | null;
          finish: "stop" | "tool" | null;
        }
        class StreamError extends Error {}
        export function finalize(reading: StreamReading): string {
          if (reading.refused) {
            throw new StreamError(reading.errorText ?? "internal_error");
          }
          if (reading.finish === null) {
            throw new StreamError("interrupted");
          }
          return reading.finish;
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "explicit nullish ternary unwrap across early-exit literal tag branches",
      code: `
        interface FundFlow {
          mode: "subscribe" | "redeem";
          amount?: number;
          units?: number;
        }
        export function nextStep(flow: FundFlow): string {
          if (flow.mode === "subscribe") return flow.amount === undefined ? "amount" : "confirm";
          return flow.units === undefined ? "units" : "confirm";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "negated literal tag early-exit with complementary continuation reports once",
      code: `
        interface PaymentCard {
          kind: "debit" | "credit";
          accountLast4?: string;
          creditLimit?: number;
        }
        export function describe(card: PaymentCard): string {
          if (card.kind !== "debit") return String(card.creditLimit ?? 0);
          return card.accountLast4 ?? "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "early-exit literal tag followed by if/else on remaining 3-member union reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind === "a") return x.a ?? "";
          if (x.kind === "b") {
            return x.b ?? "";
          } else {
            return x.c ?? "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "early-exit literal tag followed by switch on remaining 3-member union reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind === "a") return x.a ?? "";
          switch (x.kind) {
            case "b":
              return x.b ?? "";
            case "c":
              return x.c ?? "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "if/else with nested if/else inside else block reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind === "a") {
            return x.a ?? "";
          } else {
            if (x.kind === "b") {
              return x.b ?? "";
            } else {
              return x.c ?? "";
            }
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "if/else with nested switch inside else block reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind === "a") {
            return x.a ?? "";
          } else {
            switch (x.kind) {
              case "b":
                return x.b ?? "";
              case "c":
                return x.c ?? "";
            }
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "if/else with nested early-exit if inside else block reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind === "a") {
            return x.a ?? "";
          } else {
            if (x.kind === "b") return x.b ?? "";
            return x.c ?? "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "early-exit literal tag followed by try-wrapped switch reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind === "a") return x.a ?? "";
          try {
            switch (x.kind) {
              case "b":
                return x.b ?? "";
              case "c":
                return x.c ?? "";
            }
          } finally {
            void 0;
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "negated literal tag if/else with nested if/else in consequent reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind !== "a") {
            if (x.kind === "b") return x.b ?? "";
            else return x.c ?? "";
          } else {
            return x.a ?? "";
          }
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "negated literal tag early-exit with nested early-exit if in consequent reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind !== "a") {
            if (x.kind === "b") return x.b ?? "";
            return x.c ?? "";
          }
          return x.a ?? "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
    {
      name: "negated literal tag early-exit with nested switch in consequent reports once",
      code: `
        interface Item {
          kind: "a" | "b" | "c";
          a?: string;
          b?: string;
          c?: string;
        }
        export function handle(x: Item): string {
          if (x.kind !== "a") {
            switch (x.kind) {
              case "b":
                return x.b ?? "";
              case "c":
                return x.c ?? "";
            }
          }
          return x.a ?? "";
        }
      `,
      errors: [{ messageId: "multiTagNullableDispatch" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-state-dependent-nullable"])).resolves.toBeGreaterThan(0);
});
