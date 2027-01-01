/**
 * @fileoverview prefer-safe-parse-data — read `data` of a Zod `safeParse` result instead of choosing it by `success`.
 *
 * A failed result has no `data`, so `parsed.success ? parsed.data : undefined` is `parsed.data`. Another fallback
 * goes after `??`, which is the same only when a parsed value cannot itself be null or undefined.
 * A proven object field can be read through `parsed.data?.field` on the same terms.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer, type StableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal, staticValue } from "../utils/static-string.js";
import { zodOutput } from "./_zod-output.js";
import {
  ZOD_PARSE_METHODS,
  ZOD_STANDALONE_PARSE_FUNCTIONS,
  zodFactory,
  zodObjectFields,
  zodObjectShape,
  zodSchemaChain,
} from "./_zod-schema.js";

const NAME = "prefer-safe-parse-data";
const ASYNC_METHODS: ReadonlySet<string> = new Set(["safeParseAsync", "spa"]);
const LOOSER_THAN_NULLISH: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression", "AssignmentExpression", "ConditionalExpression", "SequenceExpression", "YieldExpression",
]);
const SCALAR_FIELDS: ReadonlySet<string> = new Set([
  "bigint", "boolean", "coerce.bigint", "coerce.boolean", "coerce.number", "coerce.string", "email", "enum", "int",
  "literal", "number", "string", "url", "uuid",
]);
// These built-in methods preserve a scalar output without running a user-supplied refinement.
const SCALAR_FIELD_METHODS: ReadonlySet<string> = new Set([
  "brand", "email", "int", "length", "max", "min", "nonempty", "positive", "trim", "url", "uuid",
]);
const FIELD_BOUND_METHODS: ReadonlySet<string> = new Set(["length", "max", "min"]);

/** The value a branch gives: `null` stands for a bare `return;`. */
type Value = ESTree.Expression | null;

interface Choice {
  readonly result: Identifier;
  readonly field: string | null;
  readonly fallback: Value;
}

function bindsLooser(node: Node): boolean {
  return LOOSER_THAN_NULLISH.has(node.type) || node.type === "LogicalExpression" && node.operator !== "??";
}

function choiceOf(test: Node, whenTrue: Value, whenFalse: Value): Choice | null {
  const negated = test.type === "UnaryExpression" && test.operator === "!";
  const condition = negated ? test.argument : test;
  const result = resultOf(condition, "success");
  const [data, fallback] = negated ? [whenFalse, whenTrue] : [whenTrue, whenFalse];
  if (result === null || data === null) return null;
  if (resultOf(data, "data")?.name === result.name) return { result, field: null, fallback };
  const selected = dotAccess(data);
  if (
    dotAccess(condition) === null ||
    selected === null ||
    selected.property.type !== "Identifier" ||
    dotAccess(selected.object) === null ||
    resultOf(selected.object, "data")?.name !== result.name
  ) return null;
  return { result, field: selected.property.name, fallback };
}

function dotAccess(node: Node): ESTree.MemberExpression | null {
  return node.type === "MemberExpression" && !node.computed && !node.optional ? node : null;
}

/** `parsed` in `parsed.success`. */
function resultOf(node: Node, property: string): Identifier | null {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== property) return null;
  return node.object.type === "Identifier" ? node.object : null;
}

function returnIn(node: Node | null | undefined): ESTree.ReturnStatement | null {
  const statement = node?.type === "BlockStatement" && node.body.length === 1 ? node.body[0] : node;
  return statement?.type === "ReturnStatement" ? statement : null;
}

function nextStatement(statement: Node): Node | undefined {
  const siblings = siblingsOf(statement);
  return siblings[siblings.indexOf(statement) + 1];
}

function siblingsOf(statement: Node): readonly Node[] {
  const parent = parentOf(statement);
  if (parent?.type === "SwitchCase") return parent.consequent;
  return parent?.type === "BlockStatement" || parent?.type === "Program" || parent?.type === "StaticBlock" ? parent.body : [];
}

/** The schema of `S.safeParse(v)`, `z.safeParse(S, v)` or their awaited forms. */
function parsedSchema(value: ESTree.Expression, source: SourceCode, direct: boolean): Node | null {
  const call = value.type === "AwaitExpression" ? value.argument : value;
  if (call.type !== "CallExpression" || call.callee.type !== "MemberExpression" && call.callee.type !== "Identifier") return null;
  const factory = zodFactory(call.callee, source);
  const standalone = factory !== null && ZOD_STANDALONE_PARSE_FUNCTIONS.has(factory);
  if (direct && (!isDirectCall(call) || !hasOrdinaryArguments(call, standalone ? 2 : 1))) return null;
  const method = standalone ? factory : getPropertyName(call.callee);
  if (value.type === "AwaitExpression" ? !ASYNC_METHODS.has(method ?? "") : method !== "safeParse") return null;
  if (standalone) return call.arguments[0] ?? null;
  return call.callee.type === "MemberExpression" ? call.callee.object : null;
}

function isUndefined(value: Value): boolean {
  return value === null || value.type === "Identifier" && value.name === "undefined" || value.type === "UnaryExpression" && value.operator === "void" && value.argument.type === "Literal";
}

type Verdict = "readData" | "useFallback" | "checkFallback" | "checkNull" | "readField" | "useFieldFallback";

/** Which message fits, or null when `data ?? fallback` can differ from the branch for a value this schema accepts. */
function verdictOf(schema: Node, fallback: Value, source: SourceCode): Verdict | null {
  const output = zodOutput(schema, source);
  if (output === null) return null;
  if (isUndefined(fallback)) return "readData";
  const isNull = fallback !== null && staticValue(fallback)?.value === null;
  if (output.undefined || output.null && !isNull) return null;
  if (!output.assumed) return "useFallback";
  return isNull ? "checkNull" : "checkFallback";
}

/** Only direct parsing calls use a local object schema without exposing it to other code. */
function usesSchemaToParse(identifier: Identifier, source: SourceCode): boolean {
  const member = parentOf(identifier);
  if (member?.type === "CallExpression") {
    return isDirectCall(member) && hasOrdinaryArguments(member, 2) && member.arguments[0] === identifier &&
      ZOD_STANDALONE_PARSE_FUNCTIONS.has(zodFactory(member.callee, source) ?? "");
  }
  const method = member === null ? null : dotAccess(member);
  if (method === null || method.object !== identifier ||
    !ZOD_PARSE_METHODS.has(getPropertyName(method) ?? "")) return false;
  const call = parentOf(method);
  return call?.type === "CallExpression" && call.callee === method && !call.optional && hasOrdinaryArguments(call, 1);
}

function isDirectCall(call: ESTree.CallExpression): boolean {
  if (call.optional) return false;
  let callee: Node = call.callee;
  while (callee.type === "MemberExpression") {
    if (dotAccess(callee) === null) return false;
    callee = callee.object;
  }
  return callee.type === "Identifier" || callee.type === "CallExpression";
}

function hasOrdinaryArguments(call: ESTree.CallExpression, count: number): boolean {
  return call.arguments.length === count && call.arguments.every((argument) => argument.type !== "SpreadElement");
}

function fieldVerdictOf(schema: Node, field: string, fallback: Value, source: SourceCode): Verdict | null {
  // Replacing a bare return or `void` can hide an unrelated catch from no-sentinel-return-on-catch.
  const absent = fallback?.type === "Identifier" && fallback.name === "undefined" && isUnshadowedGlobal(source, fallback);
  if (!absent && !isPrimitiveLiteral(fallback)) return null;
  const value = fieldSchemaOf(schema, field, source);
  if (value?.type !== "CallExpression") return null;
  const chain = zodSchemaChain(value, source);
  if (chain === null || !isScalarFieldFactory(chain.factory, chain.base) ||
    !chain.methods.every(({ name, call }) => isScalarFieldMethod(name, call))) return null;
  const output = zodOutput(value, source);
  if (output === null || output.null || output.undefined || output.assumed) return null;
  return absent ? "readField" : "useFieldFallback";
}

function fieldSchemaOf(schema: Node, field: string, source: SourceCode): Node | null {
  let object = schema;
  if (schema.type === "Identifier") {
    const local = stableConstInitializer(source, schema);
    const statement = local === null ? null : removableStatement(local);
    if (local === null || statement === null || parentOf(statement)?.type === "ExportNamedDeclaration" ||
      !local.variable.references.every((reference) =>
        reference.isWrite() || typeOnlyReference(reference) || usesSchemaToParse(reference.identifier, source),
      )) return null;
    object = local.value;
  }
  if (object.type !== "CallExpression" || !isDirectCall(object) || !hasOrdinaryArguments(object, 1)) return null;
  const shape = zodObjectShape(object, source);
  if (shape === null || object.arguments[0] !== shape) return null;
  // Zod copies the shape. Reading a sibling getter during that copy can replace the selected field's schema.
  if (!shape.properties.every((property) => property.type === "Property" && property.kind === "init" &&
    !property.method && !property.computed && getPropertyName(property) !== "__proto__")) return null;
  return zodObjectFields(shape).find(({ name }) => name === field)?.property.value ?? null;
}

function isPrimitiveLiteral(node: Node | null | undefined): boolean {
  return node?.type === "Literal" && !("regex" in node);
}

function isScalarFieldFactory(factory: string, call: ESTree.CallExpression): boolean {
  if (!SCALAR_FIELDS.has(factory) || !isDirectCall(call)) return false;
  if (factory !== "enum" && factory !== "literal") return call.arguments.length === 0;
  if (!hasOrdinaryArguments(call, 1)) return false;
  const [values] = call.arguments;
  if (factory === "literal" && isPrimitiveLiteral(values)) return true;
  return values?.type === "ArrayExpression" && values.elements.length > 0 &&
    values.elements.every((element) => factory === "enum"
      ? element?.type === "Literal" && typeof element.value === "string"
      : isPrimitiveLiteral(element));
}

function isScalarFieldMethod(name: string, call: ESTree.CallExpression): boolean {
  if (!SCALAR_FIELD_METHODS.has(name) || !isDirectCall(call)) return false;
  if (!FIELD_BOUND_METHODS.has(name)) return call.arguments.length === 0;
  const [limit] = call.arguments;
  return call.arguments.length === 1 && limit?.type === "Literal" && typeof limit.value === "number";
}

/** TypeScript types `{ mode: "idle" }` after `??` by the parsed value, so later writes to it can stop compiling. */
function hasMembers(node: Node): boolean {
  return node.type === "ObjectExpression" && node.properties.length > 0 || node.type === "ArrayExpression" && node.elements.length > 0 ||
    forEachOwnAstChild(node, hasMembers);
}

/** The only declarator of a statement without an annotation, so that its value can move. */
function removableStatement({ declaration }: StableConstInitializer): ESTree.VariableDeclaration | null {
  const statement = parentOf(declaration);
  return statement?.type === "VariableDeclaration" && statement.declarations.length === 1 &&
    declaration.id.type === "Identifier" && declaration.id.typeAnnotation == null ? statement : null;
}

/** The statement whose first evaluated expression is `node`. */
function statementStartingWith(node: ESTree.ConditionalExpression): Node | null {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type === "ReturnStatement") return parent;
  if (parent?.type !== "VariableDeclarator") return null;
  const statement = parentOf(parent);
  if (statement?.type !== "VariableDeclaration" || statement.declarations[0] !== parent) return null;
  const exported = parentOf(statement);
  return exported?.type === "ExportNamedDeclaration" ? exported : statement;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Read `data` of a Zod `safeParse` result directly instead of choosing it by `success`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      readData: "`data` is already undefined when the parse fails. Read `parsed.data` without checking `success`.",
      useFallback: "`data` is undefined when the parse fails. Write `parsed.data ?? fallback` instead of checking `success`.",
      checkFallback: "`data` is undefined when the parse fails. Unless this imported schema accepts null or undefined, write `parsed.data ?? fallback` instead of checking `success`.",
      checkNull: "`data` is undefined when the parse fails. Unless this imported schema accepts undefined, write `parsed.data ?? null` instead of checking `success`.",
      readField: "`data` is undefined when the parse fails. Read `parsed.data?.{{field}}` without checking `success`.",
      useFieldFallback: "This field is present when the parse succeeds. Write `parsed.data?.{{field}} ?? fallback` instead of checking `success`.",
    },
  },
  createOnce(context) {
    function check(choice: Choice, node: Node, end: Node, start: Node | null): void {
      const source = context.sourceCode;
      const { result, field, fallback } = choice;
      const parsed = stableConstInitializer(source, result);
      if (parsed === null || parentOf(parentOf(parsed.declaration) ?? node)?.type === "ExportNamedDeclaration" ||
        parsed.variable.references.filter((reference) => !reference.isWrite()).length !== 2) return;
      const schema = parsedSchema(parsed.value, source, field !== null);
      const statement = removableStatement(parsed);
      if (schema === null || field !== null && (start === null || statement === null)) return;
      const verdict = field === null ? verdictOf(schema, fallback, source) : fieldVerdictOf(schema, field, fallback, source);
      if (verdict === null) return;

      const comments = source.getAllComments();
      const losesComment = (first: Node, last: Node): boolean => comments.some(({ range }) =>
        range[0] >= first.range[0] && range[1] <= last.range[1] &&
        ![parsed.value, fallback].some((kept) => kept !== null && range[0] >= kept.range[0] && range[1] <= kept.range[1]));
      const value = (read: string): string => {
        const access = field === null ? `${read}.data` : `${read}.data?.${field}`;
        if (fallback === null || isUndefined(fallback)) return access;
        const text = source.getText(fallback);
        return `${access} ?? ${bindsLooser(fallback) ? `(${text})` : text}`;
      };
      const inline = field === null && statement !== null && start !== null &&
        nextStatement(statement) === start && !losesComment(statement, end);
      const read = inline ? source.getText(parsed.value) : result.name;
      const replacement = node.type === "IfStatement" ? `return ${value(read)};` : value(read);

      const fixable = verdict !== "checkFallback" && verdict !== "checkNull" && parsed.value.type !== "AwaitExpression" &&
        !(fallback !== null && hasMembers(fallback)) && !losesComment(node, end);

      context.report({
        node,
        messageId: verdict,
        data: field === null ? {} : { field },
        fix: (fixer) => !fixable ? null : [
          ...(inline ? [fixer.removeRange([statement.range[0], start.range[0]])] : []),
          fixer.replaceTextRange([node.range[0], end.range[1]], replacement),
        ],
      });
    }

    return {
      before() {
        return context.sourceCode.text.includes(".success") && !isGeneratedFile(context, context.sourceCode.text);
      },
      ConditionalExpression(node) {
        const choice = choiceOf(node.test, node.consequent, node.alternate);
        if (choice !== null) check(choice, node, node, statementStartingWith(node));
      },
      IfStatement(node) {
        const whenTrue = returnIn(node.consequent);
        const next = node.alternate ?? nextStatement(node);
        const whenFalse = node.alternate === null ? next?.type === "ReturnStatement" ? next : null : returnIn(next);
        if (whenTrue === null || whenFalse === null || next == null) return;
        const choice = choiceOf(node.test, whenTrue.argument, whenFalse.argument);
        if (choice === null || choice.fallback !== null && hasSideEffect(choice.fallback, context.sourceCode)) return;
        check(choice, node, next, node);
      },
    };
  },
});
