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

const NAME = "no-default-on-nullable-override";
const DEFAULT_OVERRIDE_NAMES = "override|inherit";

type Options = readonly [{ overrideNames?: string }];

function compile(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_OVERRIDE_NAMES, "iu");
  } catch {
    return new RegExp(DEFAULT_OVERRIDE_NAMES, "iu");
  }
}

/** The method names chained inside a schema expression, outermost first. */
function chainMethods(input: Node): string[] {
  const methods: string[] = [];
  let node = unwrapExpression(input);
  while (node.type === "CallExpression") {
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "MemberExpression") break;
    const method = getPropertyName(callee);
    if (method !== null) methods.push(method);
    node = unwrapExpression(callee.object);
  }
  return methods;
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

/** The nearest property key or variable name that owns this schema expression. */
function ownerName(node: Node): string | null {
  for (let parent = node.parent; parent !== null && parent !== undefined; parent = parent.parent) {
    if (parent.type === "Property" || parent.type === "PropertyDefinition") return getPropertyName(parent);
    if (parent.type === "VariableDeclarator") return parent.id.type === "Identifier" ? parent.id.name : null;
    if (/(?:Statement|Declaration)$/u.test(parent.type)) return null;
  }
  return null;
}

export default defineRule({
  meta: {
    defaultOptions: [{ overrideNames: DEFAULT_OVERRIDE_NAMES }],
    type: "problem",
    docs: { description: "Use .nullish() instead of .nullable().default() on override fields.", url: docsUrl(NAME) },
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
      noDefaultOnOverride: "`{{name}}` is an override, so a missing key must stay distinct from null. `.nullable().default()` fills the missing key and overwrites the inherited value. Use `.nullish()` and resolve the effective value where it is read.",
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
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "default" ||
          ![...chainMethods(callee.object), ...outerMethods(node)].includes("nullable")) return;
        const name = ownerName(outerCall(node));
        if (name === null || !overrideNames.test(name)) return;
        context.report({ node: callee.property, messageId: "noDefaultOnOverride", data: { name } });
      },
    };
  },
});
