/** @fileoverview _shadcn-composite-matches — prove installed Skeleton, Separator, or exact class matches. */

import { resolve } from "node:path";

import type { Context, ESTree } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

import { componentModuleCandidates, fileFingerprint, findShadcnProject, isWithin, moduleExports, realpathOrOriginal } from "./_shadcn-project.js";
import { componentShapeSignatures, shapeTokens } from "./_shadcn-shapes.js";

export function shadcnConsumerUiRoot(context: Context): string | null {
  const file = { filename: context.filename, cwd: context.cwd };
  if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) return null;
  const filename = resolve(context.cwd, context.filename);
  const uiRoot = findShadcnProject(filename)?.uiRoot ?? null;
  return uiRoot === null || isWithin(uiRoot, realpathOrOriginal(filename)) ? null : uiRoot;
}

type CompositeMatch =
  | { readonly messageId: "skeleton" | "separator" }
  | { readonly messageId: "baseClassCopy"; readonly data: { readonly component: string; readonly classes: string } };

const SIGNATURES_PER_FILE = new WeakMap<ESTree.Program, Map<string, ReturnType<typeof componentShapeSignatures>>>();

export function matchShadcnComposite(
  uiRoot: string,
  node: ESTree.JSXElement,
  tag: string,
  classes: ReadonlySet<string>,
  program?: ESTree.Program,
): CompositeMatch | null {
  if (isSkeleton(classes) && !requiresInlineContent(node) && hasShadcnComponent(uiRoot, "skeleton", "Skeleton")) {
    return { messageId: "skeleton" };
  }
  if (isSeparator(node, tag, classes) && hasShadcnComponent(uiRoot, "separator", "Separator")) {
    return { messageId: "separator" };
  }
  if (shapeTokens(classes).length < 3) return null;
  const match = signaturesForFile(uiRoot, program).find((signature) => signature.classes.every((token) => classes.has(token)));
  return match === undefined ? null : {
    messageId: "baseClassCopy",
    data: { component: match.names.join(" or "), classes: match.classes.join(" ") },
  };
}

function signaturesForFile(uiRoot: string, program?: ESTree.Program): ReturnType<typeof componentShapeSignatures> {
  if (program === undefined) return componentShapeSignatures(uiRoot);
  let byRoot = SIGNATURES_PER_FILE.get(program);
  if (byRoot === undefined) {
    byRoot = new Map();
    SIGNATURES_PER_FILE.set(program, byRoot);
  }
  let cached = byRoot.get(uiRoot);
  if (cached === undefined) {
    cached = componentShapeSignatures(uiRoot);
    byRoot.set(uiRoot, cached);
  }
  return cached;
}

const INLINE_PARENTS: ReadonlySet<string> = new Set(["a", "button", "Button", "label", "p", "span", "strong", "em", "small"]);

export function hasShadcnComponent(uiRoot: string, moduleName: string, exportName: string): boolean {
  return componentModuleCandidates(uiRoot, moduleName).some((path) => {
    const fingerprint = fileFingerprint(path);
    return !fingerprint.endsWith(":missing") && !fingerprint.endsWith(":excluded") &&
      isWithin(uiRoot, realpathOrOriginal(path)) && moduleExports(path, exportName);
  });
}

function isSkeleton(classes: ReadonlySet<string>): boolean {
  return classes.has("animate-pulse") && [...classes].some((token) =>
    token === "bg-muted" || token === "bg-accent" || /^bg-muted\/\d+$/u.test(token));
}

function requiresInlineContent(node: ESTree.JSXElement): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "JSXElement") {
      const { name } = parent.openingElement;
      return name.type === "JSXIdentifier" && INLINE_PARENTS.has(name.name);
    }
    if (parent.type === "ArrowFunctionExpression" || parent.type === "FunctionExpression" || parent.type === "FunctionDeclaration") break;
  }
  return false;
}

function isSeparator(node: ESTree.JSXElement, tag: string, classes: ReadonlySet<string>): boolean {
  if (tag === "hr") return true;
  if ((tag !== "div" && tag !== "span") || classes.has("absolute") || classes.has("fixed") ||
    !classes.has("bg-border") || !(classes.has("h-px") || classes.has("w-px"))) return false;
  return node.children.every((child) =>
    child.type === "JSXText" ? child.value.trim() === "" :
      child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression"
  ) && !node.openingElement.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute" ||
    attribute.name.type === "JSXIdentifier" && (attribute.name.name === "children" || attribute.name.name === "dangerouslySetInnerHTML"));
}
