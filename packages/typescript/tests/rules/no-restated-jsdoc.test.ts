// vitest: shared-module-graph
import rule from "../../src/rules/no-restated-jsdoc.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

function restatesSignature(output: string) {
  return { messageId: "restatesSignature", suggestions: [{ messageId: "deleteBlock", output }] };
}

RULE_TESTER.run("no-restated-jsdoc", rule, {
  valid: [
    { name: "preserves unary negation", code: "/** Returns !value. */\nfunction invertValue(value: boolean) { return !value; }" },
    { name: "preserves subtraction", code: "/** Return x - y. */\nfunction subtract(x: number, y: number) { return x - y; }" },
    { name: "preserves bitwise exclusive or", code: "/** Return x ^ y. */\nfunction combine(x: number, y: number) { return x ^ y; }" },
    { name: "preserves a relation between signature parameters", code: "/** Return x < y. */\nfunction compare(x: number, y: number) { return x < y; }" },
    { name: "preserves nested parameter shape documentation", code: "/** @param config.secret */\nfunction useConfig(config) { return config; }" },
    { name: "preserves optional parameter documentation", code: "/** @param [config] */\nfunction useConfig(config) { return config; }" },
    { name: "preserves asynchronous behavior tags", code: "/** Read user.\n * @async\n */\nfunction readUser() { return user; }" },
    { name: "preserves a one-letter value absent from the signature", code: "/** Returns x. */\nexport function getY(y: number) { return y; }" },
    { name: "preserves an optional parameter default", code: "/** @param [amount=0] The amount. */\nexport function formatAmount(amount: number) { return amount; }" },
    { name: "preserves constraints also present in declaration names", code: "/** Optional user. */\nexport interface OptionalUser {}" },
    { name: "preserves JavaScript parameter types", code: "/** @param {number} value */\nfunction convert(value) { return value; }", filename: "src/convert.js" },
    { name: "preserves JavaScript return types", code: "/** @returns {number} */\nfunction count() { return 1; }", filename: "src/count.js" },
    { name: "preserves non-Latin documentation", code: "/** يعيد المستخدم */\nfunction getUser() { return user; }" },
    { name: "preserves non-Latin details mixed with signature words", code: "/** Get user بدون تخزين */\nfunction getUser() { return user; }" },
    { name: "does not delete intervening trailing comments", code: "/** Get user. */ // Preserve audit boundary.\nfunction getUser() { return user; }" },
    { name: "preserves negation even when every remaining word repeats the signature", code: "/** Does not cache the user. */\nexport function cacheUser(user: unknown) { return user; }" },
    { name: "preserves required parameter constraints", code: "/** @param user The user is required. */\nexport function getUser(user: unknown) { return user; }" },
    { name: "preserves a return sentinel contract", code: "/** @returns false */\nexport function getUser(user: unknown) { return user; }" },
    { name: "preserves numeric behavior absent from the signature", code: "/** Get 2 users. */\nexport function getUsers() { return []; }" },
    { name: "preserves conditional behavior", code: "/** Cache the user if the user is new. */\nexport function cacheUser(user: unknown) { return user; }" },
    { name: "preserves quoted value spelling", code: "/** Returns 'user'. */\nexport function getUser() { return 'user'; }" },
    { name: "accepts the documented behavioral JSDoc", code: "/** Get the user while bypassing the read replica. */\nexport function getUser(id: string) { return id; }" },

    { code: "/** Get the user, bypassing the read replica. */\nexport function getUser(id: string) { return id; }" },

    { code: "/**\n * Formats the amount.\n * @deprecated use formatMoney\n */\nexport function formatAmount(amount: number) { return amount; }" },
    { code: "/**\n * Formats the amount.\n * @see formatMoney\n */\nexport function formatAmount(amount: number) { return amount; }" },
    { code: "/**\n * Formats the amount.\n * @throws when amount is negative\n */\nexport function formatAmount(amount: number) { return amount; }" },

    { code: "/**\n * Formats the amount.\n * @satisfies Formatter\n */\nexport function formatAmount(amount: number) { return amount; }" },
    // A `@param` description that adds a word of its own.
    {
      code: "/**\n * Formats the amount.\n * @param amount minor units, not major\n */\nexport function formatAmount(amount: number) { return amount; }",
    },
    {
      name: "allows a return description with information absent from the signature",
      code: "/**\n * Formats the amount.\n * @returns The amount in minor units.\n */\nexport function formatAmount(amount: number) { return amount; }",
    },
    {
      name: "keeps novel information carried by an at-description tag",
      code: "/**\n * Get the user by id.\n * @description Bypasses the read replica.\n */\nexport function getUserById(id: string) { return id; }",
    },
    {
      name: "keeps an unknown parameter tag instead of treating it as signature repetition",
      code: "/**\n * Get the user by id.\n * @param account Account.\n */\nexport function getUserById(id: string) { return id; }",
    },
    {
      name: "defers fully typed param and return sections to no-typed-doc-sections",
      code: "/** @param id The id. @returns The id. */\nexport function getUserById(id: string): string { return id; }",
    },

    { code: "/** Retries the request, because the gateway 502s under load. */\nexport function retryRequest(times: number) { return times; }" },
    { code: "/** Formats the amount (PLT-812). */\nexport function formatAmount(amount: number) { return amount; }" },

    { code: "/* get the user */\nexport function getUser(id: string) { return id; }" },

    { code: "/** */\nexport function getUser(id: string) { return id; }" },

    { code: "/** Get the user by id. */\n\nconst x = 1;\nexport { x };" },

    {
      name: "ignores a generated header marker",
      code: "// @generated by openapi-generator. DO NOT EDIT.\n/** Get the user by id. */\nexport function getUserById(id: string) { return id; }",
      filename: "api.ts",
    },
    {
      name: "ignores a generated file path without a header marker",
      code: "/** Get the user by id. */\nexport function getUserById(id: string) { return id; }",
      filename: "/repo/src/openapi-gen/api.ts",
    },
  ],
  invalid: [
    ...["\n", "\r\n"].map(ending => ({
      name: "shared guarded deletion retains normal terminators, with its one suggestion spelled out (Oxlint takes no suggestion count) " + JSON.stringify(ending),
      code: "/** Get the user by id. */\nexport function getUserById(id: string) { return id; }".replaceAll("\n", ending),
      output: "\nexport function getUserById(id: string) { return id; }".replaceAll("\n", ending),
      errors: [{ messageId: "restatesSignature" as const, suggestions: [{ messageId: "deleteBlock" as const, output: "export function getUserById(id: string) { return id; }".replaceAll("\n", ending) }] }],
    })),
    {
      name: "automatically deletes a redundant own-line block (own filename: Oxlint rejects the duplicate code of the LF case)",
      filename: "src/user.ts",
      code: "/** Get the user by id. */\nexport function getUserById(id: string) { return id; }",
      output: "\nexport function getUserById(id: string) { return id; }",
      errors: [restatesSignature("export function getUserById(id: string) { return id; }")],
    },
    {
      name: "counts a restated at-description tag as documentation text",
      code: "/** @description Get the user by id. */\nexport function getUserById(id: string) { return id; }",
      output: "\nexport function getUserById(id: string) { return id; }",
      errors: [restatesSignature("export function getUserById(id: string) { return id; }")],
    },
    { name: "only suggests deleting the direction of a map", code: "/** Map from user to id. */\nexport const userIdMap = new Map();", output: null, errors: [restatesSignature("export const userIdMap = new Map();")] },
    { name: "only suggests deleting a direction between two parameters", code: "/** Convert user to account. */\nexport function convert(user: unknown, account: unknown) { return [user, account]; }", output: null, errors: [restatesSignature("export function convert(user: unknown, account: unknown) { return [user, account]; }")] },
    { name: "only suggests deleting a reversed direction", code: "/** Convert id to user. */\nexport function convertUserToId(value: unknown) { return value; }", output: null, errors: [restatesSignature("export function convertUserToId(value: unknown) { return value; }")] },
    { name: "only suggests deleting an untyped collection", code: "/** @param users Array of users. */\nexport function saveUsers(users) { return users; }", output: null, errors: [restatesSignature("export function saveUsers(users) { return users; }")] },
    { name: "only suggests deleting a promise of an inferred return", code: "/** @returns Promise of the user. */\nexport function loadUser() { return user; }", output: null, errors: [restatesSignature("export function loadUser() { return user; }")] },
    { name: "only suggests deleting which state is meant", code: "/** The current user. */\nexport const user = read();", output: null, errors: [restatesSignature("export const user = read();")] },
    { name: "only suggests deleting a plural the name does not have", code: "/** Get the users. */\nexport function getUser() { return user; }", output: null, errors: [restatesSignature("export function getUser() { return user; }")] },
    { name: "only suggests deleting an agent named after the action", code: "/** The user loader. */\nexport function loadUser() { return user; }", output: null, errors: [restatesSignature("export function loadUser() { return user; }")] },
    {
      name: "deletes a direction that the name spells in the same order",
      code: "/** Converts the user to an id. */\nexport function convertUserToId(value: unknown) { return value; }", output: "\nexport function convertUserToId(value: unknown) { return value; }",
      errors: [restatesSignature("export function convertUserToId(value: unknown) { return value; }")],
    },
    {
      name: "deletes a lookup by the only parameter",
      code: "/** Get the user by id. */\nexport function getUser(id: string) { return id; }", output: "\nexport function getUser(id: string) { return id; }",
      errors: [restatesSignature("export function getUser(id: string) { return id; }")],
    },
    ...[
      ["which value comes back", "/** @returns The user. */", "export function saveUser(user) { return user; }"],
      ["a direction that contradicts the name", "/** Converts user to id. */", "export function convertIdToUser(id: string) { return id; }"],
      ["a destination", "/** Move to the folder. */", "export function move(folder: string) { return folder; }"],
      ["a unit", "/** Price (€). */", "export const price = 1;"],
      ["a state", "/** The deleted user. */", "export const deleteUser = 1;"],
    ].map(([what, doc, declaration]) => ({
      name: `only suggests deleting ${what}`, code: `${doc}\n${declaration}`, output: null, errors: [restatesSignature(declaration ?? "")],
    })),
    ...[
      ["/** Renders the user card. */", "export function renderUserCard() { return 1; }"],
      ["/** Returns the user. */", "export function getUser() { return 1; }"],
      ["/** Creates a new user. */", "export function createUser() { return 1; }"],
    ].map(([doc, declaration]) => ({
      name: `deletes ${doc}`, code: `${doc}\n${declaration}`, output: `\n${declaration}`, errors: [restatesSignature(declaration ?? "")],
    })),
    // Description plus parroting `@param` / `@returns`.
    {
      code: "/**\n * Formats the amount.\n * @param amount The amount.\n * @returns\n */\nexport function formatAmount(amount: number) { return amount; }", output: "\n\n\n\n\nexport function formatAmount(amount: number) { return amount; }",
      errors: [restatesSignature("export function formatAmount(amount: number) { return amount; }")],
    },

    {
      code: "/** Logout function */\nexport const useLogout = () => logout();", output: "\nexport const useLogout = () => logout();",
      errors: [restatesSignature("export const useLogout = () => logout();")],
    },

    {
      code: "class Processor {\n  /**\n   * Calculate bounds for features\n   */\n  calculateBounds(features: number[]) { return features; }\n}", output: "class Processor {\n\n\n\n  calculateBounds(features: number[]) { return features; }\n}",
      errors: [restatesSignature("class Processor {\n  calculateBounds(features: number[]) { return features; }\n}")],
    },

    {
      code: "export interface Options {\n  /** the fetcher function */\n  fetcher?: () => void;\n}", output: "export interface Options {\n\n  fetcher?: () => void;\n}",
      errors: [restatesSignature("export interface Options {\n  fetcher?: () => void;\n}")],
    },
    // Bare `@param` tags with no description at all.
    {
      code: "/**\n * @param mutationCache\n * @param options\n */\nexport function injectMutationState(mutationCache: unknown, options: unknown) { return [mutationCache, options]; }", output: "\n\n\n\nexport function injectMutationState(mutationCache: unknown, options: unknown) { return [mutationCache, options]; }",
      errors: [restatesSignature("export function injectMutationState(mutationCache: unknown, options: unknown) { return [mutationCache, options]; }")],
    },
  ],
});
