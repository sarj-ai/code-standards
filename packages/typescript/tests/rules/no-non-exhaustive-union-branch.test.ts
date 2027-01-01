import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-non-exhaustive-union-branch.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

TESTER.run("no-non-exhaustive-union-branch", rule, typed({
  valid: [
    {
      name: "exempts single-branch boolean predicate",
      code: "type Status = 'idle' | 'running' | 'done'; export const poll = (status: Status) => status === 'running' ? 1500 : false;",
    },
    {
      name: "exempts single-branch presence predicate",
      code: "type Status = 'active' | 'paused' | 'archived'; export const badge = (status: Status) => status === 'active' ? 'ON' : null;",
    },
    {
      name: "recognizes all numeric enum values before an absent fallback",
      code: "enum Size { Small = 1, Medium = 2, Large = 3 } export function label(x: Size | undefined) { if (x === 3) return 'large'; return x === 1 || x === 2 ? 'compact' : 'absent'; }",
    },
    {
      name: "recognizes all named enum members before an absent fallback",
      code: "enum Size { Small = 1, Medium = 2, Large = 3 } export function label(x: Size | undefined) { if (x === Size.Large) return 'large'; return x === Size.Small || x === Size.Medium ? 'compact' : 'absent'; }",
    },
    {
      name: "recognizes string enum values alongside named members",
      code: "enum Mode { Fast = 'f', Balanced = 'b', Thorough = 't' } export function timeout(x: Mode | null) { if (x === 'f') return 1; return x === Mode.Balanced || x === 't' ? 2 : 0; }",
    },
    {
      name: "recognizes remaining enum values covered by a switch",
      code: "enum Mode { A = 1, B, C, D } export function score(x: Mode | null) { if (x === Mode.A) return 1; if (x === Mode.B) return 2; switch (x) { case 3: return 3; case 4: return 4; default: return 0; } }",
    },
    {
      name: "exempts two-member union ternary",
      code: "type Direction = 'asc' | 'desc'; export const label = (dir: Direction) => dir === 'asc' ? 'Up' : 'Down';",
    },
    {
      name: "exempts two-member union if/else",
      code: "type Direction = 'asc' | 'desc'; export function label(dir: Direction) { if (dir === 'asc') { return 'Up'; } else { return 'Down'; } }",
    },
    {
      name: "exempts two-member nullable union chained ternary when only null remains",
      code: "type Direction = 'asc' | 'desc' | null; export const label = (dir: Direction) => dir === 'asc' ? 'Up' : dir === 'desc' ? 'Down' : 'None';",
    },
    {
      name: "exempts open string chained ternary",
      code: "export const label = (lang: string) => lang === 'ar' ? 'Arabic' : lang === 'ur' ? 'Urdu' : 'English';",
    },
    {
      name: "exempts open string union containing string & {}",
      code: "type Lang = 'ar' | 'ur' | 'en' | (string & {}); export const label = (lang: Lang) => lang === 'ar' ? 'Arabic' : lang === 'ur' ? 'Urdu' : 'Other';",
    },
    {
      name: "exempts if/else-if chain without a trailing fallback return",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } }",
    },
    {
      name: "exempts if/else-if chain followed by a throw",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } throw new Error('unexpected'); }",
    },
    {
      name: "exempts sequential early-return if guards that cover every union member",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') return 1; if (outcome === 'converged') return 2; if (outcome === 'failed') return 3; return 0; }",
    },
    {
      name: "exempts single early-return if guard before fallback return",
      code: "type Status = 'idle' | 'running' | 'done'; export function poll(status: Status) { if (status === 'running') return 1500; return 0; }",
    },
    {
      name: "exempts a single guard and a ternary testing different subjects",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function score(x: Phase, y: Phase) { if (x === 'ready' || x === 'done') return 1; return y === 'busy' ? 2 : 3; }",
    },
    {
      name: "distinguishes a dotted property name from a nested property path",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function score(x: { 'job.kind': Phase; job: { kind: Phase } }) { if (x['job.kind'] === 'ready') return 1; return x.job.kind === 'busy' ? 2 : 3; }",
    },
    {
      name: "exempts a narrowed this value returned into a strict result union",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function normalize(this: Phase): 'pending' | 'done' { if (this === 'ready') return 'pending'; return this === 'busy' ? 'pending' : this; }",
    },
    {
      name: "exempts a single guard separated from the ternary by a reassignment",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function score(x: Phase, y: Phase) { if (x === 'ready') return 1; x = y; return x === 'busy' ? 2 : 3; }",
    },
    {
      name: "exempts a single guard and a ternary whose fallback needs the remaining payload",
      code: "type Job = { kind: 'ready' } | { kind: 'busy' } | { kind: 'done'; value: number }; export function score(job: Job) { if (job.kind === 'ready') return 1; return job.kind === 'busy' ? 2 : job.value; }",
    },
    {
      name: "exempts a narrowed subject returned into a strict result union",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function normalize(x: Phase): 'pending' | 'done' { if (x === 'ready') return 'pending'; return x === 'busy' ? 'pending' : x; }",
    },
    {
      name: "exempts a narrowed owner returned from the implicit arm",
      code: "type Job = { kind: 'ready' } | { kind: 'busy' } | { kind: 'done' }; export function normalize(job: Job): 0 | 1 | { kind: 'done' } { if (job.kind === 'ready') return 0; return job.kind === 'busy' ? 1 : job; }",
    },
    {
      name: "exempts a narrowed value nested in a typed tuple",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function normalize(x: Phase): [0] | [1] | ['done'] { if (x === 'ready') return [0]; return x === 'busy' ? [1] : [x]; }",
    },
    {
      name: "exempts closures that capture the narrowed owner",
      code: "type Job = { kind: 'ready' } | { kind: 'busy' } | { kind: 'done'; value: number }; export function score(job: Job) { if (job.kind === 'ready') return () => 1; return job.kind === 'busy' ? () => 2 : () => job.value; }",
    },
    {
      name: "exempts a narrowed instance property in the implicit arm",
      code: "export class Job { constructor(readonly kind: 'ready' | 'busy' | 'done') {} normalize(): 0 | 1 | 'done' { if (this.kind === 'ready') return 0; return this.kind === 'busy' ? 1 : this.kind; } }",
    },
    {
      name: "exempts a component only present on the remaining owner",
      filename: "view.tsx",
      languageOptions: { parserOptions: { lang: "tsx" } },
      code: "type Job = { kind: 'ready' } | { kind: 'busy' } | { kind: 'done'; View: () => null }; export function render(job: Job) { if (job.kind === 'ready') return 'ready'; return job.kind === 'busy' ? 'busy' : <job.View />; }",
    },
    {
      name: "exempts a discriminant alias that narrows the original job",
      code: "type Job = { kind: 'ready' | 'busy'; value: null } | { kind: 'done'; value: number }; export function score(job: Job): number { const kind = job.kind; if (kind === 'ready') return 1; return kind === 'busy' ? 2 : job.value; }",
    },
    {
      name: "exempts destructured parameters with a dependent value",
      code: "type Job = { kind: 'ready' | 'busy'; value: null } | { kind: 'done'; value: number }; export function score({ kind, value }: Job): number { if (kind === 'ready') return 1; return kind === 'busy' ? 2 : value; }",
    },
    {
      name: "exempts a narrowed rest tuple parameter",
      code: "type Args = ['ready', null] | ['busy', null] | ['done', number]; export function score(...[kind, value]: Args): number { if (kind === 'ready') return 1; return kind === 'busy' ? 2 : value; }",
    },
    {
      name: "exempts a narrow shorthand value in an object return",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function score(kind: Phase): 0 | 1 | { kind: 'done' } { if (kind === 'ready') return 0; return kind === 'busy' ? 1 : { kind }; }",
    },
    {
      name: "exempts a sparse projection after a single guard",
      code: "type Phase = 'ready' | 'busy' | 'done' | 'waiting'; export function score(x: Phase) { if (x === 'ready') return 1; return x === 'busy' ? 2 : null; }",
    },
    {
      name: "exempts sequential early-return if guards with sparse nullish fallback leaving two or more variants unhandled",
      code: "type Mode = 'none' | 'preserve' | 'classic' | 'automatic' | 'automatic-dev'; export function runtime(m: Mode) { if (m === 'automatic') return 'jsx-runtime'; if (m === 'automatic-dev') return 'jsx-dev-runtime'; return undefined; }",
    },
    {
      name: "exempts sequential early-return if guards with bare return leaving two or more variants unhandled",
      code: "type Mode = 'a' | 'b' | 'c' | 'd'; export function run(m: Mode) { if (m === 'a') return; if (m === 'b') return; return; }",
    },
    {
      name: "exempts sequential early-return if guards when trailing fallback uses satisfies never",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; export function label(task: Task): string { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return (task as never) satisfies never; }",
    },
    {
      name: "exempts sequential early-return if guards when trailing fallback calls a never-parameter witness",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; declare function checkNever(value: never): string; export function label(task: Task): string { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return checkNever(task as never); }",
    },
    {
      name: "exempts early-return if guards when fallback indexes a total Record by the narrowed subject",
      code: "type ShipAnswer = 'ship' | 'fix' | 'canceled' | 'error' | 'partial'; const LABELS: Readonly<Record<ShipAnswer, string>> = { ship: 'Ship', fix: 'Fix', canceled: 'Canceled', error: 'Error', partial: 'Partial' }; export function line(answer: ShipAnswer): string { if (answer === 'ship') return 'Good'; if (answer === 'fix') return 'Fix'; return LABELS[answer]; }",
    },
    {
      name: "exempts early-return if guards when fallback passes the narrowed subject to a strict finite-subset parameter",
      code: "type Event = 'init' | 'ready' | 'error' | 'closed'; function handleTerminal(ev: 'error' | 'closed'): string { return ev === 'error' ? 'Error' : 'Closed'; } export function describe(ev: Event): string { if (ev === 'init') return 'Init'; if (ev === 'ready') return 'Ready'; return handleTerminal(ev); }",
    },
    {
      name: "exempts early-return if guards when fallback switches on the narrowed subject",
      code: "type Status = 'a' | 'b' | 'c' | 'd'; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; switch (s) { case 'c': return 'C'; case 'd': return 'D'; } }",
    },
    {
      name: "exempts early-return if guards on a discriminated union when single remaining variant reads a variant-only payload property",
      code: "type Outcome = { kind: 'saved' } | { kind: 'unconfirmed' } | { kind: 'failed'; message: string } | { kind: 'closed'; replacementId: string }; export function render(outcome: Outcome): string { if (outcome.kind === 'saved') return 'Saved'; if (outcome.kind === 'unconfirmed') return 'Unconfirmed'; if (outcome.kind === 'failed') return outcome.message; return outcome.replacementId; }",
    },
    {
      name: "exempts early-return if guards when trailing conditional reads narrowed variant payloads in both branches",
      code: "type Ev = { kind: 'a' } | { kind: 'b' } | { kind: 'c'; x: string } | { kind: 'd'; y: number }; export function handle(ev: Ev): string { if (ev.kind === 'a') return 'A'; if (ev.kind === 'b') return 'B'; const label = ev.kind === 'c' ? ev.x : String(ev.y); return label; }",
    },
    {
      name: "exempts if/else-if/else chain with sparse nullish fallback leaving two or more variants unhandled",
      code: "type Mode = 'none' | 'preserve' | 'classic' | 'automatic' | 'automatic-dev'; export function runtime(m: Mode): string | undefined { if (m === 'automatic') return 'jsx-runtime'; else if (m === 'automatic-dev') return 'jsx-dev-runtime'; else return undefined; }",
    },
    {
      name: "exempts early-return if guards when sole remaining discriminated-union owner is passed to a narrowed variant helper",
      code: "type Result = { kind: 'ok'; value: number } | { kind: 'retry'; afterMs: number } | { kind: 'failed'; error: string }; function formatFailure(r: Extract<Result, { kind: 'failed' }>): string { return r.error; } export function describe(result: Result): string { if (result.kind === 'ok') return String(result.value); if (result.kind === 'retry') return String(result.afterMs); return formatFailure(result); }",
    },
    {
      name: "exempts early-return if guards when sole remaining variant narrows a shared property type from null to string",
      code: "type Item = { kind: 'pending'; detail: null } | { kind: 'running'; detail: null } | { kind: 'done'; detail: string }; export function formatDetail(item: Item): string { if (item.kind === 'pending') return 'Pending'; if (item.kind === 'running') return 'Running'; return item.detail.toUpperCase(); }",
    },
    {
      name: "exempts sequential early-return if guards with sparse false fallback leaving two or more variants unhandled",
      code: "type NodeKind = 'a' | 'b' | 'c' | 'd' | 'e'; export function matches(kind: NodeKind): boolean { if (kind === 'a') return true; if (kind === 'b') return true; return false; }",
    },
    {
      name: "exempts early-return if guards returning the narrowed subject into a strict subset return type",
      code: "type Role = 'guest' | 'banned' | 'member' | 'admin'; type ActiveRole = 'member' | 'admin'; export function toActiveRole(role: Role): ActiveRole | null { if (role === 'guest') return null; if (role === 'banned') return null; return role; }",
    },
    {
      name: "exempts early-return if guards returning the narrowed owner into a strict variant return type",
      code: "type ApiResult = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; data: number }; export function readyOrNull(res: ApiResult): Extract<ApiResult, { status: 'ready' }> | null { if (res.status === 'loading') return null; if (res.status === 'error') return null; return res; }",
    },
    {
      name: "exempts early-return if guards when destructured shared property is narrowed on the remaining variant",
      code: "type LoadResult = { kind: 'loading'; value: null } | { kind: 'error'; value: null } | { kind: 'ok'; value: string }; export function valueLength(result: LoadResult): number { if (result.kind === 'loading') return 0; if (result.kind === 'error') return -1; const { value } = result; return value.length; }",
    },
    {
      name: "exempts early-return if guards when destructured variant-only property is read on the remaining variant",
      code: "type Outcome = { kind: 'a' } | { kind: 'b' } | { kind: 'c'; payload: string }; export function getPayload(o: Outcome): string { if (o.kind === 'a') return 'A'; if (o.kind === 'b') return 'B'; const { payload } = o; return payload; }",
    },
    {
      name: "exempts early-return if guards passing narrowed owner inside an object literal with a strict subset property type",
      code: "type Step = { kind: 'welcome' } | { kind: 'auth'; reason: string } | { kind: 'ready'; payload: string }; function renderReady(opts: { readonly step: Extract<Step, { kind: 'ready' }> }): string { return opts.step.payload; } export function describeStep(step: Step): string { if (step.kind === 'welcome') return 'Welcome'; if (step.kind === 'auth') return step.reason; return renderReady({ step }); }",
    },
    {
      name: "exempts early-return if guards with a satisfies check narrowing the subject to the remaining subset",
      code: "type Mode = 'fast' | 'balanced' | 'thorough'; export function describeMode(mode: Mode): string { if (mode === 'fast') return 'Fast'; if (mode === 'balanced') return 'Balanced'; const remaining = mode satisfies 'thorough'; return `Mode: ${remaining}`; }",
    },
    {
      name: "exempts early-return if guards indexing a fixed-length readonly tuple by a numeric literal union",
      code: "type Tier = 0 | 1 | 2; const TIER_NAMES = ['free', 'pro', 'enterprise'] as const; export function tierLabel(tier: Tier): string { if (tier === 0) return 'Free Trial'; if (tier === 1) return 'Pro Plan'; return TIER_NAMES[tier]; }",
    },
    {
      name: "exempts early-return if guards with a negated conditional narrowing variant payloads in both branches",
      code: "type Ev = { kind: 'open' } | { kind: 'close' } | { kind: 'data'; chunk: string } | { kind: 'error'; code: number }; export function formatEvent(ev: Ev): string { if (ev.kind === 'open') return 'opened'; if (ev.kind === 'close') return 'closed'; const detail = ev.kind !== 'data' ? String(ev.code) : ev.chunk; return detail; }",
    },
    {
      name: "exempts loop continue guards pushing the narrowed subject into a strict subset array via rest parameter",
      code: "type JobState = 'pending' | 'queued' | 'running' | 'failed'; type ActiveOrFailed = 'running' | 'failed'; export function collect(states: readonly JobState[]): ActiveOrFailed[] { const out: ActiveOrFailed[] = []; for (const state of states) { if (state === 'pending') continue; if (state === 'queued') continue; out.push(state); } return out; }",
    },
    {
      name: "exempts early-return if guards when fallback switch has a throwing default",
      code: "type Status = 'a' | 'b' | 'c' | 'd'; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; switch (s) { case 'c': return 'C'; default: throw new Error('unexpected'); } }",
    },
    {
      name: "exempts early-return if guards when fallback switch default calls assertNever on the subject",
      code: "type Status = 'a' | 'b' | 'c' | 'd'; declare function assertNever(v: never): never; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; switch (s) { case 'c': return 'C'; case 'd': return 'D'; default: return assertNever(s); } }",
    },
    {
      name: "exempts sequential if guards when a branch does not unconditionally exit",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { let score = 0; if (outcome === 'invited') return 1; if (outcome === 'converged') { score = 2; } return score; }",
    },
    {
      name: "exempts sequential early-return if guards when a branch reassigns the subject",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { outcome = 'failed'; return 1; } if (outcome === 'converged') return 2; return 3; }",
    },
    {
      name: "exempts sequential early-return if guards when an intervening statement reassigns the subject",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') return 1; outcome = 'failed'; if (outcome === 'converged') return 2; return 3; }",
    },
    {
      name: "exempts if/else-if chain whose else throws",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } else { throw new Error('unexpected'); } }",
    },
    {
      name: "exempts if/else-if chain that explicitly covers every union member",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } else if (outcome === 'failed') { return 3; } else { return 0; } }",
    },
    {
      name: "exempts chain comparing different subjects",
      code: "type State = 'a' | 'b' | 'c'; export const pick = (x: State, y: State) => x === 'a' ? 1 : y === 'b' ? 2 : 3;",
    },
    {
      name: "exempts a chain whose later mixed test names the subject again",
      code: "type State = 'a' | 'b' | 'c'; export const pick = (x: State, on: boolean) => x === 'a' ? 1 : x === 'b' ? 2 : on && x === 'c' ? 3 : 4;",
    },
    {
      name: "exempts a chain that then tests another field of the same object",
      code: "type Run = { state: 'a' | 'b' | 'c'; error: string }; export const pick = (run: Run) => run.state === 'a' ? 1 : run.state === 'b' ? 2 : run.error ? 3 : 4;",
    },
    {
      name: "exempts a chain whose second later test names the subject",
      code: "type State = 'a' | 'b' | 'c'; export const pick = (x: State, on: boolean) => x === 'a' ? 1 : x === 'b' ? 2 : on ? 3 : x !== 'c' ? 4 : 5;",
    },
    {
      name: "exempts a chain whose later test reads the subject through a constant",
      code: "type State = 'a' | 'b' | 'c'; export function pick(x: State, on: boolean) { const last = x === 'c'; return x === 'a' ? 1 : x === 'b' ? 2 : on && last ? 3 : 4; }",
    },
    ...["const state = run.state;", "const { state } = run;"].map((alias) => ({
      name: `exempts a later test on the object behind ${alias}`,
      code: `type Run = { state: 'a' | 'b' | 'c'; error: string }; export function pick(run: Run) { ${alias} const broken = run.error !== ''; return state === 'a' ? 1 : state === 'b' ? 2 : broken ? 3 : 4; }`,
    })),
    {
      name: "exempts a sparse fallback behind a test on another subject",
      code: "type State = 'a' | 'b' | 'c' | 'd'; export const pick = (x: State, on: boolean) => x === 'a' ? 1 : x === 'b' ? 2 : on ? 3 : null;",
    },
    {
      name: "exempts a full chain that then tests another subject",
      code: "type State = 'a' | 'b' | 'c'; export const pick = (x: State, on: boolean) => x === 'a' ? 1 : x === 'b' ? 2 : x === 'c' ? 3 : on ? 4 : 5;",
    },
    {
      name: "exempts sparse nullish-fallback projections leaving two or more variants unhandled",
      code: "type Mode = 'none' | 'preserve' | 'classic' | 'automatic' | 'automatic-dev'; export const runtime = (m: Mode) => m === 'automatic' ? 'jsx-runtime' : m === 'automatic-dev' ? 'jsx-dev-runtime' : undefined;",
    },
    {
      name: "exempts very large finite unions above the 16-member bound",
      code: `type Big = ${Array.from({ length: 17 }, (_, i) => `'k${i}'`).join(" | ")}; export const label = (k: Big) => k === 'k0' ? 'zero' : k === 'k1' ? 'one' : 'other';`,
    },
    {
      name: "abstains when type-aware services are disabled",
      code: "type Locale = 'ar' | 'en' | 'ur'; export const name = (l: Locale) => l === 'ar' ? 'Arabic' : l === 'ur' ? 'Urdu' : 'English';",
      settings: { sarj: { typeAware: false } },
    },
  ],
  invalid: [
    {
      name: "flags a chain whose fallback goes on with another subject",
      code: "type State = 'ended' | 'connecting' | 'connected' | 'error'; export const label = (state: State, mode: string) => state === 'ended' ? 'Ended' : state === 'connecting' ? 'Connecting' : mode === 'phone' ? 'On a call' : 'Connected';",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "ternary chain", subject: "state", missing: '"connected", "error"' } }],
    },
    {
      name: "flags a chain that goes on with a constant of another object",
      code: "type Run = { state: 'a' | 'b' | 'c' }; export function pick(run: Run, user: { on: boolean }) { const { state } = run; const on = user.on; return state === 'a' ? 1 : state === 'b' ? 2 : on ? 3 : 4; }",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained ternary absorbing an unnamed union variant",
      code: "type Locale = 'ar' | 'en' | 'ur'; export const name = (locale: Locale) => locale === 'ar' ? 'Arabic' : locale === 'ur' ? 'Urdu' : 'English';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained if/else-if/else absorbing an unnamed union variant",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function count(outcome: Outcome) { let failed = 0; if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } else { failed += 1; } return failed; }",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags discriminated union property access in chained ternary",
      code: "type Event = { kind: 'created' } | { kind: 'updated' } | { kind: 'deleted' }; export const badge = (ev: Event) => ev.kind === 'created' ? 'New' : ev.kind === 'updated' ? 'Edited' : 'Removed';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained ternary with multiple missing variants",
      code: "type Status = 'draft' | 'queued' | 'running' | 'failed' | 'done'; export const tone = (s: Status) => s === 'draft' ? 'gray' : s === 'running' ? 'blue' : 'green';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained ternary with disjunction on the same subject",
      code: "type Status = 'draft' | 'queued' | 'running' | 'failed'; export const tone = (s: Status) => (s === 'draft' || s === 'queued') ? 'gray' : s === 'running' ? 'blue' : 'red';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags reversed literal comparisons",
      code: "type Mode = 'fast' | 'balanced' | 'thorough'; export const timeout = (mode: Mode) => 'fast' === mode ? 100 : 'balanced' === mode ? 500 : 2000;",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags nullable 3-member union when a non-null literal is absorbed",
      code: "type Mode = 'fast' | 'balanced' | 'thorough' | null; export const timeout = (mode: Mode) => mode === 'fast' ? 100 : mode === 'balanced' ? 500 : 2000;",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "preserves the missing enum member name after numeric comparisons",
      code: "enum Size { Small = 1, Medium = 2, Large = 3 } export function label(x: Size) { if (x === 3) return 'large'; return x === 1 ? 'small' : 'medium'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "x", missing: "Size.Medium" } }],
    },
    {
      name: "keeps numeric and string enum values distinct",
      code: "enum Code { Count = 1, Text = '1', None = 0 } export function score(x: Code) { if (x === 0) return 0; return x === 1 ? 1 : 2; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "x", missing: "Code.Text" } }],
    },
    {
      name: "keeps unique symbol identity separate from literal values",
      code: "declare const keys: { readonly a: unique symbol; readonly b: unique symbol; readonly c: unique symbol }; export function score(x: (typeof keys)[keyof typeof keys]) { if (x === keys.a) return 1; return x === keys.b ? 2 : 3; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "x", missing: "symbol" } }],
    },
    {
      name: "flags numeric literal union ternary chain",
      code: "type Priority = 1 | 2 | 3; export const label = (p: Priority) => p === 1 ? 'High' : p === 2 ? 'Medium' : 'Low';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "counts a returning ternary as the second test after a single guard",
      code: "type Outcome = 'idle' | 'completed' | 'retried'; export function count(x: Outcome, result: { retries: number }) { if (x === 'idle') return 0; return x === 'completed' ? 1 : result.retries + 1; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "x", missing: "\"retried\"" } }],
    },
    {
      name: "flags an awaited result with an independent fallback even when property names match",
      code: "declare function next(): Promise<'idle' | 'completed' | 'retried'>; export async function count(result: { status: number }) { const status = await next(); if (status === 'idle') return 0; return status === 'completed' ? 1 : { status: result.status }; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "status", missing: "\"retried\"" } }],
    },
    {
      name: "flags a direct call result with an independent fallback",
      code: "declare function next(): 'idle' | 'completed' | 'retried'; export function count(retries: number) { const status = next(); if (status === 'idle') return 0; return status === 'completed' ? 1 : retries + 1; }",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags a literal fallback even when the guard uses a destructured binding",
      code: "export function count({ status }: { status: 'idle' | 'completed' | 'retried' }) { if (status === 'idle') return 0; return status === 'completed' ? 1 : 2; }",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags a member discriminant with an independent call in the fallback",
      code: "type Job = { kind: 'ready' | 'busy' | 'done' }; declare function render(): string; export function label(job: Job) { if (job.kind === 'ready') return 'Ready'; return job.kind === 'busy' ? 'Busy' : render(); }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "job.kind", missing: "\"done\"" } }],
    },
    {
      name: "uses the implicit side of a negated ternary after a single guard",
      code: "type Job = { kind: 'ready' | 'busy' | 'done' }; export function score(job: Job) { if (job.kind === 'ready') return 1; return job.kind !== 'busy' ? 3 : 2; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "job.kind", missing: "\"done\"" } }],
    },
    {
      name: "preserves the existing ternary chain diagnostic after a single guard",
      code: "type Phase = 'ready' | 'busy' | 'done' | 'waiting'; export function score(x: Phase) { if (x === 'ready') return 1; return x === 'busy' ? 2 : x === 'done' ? 3 : 4; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "ternary chain", subject: "x", missing: "\"waiting\"" } }],
    },
    {
      name: "leaves a separate nested ternary dispatch in the consequent to its own visitor",
      code: "type Phase = 'ready' | 'busy' | 'done'; export function score(x: Phase, y: Phase) { if (x === 'ready') return 1; return x === 'busy' ? y === 'ready' ? 2 : y === 'busy' ? 3 : 4 : 5; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "ternary chain", subject: "y", missing: "\"done\"" } }],
    },
    {
      name: "flags sequential early-return if guards absorbing an unnamed union variant",
      code: "type BenchmarkTask = 'stt' | 'tts' | 'turn-detection'; export function leaderboardTitle(task: BenchmarkTask): string { if (task === 'stt') return 'STT Leaderboard'; if (task === 'tts') return 'TTS Leaderboard'; return 'Turn Detection Leaderboard'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags if/else-if chain without else followed by a trailing fallback return",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } return 3; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "outcome", missing: "\"failed\"" } }],
    },
    {
      name: "flags sequential early-return if guards with undefined fallback when only one variant is missing",
      code: "type BenchmarkTask = 'stt' | 'tts' | 'turn-detection'; export function defaultDatasetFor(task: BenchmarkTask): string | undefined { if (task === 'stt') return 'stt-v1'; if (task === 'turn-detection') return 'td-v1'; return undefined; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"tts\"" } }],
    },
    {
      name: "flags sequential early-return if guards with null fallback when only one variant is missing",
      code: "type BenchmarkTask = 'stt' | 'tts' | 'turn-detection'; export function defaultDatasetFor(task: BenchmarkTask): string | null { if (task === 'stt') return 'stt-v1'; if (task === 'turn-detection') return 'td-v1'; return null; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"tts\"" } }],
    },
    {
      name: "flags sequential early-return if guards with throwing branch and fallback return",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') return 1; if (outcome === 'converged') throw new Error('bad'); return 3; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "outcome", missing: "\"failed\"" } }],
    },
    {
      name: "flags sequential early-return if guards inside a nested block",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; export function label(enabled: boolean, task: Task): string { if (enabled) { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return 'Turn Detection'; } return ''; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags sequential early-return if guards inside a SwitchCase consequent",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; export function label(mode: number, task: Task): string { switch (mode) { case 1: if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return 'Turn Detection'; default: return ''; } }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags sequential early-return if guards with disjunction on the same subject",
      code: "type Status = 'draft' | 'queued' | 'running' | 'failed'; export function tone(s: Status) { if (s === 'draft' || s === 'queued') return 'gray'; if (s === 'running') return 'blue'; return 'red'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"failed\"" } }],
    },
    {
      name: "flags sequential early-return if guards preceded by an unrelated early return",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; export function label(ready: boolean, task: Task): string { if (!ready) return ''; if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return 'Turn Detection'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags sequential early-return if guards with a const binding before the trailing return",
      code: "type BenchmarkTask = 'stt' | 'tts' | 'turn-detection'; export function leaderboardTitle(task: BenchmarkTask): string { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; const fallback = 'Turn Detection'; return fallback; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags sequential void early-return if guards absorbing an unnamed variant into trailing statements",
      code: "type Mode = 'left' | 'right' | 'stereo'; export function apply(g: { left: number; right: number }, mode: Mode): void { if (mode === 'left') { g.left = 1; g.right = 0; return; } if (mode === 'right') { g.left = 0; g.right = 1; return; } g.left = 0.5; g.right = 0.5; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "mode", missing: "\"stereo\"" } }],
    },
    {
      name: "flags sequential early-return if guards whose fallback calls a non-never-parameter helper returning never",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; declare function redirect(url: string): never; export function label(task: Task): string { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return redirect('/'); }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "absorbs trailing ternary on the same subject into one accurate early-return diagnostic",
      code: "type Status = 'a' | 'b' | 'c' | 'd' | 'e'; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; return s === 'c' ? 'C' : s === 'd' ? 'D' : 'E'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"e\"" } }],
    },
    {
      name: "flags sequential early-return if guards with try/catch returning in both branches",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; declare function loadStt(): string; export function load(task: Task): string { if (task === 'stt') { try { return loadStt(); } catch { return 'STT'; } } if (task === 'tts') return 'TTS'; return 'Turn Detection'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags sequential loop continue guards absorbing an unnamed union variant",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; export function collect(tasks: readonly Task[]): string[] { const out: string[] = []; for (const task of tasks) { if (task === 'stt') { out.push('STT'); continue; } if (task === 'tts') { out.push('TTS'); continue; } out.push('Turn Detection'); } return out; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags early-return if guards when fallback indexes an open Record<string, string>",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; declare const LABELS: Record<string, string>; export function label(task: Task): string { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; return LABELS[task] ?? ''; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags if/else-if/else chain with undefined fallback when only one variant is missing",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; export function dataset(task: Task): string | undefined { if (task === 'stt') return 'stt-v1'; else if (task === 'turn-detection') return 'td-v1'; else return undefined; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "if/else chain", subject: "task", missing: "\"tts\"" } }],
    },
    {
      name: "flags early-return if guards when fallback indexes a Partial<Record<Union, V>>",
      code: "type Status = 'a' | 'b' | 'c' | 'd'; declare const partial: Partial<Record<Status, string>>; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; return partial[s] ?? 'fallback'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"c\", \"d\"" } }],
    },
    {
      name: "flags early-return if guards when fallback switch has a non-exhaustive silent default",
      code: "type Status = 'a' | 'b' | 'c' | 'd'; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; switch (s) { case 'c': return 'C'; default: return 'fallback'; } }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"c\", \"d\"" } }],
    },
    {
      name: "flags early-return if guards with helper ternary or negated return ternary still absorbing variants",
      code: "type Status = 'a' | 'b' | 'c' | 'd'; export function a(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; const p = s === 'c' ? 'C:' : 'Other:'; return p + 'x'; } export function b(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; return s !== 'c' ? 'Other' : 'C'; }",
      errors: [
        { messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"c\", \"d\"" } },
        { messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"d\"" } },
      ],
    },
    {
      name: "flags early-return if guards with both helper ternary and trailing ternary without poisoning consumedTernaries",
      code: "type Status = 'a' | 'b' | 'c' | 'd' | 'e'; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; const tag = s === 'c' ? 'special' : 'normal'; return s === 'c' ? tag : s === 'd' ? 'D' : 'E'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"e\"" } }],
    },
    {
      name: "flags early-return if guards when fallback calls assertNever on an unrelated variable",
      code: "type Task = 'stt' | 'tts' | 'turn-detection'; declare function assertNever(v: never): never; export function label(task: Task, other: 'x'): string { if (task === 'stt') return 'STT'; if (task === 'tts') return 'TTS'; if (other !== 'x') return assertNever(other); return 'Turn Detection'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "task", missing: "\"turn-detection\"" } }],
    },
    {
      name: "flags sequential early-return if guards with false fallback when only one variant is missing",
      code: "type Op = '&&' | '||' | '??'; export function isShortCircuit(op: Op): boolean { if (op === '&&') return true; if (op === '||') return true; return false; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "op", missing: "\"??\"" } }],
    },
    {
      name: "flags early-return if guards when trailing conditional reads a narrowed payload only in its consequent and absorbs remaining variants in its alternate",
      code: "type Ev = { kind: 'a' } | { kind: 'b' } | { kind: 'c'; x: string } | { kind: 'd' }; export function handle(ev: Ev): string { if (ev.kind === 'a') return 'A'; if (ev.kind === 'b') return 'B'; const label = ev.kind === 'c' ? ev.x : 'fallback'; return label; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "ev.kind", missing: "\"c\", \"d\"" } }],
    },
    {
      name: "flags early-return if guards when fallback indexes an empty object cast or open Record",
      code: "type Status = 'a' | 'b' | 'c'; const empty: Record<string, string> = {}; export function label(s: Status): string { if (s === 'a') return 'A'; if (s === 'b') return 'B'; return empty[s] ?? 'fallback'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "s", missing: "\"c\"" } }],
    },
    {
      name: "flags early-return if guards when fallback indexes an open array by a numeric literal union",
      code: "type Tier = 0 | 1 | 2; const names: readonly string[] = ['free', 'pro', 'enterprise']; export function tierLabel(tier: Tier): string { if (tier === 0) return 'Free'; if (tier === 1) return 'Pro'; return names[tier] ?? 'Other'; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "tier", missing: "2" } }],
    },
    {
      name: "flags early-return if guards when return type is the full un-narrowed union",
      code: "type Role = 'guest' | 'banned' | 'member' | 'admin'; export function keep(role: Role): Role { if (role === 'guest') return 'member'; if (role === 'banned') return 'member'; return role; }",
      errors: [{ messageId: "nonExhaustiveBranch", data: { kind: "early-return if chain", subject: "role", missing: "\"admin\", \"member\"" } }],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-non-exhaustive-union-branch"])).resolves.toBeGreaterThan(0);
});
