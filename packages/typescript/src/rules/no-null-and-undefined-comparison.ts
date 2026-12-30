/**
 * @fileoverview no-null-and-undefined-comparison — use `== null` or `!= null` instead of comparing a plain identifier to both `null` and `undefined`.
 */

import type { Comment, Fixer, Token } from "@oxlint/plugins";
import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-null-and-undefined-comparison";
const SUMMARY =
  "Use `== null` or `!= null` instead of comparing a plain identifier to both `null` and `undefined`.";

type LooseNullOperator = "==" | "!=";
type StrictNullOperator = "===" | "!==";
type LogicalChainOperator = "&&" | "||";

interface NullishComparison {
  readonly node: ESTree.BinaryExpression;
  readonly identifier: ESTree.IdentifierReference;
  readonly kind: "null" | "undefined";
  readonly undefinedNode: ESTree.IdentifierReference | null;
}

interface Candidate {
  readonly left: NullishComparison;
  readonly right: NullishComparison;
  readonly operator: LooseNullOperator;
  readonly fixSpan: FixSpan | null;
}

interface FixSpan {
  readonly start: number;
  readonly end: number;
  readonly firstToken: Token;
  readonly lastToken: Token;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      noNullAndUndefinedComparison:
        "Replace the strict `null` and `undefined` checks on `{{name}}` with `{{name}} {{operator}} null`.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    let comments: readonly Comment[] | null = null;

    function getComments(): readonly Comment[] {
      if (comments === null) comments = context.sourceCode.getAllComments();
      return comments;
    }

    function reportCandidate(candidate: Candidate): void {
      const sourceCode = context.sourceCode;
      const name = candidate.left.identifier.name;
      const fixSpan = candidate.fixSpan;
      const canFix = fixSpan !== null && hasLocalValueBinding(sourceCode, candidate.left.identifier);
      context.report({
        loc: { start: candidate.left.node.loc.start, end: candidate.right.node.loc.end },
        messageId: "noNullAndUndefinedComparison",
        data: { name, operator: candidate.operator },
        ...(canFix && {
          fix: (fixer: Fixer) =>
            fixer.replaceTextRange(
              [fixSpan.start, fixSpan.end],
              formatReplacement(name, candidate.operator, fixSpan, sourceCode.text),
            ),
        }),
      });
    }

    return {
      before() {
        candidates = [];
        comments = null;
        const sourceText = context.sourceCode.text;
        if (
          !sourceText.includes("null") ||
          !sourceText.includes("undefined") ||
          (!sourceText.includes("===") && !sourceText.includes("!=="))
        ) {
          return false;
        }
        return !isGeneratedFile({ filename: context.filename, cwd: context.cwd }, sourceText);
      },
      LogicalExpression(node) {
        if (node.operator !== "||" && node.operator !== "&&") return;
        const parent = parentOf(node);
        if (
          (parent?.type === "LogicalExpression" && parent.operator === node.operator) ||
          isInsideWithStatement(node)
        ) {
          return;
        }

        const sourceCode = context.sourceCode;
        const expectedCmp: StrictNullOperator = node.operator === "||" ? "===" : "!==";
        const replacementOp: LooseNullOperator = node.operator === "||" ? "==" : "!=";
        const terms = flattenSameOperator(node, node.operator);

        for (let i = 0; i < terms.length - 1; i += 1) {
          const leftTerm = terms[i];
          const rightTerm = terms[i + 1];
          if (leftTerm === undefined || rightTerm === undefined) continue;
          const left = parseNullishComparison(leftTerm, expectedCmp);
          const right = parseNullishComparison(rightTerm, expectedCmp);
          if (
            left === null ||
            right === null ||
            left.identifier.name !== right.identifier.name ||
            left.kind === right.kind
          ) {
            continue;
          }
          const undefinedNode = left.undefinedNode ?? right.undefinedNode;
          if (undefinedNode === null || hasLocalValueBinding(sourceCode, undefinedNode)) continue;

          const binding = findVariable(sourceCode.getScope(left.identifier), left.identifier.name);
          if (hasSyntacticDocumentAllBinding(binding)) continue;

          const fixSpan = buildFixSpan(left.node, right.node, node.operator, sourceCode, getComments());
          candidates.push({ left, right, operator: replacementOp, fixSpan });
          i += 1;
        }
      },
      "Program:exit"() {
        try {
          if (candidates.length === 0) return;
          const tsrs = tsrsServices(context);
          if (tsrs === null) {
            for (const candidate of candidates) reportCandidate(candidate);
            return;
          }
          const excluded = tsrs.run((file) => {
            const native = nativeTypes(file);
            const htmlAllCollection = resolveHtmlAllCollectionType(native);
            const types = native.file.typesOf(candidates.map((item) => item.left.identifier)) as (Type | undefined)[];
            return types.map(
              (type) => type !== undefined && typeMayBeHtmlAllCollection(native, type, htmlAllCollection),
            );
          });
          for (const [index, candidate] of candidates.entries()) {
            if (excluded?.[index] === true) continue;
            reportCandidate(candidate);
          }
        } finally {
          candidates = [];
          comments = null;
        }
      },
    };
  },
});

function isInsideWithStatement(node: Node): boolean {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "WithStatement") return true;
  }
  return false;
}

function flattenSameOperator(node: ESTree.LogicalExpression, operator: LogicalChainOperator): Node[] {
  const terms: Node[] = [];
  function collect(current: Node): void {
    if (current.type === "LogicalExpression" && current.operator === operator) {
      collect(current.left);
      collect(current.right);
      return;
    }
    terms.push(current);
  }
  collect(node);
  return terms;
}

function parseNullishComparison(
  node: Node,
  expectedOperator: StrictNullOperator,
): NullishComparison | null {
  if (node.type !== "BinaryExpression" || node.operator !== expectedOperator) return null;
  const fromLeft = matchNullishPair(node, node.left, node.right);
  if (fromLeft !== null) return fromLeft;
  return matchNullishPair(node, node.right, node.left);
}

function matchNullishPair(
  node: ESTree.BinaryExpression,
  candidate: ESTree.Expression | ESTree.PrivateIdentifier,
  other: ESTree.Expression | ESTree.PrivateIdentifier,
): NullishComparison | null {
  if (candidate.type !== "Identifier" || candidate.name === "undefined") return null;
  if (isNullLiteral(other)) {
    return { node, identifier: candidate, kind: "null", undefinedNode: null };
  }
  if (other.type === "Identifier" && other.name === "undefined") {
    return { node, identifier: candidate, kind: "undefined", undefinedNode: other };
  }
  return null;
}

function isNullLiteral(node: Node): boolean {
  return node.type === "Literal" && node.value === null && !("regex" in node) && !("bigint" in node);
}

function hasSyntacticDocumentAllBinding(binding: TsVariable | null): boolean {
  if (binding === null) return false;
  return (
    binding.defs.some(definitionIndicatesDocumentAll) ||
    binding.references.some((ref) => ref.isWrite() && isDocumentAllExpression(ref.writeExpr))
  );
}

function definitionIndicatesDocumentAll(def: TsVariable["defs"][number]): boolean {
  if (def.type === "Variable" && def.node.type === "VariableDeclarator") {
    const id = def.node.id as { typeAnnotation?: Node | null };
    if (
      isDocumentAllExpression(def.node.init) ||
      isDestructuredDocumentAll(def.name, def.node.init) ||
      mentionsHtmlAllCollection(id.typeAnnotation)
    ) {
      return true;
    }
  }
  const defName = def.name as { typeAnnotation?: Node | null };
  const parent = parentOf(def.name);
  return (
    mentionsHtmlAllCollection(defName.typeAnnotation) ||
    (parent?.type === "AssignmentPattern" && isDocumentAllExpression(parent.right))
  );
}

function isDestructuredDocumentAll(bindingName: Node, init: Node | null | undefined): boolean {
  if (!isDocumentExpression(init)) return false;
  let current = parentOf(bindingName);
  if (current?.type === "AssignmentPattern" && current.left === bindingName) {
    current = parentOf(current);
  }
  return current?.type === "Property" && getPropertyName(current) === "all" && parentOf(current)?.type === "ObjectPattern";
}

function isDocumentAllExpression(node: Node | null | undefined): boolean {
  if (node == null) return false;
  let current = unwrapExpression(node);
  if (current.type === "ChainExpression") current = unwrapExpression(current.expression);
  if (current.type === "ConditionalExpression") {
    return isDocumentAllExpression(current.consequent) || isDocumentAllExpression(current.alternate);
  }
  if (current.type === "LogicalExpression") {
    return isDocumentAllExpression(current.left) || isDocumentAllExpression(current.right);
  }
  return current.type === "MemberExpression" && getPropertyName(current) === "all" && isDocumentExpression(current.object);
}

function isDocumentExpression(node: Node | null | undefined): boolean {
  if (node == null) return false;
  let current = unwrapExpression(node);
  if (current.type === "ChainExpression") current = unwrapExpression(current.expression);
  if (current.type === "Identifier" && current.name === "document") return true;
  if (current.type === "MemberExpression" && getPropertyName(current) === "document") {
    const root = unwrapExpression(current.object);
    return root.type === "Identifier" && (root.name === "window" || root.name === "globalThis" || root.name === "self");
  }
  return false;
}

function mentionsHtmlAllCollection(typeNode: Node | null | undefined): boolean {
  if (typeNode == null) return false;
  switch (typeNode.type) {
    case "TSTypeAnnotation":
      return mentionsHtmlAllCollection(typeNode.typeAnnotation);
    case "TSTypeReference":
      return (
        typeNameMentionsHtmlAllCollection(typeNode.typeName) ||
        (typeNode.typeArguments?.params.some((param) => mentionsHtmlAllCollection(param)) ?? false)
      );
    case "TSTypeQuery":
      return typeQueryMentionsDocumentAll(typeNode.exprName);
    case "TSUnionType":
    case "TSIntersectionType":
      return typeNode.types.some((member) => mentionsHtmlAllCollection(member));
    case "TSParenthesizedType":
      return mentionsHtmlAllCollection(typeNode.typeAnnotation);
    default:
      return false;
  }
}

function typeNameMentionsHtmlAllCollection(name: ESTree.TSTypeName): boolean {
  switch (name.type) {
    case "Identifier":
      return name.name === "HTMLAllCollection";
    case "TSQualifiedName":
      return name.right.name === "HTMLAllCollection";
    case "ThisExpression":
      return false;
  }
}

function typeQueryMentionsDocumentAll(exprName: ESTree.TSTypeQuery["exprName"]): boolean {
  if (exprName.type !== "TSQualifiedName" || exprName.right.name !== "all") return false;
  if (exprName.left.type === "Identifier" && exprName.left.name === "document") return true;
  return (
    exprName.left.type === "TSQualifiedName" &&
    exprName.left.right.name === "document" &&
    exprName.left.left.type === "Identifier" &&
    (exprName.left.left.name === "window" ||
      exprName.left.left.name === "globalThis" ||
      exprName.left.left.name === "self")
  );
}

function buildFixSpan(
  leftNode: ESTree.BinaryExpression,
  rightNode: ESTree.BinaryExpression,
  logicalOperator: LogicalChainOperator,
  sourceCode: SourceCode,
  comments: readonly Comment[],
): FixSpan | null {
  const leftSpan = expandOwnParens(leftNode, sourceCode);
  const rightSpan = expandOwnParens(rightNode, sourceCode);
  if (leftSpan === null || rightSpan === null) return null;
  const between = sourceCode.getTokensBetween(leftSpan.lastToken, rightSpan.firstToken, { includeComments: false });
  if (between.length !== 1 || between[0]?.value !== logicalOperator) return null;

  const start = leftSpan.start;
  const end = rightSpan.end;
  if (comments.some((comment) => comment.range[0] < end && comment.range[1] > start)) return null;

  const allTokens = [
    leftSpan.firstToken,
    ...sourceCode.getTokensBetween(leftSpan.firstToken, rightSpan.lastToken, { includeComments: false }),
    rightSpan.lastToken,
  ];
  let depth = 0;
  for (const token of allTokens) {
    if (token.value === "(") depth += 1;
    else if (token.value === ")") {
      depth -= 1;
      if (depth < 0) return null;
    }
  }
  return depth === 0
    ? { start, end, firstToken: leftSpan.firstToken, lastToken: rightSpan.lastToken }
    : null;
}

function expandOwnParens(node: Node, sourceCode: SourceCode): FixSpan | null {
  const initialFirst = sourceCode.getFirstToken(node);
  const initialLast = sourceCode.getLastToken(node);
  if (initialFirst === null || initialLast === null) return null;
  let firstToken: Token = initialFirst;
  let lastToken: Token = initialLast;

  // Balance any parentheses belonging to parenthesized operands inside the binary expression.
  const innerTokens = sourceCode.getTokensBetween(firstToken, lastToken, { includeComments: false });
  let depth = 0;
  let minDepth = 0;
  for (const token of [firstToken, ...innerTokens, lastToken]) {
    if (token.value === "(") depth += 1;
    else if (token.value === ")") {
      depth -= 1;
      if (depth < minDepth) minDepth = depth;
    }
  }
  for (let i = 0; i < -minDepth; i += 1) {
    const before: Token | null = sourceCode.getTokenBefore(firstToken);
    if (before?.value !== "(") return null;
    firstToken = before;
    depth += 1;
  }
  for (let i = 0; i < depth; i += 1) {
    const after: Token | null = sourceCode.getTokenAfter(lastToken);
    if (after?.value !== ")") return null;
    lastToken = after;
  }

  while (true) {
    const before: Token | null = sourceCode.getTokenBefore(firstToken);
    const after: Token | null = sourceCode.getTokenAfter(lastToken);
    if (before?.value === "(" && after?.value === ")") {
      firstToken = before;
      lastToken = after;
    } else {
      break;
    }
  }
  return { start: firstToken.range[0], end: lastToken.range[1], firstToken, lastToken };
}

function resolveHtmlAllCollectionType(native: NativeTypes): Type | null {
  const symbol = native.checker.resolveName("HTMLAllCollection", native.sync.SymbolFlags.Type, undefined, false);
  if (symbol === undefined || !isDefaultLibraryHtmlAllCollection(native, symbol)) return null;
  return native.checker.getDeclaredTypeOfSymbol(symbol);
}

function typeMayBeHtmlAllCollection(
  native: NativeTypes,
  type: Type,
  htmlAllCollection: Type | null,
  visiting: Set<Type> = new Set(),
): boolean {
  if (visiting.has(type)) return false;
  visiting.add(type);
  try {
    const flags = native.sync.TypeFlags;
    const deferredFlags = flags.TypeParameter | flags.Conditional | flags.IndexedAccess | flags.Substitution;
    for (const member of unionMembers(type)) {
      if (member.isIntersectionType()) {
        if (member.getTypes().some((part) => typeMayBeHtmlAllCollection(native, part, htmlAllCollection, visiting))) {
          return true;
        }
        continue;
      }
      if ((member.flags & deferredFlags) !== 0) {
        const constraint = native.checker.getBaseConstraintOfType(member);
        if (constraint !== undefined && typeMayBeHtmlAllCollection(native, constraint, htmlAllCollection, visiting)) {
          return true;
        }
        continue;
      }
      if (
        isDefaultLibraryHtmlAllCollection(native, member.getSymbol()) ||
        (htmlAllCollection !== null &&
          (member.flags & flags.Object) !== 0 &&
          ((hasHtmlAllCollectionMember(member) && native.checker.isTypeAssignableTo(htmlAllCollection, member)) ||
            native.checker.isTypeAssignableTo(member, htmlAllCollection)))
      ) {
        return true;
      }
    }
    return false;
  } finally {
    visiting.delete(type);
  }
}

function hasHtmlAllCollectionMember(type: Type): boolean {
  return (
    type.getProperty("length") !== undefined ||
    type.getProperty("item") !== undefined ||
    type.getProperty("namedItem") !== undefined
  );
}

function isDefaultLibraryHtmlAllCollection(native: NativeTypes, symbol: ReturnType<Type["getSymbol"]>): boolean {
  if (symbol?.name !== "HTMLAllCollection") return false;
  if (native.file.isDefaultLibrarySymbol(symbol)) return true;
  return symbol.declarations.some(
    (declaration) => native.program.getSourceFileMetadataByPath(declaration.path)?.isDefaultLibrary === true,
  );
}

function formatReplacement(
  name: string,
  operator: LooseNullOperator,
  span: FixSpan,
  sourceText: string,
): string {
  const lead = span.start > 0 && /[\w$]/.test(sourceText[span.start - 1] ?? "") ? " " : "";
  const trail = span.end < sourceText.length && /[\w$]/.test(sourceText[span.end] ?? "") ? " " : "";
  return `${lead}${name} ${operator} null${trail}`;
}
