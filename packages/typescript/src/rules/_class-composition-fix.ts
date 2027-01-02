/** @fileoverview _class-composition-fix — rewrite a string-built class name as arguments of an imported `cn(...)`. */

import { basename, dirname, join } from "node:path";

import type { Fix, Fixer } from "@oxlint/plugins";
import { twMerge } from "tailwind-merge";

import type { ESTree, Node, SourceCode } from "../types.js";
import { isErasedExpression, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { findVariable, scopedStaticString, staticString } from "../utils/static-string.js";
import { classTokens } from "../utils/tailwind.js";
import { booleanProof, formatWithParens, isEmptyClassAlternate, NEEDS_LOGICAL_PARENS, negateConditionText } from "./_cn-ternary.js";
import { hasDirective, hasServerBoundary } from "./_import-binding.js";
import { relativeModulePath } from "./_relative-module.js";
import { fileFingerprint, findPackageRoot, parseModuleSource, readJsonc, readSmallRegularFile, resolveAlias, stringProperty } from "./_shadcn-project.js";

const HELPER = "cn";
const HELPER_MODULES = ["@/lib/utils", "@/lib/cn"] as const;
// The only accepted helper: default tailwind-merge over clsx. Any other body can keep or drop other classes.
const PLAIN_HELPER_RE =
  /^export (?:function cn|const cn = )\(\.\.\.(\w+): ClassValue\[\]\)(?:: string)? (?:\{ return|=>) twMerge\(clsx\((?:\.\.\.)?\1\)\);?(?: \})?;?$/u;
const MAX_COMBINATIONS = 256;
const STYLESHEET_RE = /\.(?:css|less|sass|scss)$/u;
// Next.js builds a class name from the file name (`text-module__hash__root`), or from the folder name for `index`.
// `cn` reads the text before the first dash as a Tailwind utility, and these utilities accept any value after it.
const CSS_MODULE_RE =
  /(?:^|\/)(?!(?:accent|bg|border|caret|decoration|divide|fill|font|from|index|outline|placeholder|ring|shadow|stroke|text|to|via)\.)\w+\.module\.(?:css|less|sass|scss)$/u;
const COMPARISON_RE = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;
const NON_HTML_WHITESPACE = /[^\S\t\n\f\r ]/u;
const HTML_WHITESPACE_RE = /[\t\n\f\r ]+/u;
const SAFE_TAILWIND_MERGE_V3_RE = /^(?:[~^]|>=)?\s*(?:[3-9]|\d{2,})(?:\.\d+){0,2}(?:-[\w.-]+)?$/u;
const DEPENDENCY_SECTIONS = ["dependencies", "devDependencies", "peerDependencies"] as const;
type TailwindMergeStatus = "absent" | "compatible" | "incompatible";
const TAILWIND_MERGE_STATUS_CACHE = new Map<
  string,
  { readonly fingerprint: string; readonly status: TailwindMergeStatus }
>();
const NEEDS_CONDITIONAL_TEST_PARENS: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression",
  "AssignmentExpression",
  "ConditionalExpression",
  "SequenceExpression",
  "YieldExpression",
]);

/** Split a class list on HTML ASCII whitespace without splitting non-breaking spaces. */
export function htmlClassTokens(value: string): readonly string[] {
  return value.split(HTML_WHITESPACE_RE).filter(Boolean);
}

/** Resolve a static string literal, no-expression template literal, or static `+` chain of them. */
export function staticClassString(node: Node): string | null {
  const direct = staticString(node);
  if (direct !== null) return direct;
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "BinaryExpression" || unwrapped.operator !== "+") return null;
  const left = staticClassString(unwrapped.left);
  const right = left === null ? null : staticClassString(unwrapped.right);
  return left !== null && right !== null ? left + right : null;
}

/** One static branch leaf of a shared-class ternary chain. */
export interface SharedClassLeaf {
  readonly node: Node;
  readonly raw: string;
  readonly only: readonly string[];
}

/** Shared and branch-only classes of a static-string class ternary or ternary chain. */
export interface SharedClassSplit {
  readonly shared: readonly string[];
  readonly leaves: readonly SharedClassLeaf[];
}

/** One static run of class names, or one expression that yields whole class names. */
export type ClassPart = string | Node;

type SingleFix = (fixer: Fixer) => Fix;

export interface ClassCompositionFix {
  /** Whether `cn` keeps every class: false when it could merge conflicting Tailwind utilities. */
  readonly keepsClasses: boolean;
  readonly fix: SingleFix;
  /** Adds the missing import. Null when the file already imports `cn`. */
  readonly importFix: SingleFix | null;
}

/** Build the fix when `cn` is imported, or can be, and the expression has no comment to lose. */
export function classCompositionFix(
  sourceCode: Readonly<SourceCode>,
  filename: string,
  expression: Node,
  parts: readonly ClassPart[],
  filtered: boolean,
): ClassCompositionFix | null {
  if (sourceCode.getCommentsInside(expression).length > 0 || testsTruthiness(expression)) return null;
  const target = compositionTarget(expression, sourceCode);
  if (target === null) return null;
  const source = importedHelper(target.kind === "splice" ? target.call.callee : expression, sourceCode);
  const texts = parts.filter((part) => typeof part === "string");
  const nodes = parts.filter((part) => typeof part !== "string");
  if (texts.some((text) => NON_HTML_WHITESPACE.test(text))) return null;
  const values = nodes.map((node) => moduleClassCount(node, sourceCode, filtered));
  const plainClasses = texts.reduce((count, text) => count + classTokens(text).length, 0);
  const formatted = parts.map((part) => argumentText(part, sourceCode));
  const cleanTernaries = formatted.every((text) => text !== null);
  const args = (cleanTernaries ? formatted : parts.map((part) => rawArgumentText(part, sourceCode))).filter((text) => text !== "");
  if (args.length === 0 || (args.length === 1 && isSingleStaticPart(parts))) return null;
  const replacement = target.kind === "splice" ? args.join(", ") : `${HELPER}(${args.join(", ")})`;
  const fix: SingleFix = (fixer) => fixer.replaceText(expression, replacement);
  const unchanged = cleanTernaries && mergeKeepsClasses(parts, sourceCode, filtered);
  if (source === null) {
    const importFix = target.kind === "wrap" && unchanged ? helperImportFix(sourceCode, filename) : null;
    return importFix === null ? null : { keepsClasses: true, fix, importFix };
  }
  // One plain class beside CSS-module classes has nothing to conflict with.
  const onlyModules = cleanTernaries && values.every((value) => value !== null) &&
    plainClasses + values.reduce((sum, value) => sum + value, 0) <= 1;
  return { keepsClasses: onlyModules || (unchanged && isPlainHelper(modulePath(filename, source))), fix, importFix: null };
}

type CompositionTarget =
  | { readonly kind: "splice"; readonly call: ESTree.CallExpression }
  | { readonly kind: "wrap" };

// Splice directly into an enclosing `cn(...)` call instead of nesting `cn(cn(...))`.
function compositionTarget(
  expression: Node,
  sourceCode: Readonly<SourceCode>,
): CompositionTarget | null {
  const directParent = parentOf(expression);
  if (directParent?.type === "CallExpression" && directParent.arguments.some((arg) => arg === expression)) {
    const callee = unwrapExpression(directParent.callee);
    if (callee.type === "Identifier" && callee.name === HELPER) {
      return isParenthesizedCallArg(directParent, expression, sourceCode)
        ? null
        : { kind: "splice", call: directParent };
    }
  }
  return { kind: "wrap" };
}

/** Extract shared classes of a ternary into `cn(...)` when tailwind-merge preserves every class in all branches. */
export function sharedClassTernaryFix(
  sourceCode: Readonly<SourceCode>,
  filename: string,
  expression: ESTree.ConditionalExpression,
  split: SharedClassSplit,
  minSharedClasses: number,
): ClassCompositionFix | null {
  if (
    sourceCode.getCommentsInside(expression).length > 0 ||
    testsTruthiness(expression) ||
    split.leaves.some((leaf) => NON_HTML_WHITESPACE.test(leaf.raw)) ||
    hasIncompatibleTailwindMerge(filename) ||
    outerSiblingSharesClasses(expression, split.shared, minSharedClasses)
  ) {
    return null;
  }
  const placement = ternaryFixPlacement(expression, sourceCode);
  if (placement === null) return null;
  const sharedText = split.shared.join(" ");
  const leafOnly = new Map<Node, string>();
  for (const leaf of split.leaves) {
    const onlyText = leaf.only.join(" ");
    if (!branchMergeSafe(htmlClassTokens(leaf.raw), sharedText, onlyText)) return null;
    leafOnly.set(leaf.node, onlyText);
  }
  const branchText = formatBranchTree(expression, leafOnly, sourceCode);
  if (branchText === null) return null;
  if (placement.kind === "splice") {
    const source = importedHelper(placement.call.callee, sourceCode);
    if (source === null || !isPlainHelper(modulePath(filename, source))) return null;
    const replacement = `${JSON.stringify(sharedText)}, ${branchText}`;
    return { keepsClasses: true, fix: (fixer) => fixer.replaceText(expression, replacement), importFix: null };
  }
  const source = importedHelper(expression, sourceCode);
  const importFix = source === null ? helperImportFix(sourceCode, filename) : null;
  if (source === null ? importFix === null : !isPlainHelper(modulePath(filename, source))) return null;
  const replacement = `${HELPER}(${JSON.stringify(sharedText)}, ${branchText})`;
  return { keepsClasses: true, fix: (fixer) => fixer.replaceText(expression, replacement), importFix };
}

function hasIncompatibleTailwindMerge(filename: string): boolean {
  let root = findPackageRoot(dirname(filename));
  while (root !== null) {
    const status = packageTailwindMergeStatus(join(root, "package.json"));
    if (status !== "absent") return status === "incompatible";
    const parent = dirname(root);
    root = parent === root ? null : findPackageRoot(parent);
  }
  return false;
}

function packageTailwindMergeStatus(manifestPath: string): TailwindMergeStatus {
  const fingerprint = fileFingerprint(manifestPath);
  const cached = TAILWIND_MERGE_STATUS_CACHE.get(manifestPath);
  if (cached?.fingerprint === fingerprint) return cached.status;
  const status = readTailwindMergeStatus(manifestPath);
  TAILWIND_MERGE_STATUS_CACHE.set(manifestPath, { fingerprint, status });
  return status;
}

function readTailwindMergeStatus(manifestPath: string): TailwindMergeStatus {
  const manifest = readJsonc(manifestPath);
  let found = false;
  for (const section of DEPENDENCY_SECTIONS) {
    const spec = stringProperty(manifest, section, "tailwind-merge");
    if (spec === null) continue;
    found = true;
    if (!SAFE_TAILWIND_MERGE_V3_RE.test(spec.trim())) return "incompatible";
  }
  return found ? "compatible" : "absent";
}

function outerSiblingSharesClasses(
  expression: ESTree.ConditionalExpression,
  shared: readonly string[],
  minSharedClasses: number,
): boolean {
  const sharedSet = new Set(shared);
  let current: Node = outerExpression(expression);
  for (let parent = parentOf(current); parent !== null; current = outerExpression(parent), parent = parentOf(current)) {
    if (parent.type === "ConditionalExpression") {
      const sibling = parent.consequent === current ? parent.alternate : parent.consequent;
      const siblingText = staticClassString(sibling);
      if (siblingText !== null) {
        const overlap = [...new Set(htmlClassTokens(siblingText))].filter((token) => sharedSet.has(token)).length;
        if (overlap >= minSharedClasses) return true;
      }
      continue;
    }
    if (parent.type !== "LogicalExpression") break;
  }
  return false;
}

function ternaryFixPlacement(
  expression: ESTree.ConditionalExpression,
  sourceCode: Readonly<SourceCode>,
): { readonly kind: "splice"; readonly call: ESTree.CallExpression } | { readonly kind: "wrap" } | null {
  const directParent = parentOf(expression);
  if (directParent === null) return null;
  if (directParent.type === "CallExpression" && directParent.arguments.includes(expression)) {
    const callee = unwrapExpression(directParent.callee);
    if (callee.type !== "Identifier" || callee.name !== HELPER) return null;
    return isParenthesizedCallArg(directParent, expression, sourceCode) ? null : { kind: "splice", call: directParent };
  }
  let current: Node = expression;
  for (let parent: Node | null = directParent; parent !== null; current = parent, parent = parentOf(parent)) {
    if (parent.type === "JSXExpressionContainer") return { kind: "wrap" };
    if (parent.type === "VariableDeclarator" && parent.init === current) {
      return allowsStringVariableInit(parent) ? { kind: "wrap" } : null;
    }
    if (parent.type === "ConditionalExpression" || parent.type === "LogicalExpression") continue;
    return null;
  }
  return null;
}

export function allowsStringVariableInit(declarator: ESTree.VariableDeclarator): boolean {
  if (declarator.id.type !== "Identifier") return false;
  const annotation = declarator.id.typeAnnotation?.typeAnnotation;
  return annotation === undefined || annotation.type === "TSStringKeyword";
}

function isParenthesizedCallArg(
  call: ESTree.CallExpression,
  argument: Node,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const before = sourceCode.getTokenBefore(argument);
  const after = sourceCode.getTokenAfter(argument);
  if (before?.value !== "(" || after?.value !== ")") return false;
  const openParen = sourceCode.getTokenAfter(call.typeArguments ?? call.callee, (token) => token.value === "(");
  return openParen === null || before.range[0] > openParen.range[0];
}

function branchMergeSafe(origTokens: readonly string[], sharedText: string, onlyText: string): boolean {
  const origJoined = origTokens.join(" ");
  if (twMerge(origJoined) !== origJoined) return false;
  const reordered = onlyText === "" ? sharedText : `${sharedText} ${onlyText}`;
  return twMerge(sharedText, onlyText) === reordered;
}

function formatBranchTree(
  node: Node,
  leafOnly: ReadonlyMap<Node, string>,
  sourceCode: Readonly<SourceCode>,
): string | null {
  if (isErasedExpression(node)) return null;
  const direct = leafOnly.get(node);
  if (direct !== undefined) return direct === "" ? "" : JSON.stringify(direct);
  if (node.type !== "ConditionalExpression") return null;
  const consequentText = formatBranchTree(node.consequent, leafOnly, sourceCode);
  const alternateText = formatBranchTree(node.alternate, leafOnly, sourceCode);
  if (consequentText === null || alternateText === null || (consequentText === "" && alternateText === "")) return null;
  if (consequentText !== "" && alternateText !== "") {
    const testText = formatWithParens(node.test, sourceCode, NEEDS_CONDITIONAL_TEST_PARENS);
    const wrappedConsequent = leafOnly.has(node.consequent) ? consequentText : `(${consequentText})`;
    return `${testText} ? ${wrappedConsequent} : ${alternateText}`;
  }
  if (alternateText === "") {
    if (booleanProof(node.test, sourceCode) === null) return null;
    const testText = formatWithParens(node.test, sourceCode, NEEDS_LOGICAL_PARENS);
    const wrappedConsequent = leafOnly.has(node.consequent) ? consequentText : `(${consequentText})`;
    return `${testText} && ${wrappedConsequent}`;
  }
  const negatedTest = negateConditionText(node.test, sourceCode);
  if (negatedTest === null) return null;
  const wrappedAlternate = leafOnly.has(node.alternate) ? alternateText : `(${alternateText})`;
  return `${negatedTest} && ${wrappedAlternate}`;
}

// Whether `cn` returns exactly the classes of the original string for every combination of branches.
function mergeKeepsClasses(parts: readonly ClassPart[], sourceCode: Readonly<SourceCode>, filtered: boolean): boolean {
  const classes = combine(parts.map((part) => (typeof part === "string" ? [part] : possibleStrings(part, sourceCode, filtered))), " ");
  return classes?.every((text) => !NON_HTML_WHITESPACE.test(text) && twMerge(text) === classTokens(text).join(" ")) === true;
}

function isSingleStaticPart(parts: readonly ClassPart[]): boolean {
  const nonEmpty = parts.filter((part) => typeof part !== "string" || classTokens(part).length > 0);
  if (nonEmpty.length !== 1) return false;
  const [only] = nonEmpty;
  if (only === undefined || typeof only === "string") return true;
  const value = unwrapExpression(only);
  return (value.type === "Literal" && typeof value.value === "string") ||
    (value.type === "TemplateLiteral" && value.expressions.length === 0);
}

// Every string the expression can yield. Null when one is unknown, or when a guard could print a word such as `false`.
function possibleStrings(node: Node, sourceCode: Readonly<SourceCode>, filtered: boolean): readonly string[] | null {
  const value = unwrapExpression(node);
  if (value.type === "ConditionalExpression") {
    const left = possibleStrings(value.consequent, sourceCode, filtered);
    const right = possibleStrings(value.alternate, sourceCode, filtered);
    return left === null || right === null ? null : [...new Set([...left, ...right])];
  }
  if (value.type === "LogicalExpression") {
    const right = filtered && value.operator === "&&" && isBoolean(value.left) ? possibleStrings(value.right, sourceCode, filtered) : null;
    return right === null ? null : ["", ...right];
  }
  if (value.type === "TemplateLiteral") {
    return combine(value.quasis.flatMap((quasi, index) => {
      const expression = value.expressions[index];
      return [[quasi.value.cooked ?? ""], expression === undefined ? [""] : possibleStrings(expression, sourceCode, false)];
    }), "");
  }
  if (value.type === "BinaryExpression" && value.operator === "+") {
    return combine([possibleStrings(value.left, sourceCode, false), possibleStrings(value.right, sourceCode, false)], "");
  }
  const text = scopedStaticString(value, sourceCode);
  return text === null ? null : [text];
}

function combine(choices: readonly (readonly string[] | null)[], separator: string): readonly string[] | null {
  let results: readonly string[] = [""];
  for (const choice of choices) {
    if (choice === null || results.length * choice.length > MAX_COMBINATIONS) return null;
    results = results.flatMap((start) => choice.map((text) => start + separator + text));
  }
  return results;
}

// An all-space class list is truthy but cn() normalizes it to an empty string.
function testsTruthiness(expression: Node): boolean {
  let value = outerExpression(expression);
  for (let parent = parentOf(value); parent !== null; parent = parentOf(value)) {
    if (parent.type !== "LogicalExpression" && parent.type !== "ConditionalExpression") break;
    if (parent.type === "LogicalExpression" && parent.operator !== "??" && parent.left === value) return true;
    value = outerExpression(parent);
  }
  return false;
}

// The module `cn` is imported from, or null when the file does not import it here.
function importedHelper(expression: Node, sourceCode: Readonly<SourceCode>): string | null {
  const helper = findVariable(sourceCode.getScope(expression), HELPER)?.defs[0];
  return helper?.type === "ImportBinding" && helper.node.type === "ImportSpecifier" && helper.node.importKind !== "type" &&
    helper.node.imported.type === "Identifier" && helper.node.imported.name === HELPER &&
    helper.parent?.type === "ImportDeclaration" && helper.parent.importKind !== "type" &&
    !STYLESHEET_RE.test(helper.parent.source.value) ? helper.parent.source.value : null;
}

// Import the project's own helper. Null when it has none, `cn` is already a name in the file, or no place is safe.
function helperImportFix(sourceCode: Readonly<SourceCode>, filename: string): SingleFix | null {
  const { scopes, globalScope } = sourceCode.scopeManager;
  if (scopes.some((scope) => scope.set.has(HELPER)) || globalScope?.through.some(({ identifier }) => identifier.name === HELPER) === true) return null;
  const root = findPackageRoot(dirname(filename));
  if (root === null) return null;
  const alias = stringProperty(readJsonc(`${root}/components.json`), "aliases", "utils");
  const source = [...(alias === null ? [] : [alias]), ...HELPER_MODULES].find((module) => isPlainHelper(modulePath(filename, module)));
  if (source === undefined) return null;

  const { body } = sourceCode.ast;
  const imports = body.filter((statement) => statement.type === "ImportDeclaration");
  const path = modulePath(filename, source);
  const sibling = imports.filter((item) => item.importKind !== "type" &&
    (item.source.value === source || (path !== null && relativeModulePath(filename, item.source.value) === path)))
    .flatMap((item) => item.specifiers).find(({ type }) => type === "ImportSpecifier");
  if (sibling !== undefined) return (fixer) => fixer.insertTextBefore(sibling, `${HELPER}, `);

  const style = imports[0] === undefined ? '";' : sourceCode.getText(imports[0]).slice(-2);
  const quote = style.includes("'") ? "'" : '"';
  const text = `import { ${HELPER} } from ${quote}${source}${quote}${style.endsWith(";") ? ";" : ""}`;
  const first = body.find((statement) => statement.type !== "ExpressionStatement" || statement.directive == null);
  const previous = imports.findLast((item) => importOrder(item.source.value) <= importOrder(source));
  if (previous === undefined && first !== undefined && sourceCode.getCommentsBefore(first).length === 0) {
    return (fixer) => fixer.insertTextBefore(first, `${text}\n`);
  }
  // A comment before the first statement may belong to it, or must stay at the top of the file.
  const lastDirective = first === undefined ? body.at(-1) : body[body.indexOf(first) - 1];
  const anchor = previous ?? imports.at(-1) ?? lastDirective;
  if (anchor === undefined) return null;
  const end = anchor.range[1] + (/^[ \t]*\/\/.*/u.exec(sourceCode.text.slice(anchor.range[1]))?.[0].length ?? 0);
  return (fixer) => fixer.insertTextAfterRange([0, end], `\n${text}`);
}

// Packages, then aliases, then relative paths; by name inside each group.
function importOrder(source: string): string {
  return `${source.startsWith(".") ? 2 : Number(/^[@~#]?\//u.test(source))}${source}`;
}

function modulePath(filename: string, source: string): string | null {
  if (source.startsWith(".")) return relativeModulePath(filename, source);
  const root = findPackageRoot(dirname(filename));
  const target = root === null ? null : resolveAlias(root, source);
  return target === null ? null : relativeModulePath(target, `./${basename(target)}`);
}

// Whether the module exports `cn` as plain `twMerge(clsx(...))` and can be imported from server and client files.
function isPlainHelper(path: string | null): boolean {
  if (path === null) return false;
  const source = readSmallRegularFile(path) ?? "";
  const program = source.includes("twMerge") ? parseModuleSource({ path, source }) : null;
  return program !== null && !hasDirective(program, "use client") && !hasServerBoundary(program) &&
    importsName(program, "twMerge", "tailwind-merge", { valueOnly: true, allowDefault: false }) &&
    importsName(program, "clsx", "clsx", { valueOnly: true, allowDefault: true }) &&
    importsName(program, "ClassValue", "clsx", { valueOnly: false, allowDefault: false }) &&
    program.body.some((statement) => PLAIN_HELPER_RE.test(source.slice(statement.start, statement.end).replaceAll(/\s+/gu, " ")));
}

function importsName(
  program: ESTree.Program,
  name: string,
  source: string,
  options: { readonly valueOnly: boolean; readonly allowDefault: boolean },
): boolean {
  return program.body.some((statement) => statement.type === "ImportDeclaration" && statement.source.value === source &&
    (!options.valueOnly || statement.importKind !== "type") &&
    statement.specifiers.some((specifier) => specifier.local.name === name && (
      (options.allowDefault && specifier.type === "ImportDefaultSpecifier") ||
      (specifier.type === "ImportSpecifier" && (!options.valueOnly || specifier.importKind !== "type") && importSpecifierName(specifier) === name)
    )));
}

function rawArgumentText(part: ClassPart, sourceCode: Readonly<SourceCode>): string {
  if (typeof part === "string") {
    const classes = classTokens(part).join(" ");
    return classes === "" ? "" : JSON.stringify(classes);
  }
  const text = sourceCode.getText(part);
  return part.type === "SequenceExpression" ? `(${text})` : text;
}

// Rewrite provably-safe empty-branch ternaries to `&&` so `cn(...)` does not trigger `no-redundant-cn-wrapper`.
function argumentText(part: ClassPart, sourceCode: Readonly<SourceCode>): string | null {
  if (typeof part === "string") return rawArgumentText(part, sourceCode);
  return formatClassExpression(part, sourceCode);
}

function formatClassExpression(node: Node, sourceCode: Readonly<SourceCode>): string | null {
  const value = unwrapExpression(node);
  if (value.type === "ArrayExpression") return hasEmptyClassTernary(value.elements) ? null : sourceCode.getText(node);
  if (value.type !== "ConditionalExpression") return rawArgumentText(node, sourceCode);
  const emptyConsequent = isEmptyClassAlternate(value.consequent);
  const emptyAlternate = isEmptyClassAlternate(value.alternate);
  if (emptyConsequent !== emptyAlternate) {
    return isErasedExpression(node) ? null : formatEmptyBranchTernary(value, emptyAlternate, sourceCode);
  }
  if (emptyConsequent) return sourceCode.getText(node);
  return formatNestedTernary(node, value, sourceCode);
}

function formatEmptyBranchTernary(
  value: ESTree.ConditionalExpression,
  emptyAlternate: boolean,
  sourceCode: Readonly<SourceCode>,
): string | null {
  const branch = emptyAlternate ? value.consequent : value.alternate;
  const testText = emptyAlternate
    ? (booleanProof(value.test, sourceCode) === null ? null : formatWithParens(value.test, sourceCode, NEEDS_LOGICAL_PARENS))
    : negateConditionText(value.test, sourceCode);
  if (testText === null) return null;
  const branchText = formatClassExpression(branch, sourceCode);
  if (branchText === null) return null;
  const wrapped = NEEDS_LOGICAL_PARENS.has(branch.type) || branchText !== sourceCode.getText(branch) ? `(${branchText})` : branchText;
  return `${testText} && ${wrapped}`;
}

function formatNestedTernary(
  node: Node,
  value: ESTree.ConditionalExpression,
  sourceCode: Readonly<SourceCode>,
): string | null {
  const consequentText = formatClassExpression(value.consequent, sourceCode);
  const alternateText = formatClassExpression(value.alternate, sourceCode);
  if (consequentText === null || alternateText === null) return null;
  if (consequentText === sourceCode.getText(value.consequent) && alternateText === sourceCode.getText(value.alternate)) {
    return sourceCode.getText(node);
  }
  if (isErasedExpression(node)) return null;
  return `${sourceCode.text.slice(value.range[0], value.consequent.range[0])}${consequentText}${
    sourceCode.text.slice(value.consequent.range[1], value.alternate.range[0])
  }${alternateText}${sourceCode.text.slice(value.alternate.range[1], value.range[1])}`;
}

function hasEmptyClassTernary(nodes: readonly (Node | null)[]): boolean {
  for (const raw of nodes) {
    if (raw === null || raw.type === "SpreadElement") continue;
    const value = unwrapExpression(raw);
    if (value.type === "ArrayExpression" && hasEmptyClassTernary(value.elements)) return true;
    if (value.type !== "ConditionalExpression") continue;
    const emptyConsequent = isEmptyClassAlternate(value.consequent);
    const emptyAlternate = isEmptyClassAlternate(value.alternate);
    if (emptyConsequent !== emptyAlternate || (!emptyConsequent && hasEmptyClassTernary([value.consequent, value.alternate]))) return true;
  }
  return false;
}

// Count the plain class names an expression can yield beside CSS-module classes; null when its value is unknown.
function moduleClassCount(node: Node, sourceCode: Readonly<SourceCode>, filtered: boolean): number | null {
  const value = unwrapExpression(node);
  if (value.type === "Literal") {
    return typeof value.value === "string" && !NON_HTML_WHITESPACE.test(value.value) ? classTokens(value.value).length : null;
  }
  if (value.type === "ConditionalExpression") {
    return sum(moduleClassCount(value.consequent, sourceCode, filtered), moduleClassCount(value.alternate, sourceCode, filtered));
  }
  if (value.type === "LogicalExpression") {
    const right = moduleClassCount(value.right, sourceCode, filtered);
    if (value.operator !== "&&") return sum(moduleClassCount(value.left, sourceCode, filtered), right);
    // Templates, concatenation and unfiltered joins stringify false. Only filter(Boolean) drops it like cn().
    return filtered && isBoolean(value.left) ? right : null;
  }
  if (value.type !== "MemberExpression" || value.object.type !== "Identifier" || (value.computed && !staticString(value.property))) return null;
  const definition = findVariable(sourceCode.getScope(value.object), value.object.name)?.defs[0];
  const source = definition?.type === "ImportBinding" ? definition.parent : null;
  return source?.type === "ImportDeclaration" && CSS_MODULE_RE.test(source.source.value) ? 0 : null;
}

// Whether the value is a boolean: `cn` may not accept the type of any other `&&` operand.
function isBoolean(node: Node): boolean {
  return (node.type === "UnaryExpression" && node.operator === "!") ||
    (node.type === "BinaryExpression" && COMPARISON_RE.test(node.operator));
}

function sum(left: number | null, right: number | null): number | null {
  return left === null || right === null ? null : left + right;
}
