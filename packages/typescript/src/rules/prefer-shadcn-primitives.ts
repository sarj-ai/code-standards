/**
 * @fileoverview prefer-shadcn-primitives — visible application UI should use shared shadcn primitives.
 *
 * Port of the 18.x `prefer-shadcn-primitives` rule. The rule is untyped,
 * so the port covers all of it. Project detection parses primitive modules
 * with `oxc-parser` (Oxlint's own parser, loaded at runtime) instead of
 * `@typescript-eslint/typescript-estree`; a module that cannot be parsed, or a
 * missing parser, fails closed exactly like the original's parse error path.
 */

import { join } from "node:path";

import { defineRule, type ESTree, type Node } from "../types.js";
import { isErasedExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

import { componentModuleCandidates, fileFingerprint, findShadcnProject, isWithin, moduleExports, realpathOrOriginal } from "./_shadcn-project.js";

const NAME = "prefer-shadcn-primitives";

interface RuleOptions {
  readonly assumeAvailable?: boolean;
  readonly detectProjectPrimitives?: boolean;
}

const RAW_PRIMITIVES = {
  button: { capability: "Button", replacement: "Button" },
  dialog: { capability: "Dialog", replacement: "Dialog or AlertDialog family" },
  input: { capability: "Input", replacement: "Input" },
  label: { capability: "Label", replacement: "Label" },
  progress: { capability: "Progress", replacement: "Progress" },
  select: { capability: "Select", replacement: "Select family" },
  table: { capability: "Table", replacement: "Table family" },
  textarea: { capability: "Textarea", replacement: "Textarea" },
} as const;

const CAPABILITIES = {
  Button: "button",
  Checkbox: "checkbox",
  Dialog: "dialog",
  Input: "input",
  Label: "label",
  Progress: "progress",
  RadioGroup: "radio-group",
  Select: "select",
  Table: "table",
  Textarea: "textarea",
} as const;

type RawPrimitive = keyof typeof RAW_PRIMITIVES;
type PrimitiveCapability = keyof typeof CAPABILITIES;

const LABELABLE_ELEMENTS: ReadonlySet<string> = new Set([
  "button",
  "input",
  "meter",
  "output",
  "progress",
  "select",
  "textarea",
]);

const SHARED_PRIMITIVE_IMPLEMENTATION_RE =
  /(?:^|\/)components\/ui(?:\/|$)/i;
const SHARED_PRIMITIVE_IMPORT_RE = /(?:^|\/)components\/ui\/([^/]+)$/i;
const AMBIGUOUS_INPUT_TYPES: ReadonlySet<string> = new Set([
  "button",
  "color",
  "image",
  "range",
  "reset",
  "submit",
]);

interface ProjectPrimitives {
  readonly available: ReadonlySet<PrimitiveCapability>;
  readonly uiRoot: string | null;
}

interface Replacement {
  readonly capability: PrimitiveCapability;
  readonly replacement: string;
}

interface CachedProjectPrimitives {
  readonly fingerprint: string;
  readonly value: ProjectPrimitives;
}

const PROJECT_PRIMITIVES_CACHE = new Map<string, CachedProjectPrimitives>();

function detectProjectPrimitives(
  filename: string,
  requested: ReadonlySet<PrimitiveCapability>,
): ProjectPrimitives {
  const project = findShadcnProject(filename);
  if (project === null) return { available: new Set(), uiRoot: null };
  const { packageRoot, uiRoot } = project;

  const moduleCandidates = new Map<PrimitiveCapability, readonly string[]>();
  for (const [capability, moduleName] of Object.entries(CAPABILITIES) as Array<
    [PrimitiveCapability, string]
  >) {
    if (!requested.has(capability)) continue;
    moduleCandidates.set(capability, componentModuleCandidates(uiRoot, moduleName));
  }
  const fingerprint = [
    join(packageRoot, "components.json"),
    join(packageRoot, "tsconfig.json"),
    join(packageRoot, "jsconfig.json"),
    ...[...moduleCandidates.values()].flat(),
  ].map(fileFingerprint).join("|");
  const cacheKey = `${packageRoot}:${[...requested].sort().join(",")}`;
  const cached = PROJECT_PRIMITIVES_CACHE.get(cacheKey);
  if (cached?.fingerprint === fingerprint) return cached.value;

  const available = new Set<PrimitiveCapability>();
  for (const [capability, candidates] of moduleCandidates) {
    if (
      candidates.some(
        (candidate) => moduleExports(candidate, capability),
      )
    ) {
      available.add(capability);
    }
  }
  const value = { available, uiRoot } as const;
  PROJECT_PRIMITIVES_CACHE.set(cacheKey, { fingerprint, value });
  return value;
}

function rawElementName(
  node: ESTree.JSXOpeningElement,
): RawPrimitive | null {
  if (node.name.type !== "JSXIdentifier") return null;
  const name = node.name.name;
  return Object.hasOwn(RAW_PRIMITIVES, name)
    ? (name as RawPrimitive)
    : null;
}

type StaticAttribute =
  | { readonly kind: "known"; readonly value: string }
  | { readonly kind: "missing" }
  | { readonly kind: "unknown" };

function effectiveAttribute(
  node: ESTree.JSXOpeningElement,
  attributeName: string,
): StaticAttribute {
  for (const attribute of node.attributes.toReversed()) {
    if (attribute.type === "JSXSpreadAttribute") {
      return { kind: "unknown" };
    }
    if (
      attribute.name.type !== "JSXIdentifier" ||
      attribute.name.name !== attributeName
    ) {
      continue;
    }
    const value = staticString(attribute.value);
    return value === null
      ? { kind: "unknown" }
      : { kind: "known", value };
  }
  return { kind: "missing" };
}

function staticString(value: ESTree.JSXAttribute["value"]): string | null {
  if (value?.type === "Literal") {
    return typeof value.value === "string" ? value.value : null;
  }
  if (value?.type !== "JSXExpressionContainer") return null;
  return staticExpressionString(value.expression);
}

function staticExpressionString(
  expression: ESTree.Expression | ESTree.JSXEmptyExpression,
): string | null {
  if (expression.type === "Literal") {
    return typeof expression.value === "string" ? expression.value : null;
  }
  if (expression.type === "TemplateLiteral") {
    let value = expression.quasis[0]?.value.cooked ?? "";
    for (const [index, substitution] of expression.expressions.entries()) {
      const staticSubstitution = staticExpressionString(substitution);
      if (staticSubstitution === null) return null;
      value += staticSubstitution;
      value += expression.quasis[index + 1]?.value.cooked ?? "";
    }
    return value;
  }
  return isErasedExpression(expression) ? staticExpressionString(expression.expression) : null;
}

function isLabelableElement(node: ESTree.JSXElement): boolean {
  if (node.openingElement.name.type !== "JSXIdentifier") {
    return false;
  }
  const name = node.openingElement.name.name;
  if (!LABELABLE_ELEMENTS.has(name)) return false;
  if (name !== "input") return true;
  const typeAttribute = effectiveAttribute(node.openingElement, "type");
  if (typeAttribute.kind === "unknown") return false;
  return !(
    typeAttribute.kind === "known" &&
    typeAttribute.value.toLowerCase() === "hidden"
  );
}

function containsLabelableElement(
  node: ESTree.JSXElement | ESTree.JSXFragment,
): boolean {
  return node.children.some((child) => {
    if (child.type === "JSXElement") {
      return isLabelableElement(child) || containsLabelableElement(child);
    }
    if (child.type === "JSXFragment") {
      return containsLabelableElement(child);
    }
    return false;
  });
}

function isStaticallyAssociatedLabel(node: ESTree.JSXOpeningElement): boolean {
  const htmlFor = effectiveAttribute(node, "htmlFor");
  if (htmlFor.kind === "known" && htmlFor.value.trim().length > 0) return true;
  return (
    node.parent.type === "JSXElement" &&
    containsLabelableElement(node.parent)
  );
}

function replacementFor(
  node: ESTree.JSXOpeningElement,
  element: RawPrimitive,
): Replacement | null {
  if (element === "select" && mayHaveBooleanAttribute(node, "multiple")) return null;
  if (element !== "input") return RAW_PRIMITIVES[element];
  const typeAttribute = effectiveAttribute(node, "type");
  if (typeAttribute.kind === "unknown") return null;
  const inputType =
    typeAttribute.kind === "known" ? typeAttribute.value.toLowerCase() : "text";
  if (inputType === "hidden" || inputType === "file") return null;
  if (inputType === "checkbox") {
    return { capability: "Checkbox", replacement: "Checkbox" };
  }
  if (inputType === "radio") {
    return { capability: "RadioGroup", replacement: "RadioGroup family" };
  }
  if (AMBIGUOUS_INPUT_TYPES.has(inputType)) return null;
  return RAW_PRIMITIVES.input;
}

function mayHaveBooleanAttribute(node: ESTree.JSXOpeningElement, name: string): boolean {
  for (const attribute of node.attributes.toReversed()) {
    if (attribute.type === "JSXSpreadAttribute") return true;
    if (attribute.name.type !== "JSXIdentifier" || attribute.name.name !== name) continue;
    return !(attribute.value?.type === "JSXExpressionContainer" &&
      attribute.value.expression.type === "Literal" &&
      attribute.value.expression.value === false);
  }
  return false;
}

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "suggestion",
    docs: {
      description:
        "Require visible raw JSX controls to use the corresponding shared shadcn primitive.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        properties: {
          assumeAvailable: { description: "Assume supported shared UI primitives are available in this project.", type: "boolean" },
          detectProjectPrimitives: { description: "Resolve project-owned UI primitives before recommending replacements.", type: "boolean" },
        },
        additionalProperties: false,
      },
    ],
    messages: {
      preferShadcnPrimitive:
        "Use the shared {{ replacement }} shadcn primitive instead of raw <{{ element }}> markup.",
    },
  },
  createOnce(context) {
    let options: RuleOptions | undefined;
    let detectsProject = false;
    // ESLint rules see one file at a time. Require local proof that the
    // repository actually owns a shadcn primitive tree before prescribing it;
    // otherwise every raw control in a non-shadcn project becomes noise.
    let hasSharedPrimitiveImport = false;
    const importedCapabilities = new Set<PrimitiveCapability>();
    const candidates: Array<{
      readonly capability: PrimitiveCapability;
      readonly element: RawPrimitive;
      readonly node: ESTree.JSXOpeningElement;
      readonly replacement: string;
    }> = [];
    return {
      before() {
        const filename = context.filename.replaceAll("\\", "/");
        const path = { filename: context.filename, cwd: context.cwd };
        if (
          isTestFile(path) ||
          isStoryFile(path) ||
          isGeneratedFile(path, context.sourceCode.text) ||
          SHARED_PRIMITIVE_IMPLEMENTATION_RE.test(filename)
        ) {
          return false;
        }
        options = context.options[0] as RuleOptions | undefined;
        detectsProject = options?.detectProjectPrimitives === true;
        hasSharedPrimitiveImport = false;
        importedCapabilities.clear();
        candidates.length = 0;
        return undefined;
      },
      ImportDeclaration(node: ESTree.ImportDeclaration): void {
        if (typeof node.source.value !== "string") return;
        const match = SHARED_PRIMITIVE_IMPORT_RE.exec(node.source.value);
        if (match?.[1] === undefined) return;
        hasSharedPrimitiveImport = true;
        for (const [capability, moduleName] of Object.entries(CAPABILITIES) as Array<
          [PrimitiveCapability, string]
        >) {
          if (match[1].toLowerCase() === moduleName) importedCapabilities.add(capability);
        }
      },
      JSXOpeningElement(node: ESTree.JSXOpeningElement): void {
        const element = rawElementName(node);
        if (element === null || mayHaveBooleanAttribute(node, "hidden") || hasHiddenAncestor(node) || element === "label" && !isStaticallyAssociatedLabel(node)) return;
        const replacement = replacementFor(node, element);
        if (replacement === null) return;
        candidates.push({ element, node, ...replacement });
      },
      "Program:exit"(): void {
        const requested = new Set(candidates.map(({ capability }) => capability));
        const projectPrimitives = detectsProject && requested.size > 0
          ? detectProjectPrimitives(context.filename, requested)
          : { available: new Set<PrimitiveCapability>(), uiRoot: null };
        if (
          projectPrimitives.uiRoot !== null &&
          isWithin(projectPrimitives.uiRoot, realpathOrOriginal(context.filename))
        ) return;
        for (const { capability, element, node, replacement } of candidates) {
          const available =
            options?.assumeAvailable === true ||
            (detectsProject
              ? projectPrimitives.available.has(capability) || importedCapabilities.has(capability)
              : hasSharedPrimitiveImport);
          if (!available) continue;
          context.report({
            node,
            messageId: "preferShadcnPrimitive",
            data: { element, replacement },
          });
        }
      },
    };
  },
});


/** Same as the original's `getAncestors(node).some(...)` check, without building the ancestor array. */
function hasHiddenAncestor(node: Node): boolean {
  for (let ancestor = parentOf(node); ancestor !== null; ancestor = parentOf(ancestor)) {
    if (ancestor.type === "JSXElement" && mayHaveBooleanAttribute(ancestor.openingElement, "hidden")) return true;
  }
  return false;
}
