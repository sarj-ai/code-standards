import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-open-record-in-domain-model.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-open-record-in-domain-model", rule, {
  valid: [
    {
      name: "accepts explicit domain interface fields",
      code: "export interface CallSummary { readonly id: string; readonly durationSeconds: number; }",
    },
    {
      name: "accepts typed Record with specific value type",
      code: "export interface CallMetrics { readonly countsByStatus: Readonly<Record<string, number>>; }",
    },
    {
      name: "exempts named JsonObject helper alias",
      code: "export type JsonObject = Readonly<Record<string, unknown>>;",
    },
    {
      name: "exempts named Metadata helper alias",
      code: "export type EventMetadata = Record<string, unknown>;",
    },
    {
      name: "ignores non-exported local types",
      code: "interface InternalBag { readonly raw: Record<string, unknown>; }",
    },
    {
      name: "skips declaration files",
      filename: "src/types.d.ts",
      code: "export interface External { readonly data: Record<string, unknown>; }",
    },
    {
      name: "skips test files",
      filename: "src/order.test.ts",
      code: "export interface Fixture { readonly data: Record<string, unknown>; }",
    },
    {
      name: "exempts JsonSchema and JSONSchema meta-type aliases",
      code: "export type JSONSchema = boolean | (Record<string, unknown> & { readonly $defs?: Record<string, JSONSchema> });",
    },
    {
      name: "exempts unknown-narrowing type guard",
      code: "export function isRecord(value: unknown): value is Record<string, unknown> { return typeof value === \"object\" && value !== null; }",
    },
    {
      name: "exempts readonly unknown-narrowing type guard arrow function",
      code: "export const isReadonlyRecord = (value: unknown): value is Readonly<Record<string, unknown>> => typeof value === \"object\" && value !== null;",
    },
    {
      name: "exempts single-parameter unknown-narrowing helper returning Record<string, unknown> | null",
      code: "export function asRecord(value: unknown): null | Record<string, unknown> { return typeof value === \"object\" && value !== null ? (value as Record<string, unknown>) : null; }",
    },
    {
      name: "exempts single-parameter unknown-narrowing arrow returning Readonly<Record<string, unknown>> | undefined",
      code: "export const asReadonlyRecord = (value: unknown): Readonly<Record<string, unknown>> | undefined => undefined;",
    },
    {
      name: "skips script files under scripts/",
      filename: "scripts/sync-catalog.ts",
      code: "export function runSync(env: Readonly<Record<string, unknown>>): void {}",
    },
    {
      name: "skips script files under .github/scripts/",
      filename: ".github/scripts/preflight.mts",
      code: "export function runPreflight(env: Readonly<Record<string, unknown>>): void {}",
    },
    {
      name: "skips ambient export declare function",
      code: "export declare function legacy(payload: Record<string, unknown>): void;",
    },
    {
      name: "ignores callbacks passed to exported factory calls",
      code: "export const Route = defineRoute({ validateSearch: (search: Record<string, unknown>) => search });",
    },
    {
      name: "skips files with @generated header",
      filename: "src/schema.ts",
      code: "// @generated\nexport interface Gen { readonly data: Record<string, unknown>; }",
    },
    {
      name: "ignores an unexported alias that no exported contract uses",
      code: "type Json = Record<string, unknown>;\nfunction local(value: Json): void {}\nexport function total(value: number): number { return value; }",
    },
    {
      name: "exempts an unexported JsonObject alias in an exported contract",
      code: "type JsonObject = Record<string, unknown>;\nexport interface Order { readonly metadata: JsonObject; }",
    },
    {
      name: "exempts unknown-narrowing helpers and guards that return a local alias",
      code: "type Json = Record<string, unknown>;\nexport function readJson(value: unknown): Json | null { return null; }\nexport function isJson(value: unknown): value is Json { return true; }",
    },
    {
      name: "ignores type re-exports from another module",
      code: "interface Order { readonly payload: Record<string, unknown>; }\nexport type { Order } from './order.js';",
    },
    {
      name: "ignores private, protected, and overriding class members",
      code: "export class Client extends Base { #raw: Record<string, unknown> = {}; private cached: Record<string, unknown> = {}; protected send(body: Record<string, unknown>): void {} override post(body: Record<string, unknown>): void {} }",
    },
    {
      name: "ignores classes that implement an interface",
      code: "export class Client implements Port { post(body: Record<string, unknown>): void {} }",
    },
    {
      name: "ignores a type parameter that shadows an open alias",
      code: "type Payload = Record<string, unknown>;\nexport interface Job<Payload> { readonly payload: Payload; }\nexport function id<Payload>(value: Payload): Payload { return value; }",
    },
    {
      name: "ignores an inferred type and a namespace member that shadow an open alias",
      code: "type Item = Record<string, unknown>;\nexport type Element<List> = List extends (infer Item)[] ? Item : never;\nexport namespace Orders { type Item = { readonly id: string }; export interface Order { readonly item: Item; } }",
    },
    {
      name: "ignores unexported classes",
      code: "class Client { post(body: Record<string, unknown>): void {} }",
    },
  ],
  invalid: [
    {
      name: "reports a local alias once when exported contracts use it",
      code: "type Json = Readonly<Record<string, unknown>>;\nexport function toFacts(config: Json): string[] { return []; }\nexport interface Version { readonly config: Json | null; }",
      errors: [{ messageId: "openAliasInDomainModel", data: { alias: "Json" }, line: 1, column: 13 }],
    },
    {
      name: "reports declarations exported through a separate export list",
      code: "interface Order { readonly payload: Record<string, unknown>; }\nfunction submit(body: Record<string, unknown>): void {}\nconst send = (body: Record<string, unknown>): void => {};\nexport { submit, send };\nexport type { Order };",
      errors: [
        { messageId: "openRecordInDomainModel", line: 1 },
        { messageId: "openRecordInDomainModel", line: 2 },
        { messageId: "openRecordInDomainModel", line: 3 },
      ],
    },
    {
      name: "reports a declaration exported as default by name",
      code: "function submit(body: Record<string, unknown>): void {}\nexport default submit;",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports a separately exported alias at its declaration",
      code: "type Payload = Record<string, unknown>;\nexport interface Order { readonly payload: Payload; }\nexport type { Payload };",
      errors: [{ messageId: "openRecordInDomainModel", line: 1 }],
    },
    {
      name: "reports public class methods, properties, and constructor parameters",
      code: "export class Client { readonly last: Record<string, unknown> = {}; constructor(private readonly defaults: Record<string, unknown>) {} post(body: Record<string, unknown>): void {} }",
      errors: [
        { messageId: "openRecordInDomainModel" },
        { messageId: "openRecordInDomainModel" },
        { messageId: "openRecordInDomainModel" },
      ],
    },
    {
      name: "reports a local alias in an exported extends clause",
      code: "type Json = Record<string, unknown>;\nexport interface Order extends Json { readonly id: string; }",
      errors: [{ messageId: "openAliasInDomainModel", line: 1 }],
    },
    {
      name: "reports an arrow function property of an exported class",
      code: "export class Client { post = (body: Record<string, unknown>): void => {}; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports abstract members of an exported class",
      code: "export abstract class Store { abstract readonly state: Record<string, unknown>; abstract save(row: Record<string, unknown>): void; }",
      errors: [{ messageId: "openRecordInDomainModel" }, { messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports Record<string, unknown> in exported interface",
      code: "export interface Order { readonly payload: Record<string, unknown>; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports Readonly<Record<string, any>> in exported type alias",
      code: "export type OrderProps = { readonly extra: Readonly<Record<string, any>> };",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports { [key: string]: unknown } in exported interface",
      code: "export interface BatchRow { readonly cells: { [key: string]: unknown }; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports open index signature directly on exported interface",
      code: "export interface OpenContract { readonly [key: string]: unknown; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports Record<string, unknown> in exported function contract",
      code: "export function submitOrder(payload: Record<string, unknown>): Promise<Record<string, unknown>> { return Promise.resolve(payload); }",
      errors: [{ messageId: "openRecordInDomainModel" }, { messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports open index signature in mixed exported interface",
      code: "export interface Order { readonly id: string; readonly [key: string]: unknown; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports open index signature in mixed exported type literal",
      code: "export type Order = { readonly id: string; readonly [key: string]: unknown };",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports exported interface extending Record<string, unknown>",
      code: "export interface OpenOrder extends Record<string, unknown> { readonly id: string; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports directly exported arrow function contract",
      code: "export const submitOrder = (payload: Record<string, unknown>): Promise<Record<string, unknown>> => Promise.resolve(payload);",
      errors: [{ messageId: "openRecordInDomainModel" }, { messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports directly exported typed arrow variable",
      code: "export const handleOrder: (payload: Record<string, unknown>) => void = () => {};",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports exported default arrow function",
      code: "export default (payload: Record<string, unknown>): Record<string, unknown> => payload;",
      errors: [{ messageId: "openRecordInDomainModel" }, { messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports exported function overload signature",
      code: "export function parseOrder(payload: Record<string, unknown>): void;\nexport function parseOrder(payload: unknown): void {}",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports non-unknown intersection type guard parameter and predicate",
      code: "export function isStructured(result: null | Record<string, unknown>): result is Record<string, unknown> & { readonly ok: boolean } { return result !== null; }",
      errors: [{ messageId: "openRecordInDomainModel" }, { messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports unknown-narrowing helper returning Record<string, any> | null",
      code: "export function asAnyRecord(value: unknown): null | Record<string, any> { return null; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports multi-parameter function returning Record<string, unknown> | null",
      code: "export function parseRecord(value: unknown, label: string): null | Record<string, unknown> { return null; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-open-record-in-domain-model"])).resolves.toBeGreaterThan(0);
});
