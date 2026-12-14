import rule from "../../src/rules/prefer-readonly-record-constant.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "readonlyRecord" } as const;

ruleTester().run("prefer-readonly-record-constant", rule, {
  valid: [
    "type Fault = 'denied' | 'missing'; const FAULT_TEXT: Readonly<Record<Fault, string>> = { denied: 'Allow access', missing: 'Connect one' }; export const text = (fault: Fault): string => FAULT_TEXT[fault];",
    "const COUNTS: Record<string, number> = {}; export function bump(key: string): void { COUNTS[key] = (COUNTS[key] ?? 0) + 1; }",
    "const SEEN: Record<string, boolean> = {}; export function forget(key: string): void { delete SEEN[key]; }",
    "const TOTALS: Record<string, number> = { a: 0 }; export function bump(): void { TOTALS.a++; }",
    "const EXTRA: Record<string, string> = {}; export function merge(next: Record<string, string>): void { Object.assign(EXTRA, next); }",
    "const TABLE: Record<string, string> = {}; export function put(key: string): void { const alias = TABLE; alias[key] = key; }",
    "const QUEUES: Record<string, number[]> = { a: [] }; export function push(value: number): void { QUEUES.a.push(value); }",
    "const labels: Record<string, string> = { a: 'A' }; export const label = (key: string): string | undefined => labels[key];",
    "export function local(): string { const LABELS: Record<string, string> = { a: 'A' }; return LABELS.a ?? ''; }",
    "type Record<K extends string, V> = { [key in K]: V }; const LABELS: Record<'a', string> = { a: 'A' }; export const a = LABELS.a;",
    "const LABELS: Map<string, string> = new Map(); export const a = LABELS.get('a');",
    "const LABELS: Labels = { a: 'A' }; type Labels = Record<string, string>; export const a = LABELS.a;",
    { code: "const LABELS: Record<string, string> = { a: 'A' }; export const a = LABELS.a;", filename: "src/labels.test.ts" },
  ],
  invalid: [
    {
      code: "type Failure = 'PermissionDenied' | 'NotFound'; const MICROPHONE_MESSAGES: Record<Failure, string> = { PermissionDenied: 'Allow access', NotFound: 'Connect one' }; export const message = (failure: Failure): string => MICROPHONE_MESSAGES[failure];",
      output: "type Failure = 'PermissionDenied' | 'NotFound'; const MICROPHONE_MESSAGES: Readonly<Record<Failure, string>> = { PermissionDenied: 'Allow access', NotFound: 'Connect one' }; export const message = (failure: Failure): string => MICROPHONE_MESSAGES[failure];",
      errors: [error],
    },
    {
      code: "type Range = 'short' | 'long'; export const RANGE_TO_SECONDS: Record<Range, { min: number; max: number | null }> = { short: { min: 0, max: 60 }, long: { min: 60, max: null } };",
      errors: [error],
    },
    {
      code: "type Kind = 'date' | 'email' | 'url'; const KIND_TO_FORMAT: Partial<Record<Kind, 'date' | 'email'>> = { date: 'date', email: 'email' }; export const format = (kind: Kind) => KIND_TO_FORMAT[kind];",
      output: "type Kind = 'date' | 'email' | 'url'; const KIND_TO_FORMAT: Readonly<Partial<Record<Kind, 'date' | 'email'>>> = { date: 'date', email: 'email' }; export const format = (kind: Kind) => KIND_TO_FORMAT[kind];",
      errors: [error],
    },
    {
      code: "const env: Record<string, string> = { dev: 'Development' }; export { env }; export const keys = Object.keys(env);",
      errors: [error],
    },
    {
      code: "const LABELS: Record<string, string> = { a: 'A' }; export function all(): string[] { const view = LABELS; for (const key in view) void key; return Object.values(LABELS); }",
      output: "const LABELS: Readonly<Record<string, string>> = { a: 'A' }; export function all(): string[] { const view = LABELS; for (const key in view) void key; return Object.values(LABELS); }",
      errors: [error],
    },
  ],
});
