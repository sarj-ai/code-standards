/** @fileoverview no-throwing-zod-refinement — a broken value must become a Zod issue, not an exception out of `safeParse`. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, isFunction, outerExpression, parentOf, rootIdentifier, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import type { FunctionNode } from "../utils/private-function.js";
import { behindConstants, stableFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";
import { contains, rethrows } from "./_settling-helper.js";
import { fieldReader, resolveSchemaFields } from "./_zod-refinement.js";
import { NON_SCHEMA_METHODS, OBJECT_FACTORIES, type ZodMethod, type ZodSchemaChain, zodFactory, zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-throwing-zod-refinement";
const MAX_HELPERS = 2;
const MAX_DERIVATIONS = 4;
const REFINEMENTS: ReadonlySet<string | null> = new Set(["refine", "superRefine"]);
const TEXT_FACTORIES: ReadonlySet<string> = new Set([
  "base64", "base64url", "coerce.string", "hex", "hostname", "httpUrl", "iso.date", "iso.datetime", "jwt", "string", "stringFormat", "url",
]);
/** After these, the callback gets another value, or doesn't run for a value that failed before. */
const REPLACING: ReadonlySet<string> = new Set(["and", "array", "catch", "or", "overwrite", "pipe", "transform"]);
const SAME_TEXT: ReadonlySet<string | null> = new Set(["normalize", "toLowerCase", "toString", "toUpperCase", "trim", "trimEnd", "trimStart"]);
const THROWING_BUILTINS: ReadonlySet<string> = new Set([
  "BigInt", "JSON.parse", "atob", "decodeURI", "decodeURIComponent", "new RegExp", "new URL",
]);
const FIXED_HOST = /^\w+:\/\/[^/]+\//u;

/** Whether an expression holds text that the schema has not proven. */
type IsUnproven = (node: Node) => boolean;

interface Thrower {
  readonly code: string;
  readonly input: Node;
}

interface Thrown {
  readonly node: Node;
  readonly code: string;
}

function parameterRead(schema: Node, callback: FunctionNode, source: SourceCode): IsUnproven | null {
  const [parameter] = callback.params;
  if (parameter === undefined) return null;
  if (reachesRefinement(schema, source)) return (node) => node.type === "Identifier" && isParameterOf(node, callback, source);
  const chain = wholeChain(schema, source);
  if (chain === null || !OBJECT_FACTORIES.has(chain.factory) || chain.methods.some(({ call }) => stops(call, source))) return null;
  const fields = resolveSchemaFields(behindConstants(schema, source), source, {
    classify: reachesRefinement,
    setOptional: (isUnproven) => isUnproven,
  });
  const readField = fields === null ? null : fieldReader(parameter, fields);
  if (fields === null || readField === null) return null;
  return (node) => {
    const field = readField(node);
    const root = field === null ? null : rootIdentifier(node);
    return field !== null && fields.get(field) === true && root !== null && isParameterOf(root, callback, source);
  };
}

function reachesRefinement(schema: Node, source: SourceCode): boolean {
  const chain = wholeChain(schema, source);
  return chain !== null && TEXT_FACTORIES.has(chain.factory) && !chain.methods.some(({ name }) => REPLACING.has(name)) &&
    ![chain.base, ...chain.methods.map(({ call }) => call)].some((call) => stops(call, source));
}

function wholeChain(schema: Node, source: SourceCode): ZodSchemaChain | null {
  const later: ZodMethod[] = [];
  for (let node = behindConstants(schema, source); node.type === "CallExpression";) {
    const chain = zodSchemaChain(node, source);
    if (chain !== null) return { ...chain, methods: [...chain.methods, ...later] };
    const callee = unwrapChain(node.callee);
    const name = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
    if (callee.type !== "MemberExpression" || name === null || NON_SCHEMA_METHODS.has(name) || zodFactory(callee, source) !== null) return null;
    later.unshift({ name, call: node });
    node = behindConstants(callee.object, source);
  }
  return null;
}

function stops(call: ESTree.CallExpression, source: SourceCode): boolean {
  return call.arguments.some((argument) => contains(behindConstants(argument, source), (node) => {
    if (node.type !== "Property") return false;
    const name = getPropertyName(node);
    const isFalse = node.value.type === "Literal" && node.value.value === false;
    return name === "continue" ? isFalse : (name === "abort" || name === "fatal") && !isFalse;
  }, "all-functions"));
}

function isParameterOf(node: Node & { readonly name: string }, owner: FunctionNode, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(node), node.name);
  return variable !== null && variable.defs.length === 1 && variable.defs[0]?.node === owner && stableValueBinding(variable);
}

function choosesWhenToRun({ arguments: [, options] }: ESTree.CallExpression, source: SourceCode): boolean {
  return options !== undefined && contains(behindConstants(options, source), (node) => node.type === "Property" && getPropertyName(node) === "when");
}

function isPipeTarget(schema: Node, source: SourceCode): boolean {
  for (let child = schema, parent = parentOf(schema); parent !== null && !isFunction(parent); child = parent, parent = parentOf(parent)) {
    if (parent.type === "CallExpression" && parent.callee !== child) {
      const callee = unwrapChain(parent.callee);
      if (callee.type === "MemberExpression" && getPropertyName(callee) === "pipe") return true;
    }
    if (parent.type !== "VariableDeclarator" || parent.id.type !== "Identifier") continue;
    const uses = findVariable(source.getScope(parent), parent.id.name)?.references.filter(({ init }) => init !== true) ?? [];
    return uses.length > 0 && uses.every(({ identifier }) => identifier.range[0] > parent.range[1] && isPipeTarget(identifier, source));
  }
  return false;
}

function findThrow(owner: FunctionNode, isRead: IsUnproven, source: SourceCode, depth = 0): Thrown | null {
  let found: Thrown | null = null;
  const visit = (node: Node): void => {
    if (found !== null) return;
    const code = throwingCode(node, isRead, source, depth);
    if (code !== null && !isGuarded(node, owner, source)) found = { node, code };
    else forEachOwnAstChild(node, visit);
  };
  if (owner.body !== null) visit(owner.body);
  return found;
}

function throwingCode(node: Node, isRead: IsUnproven, source: SourceCode, depth: number): string | null {
  const thrower = throwingBuiltin(node, source) ?? throwingDate(node, source);
  if (thrower !== null) return isDerived(thrower.input, isRead, source) ? thrower.code : null;
  if (node.type !== "CallExpression" || depth === MAX_HELPERS) return null;
  const helper = stableFunction(source, node.callee);
  const parameter = helper?.params[node.arguments.findIndex((argument) => isDerived(argument, isRead, source))];
  if (helper === null || parameter?.type !== "Identifier") return null;
  const isHelperRead: IsUnproven = (read) => read.type === "Identifier" && read.name === parameter.name && isParameterOf(read, helper, source);
  return findThrow(helper, isHelperRead, source, depth + 1)?.code ?? null;
}

function throwingBuiltin(node: Node, source: SourceCode): Thrower | null {
  if (node.type !== "CallExpression" && node.type !== "NewExpression") return null;
  const code = `${node.type === "NewExpression" ? "new " : ""}${source.getText(node.callee)}`;
  const global = THROWING_BUILTINS.has(code) ? rootIdentifier(node.callee) : null;
  const [input, base] = node.arguments;
  if (global === null || input === undefined || !isUnshadowedGlobal(source, global)) return null;
  return code === "new URL" && base !== undefined ? null : { code, input };
}

function throwingDate(node: Node, source: SourceCode): Thrower | null {
  const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : null;
  if (callee?.type !== "MemberExpression" || getPropertyName(callee) !== "toISOString") return null;
  const date = behindConstants(callee.object, source);
  if (date.type !== "NewExpression" || date.callee.type !== "Identifier" || date.callee.name !== "Date") return null;
  const [input] = date.arguments;
  return input === undefined || !isUnshadowedGlobal(source, date.callee) ? null : { code: "toISOString", input };
}

function isDerived(expression: Node, isRead: IsUnproven, source: SourceCode, depth = 0): boolean {
  const node = behindConstants(expression, source);
  if (isRead(node)) return true;
  if (depth === MAX_DERIVATIONS) return false;
  if (node.type === "TemplateLiteral") {
    return !FIXED_HOST.test(node.quasis[0]?.value.raw ?? "") && node.expressions.some((part) => isDerived(part, isRead, source, depth + 1));
  }
  const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : null;
  return callee?.type === "MemberExpression" && SAME_TEXT.has(getPropertyName(callee)) && isDerived(callee.object, isRead, source, depth + 1);
}

function isGuarded(node: Node, owner: FunctionNode, source: SourceCode): boolean {
  for (let child = node, parent = parentOf(node); parent !== null && child !== owner; child = parent, parent = parentOf(parent)) {
    const test = decidingTest(parent, child);
    if ((parent.type === "TryStatement" && parent.block === child && !rethrows(parent.handler)) ||
      (test !== null && isCheck(test, source)) ||
      (parent.type === "BlockStatement" && parent.body.some((earlier) => earlier.range[1] <= child.range[0] && leavesOnFailure(earlier, source)))) return true;
  }
  return false;
}

function decidingTest(parent: Node, child: Node): Node | null {
  if (parent.type === "LogicalExpression") return parent.right === child ? parent.left : null;
  if (parent.type === "SwitchStatement") return parent.discriminant === child ? null : parent.discriminant;
  return (parent.type === "ConditionalExpression" || parent.type === "IfStatement") && parent.test !== child ? parent.test : null;
}

function leavesOnFailure(statement: Node, source: SourceCode): boolean {
  if (statement.type === "TryStatement") return true;
  return statement.type === "IfStatement" && isCheck(statement.test, source) &&
    [statement.consequent, statement.alternate].some((branch) => branch !== null && unconditionallyTerminates(branch));
}

function isCheck(test: Node, source: SourceCode): boolean {
  return contains(test, (node) => {
    if (node.type === "CallExpression") return true;
    if (node.type === "MemberExpression") return getPropertyName(node) === "issues";
    const declaration = node.type === "Identifier" ? findVariable(source.getScope(node), node.name)?.defs[0]?.node : undefined;
    const initial = declaration?.type === "VariableDeclarator" ? declaration.init : null;
    return initial !== null && contains(initial, (part) => part.type === "CallExpression");
  });
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Keep Zod refinements from throwing on a value that an earlier check refused.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      url: "`new URL` throws on a broken value, and Zod runs this check even after an earlier one failed, so `safeParse` throws instead of returning an issue. Test the value first with `URL.canParse(value)`, or in Zod 4 stop at the failed check with `z.url({ abort: true })`.",
      value: "`{{code}}` throws on a broken value, and Zod runs this check even after an earlier one failed, so `safeParse` throws instead of returning an issue. Catch the error in the callback and refuse the value.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!context.sourceCode.text.includes("zod") || isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const callee = unwrapChain(node.callee);
        if (callee.type !== "MemberExpression" || !REFINEMENTS.has(getPropertyName(callee))) return;
        const [argument] = node.arguments;
        const callback = argument === undefined ? null : stableFunction(source, argument);
        if (argument === undefined || callback === null || choosesWhenToRun(node, source) || isPipeTarget(node, source)) return;
        const isRead = parameterRead(callee.object, callback, source);
        const thrown = isRead === null ? null : findThrow(callback, isRead, source);
        if (thrown === null) return;
        const isInline = outerExpression(callback) === argument;
        const messageId = thrown.code === "new URL" ? "url" : "value";
        context.report({ node: isInline ? thrown.node : argument, messageId, data: { code: thrown.code } });
      },
    };
  },
});
