/** @fileoverview no-default-retry-on-post-client — Disallow defaulting retry to true in a POST-only HTTP client. */

import type { ESTree, Node } from "../types.js";
import { defineRule } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-default-retry-on-post-client";
const NON_POST_METHODS: ReadonlySet<string> = new Set(["GET", "HEAD", "OPTIONS", "PUT", "DELETE", "PATCH"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not default retry to true in a POST-only HTTP client.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      defaultRetryOnPost:
        "Do not default `retry` to `true` in a POST-only HTTP client; opt in explicitly via an allow-list of read-only or idempotent endpoints.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ClassBody(node) {
        checkClientClass(node, context);
      },
    };
  },
});

function checkClientClass(
  classBody: ESTree.ClassBody,
  context: { report: (descriptor: { node: Node; messageId: "defaultRetryOnPost" }) => void },
): void {
  if (!isPostOnlyClientClass(classBody)) return;

  const visit = (node: Node): void => {
    if (isRetryDefaultTrue(node)) {
      context.report({ node, messageId: "defaultRetryOnPost" });
      return;
    }
    if (node.type === "ClassBody") return;
    forEachOwnAstChild(node, visit);
  };

  forEachOwnAstChild(classBody, visit);
}

function isPostOnlyClientClass(body: ESTree.ClassBody): boolean {
  let hasExplicitPost = false;
  let hasNonPostHttp = false;

  const visit = (node: Node): void => {
    if (hasNonPostHttp || node.type === "ClassBody") return;
    if (node.type === "ObjectExpression") {
      const classification = classifyRequestObject(node);
      if (classification === "post") {
        hasExplicitPost = true;
      } else if (classification === "non-post") {
        hasNonPostHttp = true;
        return;
      }
    }
    forEachOwnAstChild(node, visit);
  };

  forEachOwnAstChild(body, visit);
  return hasExplicitPost && !hasNonPostHttp;
}

function classifyRequestObject(obj: ESTree.ObjectExpression): "post" | "non-post" | "none" {
  let hasHeaders = false;
  let methodValue: string | null | undefined;

  for (const prop of obj.properties) {
    if (prop.type !== "Property" || prop.computed) continue;
    const key = propertyKeyName(prop);
    if (key === "headers") {
      hasHeaders = true;
    } else if (key === "method") {
      methodValue = staticString(prop.value);
    }
  }

  if (methodValue !== undefined) {
    if (methodValue === null) return hasHeaders ? "non-post" : "none";
    const upper = methodValue.toUpperCase();
    if (upper === "POST") return "post";
    if (NON_POST_METHODS.has(upper)) return "non-post";
    return "none";
  }

  return hasHeaders ? "non-post" : "none";
}

function propertyKeyName(prop: ESTree.ObjectProperty): string | null {
  if (prop.key.type === "Identifier") return prop.key.name;
  return staticString(prop.key);
}

function isRetryDefaultTrue(node: Node): boolean {
  if (node.type === "LogicalExpression") {
    return (
      (node.operator === "??" || node.operator === "||") &&
      isTrueLiteral(node.right) &&
      isRetryExpression(node.left)
    );
  }
  if (node.type === "AssignmentPattern") {
    return isTrueLiteral(node.right) && node.left.type === "Identifier" && node.left.name === "retry";
  }
  return false;
}

function isTrueLiteral(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "Literal" && unwrapped.value === true;
}

function isRetryExpression(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "ChainExpression") {
    return isRetryExpression(unwrapped.expression);
  }
  if (unwrapped.type === "Identifier") {
    return unwrapped.name === "retry";
  }
  return unwrapped.type === "MemberExpression" && !unwrapped.computed && getPropertyName(unwrapped) === "retry";
}
