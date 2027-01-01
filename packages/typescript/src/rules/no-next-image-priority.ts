/** @fileoverview no-next-image-priority — report the deprecated `priority` prop on `next/image` in Next.js 16 and later. */

import { existsSync, lstatSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

import type { Fix, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type Scope, type SourceCode, tsVariable } from "../types.js";
import { isErasedExpression, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-next-image-priority";
const NEXT_IMAGE_MODULE = "next/image";
const NEXT_16 = 16;
const INTRINSIC_JSX_TAG = /^[a-z]/u;
const MANIFEST_NEXT = new Map<string, { readonly fingerprint: string; readonly specs: readonly string[] }>();
const VERSION_TOKEN = /^(?:\^|~|>=|=|>)?v?(?<major>\d+)(?:\.(?<minor>\d+|x|\*))?(?:\.(?<patch>\d+|x|\*))?(?<prerelease>-[^\s+]*)?(?:\+[^\s]*)?$/iu;
const UPPER_TOKEN = /^(?:<=|<|!=)v?\d+(?:\.(?:\d+|x|\*))?(?:\.(?:\d+|x|\*))?(?:-[^\s+]*)?(?:\+[^\s]*)?$/iu;
const HYPHEN_BOUND = /^v?(?<major>\d+)(?:\.(?<minor>\d+|x|\*))?(?:\.(?<patch>\d+|x|\*))?(?<prerelease>-[^\s+]*)?(?:\+[^\s]*)?$/iu;

interface NextImageBindings {
  readonly imageComponents: Set<string>;
  readonly getImagePropsFns: Set<string>;
  readonly imageNamespaces: Set<string>;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Use `preload` instead of the deprecated `priority` prop on `next/image` in Next.js 16.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      deprecatedPriority:
        "The `priority` prop on `next/image` is deprecated in Next.js 16. Use `preload` for the same behavior, or `loading=\"eager\"` / `fetchPriority=\"high\"` when a `<link rel=\"preload\">` tag is unnecessary.",
      priorityWithPreload:
        "Remove `priority`: Next.js 16 rejects passing both `priority` and `preload` to `next/image`.",
    },
  },
  createOnce(context) {
    const bindings: NextImageBindings = {
      imageComponents: new Set(),
      getImagePropsFns: new Set(),
      imageNamespaces: new Set(),
    };
    let hasNextImageImport = false;

    return {
      before(): boolean | void {
        bindings.imageComponents.clear();
        bindings.getImagePropsFns.clear();
        bindings.imageNamespaces.clear();
        hasNextImageImport = false;
        if (!declaresNextMajorAtLeast(context.filename, NEXT_16)) return false;
      },
      Program(program): void {
        collectNextImageBindings(program, bindings);
        hasNextImageImport =
          bindings.imageComponents.size > 0 ||
          bindings.getImagePropsFns.size > 0 ||
          bindings.imageNamespaces.size > 0;
      },
      JSXOpeningElement(opening): void {
        if (!hasNextImageImport || !isNextImageElement(opening, bindings, context.sourceCode)) return;
        const hasPreload = opening.attributes.some(
          (attribute) => attribute.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" && attribute.name.name === "preload",
        );
        const hasSpread = opening.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute");
        for (const attribute of opening.attributes) {
          if (attribute.type !== "JSXAttribute" || attribute.name.type !== "JSXIdentifier" || attribute.name.name !== "priority") {
            continue;
          }
          const fix: ((fixer: Fixer) => Fix) | null =
            hasPreload || hasSpread ? null : (fixer) => fixer.replaceText(attribute.name, "preload");
          context.report({
            node: attribute.name,
            messageId: hasPreload ? "priorityWithPreload" : "deprecatedPriority",
            ...(fix !== null && { fix }),
          });
        }
      },
      CallExpression(call): void {
        if (!hasNextImageImport || !isGetImagePropsCall(call, bindings, context.sourceCode)) return;
        const firstArg = call.arguments[0];
        if (firstArg === undefined || firstArg.type === "SpreadElement") return;
        const options = unwrapExpression(firstArg);
        if (options.type !== "ObjectExpression") return;
        const hasPreload = options.properties.some(
          (property) => property.type === "Property" && getPropertyName(property) === "preload",
        );
        const hasPreloadValue = options.properties.some(
          (property) =>
            property.type === "Property" &&
            (property.kind === "init" || property.kind === "get") &&
            getPropertyName(property) === "preload",
        );
        const hasDynamicKeyOrSpread = options.properties.some(
          (property) =>
            property.type === "SpreadElement" ||
            (property.type === "Property" && property.computed && getPropertyName(property) === null),
        );
        for (const property of options.properties) {
          if (
            property.type !== "Property" ||
            (property.kind !== "init" && property.kind !== "get") ||
            getPropertyName(property) !== "priority"
          ) {
            continue;
          }
          const fix = hasPreload || hasDynamicKeyOrSpread ? null : objectPropertyFix(property);
          context.report({
            node: property.key,
            messageId: hasPreloadValue ? "priorityWithPreload" : "deprecatedPriority",
            ...(fix !== null && { fix }),
          });
        }
      },
    };
  },
});

function collectNextImageBindings(program: ESTree.Program, bindings: NextImageBindings): void {
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || statement.importKind === "type" || statement.source.value !== NEXT_IMAGE_MODULE) {
      continue;
    }
    for (const specifier of statement.specifiers) {
      recordSpecifier(specifier, bindings);
    }
  }
}

function recordSpecifier(specifier: ESTree.ImportDeclarationSpecifier, bindings: NextImageBindings): void {
  if (specifier.type === "ImportDefaultSpecifier") {
    bindings.imageComponents.add(specifier.local.name);
    return;
  }
  if (specifier.type === "ImportNamespaceSpecifier") {
    bindings.imageNamespaces.add(specifier.local.name);
    return;
  }
  if (specifier.importKind === "type") return;
  const exported = specifier.imported.type === "Identifier" ? specifier.imported.name : specifier.imported.value;
  if (exported === "default") bindings.imageComponents.add(specifier.local.name);
  if (exported === "getImageProps") bindings.getImagePropsFns.add(specifier.local.name);
}

function isNextImageElement(opening: ESTree.JSXOpeningElement, bindings: NextImageBindings, sourceCode: SourceCode): boolean {
  const { name } = opening;
  if (name.type === "JSXIdentifier") {
    return (
      !INTRINSIC_JSX_TAG.test(name.name) &&
      bindings.imageComponents.has(name.name) &&
      isNextImageBinding(opening, name.name, sourceCode)
    );
  }
  if (
    name.type === "JSXMemberExpression" &&
    name.object.type === "JSXIdentifier" &&
    name.property.type === "JSXIdentifier" &&
    name.property.name === "default"
  ) {
    return bindings.imageNamespaces.has(name.object.name) && isNextImageBinding(opening, name.object.name, sourceCode);
  }
  return false;
}

function isGetImagePropsCall(call: ESTree.CallExpression, bindings: NextImageBindings, sourceCode: SourceCode): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier") {
    return bindings.getImagePropsFns.has(callee.name) && isNextImageBinding(callee, callee.name, sourceCode);
  }
  if (callee.type === "MemberExpression" && getPropertyName(callee) === "getImageProps") {
    const object = unwrapChain(callee.object);
    return object.type === "Identifier" && bindings.imageNamespaces.has(object.name) && isNextImageBinding(object, object.name, sourceCode);
  }
  return false;
}

function unwrapChain(node: Node): Node {
  let current = node;
  while (isErasedExpression(current) || current.type === "ChainExpression") {
    current = current.expression;
  }
  return current;
}

function isNextImageBinding(node: Node, name: string, sourceCode: SourceCode): boolean {
  let scope: Scope | null = sourceCode.getScope(node);
  while (scope !== null) {
    const raw = scope.set.get(name);
    if (raw !== undefined) {
      const binding = tsVariable(raw);
      if (binding.isValueVariable) return isNextImageVariable(binding);
    }
    scope = scope.upper;
  }
  return false;
}

function isNextImageVariable(binding: ReturnType<typeof tsVariable>): boolean {
  let fromNextImage = false;
  for (const def of binding.defs) {
    if (def.type !== "ImportBinding") {
      if (def.isVariableDefinition) return false;
      continue;
    }
    const declaration = def.parent;
    if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type" || declaration.source.value !== NEXT_IMAGE_MODULE) {
      if (def.isVariableDefinition) return false;
      continue;
    }
    if (def.node.type === "ImportSpecifier" && def.node.importKind === "type") continue;
    fromNextImage = true;
  }
  return fromNextImage;
}

function objectPropertyFix(property: ESTree.ObjectProperty | ESTree.ObjectMethodProperty): ((fixer: Fixer) => Fix) | null {
  if (property.kind !== "init" || property.method || property.computed) return null;
  if (property.shorthand && property.key.type === "Identifier") {
    return (fixer) => fixer.insertTextBefore(property.key, "preload: ");
  }
  if (property.key.type === "Identifier") {
    return (fixer) => fixer.replaceText(property.key, "preload");
  }
  if (property.key.type === "Literal" && typeof property.key.value === "string") {
    const quote = property.key.raw?.startsWith("'") ? "'" : '"';
    return (fixer) => fixer.replaceText(property.key, `${quote}preload${quote}`);
  }
  return null;
}

function declaresNextMajorAtLeast(filename: string, minimumMajor: number): boolean {
  const lookup = nearestNextSpecs(filename);
  if (!lookup.ok || lookup.specs.length === 0) return false;
  return lookup.specs.every((spec) => rangeRequiresMajorAtLeast(spec, minimumMajor));
}

type ManifestLookup =
  | { readonly ok: true; readonly specs: readonly string[] }
  | { readonly ok: false };

function nearestNextSpecs(filename: string): ManifestLookup {
  let directory = dirname(resolve(filename));
  for (;;) {
    const manifestPath = join(directory, "package.json");
    if (existsSync(manifestPath)) return manifestNextSpecs(manifestPath);
    const parent = dirname(directory);
    if (parent === directory) return { ok: false };
    directory = parent;
  }
}

function manifestNextSpecs(manifestPath: string): ManifestLookup {
  try {
    const stat = lstatSync(manifestPath);
    const fingerprint = `${stat.size}:${stat.mtimeMs}`;
    const cached = MANIFEST_NEXT.get(manifestPath);
    if (cached?.fingerprint === fingerprint) return { ok: true, specs: cached.specs };
    const manifest: unknown = JSON.parse(readFileSync(manifestPath, "utf8"));
    const specs: string[] = [];
    if (typeof manifest === "object" && manifest !== null) {
      for (const section of ["dependencies", "devDependencies", "peerDependencies"] as const) {
        const bag = (manifest as Record<string, unknown>)[section];
        if (typeof bag === "object" && bag !== null) {
          const value = (bag as Record<string, unknown>)["next"];
          if (typeof value === "string") specs.push(value);
        }
      }
    }
    MANIFEST_NEXT.set(manifestPath, { fingerprint, specs });
    return { ok: true, specs };
  } catch {
    return { ok: false };
  }
}

function rangeRequiresMajorAtLeast(spec: string, minimumMajor: number): boolean {
  const branches = spec.split("||");
  for (const rawBranch of branches) {
    const branch = rawBranch.trim();
    if (branch === "" || !branchRequiresMajorAtLeast(branch, minimumMajor)) return false;
  }
  return branches.length > 0;
}

function branchRequiresMajorAtLeast(branch: string, minimumMajor: number): boolean {
  const hyphen = branch.split(/\s+-\s+/u);
  if (hyphen.length > 2) return false;
  if (hyphen.length === 2) {
    const [low = "", high = ""] = hyphen;
    return HYPHEN_BOUND.test(high) && tokenMeetsMajor(low, HYPHEN_BOUND, minimumMajor);
  }
  const normalized = branch.replaceAll(/(>=|<=|!=|>|<|=|\^|~)\s+/gu, "$1");
  let hasLowerBound = false;
  for (const token of normalized.split(/\s+/u)) {
    if (token.startsWith("<") || token.startsWith("!=")) {
      if (!UPPER_TOKEN.test(token)) return false;
      continue;
    }
    if (!tokenMeetsMajor(token, VERSION_TOKEN, minimumMajor)) return false;
    hasLowerBound = true;
  }
  return hasLowerBound;
}

function tokenMeetsMajor(token: string, pattern: RegExp, minimumMajor: number): boolean {
  const groups = pattern.exec(token)?.groups;
  if (groups === undefined) return false;
  const major = Number(groups["major"]);
  if (major > minimumMajor) return true;
  if (major < minimumMajor) return false;
  const { minor, patch, prerelease } = groups;
  const isZeroZeroPrerelease =
    prerelease !== undefined &&
    (minor === undefined || minor === "0") &&
    (patch === undefined || patch === "0");
  return !isZeroZeroPrerelease;
}
