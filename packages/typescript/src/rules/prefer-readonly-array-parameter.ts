/** @fileoverview prefer-readonly-array-parameter — Declare array parameters readonly when the body only reads them. */

import type { Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode, tsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { ZOD_SCHEMA_NAME_RE } from "../utils/zod.js";
import { ZOD_PARSE_METHODS, zodSchemaChain } from "./_zod-schema.js";

const NAME = "prefer-readonly-array-parameter";
const SUMMARY = "Declare array parameters readonly when the function only reads them.";
const NON_TS_FILE_RE = /\.[cm]?jsx?$|\.d\.[cm]?ts$/i;

/** Array members that neither write the receiver nor hand out a mutable alias of it. */
const READ_MEMBERS: ReadonlySet<string> = new Set([
  "at", "concat", "entries", "every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flat", "flatMap",
  "forEach", "includes", "indexOf", "join", "keys", "lastIndexOf", "length", "map", "reduce", "reduceRight", "slice",
  "some", "toReversed", "toSorted", "toSpliced", "values", "with",
]);

/** Unshadowed global calls that only iterate or inspect an array argument. */
const READ_CALLS: ReadonlySet<string> = new Set(["Array.from", "Array.isArray", "JSON.stringify", "Object.entries", "Object.keys", "Object.values"]);
const READ_CONSTRUCTORS: ReadonlySet<string> = new Set(["Map", "Set"]);
const CHILD_PROCESS_MODULES: ReadonlySet<string> = new Set(["child_process", "node:child_process"]);
/** `node:child_process` functions whose second argument is typed `readonly string[]`. */
const CHILD_PROCESS_CALLS: ReadonlySet<string> = new Set(["execFile", "execFileSync", "fork", "spawn", "spawnSync"]);

/** Members that hand the array itself to their callback. */
const CALLBACK_METHODS: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flatMap", "forEach", "map", "reduce", "reduceRight", "some",
]);

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface Finding {
  readonly annotation: ESTree.TSArrayType;
  readonly name: string;
  /** Whether every parameter this array reaches can become readonly too. The edit only compiles then. */
  readonly free: boolean;
  /** Whether other code may infer a type from one of those functions. */
  readonly shared: boolean;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      readonlyArrayParameter:
        "Parameter `{{name}}` is only read here. Declare it `readonly` so callers can pass readonly arrays and this function cannot mutate the caller's array.",
    },
  },
  createOnce(context) {
    let findings: Finding[] = [];

    function inspect(fn: FunctionNode): void {
      if (fn.body === null || fn.body === undefined) return;
      for (const parameter of fn.params) {
        const annotation = mutableArrayAnnotation(parameter);
        const chain = new Set<Node>([parameter]);
        if (annotation === null || !onlyReads(parameter, fn, context.sourceCode, chain)) continue;
        const binding = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
        const reached = [...chain];
        findings.push({
          annotation,
          name: binding.type === "Identifier" ? binding.name : "",
          free: reached.every((item) => parameterTypeIsFree(item, context.sourceCode)),
          shared: reached.some((item) => functionIsUsedAsValue(parentOf(item) as FunctionNode, context.sourceCode)),
        });
      }
    }

    return {
      before() {
        findings = [];
        return !NON_TS_FILE_RE.test(context.filename) && !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      FunctionDeclaration: inspect,
      FunctionExpression: inspect,
      ArrowFunctionExpression: inspect,
      "Program:exit"() {
        // A function that stays mutable may have to match another one's inferred type, so then no shared function changes.
        const someStayMutable = findings.some((finding) => !finding.free);
        for (const { annotation, name, free, shared } of findings) {
          context.report({
            node: annotation,
            messageId: "readonlyArrayParameter",
            data: { name },
            ...(free && !(shared && someStayMutable) && { fix: (fixer: Fixer) => fixer.insertTextBefore(annotation, "readonly ") }),
          });
        }
      },
    };
  },
});

/** Whether no other code takes its own type from this parameter: a callback that receives the array, `typeof fn`, or a reassigned binding. */
function parameterTypeIsFree(parameter: Node, source: SourceCode): boolean {
  const fn = parentOf(parameter) as FunctionNode;
  const binding = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  const handsArrayOn = source.getDeclaredVariables(fn)
    .find((variable) => variable.identifiers.includes(binding as ESTree.BindingIdentifier))
    ?.references.some((reference) => callbackReceivesArray(reference.identifier, source) || isArrayChecked(reference.identifier)) ?? true;
  if (handsArrayOn || siblingTakesInferredType(fn)) return false;
  const owner = fn.type === "FunctionDeclaration" ? fn : parentOf(outerExpression(fn));
  if (owner?.type !== "FunctionDeclaration" && owner?.type !== "VariableDeclarator") return true;
  if (owner.type === "VariableDeclarator" && !isConstDeclaration(parentOf(owner))) return false;
  const name = owner.id;
  return name?.type !== "Identifier" || !source.getDeclaredVariables(owner)
    .find((variable) => variable.name === name.name)
    ?.references.some((reference) => parentOf(reference.identifier)?.type === "TSTypeQuery");
}

/** `Array.isArray` narrows a readonly array to `any[]`, and its elements lose their type. */
function isArrayChecked(identifier: Node): boolean {
  const value = outerExpression(identifier);
  const call = parentOf(value);
  return call?.type === "CallExpression" && call.arguments[0] === value && call.callee.type === "MemberExpression" &&
    getPropertyName(call.callee) === "isArray";
}

/** In `run({ load: (ids: string[]) => …, done: (ids) => … })` the second callback gets its type from the first. */
function siblingTakesInferredType(fn: FunctionNode): boolean {
  let value = outerExpression(fn);
  const siblings: Node[] = [];
  for (let parent = parentOf(value); parent?.type === "Property"; parent = parentOf(value)) {
    const object = parentOf(parent);
    if (object?.type !== "ObjectExpression") return false;
    for (const property of object.properties) if (property.type === "Property") siblings.push(property.value);
    value = outerExpression(object);
  }
  const call = parentOf(value);
  if (call?.type !== "CallExpression" && call?.type !== "NewExpression") return false;
  return [...siblings, ...call.arguments].some((sibling) => {
    const other = unwrapExpression(sibling);
    return other !== fn && (other.type === "ArrowFunctionExpression" || other.type === "FunctionExpression") &&
      other.params.some((parameter) => !("typeAnnotation" in parameter) || parameter.typeAnnotation == null);
  });
}

/** A function without a name of its own, or a named one that is read without being called or exported. */
function functionIsUsedAsValue(fn: FunctionNode, source: SourceCode): boolean {
  const owner = fn.type === "FunctionDeclaration" ? fn : parentOf(outerExpression(fn));
  if (owner?.type !== "FunctionDeclaration" && owner?.type !== "VariableDeclarator") {
    return owner?.type !== "MethodDefinition" && !(owner?.type === "Property" && owner.method) &&
      !(owner?.type === "CallExpression" && owner.callee === outerExpression(fn));
  }
  const name = owner.id;
  return name?.type === "Identifier" && (source.getDeclaredVariables(owner)
    .find((variable) => variable.name === name.name)
    ?.references.some((reference) => {
      const value = outerExpression(reference.identifier);
      const parent = parentOf(value);
      return reference.init !== true && parent?.type !== "ExportSpecifier" && !(parent?.type === "CallExpression" && parent.callee === value);
    }) ?? false);
}

/** `rows.map((row, index, all) => …)` hands the array itself to its callback, `reduce` one place later. */
function callbackReceivesArray(expression: Node, source: SourceCode): boolean {
  const value = outerExpression(expression);
  const member = parentOf(value);
  if (member?.type === "LogicalExpression" || (member?.type === "ConditionalExpression" && member.test !== value)) return callbackReceivesArray(member, source);
  if (member?.type !== "MemberExpression" || !CALLBACK_METHODS.has(getPropertyName(member) ?? "")) return false;
  let callee = outerExpression(member);
  const chain = parentOf(callee);
  if (chain?.type === "ChainExpression") callee = outerExpression(chain);
  const call = parentOf(callee);
  if (call?.type !== "CallExpression" || call.callee !== callee) return false;
  const [callback] = call.arguments;
  const inline = callback?.type === "ArrowFunctionExpression" || callback?.type === "FunctionExpression";
  const received = inline ? callback : callback === undefined ? null : localFunction(callback, source);
  const arrayIndex = (getPropertyName(member) ?? "").startsWith("reduce") ? 3 : 2;
  if (received === null) return callback !== undefined && hasUnknownParameters(callback, arrayIndex, source);
  if (received.params.some((item) => item.type === "RestElement")) return true;
  const array = received.params[arrayIndex];
  return array !== undefined && !(inline && onlyReadsInferred(array, received, source));
}

/** `filter((row, index, all) => all.indexOf(row) === index)`: the callback takes its type from the array and only reads it. */
function onlyReadsInferred(array: Node, callback: FunctionNode, source: SourceCode): boolean {
  if (array.type !== "Identifier" || array.typeAnnotation != null) return false;
  const reached = new Set<Node>();
  return (source.getDeclaredVariables(callback).find((variable) => variable.name === array.name)?.references ?? [])
    .every((reference) => readOnlyUse(reference.identifier, source, reached) && !callbackReceivesArray(reference.identifier, source)) && reached.size === 0;
}

/** Whether a callback that is not written here, imported or global may declare a mutable array parameter. */
function hasUnknownParameters(callback: Node, arrayIndex: number, source: SourceCode): boolean {
  if (callback.type === "CallExpression") return false;
  if (callback.type !== "Identifier") return true;
  const variable = findVariable(source.getScope(callback), callback.name);
  const definition = variable?.defs[0];
  const binding = variable?.identifiers[0];
  const annotation = binding?.type === "Identifier" ? binding.typeAnnotation?.typeAnnotation : undefined;
  if (annotation?.type === "TSFunctionType") {
    return annotation.params.length > arrayIndex || annotation.params.some((item) => item.type === "RestElement");
  }
  return definition !== undefined && (definition.type as string) !== "ImportBinding";
}

function onlyReads(parameter: Node, fn: FunctionNode, source: SourceCode, visiting: Set<Node>): boolean {
  const binding = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  const declared = source.getDeclaredVariables(fn).find(variable => variable.identifiers.includes(binding as ESTree.BindingIdentifier));
  if (declared === undefined) return false;
  const references = tsVariable(declared).references.filter(reference => reference.identifier !== binding);
  return references.length > 0 && references.every(reference =>
    reference.isValueReference && !reference.isTypeReference && !reference.isWrite() &&
    readOnlyUse(reference.identifier, source, visiting));
}

/** Whether one expression that evaluates to the array only reads it. */
function readOnlyUse(expression: Node, source: SourceCode, visiting: Set<Node>): boolean {
  const value = outerExpression(expression);
  const parent = parentOf(value);
  switch (parent?.type) {
    case "MemberExpression": return parent.object === value && readsMember(parent);
    case "ForOfStatement": return parent.right === value;
    case "SpreadElement": return parentOf(parent)?.type !== "ObjectExpression";
    case "VariableDeclarator": return parent.init === value && parent.id.type === "ArrayPattern";
    case "TemplateLiteral": return parentOf(parent)?.type !== "TaggedTemplateExpression";
    case "IfStatement": return parent.test === value;
    case "ConditionalExpression": return parent.test === value || readOnlyUse(parent, source, visiting);
    // An array is truthy, so `rows && x` never evaluates to the array.
    case "LogicalExpression":
      return parent.operator === "&&" && parent.left === value || readOnlyUse(parent, source, visiting);
    case "UnaryExpression": return parent.operator === "!" || parent.operator === "typeof";
    case "BinaryExpression": return ["===", "!==", "==", "!="].includes(parent.operator);
    case "CallExpression":
    case "NewExpression":
      return parent.arguments.includes(value as ESTree.Expression) && (readsCallArgument(parent, value, source) ||
        parent.type === "CallExpression" && readsLocalArgument(parent, value, source, visiting));
    default: return false;
  }
}

/** A member read: `xs.length`, `xs[i]` or an invoked read-only method such as `xs.map(f)`. */
function readsMember(member: ESTree.MemberExpression): boolean {
  const outer = outerExpression(member);
  if (writesArray(outer)) return false;
  if (member.computed) {
    const key = member.property;
    return key.type !== "Literal" || typeof key.value === "number";
  }
  const name = getPropertyName(member);
  if (name === null || !READ_MEMBERS.has(name)) return false;
  if (name === "length") return true;
  let callee: Node = outer;
  let parent = parentOf(callee);
  if (parent?.type === "ChainExpression") {
    callee = outerExpression(parent);
    parent = parentOf(callee);
  }
  return parent?.type === "CallExpression" && parent.callee === callee;
}

function writesArray(member: Node): boolean {
  const parent = parentOf(member);
  switch (parent?.type) {
    case "AssignmentExpression": return parent.left === member;
    case "UpdateExpression": return true;
    case "UnaryExpression": return parent.operator === "delete";
    case "ArrayPattern":
    case "RestElement":
      return true;
    case "Property": return parentOf(parent)?.type === "ObjectPattern";
    case "AssignmentPattern": return parent.left === member;
    case "ForInStatement":
    case "ForOfStatement":
      return parent.left === member;
    default: return false;
  }
}

function readsCallArgument(call: ESTree.CallExpression | ESTree.NewExpression, value: Node, source: SourceCode): boolean {
  const callee = call.callee;
  if (call.type === "NewExpression") return callee.type === "Identifier" && READ_CONSTRUCTORS.has(callee.name) && isGlobal(callee, source);
  if (callee.type === "Identifier") return call.arguments[1] === value && call.arguments[0]?.type !== "SpreadElement" && isChildProcessCall(callee, source);
  if (callee.type !== "MemberExpression" || callee.computed || callee.object.type !== "Identifier") return false;
  const method = getPropertyName(callee) ?? "";
  if (call.arguments[0] === value && ZOD_PARSE_METHODS.has(method) && isArraySchema(callee.object, source)) return true;
  return READ_CALLS.has(`${callee.object.name}.${method}`) && isGlobal(callee.object, source);
}

/** A local `z.array(…)` schema, which copies its input, or an imported binding named like a schema. */
function isArraySchema(schema: ESTree.IdentifierReference, source: SourceCode): boolean {
  const definition = findVariable(source.getScope(schema), schema.name)?.defs[0]?.node;
  if (definition?.type === "ImportSpecifier") return ZOD_SCHEMA_NAME_RE.test(schema.name);
  return definition?.type === "VariableDeclarator" && definition.init !== null &&
    zodSchemaChain(definition.init, source)?.factory === "array";
}

function isChildProcessCall(callee: ESTree.IdentifierReference, source: SourceCode): boolean {
  const specifier = findVariable(source.getScope(callee), callee.name)?.defs[0]?.node;
  if (specifier?.type !== "ImportSpecifier" || !CHILD_PROCESS_CALLS.has(importSpecifierName(specifier))) return false;
  const declaration = parentOf(specifier);
  return declaration?.type === "ImportDeclaration" && CHILD_PROCESS_MODULES.has(declaration.source.value);
}

function isGlobal(identifier: Node, source: SourceCode): boolean {
  return identifier.type === "Identifier" && (findVariable(source.getScope(identifier), identifier.name)?.defs.length ?? 0) === 0;
}

/** A positional argument of a same-file function whose matching parameter is, or can be, readonly. */
function readsLocalArgument(call: ESTree.CallExpression, value: Node, source: SourceCode, visiting: Set<Node>): boolean {
  const fn = localFunction(call.callee, source);
  const index = call.arguments.indexOf(value as ESTree.Expression);
  const parameter = fn?.params[index];
  if (fn === null || parameter === undefined || parameter.type === "RestElement" ||
    call.arguments.slice(0, index).some(argument => argument.type === "SpreadElement")) return false;
  if (readonlyArrayAnnotation(parameter)) return true;
  if (mutableArrayAnnotation(parameter) === null) return false;
  // Already part of this check: one write anywhere in it rejects the whole chain.
  if (visiting.has(parameter)) return true;
  visiting.add(parameter);
  return onlyReads(parameter, fn, source, visiting);
}

/** The function a same-file call targets: a function declaration or a const function expression. */
function localFunction(callee: Node, source: SourceCode): FunctionNode | null {
  if (callee.type !== "Identifier") return null;
  const [definition, extra] = findVariable(source.getScope(callee), callee.name)?.defs ?? [];
  // A parameter's definition node is the function that declares it.
  const node = extra === undefined && (definition?.type as string) !== "Parameter" ? definition?.node : undefined;
  if (node?.type === "FunctionDeclaration") return node;
  if (node?.type !== "VariableDeclarator") return null;
  const declaration = parentOf(node);
  const init = node.init;
  return declaration?.type === "VariableDeclaration" && declaration.kind === "const" &&
    (init?.type === "ArrowFunctionExpression" || init?.type === "FunctionExpression") ? init : null;
}

function readonlyArrayAnnotation(parameter: Node): boolean {
  const binding = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  if (binding.type !== "Identifier") return false;
  const annotation = binding.typeAnnotation?.typeAnnotation;
  const types = annotation?.type === "TSUnionType" ? annotation.types : annotation === undefined ? [] : [annotation];
  return types.some(type => type.type === "TSTypeOperator" && type.operator === "readonly");
}

/** The mutable `T[]` annotation of a parameter, directly or as the only array member of a nullable union. */
function mutableArrayAnnotation(parameter: Node): ESTree.TSArrayType | null {
  const binding = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  if (binding.type !== "Identifier") return null;
  const annotation = binding.typeAnnotation?.typeAnnotation;
  if (annotation?.type === "TSArrayType") return annotation;
  if (annotation?.type !== "TSUnionType") return null;
  const [array, extra] = annotation.types.filter(type => type.type === "TSArrayType");
  const rest = annotation.types.filter(type => type.type !== "TSArrayType");
  return array?.type === "TSArrayType" && extra === undefined &&
    rest.every(type => type.type === "TSNullKeyword" || type.type === "TSUndefinedKeyword") ? array : null;
}
