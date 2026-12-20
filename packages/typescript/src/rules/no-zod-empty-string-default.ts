/**
 * @fileoverview no-zod-empty-string-default — Avoid empty-string defaults on Zod string schemas; model absence with optional() or nullable().
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { type ZodMethod, unwrapZodFieldWrappers, zodFactory, zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-zod-empty-string-default";
const SUMMARY = "Avoid empty-string defaults on Zod string schemas; model absence with optional() or nullable().";
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const DEFAULT_METHODS: ReadonlySet<string> = new Set(["default", "prefault"]);
/** Zod 4 top-level string formats: `""` never satisfies them, and `.default()` skips validation. */
const STRING_FORMAT_FACTORIES: ReadonlySet<string> = new Set([
  "cidrv4",
  "cidrv6",
  "cuid",
  "cuid2",
  "e164",
  "email",
  "emoji",
  "guid",
  "hostname",
  "httpUrl",
  "ipv4",
  "ipv6",
  "jwt",
  "ksuid",
  "mac",
  "nanoid",
  "ulid",
  "url",
  "uuid",
  "uuidv4",
  "uuidv6",
  "uuidv7",
  "xid",
  "iso.date",
  "iso.datetime",
  "iso.duration",
  "iso.time",
]);
const TYPE_CHANGING_METHODS: ReadonlySet<string> = new Set(["pipe", "transform"]);

function emptyStringDefaultTarget(
  call: ESTree.CallExpression,
  sourceCode: Parameters<typeof zodFactory>[1],
): Node | null {
  const callee = unwrapExpression(call.callee);
  if (zodFactory(callee, sourceCode) === "prefault") {
    if (call.arguments.length !== 2) return null;
    const [target, fallback] = call.arguments;
    if (
      target === undefined ||
      target.type === "SpreadElement" ||
      fallback === undefined ||
      fallback.type === "SpreadElement" ||
      staticString(fallback) !== ""
    ) {
      return null;
    }
    return target;
  }
  if (
    callee.type !== "MemberExpression" ||
    callee.optional ||
    !DEFAULT_METHODS.has(getPropertyName(callee) ?? "") ||
    !isEmptyStringDefaultArg(call)
  ) {
    return null;
  }
  return callee.object;
}

function isEmptyStringDefaultArg(call: ESTree.CallExpression): boolean {
  if (call.arguments.length !== 1) return false;
  const [argument] = call.arguments;
  return argument !== undefined && argument.type !== "SpreadElement" && staticString(argument) === "";
}

/** Whether the chain validates `""` as a legal value through a regex literal, so `""` is a domain value, not a sentinel. */
function acceptsEmptyByRegex(methods: readonly ZodMethod[]): boolean {
  return methods.some(({ name, call }) => {
    if (name !== "regex") return false;
    const [pattern] = call.arguments;
    if (pattern?.type !== "Literal" || !("regex" in pattern)) return false;
    try {
      return new RegExp(pattern.regex.pattern, pattern.regex.flags).test("");
    } catch {
      return false;
    }
  });
}

/** Whether a `.transform()`/`.pipe()` consumes this call's result, so `""` never leaves the schema. */
function hasOuterTypeChange(call: ESTree.CallExpression): boolean {
  let node: Node = call;
  for (;;) {
    const member = parentOf(outerExpression(node));
    if (member?.type !== "MemberExpression" || member.optional || unwrapExpression(member.object) !== node) return false;
    const outer = parentOf(outerExpression(member));
    if (outer?.type !== "CallExpression" || outer.optional || unwrapExpression(outer.callee) !== member) return false;
    const name = getPropertyName(member);
    if (name === null) return false;
    if (TYPE_CHANGING_METHODS.has(name)) return true;
    node = outer;
  }
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      noZodEmptyStringDefault:
        'Avoid `.default("")` on a Zod string schema; it turns missing input into an empty-string sentinel. Model absence with `.optional()` or `.nullable()`.',
      noZodEmptyFormatDefault:
        'Avoid `.default("")` on `z.{{factory}}()`; the default skips validation and yields an empty string the schema would reject. Model absence with `.optional()` or `.nullable()`.',
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    return {
      before() {
        hasZodImport = false;
        const text = context.sourceCode.text;
        if (!text.includes("zod") || (!text.includes("default") && !text.includes("prefault"))) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, text);
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!hasZodImport || node.optional || hasOuterTypeChange(node)) return;
        const target = emptyStringDefaultTarget(node, context.sourceCode);
        if (target === null) return;
        const chain = zodSchemaChain(unwrapZodFieldWrappers(target, context.sourceCode), context.sourceCode);
        if (
          chain === null ||
          chain.methods.some((method) => TYPE_CHANGING_METHODS.has(method.name)) ||
          acceptsEmptyByRegex(chain.methods)
        ) {
          return;
        }
        if (STRING_FACTORIES.has(chain.factory)) {
          context.report({ node, messageId: "noZodEmptyStringDefault" });
        } else if (STRING_FORMAT_FACTORIES.has(chain.factory)) {
          context.report({ node, messageId: "noZodEmptyFormatDefault", data: { factory: chain.factory } });
        }
      },
    };
  },
});
