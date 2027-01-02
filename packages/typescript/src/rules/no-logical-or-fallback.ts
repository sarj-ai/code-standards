/**
 * @fileoverview no-logical-or-fallback — distinguish missing values from empty strings and zero.
 *
 * Port of the 18.x `no-logical-or-fallback` rule. Typed: it needs type
 * information and `strictNullChecks`; without either it skips the file, as the
 * original returns no visitors without a program.
 *
 * Types come from tsrs (`tsrsServices`). The walk collects `||` and `||=`
 * candidates; `Program:exit` resolves them all at once, so tsrs answers a file
 * in a few batched requests. Each left-hand type is reduced to a `Member` view,
 * which one decision function reads; the two `ts-api-utils` checks are inlined.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import type { TsrsFile, TsrsServices, TsrsSymbol, TsrsType, TsrsTypeFlags } from "../utils/tsrs-services.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-logical-or-fallback";
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["globalThis", "window", "self"]);

// View of a type: string/number/bigint/boolean-like, type parameter, and which of the three fallback types it is.
const PRIMITIVE = 1;
const TYPE_PARAMETER = 2;
const STRING = 4;
const NUMBER = 8;
const BIGINT = 16;
const FALLBACK = STRING | NUMBER | BIGINT;

const DIFFERENCE: ReadonlySet<string> = new Set(["-", "%"]);
const ARITHMETIC: ReadonlySet<string> = new Set(["+", "-", "*", "/", "%", "**"]);
const DIVISION: ReadonlySet<string> = new Set(["/", "%", "/=", "%="]);
const COMPARATOR = /^(?:compare|cmp)/u;

interface Member {
  readonly bits: number;
  /** Truthiness of a string, number, boolean or bigint literal; undefined otherwise. */
  readonly truth: boolean | undefined;
  /** Members of an intersection. */
  readonly parts: readonly Member[] | undefined;
}

function primitivePart(member: Member): Member | undefined {
  if ((member.bits & PRIMITIVE) !== 0) return member;
  if (member.parts === undefined || member.parts.some((part) => (part.bits & TYPE_PARAMETER) !== 0)) return undefined;
  return member.parts.find((part) => (part.bits & PRIMITIVE) !== 0);
}

/** The original's check on the left-hand type, given its union members (or the type itself). */
function fallbackType(members: readonly Member[]): boolean {
  const parts = members.map(primitivePart);
  if (parts.some((part) => part === undefined) || !parts.some((part) => part !== undefined && (part.bits & FALLBACK) !== 0 && part.truth !== true)) return false;
  const truthiness = parts.map((part) => part?.truth);
  return !(truthiness.every((value) => value === true) || truthiness.every((value) => value === false));
}

/** A call callee that may be the native `Boolean`: the identifier, or the global receiver of `<receiver>.Boolean`. */
interface BooleanCallee {
  readonly identifier: ESTree.IdentifierReference | null;
  readonly receiver: ESTree.IdentifierReference | null;
}

interface Candidate {
  readonly node: ESTree.LogicalExpression | ESTree.AssignmentExpression;
  /** Set when the expression is the first argument of a call that may be the native `Boolean`. */
  readonly callee: BooleanCallee | null;
  /** Left-hand types whose falsy value this `||` replaces on purpose, as in `text || ""` or `(high - low) || 1`. */
  readonly exempt: number;
}

/** A difference, remainder or comparison, where 0 means "the same", or with a fallback of 1 any other calculated divisor. */
function isCalculated(node: Node, isDivisor: boolean): boolean {
  const value = unwrapExpression(node);
  if (value.type === "BinaryExpression") return (isDivisor ? ARITHMETIC : DIFFERENCE).has(value.operator);
  if (value.type === "LogicalExpression") return isCalculated(value.left, isDivisor) && isCalculated(value.right, isDivisor);
  if (value.type !== "CallExpression") return false;
  const { callee } = value;
  const name = (callee.type === "Identifier" ? callee.name : getPropertyName(callee)) ?? "";
  return name === "localeCompare" || (value.arguments.length >= 2 && COMPARATOR.test(name)) ||
    (isDivisor && callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Math");
}

function isOne(node: Node): boolean {
  const value = unwrapExpression(node);
  return value.type === "Literal" && (value.value === 1 || value.value === 1n);
}

function divides(node: Node): boolean {
  const value = outerExpression(node);
  const parent = parentOf(value);
  return (parent?.type === "BinaryExpression" || parent?.type === "AssignmentExpression") &&
    DIVISION.has(parent.operator) && parent.right === value;
}

/** The result of an inline `sort` callback or a named binary `compare*`/`cmp*` comparator, where 0 means "equal, use the next key". */
function isSortResult(node: Node): boolean {
  let current = outerExpression(node);
  let parent = parentOf(current);
  while (parent?.type === "LogicalExpression" && parent.operator === "||") {
    current = outerExpression(parent);
    parent = parentOf(current);
  }
  if (parent?.type === "ReturnStatement") {
    while (parent !== null && !isFunction(parent)) parent = parentOf(parent);
  }
  if (parent === null || !isFunction(parent)) return false;
  const call = parentOf(parent);
  const name = call?.type === "CallExpression" && call.arguments[0] === parent ? getPropertyName(call.callee) : null;
  if (name === "sort" || name === "toSorted") return true;
  return isNamedComparator(parent);
}

function isNamedComparator(fn: ESTree.Function | ESTree.ArrowFunctionExpression): boolean {
  if (fn.async || fn.generator || fn.params.length !== 2 || fn.params.some((param) => param.type === "RestElement")) {
    return false;
  }
  const name = fn.type !== "ArrowFunctionExpression" && fn.id !== null
    ? fn.id.name
    : (() => {
        const decl = parentOf(fn);
        return decl?.type === "VariableDeclarator" && decl.init === fn && decl.id.type === "Identifier" ? decl.id.name : null;
      })();
  return name !== null && COMPARATOR.test(name);
}

/** `LABELS[key]` or `items[0]` can be missing although its type says otherwise, so `??` is the fix; static quoted properties like `row["role_id"]` behave like dot access. */
function isLookup(node: Node): boolean {
  const value = unwrapExpression(node);
  return value.type === "LogicalExpression"
    ? isLookup(value.right)
    : value.type === "MemberExpression" && value.computed && staticString(value.property) === null;
}

/** The type whose only falsy value is this literal. */
function repeatedFalsyType(node: Node): number {
  const value = unwrapExpression(node);
  if (staticString(value) === "") return STRING;
  if (value.type !== "Literal") return 0;
  return value.value === 0 ? NUMBER : value.value === 0n ? BIGINT : 0;
}

function bitsOf(flags: number, table: ReturnType<typeof tsrsTable>): number {
  return ((flags & table.primitive) !== 0 ? PRIMITIVE : 0) | ((flags & table.typeParameter) !== 0 ? TYPE_PARAMETER : 0) |
    ((flags & table.string) !== 0 ? STRING : 0) | ((flags & table.number) !== 0 ? NUMBER : 0) |
    ((flags & table.bigint) !== 0 ? BIGINT : 0);
}

/** Left-hand union members (or the type itself) for every node, in at most three batched tsrs requests. */
function tsrsMembers(file: TsrsFile, nodes: readonly Node[]): (readonly Member[] | undefined)[] {
  const table = tsrsTable(file.flags);
  const types = file.typesOf(nodes);
  const unions = [...new Set(types.flatMap((type) => type?.isUnionType() === true ? [type] : []))];
  const unionMembers = file.batch(unions.map((union) => union.getTypes.gen()));
  const membersOf = new Map(unions.map((union, i) => [union, unionMembers[i] ?? []]));
  const views = types.map((type) => type === undefined ? undefined : membersOf.get(type) ?? [type]);
  // primitivePart reads an intersection's members only when the intersection itself is not primitive.
  const intersections = [...new Set(views.flat().flatMap((type) =>
    type !== undefined && (type.flags & table.primitive) === 0 && type.isIntersectionType() ? [type] : []))];
  const intersectionParts = file.batch(intersections.map((intersection) => intersection.getTypes.gen()));
  const partsOf = new Map(intersections.map((intersection, i) => [intersection, intersectionParts[i] ?? []]));
  const leaf = (type: TsrsType): Member => ({ bits: bitsOf(type.flags, table), truth: truth(type), parts: undefined });

  function truth(type: TsrsType): boolean | undefined {
    if (type.isStringLiteralType() || type.isNumberLiteralType()) return Boolean(type.value);
    // TypeScript names boolean literals by intrinsicName; tsrs leaves it unset and gives the value.
    if ((type.flags & table.booleanLiteral) !== 0) return type.value === true;
    if ((type.flags & table.bigIntLiteral) !== 0) return BigInt(type.value) !== 0n;
    return undefined;
  }
  return views.map((view) => view?.map((type) => ({ ...leaf(type), parts: partsOf.get(type)?.map(leaf) })));
}

// tsrs numbers flags as TypeScript 7 does.
function tsrsTable(flags: TsrsTypeFlags) {
  return {
    primitive: flags.StringLike | flags.NumberLike | flags.BigIntLike | flags.BooleanLike,
    typeParameter: flags.TypeParameter,
    string: flags.StringLike,
    number: flags.NumberLike,
    bigint: flags.BigIntLike,
    booleanLiteral: flags.BooleanLiteral,
    bigIntLiteral: flags.BigIntLiteral,
  };
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Use nullish defaults or explicit falsy-value checks instead of logical OR fallbacks.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      logicalOrFallback:
        "Use ?? for a missing-value default. If an empty string, zero or false should trigger this fallback, test that condition explicitly; replacing || blindly changes behavior.",
      logicalOrAssignmentFallback:
        "Use ??= for a missing-value assignment. If an empty string, zero, NaN or false should trigger the assignment, test that condition explicitly.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    /** True or false when the context alone decides; a callee when the native `Boolean` check decides. */
    function booleanContext(node: Node): boolean | BooleanCallee {
      let current = outerExpression(node);
      for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
        switch (parent.type) {
          case "LogicalExpression":
            if (parent.operator === "&&" && parent.left === current) return true;
            current = outerExpression(parent);
            continue;
          case "IfStatement":
          case "WhileStatement":
          case "DoWhileStatement":
          case "ForStatement":
          case "ConditionalExpression":
            return parent.test === current;
          case "UnaryExpression":
            return parent.operator === "!";
          case "CallExpression":
            return parent.arguments[0] === current && (booleanCallee(parent.callee) ?? false);
          default:
            return false;
        }
      }
      return false;
    }

    /** The untyped half of the original's `nativeBoolean`; the symbol check waits for `Program:exit`. */
    function booleanCallee(node: Node): BooleanCallee | null {
      const callee = unwrapExpression(node);
      if (callee.type === "Identifier" && callee.name === "Boolean" && !shadowed(callee)) {
        return { identifier: callee as ESTree.IdentifierReference, receiver: null };
      }
      if (callee.type === "MemberExpression" && getPropertyName(callee) === "Boolean") {
        const receiver = unwrapExpression(callee.object);
        if (receiver.type !== "Identifier" || !GLOBAL_RECEIVERS.has(receiver.name) || shadowed(receiver)) return null;
        return { identifier: null, receiver: receiver as ESTree.IdentifierReference };
      }
      return null;
    }

    function shadowed(node: Node & { readonly name: string }): boolean {
      return (findVariable(context.sourceCode.getScope(node), node.name)?.defs.length ?? 0) !== 0;
    }

    /** Whether the value divides here, or initializes an unexported `const` that does nothing else. */
    function onlyDivides(node: Node): boolean {
      if (divides(node)) return true;
      const declarator = parentOf(outerExpression(node));
      if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "Identifier") return false;
      const declaration = parentOf(declarator);
      if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const" ||
        parentOf(declaration)?.type === "ExportNamedDeclaration") return false;
      const variable = findVariable(context.sourceCode.getScope(declarator), declarator.id.name);
      const uses = variable?.references.filter((reference) => reference.init !== true) ?? [];
      return uses.length > 0 && uses.every((reference) => divides(reference.identifier));
    }

    function isMissingValue(node: Node): boolean {
      const value = unwrapExpression(node);
      return (value.type === "Literal" && value.raw === "null") ||
        (value.type === "Identifier" && value.name === "undefined" && !shadowed(value));
    }

    /** Whether each candidate reports. */
    function resolve(file: TsrsFile): boolean[] {
      const members = tsrsMembers(file, candidates.map((candidate) => candidate.node.left));
      const typed = members.map((view, i) => view !== undefined && fallbackType(view) &&
        !view.every((member) => ((primitivePart(member)?.bits ?? 0) & candidates[i]!.exempt) !== 0));
      // Only candidates the type check keeps need the native Boolean check.
      const pending = candidates.flatMap((candidate, i) => typed[i] === true && candidate.callee !== null ? [i] : []);
      const identifiers = pending.flatMap((i) => candidates[i]!.callee!.identifier ?? []);
      const receivers = pending.flatMap((i) => candidates[i]!.callee!.receiver ?? []);
      const identifierSymbols = file.symbolsOf(identifiers);
      const receiverTypes = file.typesOf(receivers);
      const present = receiverTypes.filter((type) => type !== undefined);
      const properties = file.batch(present.map((type) => type.getProperty.gen("Boolean")));
      const symbolOf = new Map<Node, TsrsSymbol | undefined>();
      identifiers.forEach((node, i) => symbolOf.set(node, identifierSymbols[i]));
      let next = 0;
      receivers.forEach((node, i) => symbolOf.set(node, receiverTypes[i] === undefined ? undefined : properties[next++]));
      for (const i of pending) {
        const callee = candidates[i]!.callee!;
        if (file.isDefaultLibrarySymbol(symbolOf.get((callee.identifier ?? callee.receiver)!))) typed[i] = false;
      }
      return typed;
    }

    return {
      before() {
        tsrs = null;
        candidates = [];
        const text = context.sourceCode.text;
        if (!text.includes("||") || isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        tsrs = tsrsServices(context)?.forReferencedProject() ?? null;
        return tsrs !== null;
      },
      LogicalExpression(node) {
        if (node.operator !== "||") return;
        const owner = booleanContext(node);
        if (owner === true) return;
        const replaced = isMissingValue(node.right) ? STRING : repeatedFalsyType(node.right);
        const orOne = isOne(node.right);
        const exempt = (isLookup(node.left) ? 0 : replaced) |
          (isCalculated(node.left, orOne) || isSortResult(node) || (orOne && onlyDivides(node)) ? NUMBER | BIGINT : 0);
        candidates.push({ node, callee: owner === false ? null : owner, exempt });
      },
      AssignmentExpression(node) {
        // Even in a boolean context the assignment may overwrite a meaningful value.
        if (node.operator === "||=") candidates.push({ node, callee: null, exempt: 0 });
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const options = tsrs.compilerOptions;
        if (!(options.strictNullChecks ?? options.strict ?? false)) return;
        const found = tsrs.run(resolve);
        if (found === null) return;
        candidates.forEach((candidate, i) => {
          if (found[i] === true) context.report({
            node: candidate.node,
            messageId: candidate.node.type === "AssignmentExpression" ? "logicalOrAssignmentFallback" : "logicalOrFallback",
          });
        });
      },
    };
  },
});
