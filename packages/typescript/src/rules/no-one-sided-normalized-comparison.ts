/**
 * @fileoverview no-one-sided-normalized-comparison — normalize both sides of an equality check, or neither.
 *
 * `normalize(draft) === saved` is false whenever `saved` is stored in a different spelling, so a
 * dirty check or a duplicate check reports a change that is not one. The compared operand has to
 * pass through the same normalizer, directly or through a binding that did.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-one-sided-normalized-comparison";
const DEFAULT_NORMALIZERS = String.raw`^(?:normali[sz]e|serializ)\w*$`;
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const MAX_DEPTH = 4;
const MARKED_NORMALIZED = /^(?:normali[sz]ed|canonical|serialized)/iu;

type Options = readonly [{ normalizers?: string }];

function compile(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_NORMALIZERS, "iu");
  } catch {
    return new RegExp(DEFAULT_NORMALIZERS, "iu");
  }
}

function calleeName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

function isConstantOperand(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier" && value.name === "undefined") return true;
  return staticValue(value) !== null;
}

export default defineRule({
  meta: {
    defaultOptions: [{ normalizers: DEFAULT_NORMALIZERS }],
    type: "problem",
    docs: { description: "Do not compare a normalized value with an operand that was never normalized.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        normalizers: {
          description: "Regular expression, matched case-insensitively against a callee name, that marks a normalize or serialize call.",
          type: "string",
          minLength: 1,
        },
      },
    }],
    messages: {
      oneSidedNormalization: "Only one side of this comparison passes through `{{normalizer}}`, so equal values in different spellings compare as different. Normalize both sides.",
    },
  },
  createOnce(context) {
    let normalizers = compile(undefined);
    let sourceCode: SourceCode;

    /** The normalizer call inside an expression, or null. */
    function normalizerIn(input: Node, depth = 0): ESTree.CallExpression | null {
      if (depth > MAX_DEPTH) return null;
      const node = unwrapExpression(input);
      if (node.type === "CallExpression") {
        const name = calleeName(node);
        if (name !== null && normalizers.test(name)) return node;
      }
      if (node.type === "Identifier") return normalizerBehind(node, depth);
      let found: ESTree.CallExpression | null = null;
      forEachOwnAstChild(node, (child) => {
        found = normalizerIn(child, depth);
        return found !== null;
      });
      return found;
    }

    /** An operand whose own name says it is already normalized, such as `normalizedSaved`. */
    function markedNormalized(input: Node): boolean {
      const node = unwrapExpression(input);
      const name = node.type === "Identifier" ? node.name : node.type === "MemberExpression" ? getPropertyName(node) : null;
      return name !== null && MARKED_NORMALIZED.test(name);
    }

    /** The other operand is the normalizer's own input (a change test) or a ref that holds earlier output. */
    function comparesAgainstOwnInput(call: ESTree.CallExpression, other: Node): boolean {
      if (other.type === "MemberExpression" && getPropertyName(other) === "current") return true;
      const text = sourceCode.getText(other);
      return call.arguments.some((argument) => sourceCode.getText(argument) === text);
    }

    /** A const binding initialised from a normalizer call counts as normalized. */
    function normalizerBehind(identifier: Extract<Node, { type: "Identifier" }>, depth: number): ESTree.CallExpression | null {
      const definition = findVariable(sourceCode.getScope(identifier), identifier.name)?.defs[0]?.node;
      if (definition?.type !== "VariableDeclarator" || definition.init === null || definition.init === undefined) return null;
      return normalizerIn(definition.init, depth + 1);
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        normalizers = compile(options.normalizers);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      BinaryExpression(node: ESTree.BinaryExpression) {
        if (!EQUALITY.has(node.operator)) return;
        const left = unwrapExpression(node.left);
        const right = unwrapExpression(node.right);
        if (isConstantOperand(left) || isConstantOperand(right)) return;
        const normalizedLeft = normalizerIn(left);
        const normalizedRight = normalizerIn(right);
        const call = normalizedLeft ?? normalizedRight;
        if (call === null || (normalizedLeft === null) === (normalizedRight === null)) return;
        const other = normalizedLeft === null ? left : right;
        if (markedNormalized(other) || comparesAgainstOwnInput(call, other)) return;
        context.report({ node, messageId: "oneSidedNormalization", data: { normalizer: calleeName(call) ?? "" } });
      },
    };
  },
});
