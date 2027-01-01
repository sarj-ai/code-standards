/**
 * @fileoverview no-unchecked-error-status-in-response — Answer with an error's HTTP status only when it is a failure status, and not with the status that a provider gave to this server's own key.
 *
 * The fallback in `status: describe(error)?.status ?? fallback` covers an error without a status. HTTP clients also throw
 * errors that carry a success status, when they cannot read the reply. The handler then reports success with an error
 * body.
 *
 * `_upstream-status.ts` finds the other unchecked source: the status that a provider gave to this server's own key.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";
import { upstreamStatus } from "./_upstream-status.js";

const NAME = "no-unchecked-error-status-in-response";
const RESPONSE_NAMES: ReadonlySet<string> = new Set(["Response", "NextResponse"]);
/** Members of an error description that show whether the reply was a failure. */
const OUTCOME_MEMBERS: ReadonlySet<string> = new Set(["ok", "response", "status", "statusCode"]);
const MIN_ERROR_STATUS = 400;

/** The options of `Response.json(body, options)` or `new Response(body, options)`. */
function responseOptions(node: ESTree.CallExpression | ESTree.NewExpression, source: Readonly<SourceCode>): Node | null {
  const callee = unwrapExpression(node.callee);
  const isJson = node.type === "CallExpression" && callee.type === "MemberExpression" && getPropertyName(callee) === "json";
  const factory = isJson ? unwrapExpression(callee.object) : callee;
  if ((node.type === "CallExpression" && !isJson) || factory.type !== "Identifier" || !RESPONSE_NAMES.has(factory.name)) return null;
  const declared = findVariable(source.getScope(factory), factory.name)?.defs ?? [];
  if (declared.some((definition) => definition.type !== "ImportBinding" || factory.name === "Response")) return null;
  return node.arguments[1] ?? null;
}

function statusOption(options: Node): Node | null {
  const value = unwrapExpression(options);
  if (value.type !== "ObjectExpression") return null;
  const last = value.properties.findLast((property) => property.type === "SpreadElement" || getPropertyName(property) === "status");
  return last?.type === "Property" ? last.value : null;
}

/** The second argument of Hono's `c.json(body, status)`. */
function honoStatus(node: ESTree.CallExpression | ESTree.NewExpression, source: SourceCode): Node | null {
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "json" || callee.object.type !== "Identifier") return null;
  const context = findVariable(source.getScope(callee.object), callee.object.name);
  return context !== null && isHonoContext(context, source) ? node.arguments[1] ?? null : null;
}

/** The variable of the catch clause that `node` names, when nothing assigns to it. */
function caughtError(node: Node, source: Readonly<SourceCode>): TsVariable | null {
  if (node.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(node), node.name);
  return variable?.defs.length === 1 && variable.defs[0]?.type === "CatchClause" &&
    !variable.references.some((reference) => reference.isWrite()) ? variable : null;
}

/** Whether the code reads anything else from `variable` that can tell a failure reply from a success reply. */
function readsOutcomeElsewhere(variable: TsVariable, own: Identifier): boolean {
  return variable.references.some((reference) => {
    if (reference.isWrite() || reference.identifier === own) return false;
    const parent = parentOf(reference.identifier);
    if (parent?.type !== "MemberExpression" || parent.object !== reference.identifier) return parent?.type !== "BinaryExpression";
    const member = getPropertyName(parent);
    return member === null || OUTCOME_MEMBERS.has(member);
  });
}

/** Whether an `if` in the catch block hands the error to a function, which may let only failures through. */
function isScreened(error: TsVariable, clause: Node, visitorKeys: SourceCode["visitorKeys"]): boolean {
  const names = new Set(error.references.map((reference) => reference.identifier as Node));
  const passesError = (node: Node): boolean =>
    (node.type === "CallExpression" && node.arguments.some((argument) => names.has(unwrapExpression(argument)))) ||
    forEachAstChild(node, visitorKeys, passesError);
  const screens = (node: Node): boolean =>
    (node.type === "IfStatement" && passesError(node.test)) || forEachAstChild(node, visitorKeys, screens);
  return screens(clause);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Answer with an error's HTTP status only when it is a failure status, and not with the status that a provider gave to this server's own key.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      uncheckedStatus: "`{{call}}` can return a success status, for example when a 200 reply cannot be read. This response would then report success with an error body. Answer with the status only when it is from 400 to 599, and with {{fallback}} otherwise.",
      upstreamStatus: "`{{response}}.status` is the provider's answer to this server's key, so a revoked key reaches the caller as their own 401. Answer 502 (503 for a limit), and pass on only the statuses you list.",
    },
  },
  createOnce(context) {
    function checkResponse(node: ESTree.CallExpression | ESTree.NewExpression): void {
      const options = responseOptions(node, context.sourceCode);
      const status = options === null ? honoStatus(node, context.sourceCode) : statusOption(options);
      if (status === null) return;
      if (options !== null) check(status);
      const upstream = upstreamStatus(node, status, context.sourceCode);
      if (upstream !== null) context.report({ node: status, messageId: "upstreamStatus", data: { response: upstream.name } });
    }

    function check(node: Node): void {
      const source = context.sourceCode;
      let value = unwrapExpression(node);
      if (value.type === "Identifier") {
        const constant = stableConstInitializer(source, value);
        // Any other use of the constant can be the check.
        if (constant === null || constant.variable.references.filter((reference) => !reference.isWrite()).length !== 1) return;
        value = unwrapExpression(constant.value);
      }
      if (value.type === "ConditionalExpression") {
        const test = unwrapExpression(value.test);
        if (test.type !== "BinaryExpression" || test.operator !== "instanceof") return;
        check(value.consequent);
        check(value.alternate);
        return;
      }
      if (value.type !== "LogicalExpression" || value.operator === "&&") return;
      const fallback = unwrapExpression(value.right);
      if (fallback.type !== "Literal" || typeof fallback.value !== "number" || fallback.value < MIN_ERROR_STATUS) return;
      const described = describedError(value.left);
      const clause = described?.error.defs[0]?.node;
      if (described === null || clause === undefined || isScreened(described.error, clause, source.visitorKeys)) return;
      context.report({
        node: value,
        messageId: "uncheckedStatus",
        data: { call: source.getText(described.call), fallback: String(fallback.value) },
      });
    }

    /** The `describe(error)` call behind `describe(error)?.status` or a constant that holds it. */
    function describedError(node: Node): { readonly call: ESTree.CallExpression; readonly error: TsVariable } | null {
      const source = context.sourceCode;
      const read = unwrapExpression(node);
      const member = read.type === "ChainExpression" ? read.expression : read;
      if (member.type !== "MemberExpression" || getPropertyName(member) !== "status") return null;
      let described = unwrapExpression(member.object);
      if (described.type === "Identifier") {
        const constant = stableConstInitializer(source, described);
        if (constant === null || readsOutcomeElsewhere(constant.variable, described)) return null;
        described = unwrapExpression(constant.value);
      }
      const [argument] = described.type === "CallExpression" ? described.arguments : [];
      if (described.type !== "CallExpression" || described.arguments.length !== 1 || argument === undefined) return null;
      const error = caughtError(unwrapExpression(argument), source);
      return error === null ? null : { call: described, error };
    }

    return {
      before(): boolean | void {
        const text = context.sourceCode.text;
        const mayCatch = text.includes("catch") && text.includes("Response");
        if (!text.includes("status") || !(mayCatch || text.includes("fetch")) ||
          isTestFile({ filename: context.filename, cwd: context.cwd }) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
      },
      CallExpression: checkResponse,
      NewExpression: checkResponse,
    };
  },
});
