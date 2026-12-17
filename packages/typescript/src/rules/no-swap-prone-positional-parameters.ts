/** @fileoverview no-swap-prone-positional-parameters — name positional values with distinct roles. */

import { split } from "change-case";

import { defineRule, type ESTree, type Identifier } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { ownsCallingConvention, positionalIdentifier } from "./_contracts-owned-callable.js";
import { identifierRole } from "./_nominal-id-roles.js";

const NAME = "no-swap-prone-positional-parameters";
const RISKY_WORDS: ReadonlySet<string> = new Set([
  "actual", "after", "before", "child", "dest", "destination", "dst", "email", "expected", "file", "from", "hash", "id",
  "key", "new", "next", "old", "parent", "password", "path", "previous", "secret", "signature", "source", "src", "target",
  "to", "token", "uri", "url",
]);
const RELATIVE_PAIRS: ReadonlyMap<string, string> = new Map([
  ["before", "after"], ["after", "before"], ["previous", "next"], ["next", "previous"],
]);

interface RiskyParameter {
  readonly node: Identifier;
  readonly primitive: "TSNumberKeyword" | "TSStringKeyword";
  readonly stem: string;
  readonly idRole: string | undefined;
}

function matchingRole(first: RiskyParameter, second: RiskyParameter): boolean {
  const complement = RELATIVE_PAIRS.get(first.node.name.toLowerCase());
  return complement === undefined || second.stem === complement;
}

function swapPronePair(
  node: ESTree.Function | ESTree.ArrowFunctionExpression,
): { readonly first: Identifier; readonly second: Identifier } | undefined {
  const earlier: RiskyParameter[] = [];
  for (const parameter of node.params) {
    const current = riskyParameter(parameter);
    if (current === undefined) continue;
    const other = earlier.find(previous => previous.primitive === current.primitive && previous.stem !== current.stem &&
      (previous.idRole === undefined || current.idRole === undefined) &&
      matchingRole(previous, current) && matchingRole(current, previous));
    if (other !== undefined) return { first: other.node, second: current.node };
    earlier.push(current);
  }
  return undefined;
}

function riskyParameter(parameter: ESTree.ParamPattern): RiskyParameter | undefined {
  const node = positionalIdentifier(parameter);
  const primitive = node?.typeAnnotation?.typeAnnotation.type;
  if (node === undefined || (primitive !== "TSNumberKeyword" && primitive !== "TSStringKeyword")) return undefined;
  const words = split(node.name.replace(/\d+$/u, ""));
  if (!words.some(word => RISKY_WORDS.has(word.toLowerCase()))) return undefined;
  return { node, primitive, stem: words.join("").toLowerCase(), idRole: identifierRole(node.name) };
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Distinguish swap-prone positional string and number parameters.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      swapProne: "The positional parameters `{{first}}` and `{{second}}` share a primitive type. Use named options or distinct branded types.",
    },
  },
  createOnce(context) {
    function check(node: ESTree.Function | ESTree.ArrowFunctionExpression): void {
      if (node.params.length < 2) return;
      const pair = swapPronePair(node);
      if (pair === undefined || !ownsCallingConvention(node, context.sourceCode)) return;
      const { first, second } = pair;
      context.report({ node: second, messageId: "swapProne", data: { first: first.name, second: second.name } });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      FunctionDeclaration: check,
      FunctionExpression: check,
      ArrowFunctionExpression: check,
    };
  },
});
