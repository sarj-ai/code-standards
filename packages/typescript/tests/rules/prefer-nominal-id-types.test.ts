import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/prefer-nominal-id-types.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const RULE_TESTER = ruleTester();
const OVERLOAD_SOURCE =
  "export type AccountId = string & { readonly account: unique symbol }; export type InvoiceId = string & { readonly invoice: unique symbol }; export function load(accountId: AccountId, invoiceId: InvoiceId): void; export function load(accountId: string, invoiceId: string): void {}";
const OVERLOAD_FIXED = OVERLOAD_SOURCE.replace(
  "accountId: string, invoiceId: string",
  "accountId: AccountId, invoiceId: InvoiceId",
);

RULE_TESTER.run("prefer-nominal-id-types", rule, {
  valid: [
    {
      name: "keeps open operational versions open through aliases",
      code: "type ServiceVersion = string; function start(serviceVersion: ServiceVersion = 'dev', releaseVersion: ServiceVersion = 'next') {}",
    },
    {
      name: "preserves independently constrained template identifier domains",
      code: "type AccountId = `account:${string}`; type InvoiceId = `invoice:${string}`; function load(accountId: AccountId, invoiceId: InvoiceId) {}",
    },

    "function start(serviceVersion: string = 'dev', releaseVersion: string = 'dev') {}",
    "function start(serviceVersion = 'dev', releaseVersion = 'prod') {}",
    "function load(accountId = '', invoiceId = '') {}",

    "function load(accountId: bigint, invoiceId: bigint) {}",
    "function load(accountId: boolean, invoiceId: boolean) {}",
    "function load(accountId: 'account', invoiceId: 'invoice') {}",
    "function load(accountIds: string, invoiceIds: string) {}",
    "function load(account_id: string, account_ids: ReadonlyArray<string>) {}",
    "function load(accountIds: string[][], invoiceIds: string[][]) {}",
    "function load(accountIds: [string, string], invoiceIds: [string, string]) {}",
    "function load(accountIds: Set<string>, invoiceIds: Set<string>) {}",
    "function load(accountIds: Array<string | number>, invoiceIds: string[]) {}",
    "function load(accountId: string | null | number, invoiceId: string) {}",
    "function load(accountId: null | undefined, invoiceId: null | undefined) {}",

    "type AccountId = string & { readonly account: unique symbol }; function load(accountId: AccountId, invoiceId: string) {}",
    "type AccountId = string & { readonly account: unique symbol }; function load(accountIds: AccountId[], invoiceIds: string[]) {}",
    "enum Id { Account = 'account', Invoice = 'invoice' } function load(accountId: Id, invoiceId: Id) {}",
    "interface Id { value: string } function load(accountId: Id, invoiceId: Id) {}",
    "declare namespace Domain { type Id = string } function load(accountId: Domain.Id, invoiceId: Domain.Id) {}",
    "type Id<T> = string; function load(accountId: Id<'account'>, invoiceId: Id<'invoice'>) {}",
    "type Id<T = string> = T; function load(accountId: Id, invoiceId: Id) {}",
    "type RawId = string; function outer<RawId>() { type Id = RawId; function load(accountId: Id, invoiceId: Id) {} }",
    "type Id = string; class Store<Id> { load(accountId: Id, invoiceId: Id) {} }",
    "type Id = string; interface Store<Id> { load(accountId: Id, invoiceId: Id): void }",
    "type Id = string; type Load<Id> = (accountId: Id, invoiceId: Id) => void;",
    "type Id = string; interface Load { <Id>(accountId: Id, invoiceId: Id): void }",
    "type Id = string; interface Store { new<Id>(accountId: Id, invoiceId: Id): Store }",
    "type Id = string; type Store = new<Id>(accountId: Id, invoiceId: Id) => object;",
    "type Id = Id; function load(accountId: Id, invoiceId: Id) {}",
    "type A0 = string; type A1 = A0; type A2 = A1; type A3 = A2; type A4 = A3; type A5 = A4; type A6 = A5; type A7 = A6; type A8 = A7; type A9 = A8; type A10 = A9; type A11 = A10; type A12 = A11; type A13 = A12; type A14 = A13; type A15 = A14; type A16 = A15; type A17 = A16; type A18 = A17; type A19 = A18; type A20 = A19; function load(accountId: A20, invoiceId: A20) {}",
    "function load(accountId: String, invoiceId: String) {}",
    "type AccountId = string & { readonly account: unique symbol }; type InvoiceId = string & { readonly invoice: unique symbol }; interface Load { (accountId: AccountId, invoiceId: InvoiceId): void }",
    "type ReadonlyArray<T> = { value: T }; function load(accountIds: ReadonlyArray<string>, invoiceIds: ReadonlyArray<string>) {}",
    "interface Array<T> { value: T } function load(accountIds: Array<string>, invoiceIds: Array<string>) {}",
    "import type { Array } from './wire'; function load(accountIds: Array<string>, invoiceIds: Array<string>) {}",

    "function load(accountId: string) { return (invoiceId: string) => {}; }",
    "function load(accountId: string) {} function save(invoiceId: string) {}",
    "function load({ accountId, invoiceId }: { accountId: string; invoiceId: string }) {}",
    "function load([accountId, invoiceId]: [string, string]) {}",
    "function load(accountIds: string[], ...invoiceIds: string[]) {}",
    "function load(this: { accountId: string; invoiceId: string }, accountId: string) {}",
    "function load(id: string, ids: string[], accountID: string, invoiceID: string) {}",

    "function load(request_id: string, trace_id: string, spanId: string, correlationId: string, processId: string, threadId: string, timeoutId: string, intervalId: string, accountId: string) {}",
    "function load(requestIds: string[], trace_ids: string[], accountIds: string[]) {}",
    {
      filename: "src/store.d.ts",
      code: "declare function load(accountId: string, invoiceId: string): void;",
    },
    {
      filename: "src/store.d.mts",
      code: "declare function load(accountId: string, invoiceId: string): void;",
    },
    {
      filename: "src/store.d.cts",
      code: "declare function load(accountId: string, invoiceId: string): void;",
    },
    {
      filename: "src/client.gen.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
    },
    {
      filename: "C:\\repo\\__generated__\\store.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
    },
    {
      code: "/* Generated by schema compiler. Do not edit. */\ninterface Load { (accountId: string, invoiceId: string): void }",
    },
    "function parse(accountIds: string | undefined, defaultAccountId: string | undefined) {}",
    "function load(accountId: string) {}",
    "function load(accountId: string, invoiceId: number) {}",
    "function load(accountId: string, accountIds: string[]) {}",
    "function load(accountId: string, account_id: string) {}",
    "function load(accountId: string, label: string) {}",
    "function load(requestId: string, traceId: string, accountId: string) {}",
    "function load(timeout_id: number, intervalId: number) {}",
    "function load(accountIds: string[], invoiceId: string) {}",
    "function load(accountIds: (string | number)[], invoiceIds: string[]) {}",
    "function load(accountId: string | number, invoiceId: string) {}",
    "type AccountId = string & { readonly brand: unique symbol }; type InvoiceId = string & { readonly brand: unique symbol }; function load(accountId: AccountId, invoiceId: InvoiceId) {}",
    "import type { AccountId, InvoiceId } from './ids'; function load(accountId: AccountId, invoiceId: InvoiceId) {}",
    "type A = B; type B = A; function load(accountId: A, invoiceId: B) {}",
    "type Id = string; function load<Id>(accountId: Id, invoiceId: Id) {}",
    "type Id = string; function outer() { type Id = { value: string }; function load(accountId: Id, invoiceId: Id) {} }",
    "type Array<T> = { value: T }; function load(accountIds: Array<string>, invoiceIds: Array<string>) {}",
    "interface Request { accountId: string; invoiceId: string }",
    "type Request = { accountId: string; invoiceId: string }",
    {
      filename: "src/generated/client.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
    },
    {
      code: "// @generated\nfunction load(accountId: string, invoiceId: string) {}",
    },
  ],
  invalid: [
    {
      name: "reuses already-authored public overload brands",
      code: OVERLOAD_SOURCE,
      output: OVERLOAD_FIXED,
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      name: "checks authored MTS boundaries",
      filename: "src/store.mts",
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      name: "checks authored CTS boundaries",
      filename: "src/store.cts",
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },

    {
      code: "interface Load { (accountId: string, invoiceId: string): void }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Load = { (accountId: string, invoiceId: string): void };",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "interface Store { new(accountId: string, invoiceId: string): Store }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Store = new(accountId: string, invoiceId: string) => object;",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Store = abstract new(accountId: string, invoiceId: string) => object;",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "const store = { load(accountId: string, invoiceId: string) {} };",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "class Store { constructor(public accountId: string, private readonly invoiceId: string) {} }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "class Store { constructor(public accountId: string = '', private invoiceId: string = '') {} }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "interface Store { load: (accountId: string, invoiceId: string) => void }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string, invoiceId: string): void; function load(accountId: number, invoiceId: number): void; function load(accountId: unknown, invoiceId: unknown) {}",
      errors: [
        { messageId: "preferNominalIds" },
        { messageId: "preferNominalIds" },
      ],
    },

    {
      code: "const Array = 1; function load(accountIds: Array<string>, invoiceIds: Array<string>) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(Array: unknown, accountIds: Array<string>, invoiceIds: ReadonlyArray<string>) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; const Id = 1; function load(accountId: Id, invoiceId: Id) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; function outer() { const Id = 1; function load(accountId: Id, invoiceId: Id) {} }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; function load(Id: unknown, accountId: Id, invoiceId: Id) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },

    {
      code: "type Id = string; type Alias = Id; function load<Id>(accountId: Alias, invoiceId: Alias) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; { type Id = number; function load(accountId: Id, invoiceId: Id) {} }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type A = string; type B = A; type C = B; type D = C; function load(accountId: D, invoiceId: D) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; function Id() {} function load(accountId: Id, invoiceId: Id) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; function outer() { class Other {} const Id = Other; return (accountId: Id, invoiceId: Id) => {}; }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; namespace Domain { function load(accountId: Id, invoiceId: Id) {} }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: Id, invoiceId: Id) {} type Id = string;",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string | null; type Ids = ReadonlyArray<Id>; function load(accountIds: Ids | undefined, invoiceIds: readonly (string | null)[]) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountIds: number[], invoice_ids: readonly number[]) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId?: number | null, invoiceId?: number | undefined) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string | undefined | null, invoiceId: string | null | undefined) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountIds: readonly (string | undefined)[], invoiceIds: Array<string | null>) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string, account_id: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(requestedId: string, traceableId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string, requestId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function outer(accountId: string) { return (invoiceId: string, workspaceId: string) => {}; }",
      errors: [{ messageId: "preferNominalIds" }],
    },

    {
      code: "function load(\n  accountId: string,\n  invoiceId: string,\n  workspaceId: string,\n) {}",
      errors: [
        {
          messageId: "preferNominalIds",
          type: "Identifier",
          line: 3,
          column: 3,
          endLine: 3,
          endColumn: 20,
        },
      ],
      output: null,
    },
    {
      code: "function load(accountId: string, invoiceId: string) {} function save(workspaceId: number, taskId: number) {}",
      errors: [
        { messageId: "preferNominalIds" },
        { messageId: "preferNominalIds" },
      ],
    },

    {
      filename: "src/generated-tools/store.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "const marker = '@generated'; function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "const marker = 1; // @generated\nfunction load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "// Generated by Codex\nfunction load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      filename: "src/external/store.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string, invoiceId: string, workspaceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "const load = (account_id: number, invoice_id: number) => {};",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "const load = function(accountId: string, invoiceId: string) {};",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "class Store { load(accountId: string, invoiceId: string) {} }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "interface Store { load(accountId: string, invoiceId: string): void }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Load = (accountId: string, invoiceId: string) => void;",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "declare function load(accountId: string, invoiceId: string): void;",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "abstract class Store { abstract load(accountId: string, invoiceId: string): void }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Id = string; type OtherId = Id; function load(accountId: Id, invoiceId: OtherId) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string | null, invoiceId?: string | undefined) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountIds: readonly string[], invoiceIds: ReadonlyArray<string>) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "type Ids = string[]; function load(accountIds: Ids, invoiceIds: Array<string>) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function load(accountId: string = '', invoiceId: string = '') {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      code: "function outer() { type Id = number; return (accountId: Id, invoiceId: Id) => {}; }",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      filename: "src/api/adapters/store.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
    {
      filename: "tests/store.test.ts",
      code: "function load(accountId: string, invoiceId: string) {}",
      errors: [{ messageId: "preferNominalIds" }],
    },
  ],
});

ruleTester().run("forwarded-identifier-roles", rule, {
  valid: [
    "function load(id: string, teamId: string) { send({ id, teamId }); }",
    "function load(id: string, teamId: string) { send({ userId: id }); }",
    "function load(id: string, teamId: string) { send({ userId: id, label: teamId }); }",
    "function load(id: string, teamId: string) { audit(teamId); send({ userId: id, teamId: selected }); }",
    "import { toTeamQuery } from './query'; function load(id: string, teamId: string) { audit(teamId); send({ userId: id, ...toTeamQuery(selected) }); }",
    "import { toTeamQuery } from './query'; function load(id: string, teamId: string) { send({ userId: id, ...toTeamQuery(teamId, id) }); }",
    "import { toSteamQuery } from './query'; function load(id: string, teamId: string) { send({ userId: id, ...toSteamQuery(teamId) }); }",
    "import { query as toTeamQuery } from './query'; function load(id: string, teamId: string) { send({ userId: id, ...toTeamQuery(teamId) }); }",
    "declare function query(value: string): { teamIds: string }; function load(id: string, teamId: string) { send({ userId: id, ...query(teamId) }); }",
    "function load(id: string, teamId: string) { send({ userId: id, ...extra }); }",
    "function save(id: string, teamId: string, extra: (value: string) => object): { teamId: string } { return send({ userId: id, ...extra(teamId) }); }",
    "function load(id: string, teamId: string) { return { userId: id, teamId }; }",
    "function load(id: string, teamId: string) { return () => send({ userId: id, teamId }); }",
    "function load(id: string, teamId: string) { if (teamId) { const id = 'fixed'; send({ userId: id, teamId }); } }",
    "function load(id: string, teamId: string) { if (id) { const teamId = 'fixed'; send({ userId: id, teamId }); } }",
    "function load(id: string, teamId: string) { ({ next: id } = input); send({ userId: id, teamId }); }",
    "function load(id: string, teamId: string) { teamId = 'fixed'; send({ userId: id, teamId }); }",
    "function load(id: string, team_id: string) { send({ teamId: id, team_id }); }",
    "function load(id: string, teamId: string) { if (id === teamId) send({ currentTeamId: id, ...selected(teamId) }); }",
    "function load(id: string, teamId: string) { send({ current_team_id: id, teamId }); }",
    "function load(id: string, currentTeamId: string) { send({ teamId: id, currentTeamId }); }",
    "function load(id: string, actorId: string) { if (actorId !== id) send({ userId: id, actorId }); }",
    "function load(id: string, actorId: string) { if (id === actorId) send({ userId: id, ...selected(actorId) }); }",
    "function link(id: string, parentId: string = id) { send({ nodeId: id, parentId }); }",
    "function link(id: string, parentId: string = id satisfies string) { send({ nodeId: id, parentId }); }",
    "function link(parentId: string, id: string = parentId!) { send({ nodeId: id, parentId }); }",
    "function link(id: string, parentId: string) { if (!Object.is(id, parentId)) send({ nodeId: id, parentId }); }",
    "function pair(id: number, peerId: number) { send({ nodeId: id, peerId }); send({ nodeId: peerId, peerId: id }); }",
    "function record(id: number, neighborId: number) { if (new Set([id, neighborId]).size === 2) send({ vertexId: id, neighborId }); }",
    "function overrideUser(value: string): { userId: string } { return { userId: value }; } function choose(id: string, overrideId: string) { send({ userId: id, ...overrideUser(overrideId) }); }",
    "function choose(id: string, preferredId?: string) { send({ fileId: id, ...((value?: string) => value ? { fileId: value } : {})(preferredId) }); }",
    "function display(id: string, parentId?: string) { send({ nodeId: id, ...((value?: string) => ({ isRoot: !value }))(parentId) }); }",
    "function load(id: string, teamId: string) { send({ userIds: id, teamId }); }",
    "function load(id: string, teamId: string) { send({ traceId: id, teamId }); }",
    "function load(id: string, teamId: number) { send({ userId: id, teamId }); }",
    "function load(id: string[], teamId: string[]) { send({ userId: id, teamId }); }",
    "type UserId = string & { readonly user: unique symbol }; function load(id: UserId, teamId: string) { send({ userId: id, teamId }); }",
    "function load(id: UserId, teamId: TeamId): void; function load(id: string, teamId: string) { send({ userId: id, teamId }); }",
    "class Store { load(id: UserId, teamId: TeamId): void; load(id: string, teamId: string) { send({ userId: id, teamId }); } }",
    "interface Store { load(id: UserId, teamId: TeamId): void } const Store: new () => Store = class { load(id: string, teamId: string) { send({ userId: id, teamId }); } };",
    "const load: (id: UserId, teamId: TeamId) => void = (id: string, teamId: string) => send({ userId: id, teamId });",
  ],
  invalid: [
    {
      name: "uses a singular field and a spread helper argument in the same call",
      code: "import { toTeamQuery } from './query';\nclass Store { async load(id: string, input: object, teamId?: string | null) { return parse(await send({ userId: id, ...input, ...toTeamQuery(teamId) }, options)); } }",
      errors: [{ messageId: "preferNominalIds", type: "Identifier", column: 26 }],
      output: null,
    },
    {
      name: "recognizes numeric roles in either order and quoted keys",
      code: "export function load(team_id: number, id: number) { send({ team_id, 'user_id': id }); }",
      errors: [{ messageId: "preferNominalIds" }],
      output: null,
    },
    {
      name: "keeps a function whose parameter has its name",
      code: "export function teamId(id: string, teamId: string) { send({ userId: id, teamId }); }",
      errors: [{ messageId: "preferNominalIds" }],
      output: null,
    },
    {
      name: "resolves transparent aliases and equivalent spellings",
      code: "type Raw = string; const load = (id: Raw, teamId: Raw) => send({ userId: id, team_id: teamId });",
      errors: [{ messageId: "preferNominalIds" }],
      output: null,
    },
    {
      name: "looks through type-only wrappers and preserves unrelated defaults",
      code: "declare function query(value: string): { groupId?: string }; function save(id: string, groupId: string = fallback) { send({ entryId: id, ...(query(groupId) satisfies object) }); }",
      errors: [{ messageId: "preferNominalIds" }],
      output: null,
    },
    {
      name: "uses the declared return field of a local helper and skips shadowed reads",
      code: "function query(value: string): { team_id: string } { return { team_id: value }; } function save(id: string, teamId: string) { const matches = (teamId: string) => teamId === id; send({ entryId: id, ...query(teamId), matches }); }",
      errors: [{ messageId: "preferNominalIds" }],
      output: null,
    },
  ],
});

ruleTester().run("established-identifier-contract", rule, {
  valid: [
    "type UserId = string; interface Users { load: (userId: string) => void; update: (input: { userId: UserId }) => void }",
    "type UserId = string & { readonly user: unique symbol }; interface Users { parse: (userId: string) => UserId }",
    "type UserId = string & { readonly user: unique symbol }; interface Users { load: (userId: UserId) => void; update: (input: { userId: UserId }) => void }",
  ],
  invalid: [{
    code: "type UserId = string & { readonly user: unique symbol }; interface Users { load: (userId: string) => void; update: (input: { userId: UserId }) => void }",
    errors: [{ messageId: "useEstablishedId" }],
  }],
});

const TEAM = "type TeamId = string & { readonly team: unique symbol };";
const ROUTE = "function route(teamId: string) { return '/teams/' + teamId; }";
const SHOW = "export function show(teamId: TeamId) { return route(teamId); }";
const PRIMARY = [TEAM, ROUTE, SHOW].join("\n");
const REUSE = [{ messageId: "useEstablishedId", data: { brand: "TeamId" } }];
const DOMAIN = mkdtempSync(join(tmpdir(), "nominal-ids-"));
afterAll(() => rmSync(DOMAIN, { recursive: true, force: true }));
writeFileSync(join(DOMAIN, "identity.ts"), "export " + TEAM);
writeFileSync(join(DOMAIN, "services.ts"), "export type { TeamId } from './identity';");

ruleTester({ cwd: FIXTURES }).run("private identifier consumers", rule, typed({
  valid: [
    PRIMARY.replace("teamId: string", "teamId: TeamId"),
    PRIMARY.replace("type TeamId =", "type TeamId<T> =").replace("teamId: TeamId", "teamId: TeamId<number>"),
    [TEAM.replace("TeamId", "Shared"), "type TeamId<T> = Shared;", ROUTE, SHOW.replace("TeamId", "Shared")].join("\n"),
    PRIMARY.replace("team:", "team?:"),
    PRIMARY.replace("team: unique symbol", "[Symbol.iterator]: unknown"),
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return `/teams/${teamId}` as const; }'),
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return teamId === "new"; }'),
    PRIMARY.replace(ROUTE, 'function route(teamId: string): boolean { return valid(teamId); }') + " declare function valid(key: string): key is TeamId;",
    PRIMARY.replace("team: unique symbol", "length: 8"),
    PRIMARY.replace("team: unique symbol", "team: unique symbol; region: string"),
    PRIMARY.replace("teamId: string", "teamId: string, label?: typeof teamId"),
    PRIMARY.replace(ROUTE, 'function route(teamId: string): teamId is "new" { return teamId === "new"; }'),
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return { label: teamId }; }'),
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { if (teamId === "end") return null; return { label: teamId }; }'),
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return () => "Team: " + teamId; }'),
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return tag`route/${teamId}`; }') + " declare function tag<T>(s: TemplateStringsArray, id: T): T;",
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return label(teamId); }') + " declare function label<T>(key: T): T;",
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return label(teamId); }') + " declare function label<T>(key: string): T;",
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return label(teamId); }') + " declare function label(key: string): string; declare function label(key: TeamId): boolean;",
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return label(teamId); }') + " declare function label(key: unknown): string;",
    PRIMARY.replace(ROUTE, 'function route(teamId: string) { return teamId === key; }') + " declare const key: string;",
    PRIMARY.replace(TEAM, TEAM.replace("TeamId", "Other")).replace("teamId: TeamId", "teamId: Other").replace("return '/teams/'", "type TeamId = Other; return '/teams/'"),
    PRIMARY.replace(TEAM, "type TeamId = string & `team-${string}`;"),
    PRIMARY.replace(TEAM, "type TeamId = string;"),
    PRIMARY.replace(TEAM, "type TeamId = string; type Other = string & { readonly other: unique symbol };").replace("teamId: TeamId", "teamId: Other"),
    PRIMARY.replace(TEAM, "type TeamId = string & { readonly id: unique symbol }; " + TEAM.replace("TeamId", "Other")).replace("teamId: TeamId", "teamId: Other"),
    PRIMARY.replace("function route", "export function route"),
    PRIMARY.replace("function route", "function route<T>"),
    PRIMARY.replace("teamId: string", "teamId?: string"),
    PRIMARY.replace("teamId: string", "teamId: string | null"),
    PRIMARY.replace("teamId: string", "teamId: string, prefix = ''"),
    PRIMARY.replace("teamId: string", "teamId: string, prefix?: string").replace("route(teamId)", "route(teamId, ...['new'] as const)"),
    PRIMARY.replace("return route(teamId)", "const key = () => teamId; return route(key())"),
    PRIMARY.replace("teamId: string", "teamId: string = 'new'"),
    PRIMARY.replace("return '/teams/'", "teamId = teamId.trim(); return '/teams/'"),
    PRIMARY.replace("return route(teamId)", "return route(...[teamId] as const)"),
    PRIMARY.replace("return route(teamId)", "return route(teamId.trim())"),
    PRIMARY.replace(ROUTE, "function route(teamId: string): string; " + ROUTE),
    PRIMARY + " export { route as format };",
    PRIMARY + " export const raw: (value: string) => string = route;",
    PRIMARY + " export type Input = Parameters<typeof route>[0];",
    PRIMARY + " export function preview(raw: string) { return route(raw); }",
    PRIMARY + " export function inspect(raw: TeamId | 'new') { return route(raw); }",
    PRIMARY + " export function draft(raw: unknown) { return route(String(raw)); }",
    PRIMARY + " type Other = string & { readonly other: unique symbol }; export function share(id: Other) { return route(id); }",
    PRIMARY + " export function inspect() { type TeamId = string; const raw: TeamId = 'new'; return route(raw); }",
    [TEAM, ROUTE, "declare const key: TeamId; route(key);"].join("\n"),
    [TEAM, SHOW.replace("return", ROUTE + " return")].join("\n"),
  ],
  invalid: [
    {
      name: "forwards only the private input to a raw string boundary",
      code: PRIMARY.replace(ROUTE, "function route(teamId: string): void { refresh(teamId); }") +
        " declare function refresh(value: string): void; export function preview(raw: string) { refresh(raw); }",
      errors: REUSE,
      output: null,
    },
    {
      name: "uses the exact imported type through a re-export in the second slot",
      filename: join(DOMAIN, "policy.ts"),
      code: `import type { TeamId } from './services';
        function allowed(role: string, teamId: string) { return role === 'admin' && teamId === 'hq'; }
        export function scope(role: string, teamId: TeamId) { return allowed(role, teamId) ? null : teamId; }`,
      errors: REUSE,
      output: null,
    },
    {
      name: "both callers pass the same branded parse output",
      code: `import { z } from 'zod';
        const key: z.core.$ZodBranded<z.ZodString, 'TeamId'> = z.string().brand<'TeamId'>();
        type TeamId = z.infer<typeof key>;
        const join = z.object({ teamId: key, email: z.string() });
        const leave = z.object({ teamId: key, reason: z.string() });
        ${ROUTE}
        export function add(data: unknown) { const { teamId } = join.parse(data); return route(teamId); }
        export function remove(data: unknown) { const { teamId } = leave.parse(data); return route(teamId); }`,
      errors: REUSE,
      output: null,
    },
    {
      name: "tracks async calls inside a group and ignores an unrelated shadow",
      code: `${TEAM}
        interface Store { get(id: string): Promise<string> }
        async function load(store: Store, teamId: string) { return store.get(teamId); }
        export function read(store: Store, id: TeamId) { return Promise.all([load(store, id)]); }
        export function external(load: (name: string) => void) { load("preview"); }`,
      errors: REUSE,
      output: null,
    },
  ],
}));

ruleTester().run("private identifier consumers without type information", rule, {
  valid: [{ code: PRIMARY, settings: { sarj: { typeAware: false } } }],
  invalid: [],
});
