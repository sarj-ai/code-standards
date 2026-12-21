/**
 * @fileoverview no-react-fc — disallow legacy React.FC and React.FunctionComponent annotations.
 */

import type { Fixer, FixFn } from "@oxlint/plugins";

import {
  defineRule,
  tsVariable,
  type ESTree,
  type Node,
  type SourceCode,
  type TsVariable,
} from "../types.js";
import { forEachOwnAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile } from "../utils/paths.js";
import { runtimeExports } from "../utils/runtime-exports.js";
import { findTypeBinding, typeBinding } from "../utils/type-binding.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";

const NAME = "no-react-fc";
const FC_NAMES: ReadonlySet<string> = new Set([
  "FC",
  "FunctionComponent",
  "VFC",
  "VoidFunctionComponent",
  "SFC",
  "StatelessComponent",
]);
const REACT_MODULE = "react";
const GLOBAL_REACT = "React";
const RECORD_TYPE = "Record";
const LINE_TERMINATORS: ReadonlySet<string> = new Set(["\n", "\r", "\u2028", "\u2029"]);
const DIRECTIVE_COMMENT_RE =
  /(?:(?:eslint|oxlint)-disable-next-line|@ts-(?:expect-error|ignore)|prettier-ignore|biome-ignore|istanbul ignore next|[cv]8 ignore next)\b/iu;

interface CollectedImports {
  readonly fcAliases: Map<string, ESTree.ImportSpecifier>;
  readonly reactNamespaces: Set<string>;
  shadowedReact: boolean;
}

interface TextSpan {
  readonly start: number;
  readonly end: number;
}

type ImportRemovalPlan =
  | { readonly status: "keep" }
  | { readonly status: "bail" }
  | { readonly status: "remove"; readonly span: TextSpan };

type ParameterEdit =
  | { readonly kind: "none" }
  | { readonly kind: "insertAfter"; readonly param: ESTree.BindingIdentifier | ESTree.ObjectPattern; readonly propsText: string }
  | { readonly kind: "wrapArrowParam"; readonly param: ESTree.BindingIdentifier; readonly propsText: string };

interface FixPlan {
  readonly annotationRemoval: TextSpan;
  readonly parameterEdit: ParameterEdit;
  readonly importRemoval: TextSpan | null;
}

function collectImports(program: ESTree.Program): CollectedImports {
  const result: CollectedImports = {
    fcAliases: new Map(),
    reactNamespaces: new Set(),
    shadowedReact: false,
  };

  for (const statement of program.body) {
    if (statement.type === "ImportDeclaration") {
      recordImportStatement(statement, result);
    } else if (declaresGlobalReact(statement)) {
      result.shadowedReact = true;
    }
  }

  return result;
}

function recordImportStatement(statement: ESTree.ImportDeclaration, result: CollectedImports): void {
  const fromReact = statement.source.value === REACT_MODULE;
  for (const specifier of statement.specifiers) {
    if (!fromReact) {
      if (specifier.local.name === GLOBAL_REACT) result.shadowedReact = true;
      continue;
    }
    if (specifier.type === "ImportDefaultSpecifier" || specifier.type === "ImportNamespaceSpecifier") {
      result.reactNamespaces.add(specifier.local.name);
    } else if (FC_NAMES.has(importSpecifierName(specifier))) {
      result.fcAliases.set(specifier.local.name, specifier);
    }
  }
}

function declaresGlobalReact(statement: ESTree.Statement): boolean {
  switch (statement.type) {
    case "TSTypeAliasDeclaration":
    case "TSInterfaceDeclaration":
    case "TSModuleDeclaration":
    case "ClassDeclaration":
    case "FunctionDeclaration":
      return statement.id?.type === "Identifier" && statement.id.name === GLOBAL_REACT;
    default:
      return false;
  }
}

function collectExportedLocalNames(program: ESTree.Program): ReadonlySet<string> {
  const names = new Set<string>();
  for (const entry of runtimeExports(program).exports) {
    names.add(entry.name);
  }
  for (const statement of program.body) {
    if (statement.type === "ExportDefaultDeclaration" && statement.declaration.type === "Identifier") {
      names.add(statement.declaration.name);
    } else if (statement.type === "TSExportAssignment" && statement.expression.type === "Identifier") {
      names.add(statement.expression.name);
    } else if (statement.type === "ExportNamedDeclaration" && statement.source === null) {
      for (const specifier of statement.specifiers) {
        if (specifier.local.type === "Identifier") names.add(specifier.local.name);
      }
    }
  }
  return names;
}

function buildSafeFix(
  node: ESTree.TSTypeReference,
  sourceCode: Readonly<SourceCode>,
  exportedLocals: ReadonlySet<string>,
): FixFn | null {
  const plan = planSafeFix(node, sourceCode, exportedLocals);
  if (plan === null) return null;
  return (fixer: Fixer) => {
    const edits = [fixer.removeRange([plan.annotationRemoval.start, plan.annotationRemoval.end])];
    if (plan.importRemoval !== null) {
      edits.push(fixer.removeRange([plan.importRemoval.start, plan.importRemoval.end]));
    }
    if (plan.parameterEdit.kind === "insertAfter") {
      edits.push(fixer.insertTextAfter(plan.parameterEdit.param, `: ${plan.parameterEdit.propsText}`));
    } else if (plan.parameterEdit.kind === "wrapArrowParam") {
      edits.push(
        fixer.replaceText(
          plan.parameterEdit.param,
          `(${sourceCode.getText(plan.parameterEdit.param)}: ${plan.parameterEdit.propsText})`,
        ),
      );
    }
    return edits;
  };
}

function planSafeFix(
  node: ESTree.TSTypeReference,
  sourceCode: Readonly<SourceCode>,
  exportedLocals: ReadonlySet<string>,
): FixPlan | null {
  if (hasIdentifierNamed(sourceCode, "eval") || hasWithStatement(sourceCode)) return null;

  const target = extractFixTarget(node, sourceCode, exportedLocals);
  if (target === null) return null;

  const parameterEdit = planParameterEdit(node, target.init, sourceCode);
  if (parameterEdit === null || !hasSafeComponentReferences(target.declarator, target.id, sourceCode)) return null;

  const importPlan = planImportRemoval(node, sourceCode);
  if (importPlan.status === "bail") return null;

  return {
    annotationRemoval: annotationRemovalSpan(target.typeAnnotation, sourceCode),
    parameterEdit,
    importRemoval: importPlan.status === "remove" ? importPlan.span : null,
  };
}

interface FixTarget {
  readonly typeAnnotation: ESTree.TSTypeAnnotation;
  readonly id: ESTree.BindingIdentifier;
  readonly declarator: ESTree.VariableDeclarator;
  readonly init: ESTree.ArrowFunctionExpression | ESTree.Function;
}

function extractFixTarget(
  node: ESTree.TSTypeReference,
  sourceCode: Readonly<SourceCode>,
  exportedLocals: ReadonlySet<string>,
): FixTarget | null {
  const typeAnnotation = parentOf(node);
  if (typeAnnotation?.type !== "TSTypeAnnotation" || typeAnnotation.typeAnnotation !== node) return null;

  const id = parentOf(typeAnnotation);
  if (id?.type !== "Identifier" || id.typeAnnotation !== typeAnnotation || id.optional) return null;

  const declarator = parentOf(id);
  if (declarator?.type !== "VariableDeclarator" || declarator.id !== id || declarator.init === null) return null;

  const declaration = parentOf(declarator);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const" || declaration.declare) return null;

  const container = parentOf(declaration);
  if (
    container === null ||
    container.type === "ExportNamedDeclaration" ||
    container.type === "ExportDefaultDeclaration" ||
    (container.type === "Program" && exportedLocals.has(id.name))
  ) {
    return null;
  }

  const init = declarator.init;
  if (
    (init.type !== "ArrowFunctionExpression" && init.type !== "FunctionExpression") ||
    init.typeParameters != null ||
    init.generator
  ) {
    return null;
  }

  const idToken = sourceCode.getTokenBefore(typeAnnotation);
  if (
    idToken === null ||
    sourceCode.getCommentsInside(id).length > 0 ||
    sourceCode.getCommentsInside(typeAnnotation).length > 0 ||
    sourceCode.commentsExistBetween(idToken, typeAnnotation)
  ) {
    return null;
  }

  return { typeAnnotation, id, declarator, init };
}

function planParameterEdit(
  node: ESTree.TSTypeReference,
  init: ESTree.ArrowFunctionExpression | ESTree.Function,
  sourceCode: Readonly<SourceCode>,
): ParameterEdit | null {
  const [param, extraParam] = init.params;
  const [propsType, extraTypeArg] = node.typeArguments?.params ?? [];

  if (param === undefined) {
    if (node.typeArguments == null) return { kind: "none" };
    return extraTypeArg === undefined && isRecordStringNever(propsType, sourceCode) ? { kind: "none" } : null;
  }

  if (
    extraParam !== undefined ||
    propsType === undefined ||
    extraTypeArg !== undefined ||
    (param.type !== "Identifier" && param.type !== "ObjectPattern") ||
    param.typeAnnotation != null ||
    param.optional ||
    (param.decorators?.length ?? 0) > 0 ||
    (param.type === "Identifier" && param.name === "this")
  ) {
    return null;
  }

  const boundNames = collectBoundNames(param);
  if (typeContainsShadowedTypeQuery(propsType, boundNames)) return null;

  const propsText = sourceCode.getText(propsType);
  if (
    param.type === "Identifier" &&
    init.type === "ArrowFunctionExpression" &&
    sourceCode.getTokenAfter(param)?.value === "=>"
  ) {
    return { kind: "wrapArrowParam", param, propsText };
  }
  return { kind: "insertAfter", param, propsText };
}

function isRecordStringNever(typeNode: ESTree.TSType | undefined, sourceCode: Readonly<SourceCode>): boolean {
  if (
    typeNode?.type !== "TSTypeReference" ||
    typeNode.typeName.type !== "Identifier" ||
    typeNode.typeName.name !== RECORD_TYPE
  ) {
    return false;
  }
  const [keyType, valueType, extra] = typeNode.typeArguments?.params ?? [];
  return (
    extra === undefined &&
    keyType?.type === "TSStringKeyword" &&
    valueType?.type === "TSNeverKeyword" &&
    findTypeBinding(sourceCode.getScope(typeNode.typeName), RECORD_TYPE) === null
  );
}

function collectBoundNames(pattern: ESTree.BindingIdentifier | ESTree.ObjectPattern): ReadonlySet<string> {
  const names = new Set<string>();
  const pending: Node[] = [pattern];
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined) continue;
    if (current.type === "Identifier") {
      names.add(current.name);
    } else {
      pushPatternChildren(current, pending);
    }
  }
  return names;
}

function pushPatternChildren(node: Node, pending: Node[]): void {
  switch (node.type) {
    case "ObjectPattern":
      for (const property of node.properties) {
        pending.push(property.type === "Property" ? property.value : property.argument);
      }
      return;
    case "ArrayPattern":
      for (const element of node.elements) {
        if (element !== null) pending.push(element);
      }
      return;
    case "AssignmentPattern":
      pending.push(node.left);
      return;
    case "RestElement":
      pending.push(node.argument);
      return;
    default:
      return;
  }
}

function typeContainsShadowedTypeQuery(root: ESTree.TSType, boundNames: ReadonlySet<string>): boolean {
  if (boundNames.size === 0) return false;
  const pending: Node[] = [root];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (current.type === "TSTypeQuery" && boundNames.has(leftmostEntityName(current.exprName) ?? "")) {
      return true;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return false;
}

function leftmostEntityName(node: Node): string | null {
  let current: Node = node;
  while (current.type === "TSQualifiedName") current = current.left;
  return current.type === "Identifier" ? current.name : null;
}

function hasSafeComponentReferences(
  declarator: ESTree.VariableDeclarator,
  id: ESTree.BindingIdentifier,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const variables = sourceCode.getDeclaredVariables(declarator).map(tsVariable);
  const variable = variables.length === 1 ? variables[0] : undefined;
  if (variable === undefined || variable.name !== id.name || variable.defs.length !== 1 || variable.eslintUsed) {
    return false;
  }

  for (const reference of variable.references) {
    if (reference.init === true && reference.identifier === id) continue;
    if (
      reference.isWrite() ||
      reference.isTypeReference ||
      !reference.isValueReference ||
      !isSafeJsxComponentUsage(reference.identifier)
    ) {
      return false;
    }
  }
  return !hasUnresolvedTypeQuery(sourceCode, id.name, variable);
}

function isSafeJsxComponentUsage(identifier: Node): boolean {
  const parent = parentOf(identifier);
  if (parent?.type === "JSXOpeningElement" && parent.name === identifier) {
    if (parent.typeArguments != null) return false;
    const element = parentOf(parent);
    return element?.type === "JSXElement" && element.children.length === 0 && !hasChildrenJsxAttribute(parent);
  }
  if (parent?.type === "JSXClosingElement" && parent.name === identifier) {
    const element = parentOf(parent);
    return (
      element?.type === "JSXElement" &&
      element.children.length === 0 &&
      !hasChildrenJsxAttribute(element.openingElement)
    );
  }
  return false;
}

function hasChildrenJsxAttribute(opening: ESTree.JSXOpeningElement): boolean {
  return opening.attributes.some(
    (attribute) =>
      attribute.type === "JSXAttribute" &&
      attribute.name.type === "JSXIdentifier" &&
      attribute.name.name === "children",
  );
}

function hasUnresolvedTypeQuery(sourceCode: Readonly<SourceCode>, name: string, target: TsVariable): boolean {
  if (!sourceCode.text.includes("typeof") || !sourceCode.text.includes(name)) return false;
  const pending: Node[] = [sourceCode.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (current.type === "TSTypeQuery") {
      const root = leftmostEntityIdentifier(current.exprName);
      if (root !== null && root.name === name && resolvesToVariable(sourceCode, root, target)) return true;
    }
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return false;
}

function leftmostEntityIdentifier(node: Node): ESTree.IdentifierReference | null {
  let current: Node = node;
  while (current.type === "TSQualifiedName") current = current.left;
  return current.type === "Identifier" ? current as ESTree.IdentifierReference : null;
}

function resolvesToVariable(
  sourceCode: Readonly<SourceCode>,
  identifier: ESTree.IdentifierReference,
  target: TsVariable,
): boolean {
  let scope = sourceCode.getScope(identifier) as ReturnType<SourceCode["getScope"]> | null;
  while (scope !== null) {
    const found = scope.set.get(identifier.name);
    if (found !== undefined) return tsVariable(found) === target;
    scope = scope.upper;
  }
  return false;
}

function annotationRemovalSpan(
  typeAnnotation: ESTree.TSTypeAnnotation,
  sourceCode: Readonly<SourceCode>,
): TextSpan {
  let start = typeAnnotation.range[0];
  const text = sourceCode.text;
  let probe = start;
  while (probe > 0 && (text[probe - 1] === " " || text[probe - 1] === "\t")) {
    probe -= 1;
  }
  if (probe > 0 && !LINE_TERMINATORS.has(text[probe - 1] ?? "")) {
    start = probe;
  }
  return { start, end: typeAnnotation.range[1] };
}

function planImportRemoval(node: ESTree.TSTypeReference, sourceCode: Readonly<SourceCode>): ImportRemovalPlan {
  if (node.typeName.type !== "Identifier") return { status: "keep" };

  const binding = findTypeBinding(sourceCode.getScope(node.typeName), node.typeName.name);
  const [onlyDef, extraDef] = binding?.defs ?? [];
  const specifier = onlyDef?.node;
  if (binding === null || extraDef !== undefined || specifier?.type !== "ImportSpecifier") {
    return { status: "keep" };
  }

  const importDecl = parentOf(specifier);
  const [onlyRef, extraRef] = binding.references;
  if (
    importDecl?.type !== "ImportDeclaration" ||
    importDecl.source.value !== REACT_MODULE ||
    onlyRef?.identifier !== node.typeName ||
    extraRef !== undefined
  ) {
    return { status: "keep" };
  }

  if (importDecl.specifiers.length === 1) {
    return planWholeImportRemoval(importDecl, sourceCode);
  }
  return planSpecifierRemoval(importDecl, specifier, sourceCode);
}

function planWholeImportRemoval(
  importDecl: ESTree.ImportDeclaration,
  sourceCode: Readonly<SourceCode>,
): ImportRemovalPlan {
  if (importDecl.attributes.length > 0 || importDecl.phase !== null || sourceCode.getCommentsInside(importDecl).length > 0) {
    return { status: "bail" };
  }

  const text = sourceCode.text;
  const lineStart = lineStartOffset(text, importDecl.range[0]);
  const eolStart = lineContentEndOffset(text, importDecl.range[1]);
  const eolEnd = lineEndWithTerminator(text, eolStart);

  const prefix = text.slice(lineStart, importDecl.range[0]);
  const suffix = text.slice(importDecl.range[1], eolStart);
  const onlyOnOwnLine = /^[ \t]*$/u.test(prefix) && /^[ \t]*$/u.test(suffix);

  if (!onlyOnOwnLine) {
    const nextToken = sourceCode.getTokenAfter(importDecl, { includeComments: true });
    if (nextToken !== null && isCommentToken(nextToken)) return { status: "bail" };
    let end = importDecl.range[1];
    while (end < eolStart && (text[end] === " " || text[end] === "\t")) end += 1;
    if (hasCommentOverlappingRange(sourceCode, importDecl.range[0], end)) return { status: "bail" };
    return { status: "remove", span: { start: importDecl.range[0], end } };
  }

  if (hasCommentOverlappingRange(sourceCode, lineStart, eolEnd) || precedingLineHasDirective(text, lineStart)) {
    return { status: "bail" };
  }

  let end = eolEnd;
  if (lineStart === 0 && end < text.length) {
    const nextEolStart = lineContentEndOffset(text, end);
    if (nextEolStart === end) {
      end = lineEndWithTerminator(text, nextEolStart);
    }
  }
  return { status: "remove", span: { start: lineStart, end } };
}

function planSpecifierRemoval(
  importDecl: ESTree.ImportDeclaration,
  specifier: ESTree.ImportSpecifier,
  sourceCode: Readonly<SourceCode>,
): ImportRemovalPlan {
  if (sourceCode.getCommentsInside(importDecl).length > 0) return { status: "bail" };

  const namedSpecifiers = importDecl.specifiers.filter((item) => item.type === "ImportSpecifier");
  if (namedSpecifiers.length === 1 && importDecl.specifiers.length === 2) {
    return planSoleNamedWithDefaultRemoval(importDecl, specifier, sourceCode);
  }
  if (namedSpecifiers.length < 2) return { status: "bail" };

  const isLastNamed = namedSpecifiers.at(-1) === specifier;
  const prevToken = sourceCode.getTokenBefore(specifier);
  const nextToken = sourceCode.getTokenAfter(specifier);

  if (isLastNamed && prevToken?.value === ",") {
    return planLastSpecifierRemoval(specifier, prevToken, nextToken, sourceCode);
  }
  if (nextToken?.value === ",") {
    return planLeadingSpecifierRemoval(specifier, nextToken, sourceCode);
  }
  return { status: "bail" };
}

function planSoleNamedWithDefaultRemoval(
  importDecl: ESTree.ImportDeclaration,
  specifier: ESTree.ImportSpecifier,
  sourceCode: Readonly<SourceCode>,
): ImportRemovalPlan {
  const defaultSpecifier = importDecl.specifiers.find((item) => item.type === "ImportDefaultSpecifier");
  if (defaultSpecifier === undefined) return { status: "bail" };

  const comma = sourceCode.getTokenAfter(defaultSpecifier);
  let closingBrace = sourceCode.getTokenAfter(specifier);
  if (closingBrace?.value === ",") {
    closingBrace = sourceCode.getTokenAfter(closingBrace);
  }
  if (
    comma?.value !== "," ||
    closingBrace?.value !== "}" ||
    hasCommentOverlappingRange(sourceCode, comma.range[0], closingBrace.range[1])
  ) {
    return { status: "bail" };
  }
  return { status: "remove", span: { start: comma.range[0], end: closingBrace.range[1] } };
}

function planLastSpecifierRemoval(
  specifier: ESTree.ImportSpecifier,
  prevComma: { readonly range: readonly [number, number] },
  nextToken: { readonly value: string; readonly range: readonly [number, number] } | null,
  sourceCode: Readonly<SourceCode>,
): ImportRemovalPlan {
  const text = sourceCode.text;
  const hasTrailingComma = nextToken?.value === ",";
  if (hasTrailingComma && nextToken !== null) {
    const onOwnLine = isSpecifierOnOwnLine(text, specifier.range[0], nextToken.range[1]);
    const start = onOwnLine ? prevComma.range[1] : prevComma.range[0];
    const end = onOwnLine ? nextToken.range[1] : specifier.range[1];
    if (hasCommentOverlappingRange(sourceCode, start, end)) return { status: "bail" };
    return { status: "remove", span: { start, end } };
  }
  if (hasCommentOverlappingRange(sourceCode, prevComma.range[0], specifier.range[1])) return { status: "bail" };
  return { status: "remove", span: { start: prevComma.range[0], end: specifier.range[1] } };
}

function planLeadingSpecifierRemoval(
  specifier: ESTree.ImportSpecifier,
  nextComma: { readonly range: readonly [number, number] },
  sourceCode: Readonly<SourceCode>,
): ImportRemovalPlan {
  const text = sourceCode.text;
  if (isSpecifierOnOwnLine(text, specifier.range[0], nextComma.range[1])) {
    const lineStart = lineStartOffset(text, specifier.range[0]);
    const eolEnd = lineEndWithTerminator(text, lineContentEndOffset(text, nextComma.range[1]));
    if (hasCommentOverlappingRange(sourceCode, lineStart, eolEnd)) return { status: "bail" };
    return { status: "remove", span: { start: lineStart, end: eolEnd } };
  }

  let end = nextComma.range[1];
  while (end < text.length && (text[end] === " " || text[end] === "\t")) end += 1;
  if (hasCommentOverlappingRange(sourceCode, specifier.range[0], end)) return { status: "bail" };
  return { status: "remove", span: { start: specifier.range[0], end } };
}

function isSpecifierOnOwnLine(text: string, start: number, end: number): boolean {
  const lineStart = lineStartOffset(text, start);
  const eolStart = lineContentEndOffset(text, end);
  return /^[ \t]*$/u.test(text.slice(lineStart, start)) && /^[ \t]*$/u.test(text.slice(end, eolStart));
}

function hasCommentOverlappingRange(sourceCode: Readonly<SourceCode>, start: number, end: number): boolean {
  return sourceCode.getAllComments().some((comment) => comment.range[0] < end && comment.range[1] > start);
}

function precedingLineHasDirective(text: string, lineStart: number): boolean {
  if (lineStart === 0) return false;
  const prevEnd = text[lineStart - 1] === "\n" && lineStart >= 2 && text[lineStart - 2] === "\r"
    ? lineStart - 2
    : lineStart - 1;
  const prevStart = lineStartOffset(text, prevEnd);
  return DIRECTIVE_COMMENT_RE.test(text.slice(prevStart, prevEnd));
}

function lineStartOffset(text: string, offset: number): number {
  let index = offset;
  while (index > 0 && !LINE_TERMINATORS.has(text[index - 1] ?? "")) {
    index -= 1;
  }
  return index;
}

function lineContentEndOffset(text: string, offset: number): number {
  let index = offset;
  while (index < text.length && !LINE_TERMINATORS.has(text[index] ?? "")) {
    index += 1;
  }
  return index;
}

function lineEndWithTerminator(text: string, eolStart: number): number {
  if (eolStart >= text.length) return text.length;
  if (text[eolStart] === "\r" && text[eolStart + 1] === "\n") return eolStart + 2;
  return eolStart + 1;
}

function isCommentToken(token: { readonly type: string }): boolean {
  return token.type === "Line" || token.type === "Block" || token.type === "Shebang";
}

function hasWithStatement(sourceCode: Readonly<SourceCode>): boolean {
  if (!sourceCode.text.includes("with")) return false;
  const pending: Node[] = [sourceCode.ast];
  const seen = new WeakSet<Node>();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined || seen.has(current)) continue;
    seen.add(current);
    if (current.type === "WithStatement") return true;
    forEachOwnAstChild(current, (child) => { pending.push(child); }, (key) => key !== "tokens" && key !== "comments");
  }
  return false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Disallow legacy React.FC and React.FunctionComponent type annotations on components.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noReactFc:
        "Avoid '{{name}}'. Type the component props parameter directly instead (for example `function Component(props: Props)` or `({ prop }: Props) => ...`).",
    },
  },
  createOnce(context) {
    let fcAliases = new Map<string, ESTree.ImportSpecifier>();
    let reactNamespaces = new Set<string>();
    let shadowedReact = false;
    let exportedLocals: ReadonlySet<string> = new Set();

    return {
      before() {
        const text = context.sourceCode.text;
        if (
          !text.includes("FC") &&
          !text.includes("FunctionComponent") &&
          !text.includes("StatelessComponent")
        ) {
          return false;
        }
        const file = { filename: context.filename, cwd: context.cwd };
        if (context.filename.endsWith(".d.ts") || isGeneratedFile(file, text)) return false;
        const collected = collectImports(context.sourceCode.ast);
        fcAliases = collected.fcAliases;
        reactNamespaces = collected.reactNamespaces;
        shadowedReact = collected.shadowedReact;
        exportedLocals = collectExportedLocalNames(context.sourceCode.ast);
        return undefined;
      },
      TSTypeReference(node: ESTree.TSTypeReference) {
        const { typeName } = node;
        if (typeName.type === "Identifier") {
          const specifier = fcAliases.get(typeName.name);
          if (specifier === undefined) return;
          const binding = typeBinding(context.sourceCode, typeName);
          if (!binding?.defs.some((definition) => definition.node === specifier)) return;

          const fix = buildSafeFix(node, context.sourceCode, exportedLocals);
          context.report({
            node,
            messageId: "noReactFc",
            data: { name: typeName.name },
            ...(fix !== null && { fix }),
          });
          return;
        }
        if (
          typeName.type === "TSQualifiedName" &&
          typeName.left.type === "Identifier" &&
          typeName.right.type === "Identifier" &&
          FC_NAMES.has(typeName.right.name) &&
          (reactNamespaces.has(typeName.left.name) || (typeName.left.name === GLOBAL_REACT && !shadowedReact))
        ) {
          const fix = buildSafeFix(node, context.sourceCode, exportedLocals);
          context.report({
            node,
            messageId: "noReactFc",
            data: { name: `${typeName.left.name}.${typeName.right.name}` },
            ...(fix !== null && { fix }),
          });
        }
      },
      TSImportType(node: ESTree.TSImportType) {
        const { qualifier } = node;
        if (
          node.source.value !== REACT_MODULE ||
          qualifier?.type !== "Identifier" ||
          !FC_NAMES.has(qualifier.name) ||
          parentOf(node)?.type === "TSTypeQuery"
        ) {
          return;
        }
        context.report({
          node,
          messageId: "noReactFc",
          data: { name: `import("react").${qualifier.name}` },
        });
      },
    };
  },
});
