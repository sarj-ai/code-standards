/**
 * @fileoverview no-default-on-nullable-override — an override field that can be null must not also carry a default.
 *
 * For an override, a missing key means "inherit" and `null` means "clear". `.nullable().default(x)`
 * turns a missing key into `x`, so a partial update silently overwrites the inherited value.
 * `.nullish()` keeps the three states apart and the caller resolves the effective value.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { zodFactory } from "./_zod-schema.js";

const NAME = "no-default-on-nullable-override";
const DEFAULT_OVERRIDE_NAMES = "override|inherit";
const DEFAULT_METHODS: ReadonlySet<string> = new Set(["default", "prefault"]);

type Options = readonly [{ overrideNames?: string }];

function compile(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_OVERRIDE_NAMES, "iu");
  } catch {
    return new RegExp(DEFAULT_OVERRIDE_NAMES, "iu");
  }
}

/** A flag about overrides, not an override: `allowOverride`, `canOverride`, `inheritedFlag`. */
const FLAG_NAME = /^(?:allow|can|is|has|should|enable|disable)(?:[A-Z_]|$)|^inherited/u;

function isNullSchema(input: Node): boolean {
  const node = unwrapExpression(input);
  if (node.type === "Literal") return node.value === null;
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  if (method === "null") return true;
  const [argument] = node.arguments;
  return method === "literal" && argument !== undefined && argument.type === "Literal" && argument.value === null;
}

function callAcceptsNull(method: string | null, args: ESTree.CallExpression["arguments"], depth: number): boolean {
  const [first, second] = args;
  if (method === "nullable" || method === "nullish") return true;
  if (method === "or" || method === "pipe") return first !== undefined && first.type !== "SpreadElement" && (isNullSchema(first) || acceptsNull(first, depth + 1));
  if (method === "preprocess") return second !== undefined && second.type !== "SpreadElement" && acceptsNull(second, depth + 1);
  if ((method !== "union" && method !== "xor") || first?.type !== "ArrayExpression") return false;
  return first.elements.some((element) => element !== null && element.type !== "SpreadElement" && (isNullSchema(element) || acceptsNull(element, depth + 1)));
}

/**
 * Whether the schema expression accepts null: a `.nullable()` or `.nullish()` link, an `.or(z.null())`,
 * a `z.union`/`z.xor` with `z.null()`, or a `z.preprocess` or `.pipe` wrapper around one. Element schemas of
 * arrays and objects do not count.
 */
function acceptsNull(input: Node, depth = 0): boolean {
  if (depth > 6) return false;
  let node = unwrapExpression(input);
  while (node.type === "CallExpression") {
    const callee = unwrapExpression(node.callee);
    if (callee.type === "Identifier") {
      return callAcceptsNull(callee.name, node.arguments, depth);
    }
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee);
    if (callAcceptsNull(method, node.arguments, depth)) return true;
    node = unwrapExpression(callee.object);
  }
  return false;
}

/** The method names chained after `call`, as in `.default(3).nullable()`. */
function outerMethods(call: ESTree.CallExpression): string[] {
  const methods: string[] = [];
  let current: Node = call;
  for (let member = current.parent; member?.type === "MemberExpression" && member.object === current; member = current.parent) {
    const invocation = member.parent;
    if (invocation?.type !== "CallExpression" || invocation.callee !== member) break;
    const method = getPropertyName(member);
    if (method !== null) methods.push(method);
    current = invocation;
  }
  return methods;
}

/** The outermost call of the method chain that `call` belongs to. */
function outerCall(call: ESTree.CallExpression): Node {
  let current: Node = call;
  for (let member = current.parent; member?.type === "MemberExpression" && member.object === current; member = current.parent) {
    const invocation = member.parent;
    if (invocation?.type !== "CallExpression" || invocation.callee !== member) break;
    current = invocation;
  }
  return current;
}

/** The property keys and variable names that enclose this schema expression, nearest first. */
function ownerNames(node: Node): string[] {
  const names: string[] = [];
  for (let parent = node.parent; parent !== null && parent !== undefined; parent = parent.parent) {
    if (parent.type === "Property" || parent.type === "PropertyDefinition") {
      const name = getPropertyName(parent);
      if (name !== null) names.push(name);
    } else if (parent.type === "VariableDeclarator") {
      if (parent.id.type === "Identifier") names.push(parent.id.name);
      break;
    } else if (/(?:Statement|Declaration)$/u.test(parent.type)) {
      break;
    }
  }
  return names;
}

export default defineRule({
  meta: {
    defaultOptions: [{ overrideNames: DEFAULT_OVERRIDE_NAMES }],
    type: "problem",
    docs: { description: "Do not put a .default() on a nullable or nullish override field.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        overrideNames: {
          description: "Regular expression, matched case-insensitively against the field or schema name, that marks an override field.",
          type: "string",
          minLength: 1,
        },
      },
    }],
    messages: {
      noDefaultOnOverride: "`{{name}}` is an override, so a missing key must stay distinct from null. A `.default()` on a nullable field fills the missing key and overwrites the inherited value. Use `.nullish()` without a default and resolve the effective value where it is read.",
    },
  },
  createOnce(context) {
    let overrideNames = compile(undefined);
    let importsZod = false;

    return {
      before() {
        const [options] = context.options as unknown as Options;
        overrideNames = compile(options.overrideNames);
        const source = context.sourceCode;
        importsZod = source.ast.body.some((statement) => statement.type === "ImportDeclaration" && isZodModule(statement.source.value));
        const file = { filename: context.filename, cwd: context.cwd };
        return importsZod && !(isTestFile(file) || isGeneratedFile(file, source.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        const standalone = zodFactory(node.callee, context.sourceCode);
        if (standalone !== null && DEFAULT_METHODS.has(standalone)) {
          const [schemaArg] = node.arguments;
          if (
            schemaArg === undefined ||
            schemaArg.type === "SpreadElement" ||
            !(acceptsNull(schemaArg) || outerMethods(node).some((method) => method === "nullable" || method === "nullish"))
          ) return;
          const [name, ...enclosing] = ownerNames(outerCall(node));
          if (name === undefined || FLAG_NAME.test(name) || ![name, ...enclosing].some((owner) => overrideNames.test(owner))) return;
          context.report({ node: node.callee, messageId: "noDefaultOnOverride", data: { name } });
          return;
        }
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || !DEFAULT_METHODS.has(getPropertyName(callee) ?? "") ||
          !(acceptsNull(callee.object) || outerMethods(node).some((method) => method === "nullable" || method === "nullish"))) return;
        const [name, ...enclosing] = ownerNames(outerCall(node));
        if (name === undefined || FLAG_NAME.test(name) || ![name, ...enclosing].some((owner) => overrideNames.test(owner))) return;
        context.report({ node: callee.property, messageId: "noDefaultOnOverride", data: { name } });
      },
    };
  },
});
