/**
 * @fileoverview prefer-safe-parse-data — read `data` of a Zod `safeParse` result instead of choosing it by `success`.
 *
 * A failed result has no `data`, so `parsed.success ? parsed.data : undefined` is `parsed.data`. Another fallback
 * goes after `??`, which is the same only when a parsed value cannot itself be null or undefined.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer, type StableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticValue } from "../utils/static-string.js";
import { zodOutput } from "./_zod-output.js";
import { ZOD_STANDALONE_PARSE_FUNCTIONS, zodFactory } from "./_zod-schema.js";

const NAME = "prefer-safe-parse-data";
const ASYNC_METHODS: ReadonlySet<string> = new Set(["safeParseAsync", "spa"]);
const LOOSER_THAN_NULLISH: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression", "AssignmentExpression", "ConditionalExpression", "SequenceExpression", "YieldExpression",
]);

/** The value a branch gives: `null` stands for a bare `return;`. */
type Value = ESTree.Expression | null;

interface Choice {
  readonly result: Identifier;
  readonly fallback: Value;
}

function bindsLooser(node: Node): boolean {
  return LOOSER_THAN_NULLISH.has(node.type) || node.type === "LogicalExpression" && node.operator !== "??";
}

function choiceOf(test: Node, whenTrue: Value, whenFalse: Value): Choice | null {
  const negated = test.type === "UnaryExpression" && test.operator === "!";
  const result = resultOf(negated ? test.argument : test, "success");
  const [data, fallback] = negated ? [whenFalse, whenTrue] : [whenTrue, whenFalse];
  if (result === null || data === null || resultOf(data, "data")?.name !== result.name) return null;
  return { result, fallback };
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
function parsedSchema(value: ESTree.Expression, source: SourceCode): Node | null {
  const call = value.type === "AwaitExpression" ? value.argument : value;
  if (call.type !== "CallExpression" || call.callee.type !== "MemberExpression" && call.callee.type !== "Identifier") return null;
  const factory = zodFactory(call.callee, source);
  const standalone = factory !== null && ZOD_STANDALONE_PARSE_FUNCTIONS.has(factory);
  const method = standalone ? factory : getPropertyName(call.callee);
  if (value.type === "AwaitExpression" ? !ASYNC_METHODS.has(method ?? "") : method !== "safeParse") return null;
  if (standalone) return call.arguments[0] ?? null;
  return call.callee.type === "MemberExpression" ? call.callee.object : null;
}

function isUndefined(value: Value): boolean {
  return value === null || value.type === "Identifier" && value.name === "undefined" || value.type === "UnaryExpression" && value.operator === "void" && value.argument.type === "Literal";
}

type Verdict = "readData" | "useFallback" | "checkFallback" | "checkNull";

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

/** TypeScript types `{ mode: "idle" }` after `??` by the parsed value, so later writes to it can stop compiling. */
function hasMembers(fallback: Value): boolean {
  const value = fallback === null ? null : unwrapExpression(fallback);
  return value?.type === "ObjectExpression" && value.properties.length > 0 || value?.type === "ArrayExpression" && value.elements.length > 0;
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
    },
  },
  createOnce(context) {
    function check(choice: Choice, node: Node, end: Node, start: Node | null): void {
      const source = context.sourceCode;
      const { result, fallback } = choice;
      const parsed = stableConstInitializer(source, result);
      if (parsed === null || parentOf(parentOf(parsed.declaration) ?? node)?.type === "ExportNamedDeclaration" ||
        parsed.variable.references.filter((reference) => !reference.isWrite()).length !== 2) return;
      const schema = parsedSchema(parsed.value, source);
      const verdict = schema === null ? null : verdictOf(schema, fallback, source);
      if (verdict === null) return;

      const comments = source.getAllComments();
      const losesComment = (first: Node, last: Node): boolean => comments.some(({ range }) =>
        range[0] >= first.range[0] && range[1] <= last.range[1] &&
        ![parsed.value, fallback].some((kept) => kept !== null && range[0] >= kept.range[0] && range[1] <= kept.range[1]));
      const value = (read: string): string => {
        if (fallback === null || isUndefined(fallback)) return `${read}.data`;
        const text = source.getText(fallback);
        return `${read}.data ?? ${bindsLooser(fallback) ? `(${text})` : text}`;
      };
      const statement = removableStatement(parsed);
      const inline = statement !== null && start !== null && nextStatement(statement) === start && !losesComment(statement, end);
      const read = inline ? source.getText(parsed.value) : result.name;
      const replacement = node.type === "IfStatement" ? `return ${value(read)};` : value(read);

      const fixable = verdict !== "checkFallback" && verdict !== "checkNull" && parsed.value.type !== "AwaitExpression" &&
        !hasMembers(fallback) && !losesComment(node, end);

      context.report({
        node,
        messageId: verdict,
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
