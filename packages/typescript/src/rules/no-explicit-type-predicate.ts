/**
 * @fileoverview no-explicit-type-predicate — narrow owned unions without handwritten type promises.
 *
 * Reporting needs no types. Fixing does: tsrs has to show that the annotation names exactly the
 * members that the check keeps.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isFunction, parentOf } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile } from "../utils/paths.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-explicit-type-predicate";

/** What a check keeps: the values of one typeof result, or everything but the listed nullish values. */
type Check =
  | { readonly kind: "typeof"; readonly result: "string" | "number" | "boolean" | "bigint" | "symbol" | "function" }
  | { readonly kind: "nullish"; readonly excluded: ReadonlySet<"null" | "undefined"> };

/** A predicate whose function only returns one check of a plain parameter. */
interface Guard {
  readonly callable: ESTree.Function | ESTree.ArrowFunctionExpression;
  readonly parameter: ESTree.BindingIdentifier;
  readonly target: ESTree.TSType;
  readonly check: Check;
}

function guardOf(source: SourceCode, node: ESTree.TSTypePredicate): Guard | null {
  const callable = parentOf(node)?.parent;
  const target = node.typeAnnotation?.typeAnnotation;
  const { parameterName } = node;
  if (target === undefined || parameterName.type !== "Identifier" || callable == null || !isFunction(callable)) return null;
  const parameter = callable.params.find((candidate) => isNamed(candidate, parameterName.name));
  let test: Node | null | undefined = callable.body;
  if (test?.type === "BlockStatement") {
    const [statement] = test.body;
    test = statement?.type === "ReturnStatement" ? statement.argument : null;
  }
  if (parameter?.type !== "Identifier" || test == null) return null;
  const check = typeofCheck(test, parameter.name) ?? nullishCheck(source, test, parameter.name);
  return check === null ? null : { callable, parameter, target, check };
}

function isNamed(node: Node, name: string): boolean {
  return node.type === "Identifier" && node.name === name;
}

function typeofCheck(test: Node, name: string): Check | null {
  if (test.type !== "BinaryExpression" || (test.operator !== "===" && test.operator !== "==")) return null;
  const isOperand = (node: Node) => node.type === "UnaryExpression" && node.operator === "typeof" && isNamed(node.argument, name);
  const literal = isOperand(test.left) ? test.right : isOperand(test.right) ? test.left : null;
  const result = literal?.type === "Literal" ? literal.value : null;
  switch (result) {
    case "string":
    case "number":
    case "boolean":
    case "bigint":
    case "symbol":
    case "function":
      return { kind: "typeof", result };
    default:
      return null;
  }
}

function nullishCheck(source: SourceCode, test: Node, name: string): Extract<Check, { kind: "nullish" }> | null {
  if (test.type === "LogicalExpression" && test.operator === "&&") {
    const left = nullishCheck(source, test.left, name);
    const right = nullishCheck(source, test.right, name);
    return left === null || right === null ? null : { kind: "nullish", excluded: new Set([...left.excluded, ...right.excluded]) };
  }
  if (test.type !== "BinaryExpression" || (test.operator !== "!==" && test.operator !== "!=")) return null;
  const value = isNamed(test.left, name) ? test.right : isNamed(test.right, name) ? test.left : null;
  const nullish = value?.type === "Literal" && value.raw === "null" ? "null"
    : value?.type === "Identifier" && value.name === "undefined" && !hasLocalValueBinding(source, value) ? "undefined" : null;
  return nullish === null ? null
    : { kind: "nullish", excluded: new Set(test.operator === "!=" ? ["null", "undefined"] : [nullish]) };
}

/** `(value: unknown): value is () => unknown` or `(...args: unknown[]) => unknown` with a typeof check: no schema, tag or inference gives this type. */
function isCallableCheck({ parameter, target, check }: Guard): boolean {
  return check.kind === "typeof" && check.result === "function" &&
    parameter.typeAnnotation?.typeAnnotation.type === "TSUnknownKeyword" &&
    target.type === "TSFunctionType" && target.typeParameters == null && hasUnconstrainedParams(target.params) &&
    target.returnType.typeAnnotation.type === "TSUnknownKeyword";
}

function hasUnconstrainedParams(params: readonly ESTree.ParamPattern[]): boolean {
  if (params.length === 0) return true;
  const [only] = params;
  if (only?.type !== "RestElement") return false;
  const annotation = only.typeAnnotation?.typeAnnotation;
  const list = annotation?.type === "TSTypeOperator" && annotation.operator === "readonly" ? annotation.typeAnnotation : annotation;
  return list?.type === "TSArrayType" &&
    (list.elementType.type === "TSUnknownKeyword" || list.elementType.type === "TSNeverKeyword");
}

function isCallback({ callable }: Guard): boolean {
  return parentOf(callable)?.type === "CallExpression";
}

/** A function of this module that is neither exported where it is declared nor overloaded. */
function isLocalFunction({ callable }: Guard): boolean {
  const parent = parentOf(callable);
  const statement = parent?.type === "VariableDeclarator" ? parentOf(parent) : callable;
  const owner = statement === null ? null : parentOf(statement);
  return (statement?.type === "VariableDeclaration" || statement?.type === "FunctionDeclaration") &&
    (owner?.type === "Program" || owner?.type === "BlockStatement") &&
    !owner.body.some((sibling) => (sibling.type as string) === "TSDeclareFunction" &&
      (sibling as ESTree.Function).id?.name === callable.id?.name);
}

/** Whether TypeScript infers `target` from the check: some members go, and the rest are exactly the target's. */
function infersTarget(native: NativeTypes, check: Check, parameter: Type | undefined, target: Type | undefined): boolean {
  if (parameter === undefined || target === undefined) return false;
  const flags = native.sync.TypeFlags;
  const members = unionMembers(parameter);
  const wanted = unionMembers(target);
  let keeps: (type: Type) => boolean;
  if (check.kind === "nullish") {
    const excluded = (check.excluded.has("null") ? flags.Null : 0) | (check.excluded.has("undefined") ? flags.Undefined : 0);
    keeps = (type) => (type.flags & excluded) === 0;
  } else {
    const results = {
      string: flags.StringLike, number: flags.NumberLike, boolean: flags.BooleanLike,
      bigint: flags.BigIntLike, symbol: flags.ESSymbolLike, function: 0,
    };
    const plain = flags.String | flags.Number | flags.BooleanLike | flags.BigInt | flags.ESSymbol;
    keeps = (type) => (type.flags & results[check.result]) !== 0;
    if ((parameter.flags & (flags.Any | flags.Unknown)) !== 0) {
      return wanted.every((type) => keeps(type) && (type.flags & plain) !== 0) &&
        (check.result !== "boolean" || wanted.length === 2);
    }
    if (members.some((type) => type.isIntersectionType())) return false;
  }
  // TypeScript narrows these by intersection, so what is left is another type than the one written.
  const open = flags.Any | flags.Unknown | flags.Void | flags.Instantiable;
  const isOpen = (type: Type): boolean => (type.flags & open) !== 0 || (type.isIntersectionType() && type.getTypes().some(isOpen));
  if (members.some(isOpen)) return false;
  const kept = new Set(members.filter(keeps).map((type) => type.id));
  return kept.size < members.length && kept.size === wanted.length && wanted.every((type) => kept.has(type.id));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Use compiler-checked narrowing instead of handwritten type predicates.",
      url: docsUrl(NAME),
    },
    fixable: "code",
    schema: [],
    messages: { noExplicitTypePredicate: "Replace this handwritten type predicate with a direct discriminator check or compiler-inferred narrowing. Parse unknown data with a schema and consume the validated result; preserve required external callable contracts." },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    // Guards that may get a fix wait for one batched type request in Program:exit.
    let pending: { readonly node: ESTree.TSTypePredicate; readonly guard: Guard }[] = [];

    return {
      before() {
        pending = [];
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        tsrs = tsrsServices(context);
        return undefined;
      },
      TSTypePredicate(node: ESTree.TSTypePredicate): void {
        if (node.typeAnnotation === null) return;
        const guard = guardOf(context.sourceCode, node);
        if (guard !== null && isCallableCheck(guard)) return;
        if (guard !== null && (isCallback(guard) || isLocalFunction(guard)) &&
          context.sourceCode.getCommentsInside(node.parent).length === 0) pending.push({ node, guard });
        else context.report({ node, messageId: "noExplicitTypePredicate" });
      },
      "Program:exit"(): void {
        if (pending.length === 0) return;
        const inferred = tsrs?.run((file) => {
          const native = nativeTypes(file);
          const types = file.typesOf(pending.flatMap(({ guard }) => [guard.parameter, guard.target])) as (Type | undefined)[];
          const needsAnnotations = file.program.getCompilerOptions()["isolatedDeclarations"] === true;
          return pending.map(({ guard }, i) => (isCallback(guard) || !needsAnnotations) &&
            infersTarget(native, guard.check, types[2 * i], types[2 * i + 1]));
        });
        pending.forEach(({ node }, i) => {
          context.report({
            node,
            messageId: "noExplicitTypePredicate",
            ...(inferred?.[i] === true && {
              fix: (fixer) => fixer.removeRange([context.sourceCode.getTokenBefore(node.parent)?.range[1] ?? node.parent.range[0], node.parent.range[1]]),
            }),
          });
        });
      },
    };
  },
});
