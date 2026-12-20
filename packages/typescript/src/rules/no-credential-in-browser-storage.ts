/**
 * @fileoverview no-credential-in-browser-storage — credentials stay out of script-readable browser storage.
 *
 * Port of the 18.x `no-credential-in-browser-storage` rule. Same
 * algorithm; generated files are skipped in `before()`.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isAuthSecretName, tokenize } from "../utils/secret-names.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, scopedStaticString, staticPropertyName } from "../utils/static-string.js";

const NAME = "no-credential-in-browser-storage";
const STORAGE_NAMES: ReadonlySet<string> = new Set(["localStorage", "sessionStorage"]);
/** Words that make a token-named key pagination, expiry or hint metadata rather than the credential. */
const METADATA_WORDS: ReadonlySet<string> = new Set(["page", "cursor", "next", "hint", "expires", "expiry", "expiration"]);
const GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not write credential-named values to browser storage or script-readable cookies.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noCredentialInBrowserStorage:
        "`{{key}}` names a credential written to script-readable browser storage. Keep it in an httpOnly cookie set by the server or in memory.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    const report = (node: Node, key: string | null): void => {
      if (key !== null && isAuthSecretName(key) && !tokenize(key).some((word) => METADATA_WORDS.has(word))) {
        context.report({ node, messageId: "noCredentialInBrowserStorage", data: { key } });
      }
    };
    return {
      before(): boolean | void {
        sourceCode = context.sourceCode;
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, sourceCode.text)) return false;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const callee = unwrapExpression(node.callee);
        if (
          callee.type !== "MemberExpression" ||
          staticPropertyName(callee, sourceCode) !== "setItem" ||
          !isStorage(sourceCode, callee.object)
        ) {
          return;
        }
        const [key, value] = node.arguments;
        if (value !== undefined && scopedStaticString(value, sourceCode) === "") return;
        if (key !== undefined) report(node, scopedStaticString(key, sourceCode));
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        const target = node.left as Node;
        if (target.type !== "MemberExpression") return;
        if (isStorage(sourceCode, target.object)) {
          if (node.operator === "=" && scopedStaticString(node.right, sourceCode) === "") return;
          report(node, storedPropertyKey(sourceCode, target));
          return;
        }
        if (
          staticPropertyName(target, sourceCode) === "cookie" &&
          globalMemberName(sourceCode, target.object) === "document"
        ) {
          if (node.operator === "=" && clearsCookie(node.right, sourceCode)) return;
          report(node, cookieName(node.right, sourceCode));
        }
      },
    };
  },
});

function isStorage(sourceCode: SourceCode, node: Node): boolean {
  const name = globalMemberName(sourceCode, node);
  return name !== null && STORAGE_NAMES.has(name);
}

function globalMemberName(sourceCode: SourceCode, node: Node): string | null {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") return isUnshadowed(sourceCode, value) ? value.name : null;
  if (value.type !== "MemberExpression") return null;
  const object = unwrapExpression(value.object);
  if (object.type !== "Identifier" || !GLOBAL_OBJECTS.has(object.name) || !isUnshadowed(sourceCode, object)) {
    return null;
  }
  return staticPropertyName(value, sourceCode);
}

function isUnshadowed(sourceCode: SourceCode, node: Node & { name: string }): boolean {
  const variable = findVariable(sourceCode.getScope(node), node.name);
  return variable === null || variable.defs.length === 0;
}

function storedPropertyKey(sourceCode: SourceCode, target: ESTree.MemberExpression): string | null {
  if (!target.computed) return target.property.type === "Identifier" ? target.property.name : null;
  return scopedStaticString(target.property, sourceCode);
}

function cookieName(value: Node, source: Readonly<SourceCode>): string | null {
  const text = cookiePrefix(value, source);
  if (text === null || !text.includes("=")) return null;
  return text.slice(0, text.indexOf("=")).trim();
}

function cookiePrefix(value: Node, source: Readonly<SourceCode>): string | null {
  let expression: Node = unwrapExpression(value);
  if (expression.type === "Identifier") {
    const init = stableConstInitializer(source, expression)?.value;
    if (init !== undefined) expression = unwrapExpression(init);
  }
  while (expression.type === "BinaryExpression" && expression.operator === "+") {
    const leftStatic = scopedStaticString(expression.left, source);
    if (leftStatic !== null && !leftStatic.includes("=")) {
      const rightPart = cookiePrefix(expression.right, source);
      return rightPart !== null ? leftStatic + rightPart : leftStatic;
    }
    expression = unwrapExpression(expression.left);
  }
  if (expression.type === "Literal" && typeof expression.value === "string") return expression.value;
  if (expression.type === "TemplateLiteral") return templateCookiePrefix(expression, source);
  return scopedStaticString(expression, source);
}

function templateCookiePrefix(expression: ESTree.TemplateLiteral, source: Readonly<SourceCode>): string {
  const parts: string[] = [];
  for (let i = 0; i < expression.quasis.length; i += 1) {
    const cooked = expression.quasis[i]?.value.cooked ?? "";
    parts.push(cooked);
    if (cooked.includes("=")) break;
    const expr = expression.expressions[i];
    if (expr === undefined) break;
    const part = scopedStaticString(expr, source);
    if (part === null) break;
    parts.push(part);
    if (part.includes("=")) break;
  }
  return parts.join("");
}

function clearsCookie(value: Node, source: Readonly<SourceCode>): boolean {
  const complete = scopedStaticString(value, source);
  const text = complete ?? cookiePrefix(value, source);
  if (text === null) return false;
  const end = text.indexOf(";");
  const pair = end === -1 ? text : text.slice(0, end);
  const equals = pair.indexOf("=");
  if (equals === -1) return false;
  if ((complete !== null || end !== -1) && trimCookieWhitespace(pair.slice(equals + 1)) === "") return true;
  if (complete === null) return false;
  let deleted = false;
  for (const attribute of text.split(";").slice(1)) {
    const split = attribute.indexOf("=");
    if (split === -1 || trimCookieWhitespace(attribute.slice(0, split)).toLowerCase() !== "max-age") continue;
    const age = trimCookieWhitespace(attribute.slice(split + 1));
    if (!/^-?\d+$/u.test(age)) continue;
    deleted = age.startsWith("-") || /^0+$/u.test(age);
  }
  return deleted;
}

/** RFC6265 WSP is ASCII space or tab, excluding Unicode whitespace. */
function trimCookieWhitespace(value: string): string {
  return value.replaceAll(/^[\t ]+|[\t ]+$/gu, "");
}
