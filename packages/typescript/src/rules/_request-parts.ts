/** @fileoverview _request-parts — the parts of an HTTP request that Hono validates. */

export const REQUEST_PARTS: ReadonlySet<string> = new Set(["query", "params", "headers", "cookies"]);
export const VALIDATOR_TARGETS: ReadonlySet<string> = new Set(["query", "json", "param", "form", "header", "cookie"]);
