/** @fileoverview _shadcn-shapes — derive shared component shape signatures from their local implementations. */

import { readdirSync } from "node:fs";
import { join } from "node:path";

import type { ESTree, Node } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { unconditionalClasses } from "../utils/jsx-class-names.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { classTokens, tailwindVariantPrefix } from "../utils/tailwind.js";

import { fileFingerprint, parseModuleSource, readSmallRegularFile } from "./_shadcn-project.js";

interface ShapeSignature {
  readonly classes: readonly string[];
  readonly names: readonly string[];
}

interface ModuleShapes {
  readonly fingerprint: string;
  readonly shapes: readonly ShapeSignature[];
}

const MODULE_SHAPES = new Map<string, ModuleShapes>();
const ROOT_SIGNATURES = new Map<string, { readonly fingerprint: string; readonly signatures: readonly ShapeSignature[] }>();
const SHAPE_TOKEN = /^(?:rounded(?:-.+)?|border(?:-(?:\d+|[trblxyse](?:-\d+)?))?|p[xytrblse]?-\d+(?:\.\d+)?|shadow(?:-(?:2xs|xs|sm|md|lg|xl|2xl|none|inner))?)$/u;
const POSSIBLE_SHAPE_TOKEN = /(?:rounded(?:-[^\s"'`{}()]+)?|border(?:-(?:\d+|[trblxyse](?:-\d+)?))?|p[xytrblse]?-\d+(?:\.\d+)?|shadow(?:-(?:2xs|xs|sm|md|lg|xl|2xl|none|inner))?)/gu;

export function shapeTokens(classes: Iterable<string>): readonly string[] {
  return [...new Set([...classes].filter((token) => tailwindVariantPrefix(token) === "" && SHAPE_TOKEN.test(token)))].sort();
}

export function componentShapeSignatures(uiRoot: string): readonly ShapeSignature[] {
  const files = componentFiles(uiRoot);
  const fingerprint = files.map(fileFingerprint).join("|");
  const cached = ROOT_SIGNATURES.get(uiRoot);
  if (cached?.fingerprint === fingerprint) return cached.signatures;

  const groups = new Map<string, { classes: readonly string[]; names: Set<string> }>();
  for (const path of files) {
    for (const { classes, names } of moduleShapes(path)) {
      const key = classes.join(" ");
      const group = groups.get(key) ?? { classes, names: new Set<string>() };
      for (const name of names) group.names.add(name);
      groups.set(key, group);
    }
  }
  const signatures = [...groups.values()].map(({ classes, names }) => ({ classes, names: [...names].sort() }))
    .sort((left, right) => right.classes.length - left.classes.length);
  ROOT_SIGNATURES.set(uiRoot, { fingerprint, signatures });
  return signatures;
}

function componentFiles(uiRoot: string): readonly string[] {
  try {
    return readdirSync(uiRoot, { withFileTypes: true })
      .filter((entry) => entry.isFile() && /\.[jt]sx$/u.test(entry.name) && !/\.(?:test|spec|stories|generated)\./u.test(entry.name))
      .map((entry) => join(uiRoot, entry.name))
      .sort();
  } catch {
    // eslint-disable-next-line @sarj/no-sentinel-return-on-catch -- Component discovery is optional and an unreadable UI directory proves no signatures.
    return [];
  }
}

function moduleShapes(path: string): readonly ShapeSignature[] {
  const fingerprint = fileFingerprint(path);
  const cached = MODULE_SHAPES.get(path);
  if (cached?.fingerprint === fingerprint) return cached.shapes;
  const source = readSmallRegularFile(path);
  // Formatting can parenthesize a component's root expression.
  const program = source === null || (!source.includes("className") && !source.includes("cva")) || !mayHaveThreeShapeTokens(source)
    ? null
    : parseModuleSource({ path, source, options: { preserveParens: false } });
  const shapes = program === null ? [] : shapesFromModule(program);
  MODULE_SHAPES.set(path, { fingerprint, shapes });
  return shapes;
}

function mayHaveThreeShapeTokens(source: string): boolean {
  if (source.includes("+") || source.includes("${") || source.includes("\\u")) return true;
  const seen = new Set<string>();
  for (const match of source.matchAll(POSSIBLE_SHAPE_TOKEN)) {
    seen.add(match[0]);
    if (seen.size >= 3) return true;
  }
  return false;
}

function shapesFromModule(program: ESTree.Program): readonly ShapeSignature[] {
  const declarations = new Map<string, Node>();
  for (const statement of program.body) {
    const node = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (node?.type === "FunctionDeclaration" && node.id !== null) declarations.set(node.id.name, node);
    if (node?.type !== "VariableDeclaration") continue;
    for (const { id, init } of node.declarations) {
      if (id.type === "Identifier" && init !== null) declarations.set(id.name, unwrapExpression(init));
    }
  }

  const cvaNames = cvaImportNames(program);
  const variants = new Map<string, readonly string[]>();
  for (const [name, node] of declarations) {
    if (node.type === "CallExpression" && node.callee.type === "Identifier" && cvaNames.has(node.callee.name)) {
      variants.set(name, defaultCvaClasses(node));
    }
  }

  return localComponentExports(program).flatMap(({ local, exported }) => {
    const declaration = declarations.get(local);
    if (declaration === undefined || !/^[A-Z]/u.test(exported)) return [];
    const classes = shapeTokens(componentRootClasses(declaration, variants));
    return classes.length < 3 ? [] : [{ classes, names: [exported] }];
  });
}

function cvaImportNames(program: ESTree.Program): ReadonlySet<string> {
  return new Set(program.body.flatMap((statement) =>
    statement.type === "ImportDeclaration" && statement.source.value === "class-variance-authority" && statement.importKind !== "type"
      ? statement.specifiers.flatMap((specifier) =>
        specifier.type === "ImportSpecifier" && specifier.importKind !== "type" &&
        specifier.imported.type === "Identifier" && specifier.imported.name === "cva" ? [specifier.local.name] : [])
      : []));
}

function localComponentExports(program: ESTree.Program): readonly { readonly local: string; readonly exported: string }[] {
  return program.body.flatMap((statement) => {
    if (statement.type !== "ExportNamedDeclaration" || statement.exportKind === "type" || statement.source != null) return [];
    const declaration = statement.declaration;
    if (declaration?.type === "FunctionDeclaration" && declaration.id !== null) {
      return [{ local: declaration.id.name, exported: declaration.id.name }];
    }
    if (declaration?.type === "VariableDeclaration") {
      return declaration.declarations.flatMap(({ id }) =>
        id.type === "Identifier" ? [{ local: id.name, exported: id.name }] : []);
    }
    return statement.specifiers.flatMap((specifier) =>
      specifier.exportKind !== "type" && specifier.local.type === "Identifier" && specifier.exported.type === "Identifier"
        ? [{ local: specifier.local.name, exported: specifier.exported.name }] : []);
  });
}

function objectProperties(node: Node | undefined | null): readonly ESTree.ObjectProperty[] {
  const expression = node == null ? null : unwrapExpression(node);
  return expression?.type === "ObjectExpression"
    ? expression.properties.flatMap((property) => property.type === "Property" ? [property] : [])
    : [];
}

function objectValue(node: Node | undefined | null, key: string): Node | undefined {
  return objectProperties(node).findLast((property) => getPropertyName(property) === key)?.value;
}

function defaultCvaClasses(call: ESTree.CallExpression): readonly string[] {
  const [base, settings] = call.arguments;
  const variants = objectValue(settings, "variants");
  const defaults = objectProperties(objectValue(settings, "defaultVariants"));
  return [
    ...classTokens(staticString(base) ?? ""),
    ...defaults.flatMap((property) => {
      const group = getPropertyName(property);
      const choice = unwrapExpression(property.value);
      if (group === null || choice.type !== "Literal" || choice.value === null) return [];
      return classTokens(staticString(objectValue(objectValue(variants, group), String(choice.value))) ?? "");
    }),
  ];
}

function componentRootClasses(
  node: Node,
  variants: ReadonlyMap<string, readonly string[]>,
): readonly string[] {
  if (node.type !== "FunctionDeclaration" && node.type !== "FunctionExpression" && node.type !== "ArrowFunctionExpression") return [];
  const rendered = node.body === null ? null : rootExpression(node.body);
  if (rendered?.type === "JSXElement") {
    const attribute = rendered.openingElement.attributes.findLast((entry) =>
      entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && entry.name.name === "className");
    const value = attribute?.type === "JSXAttribute" ? attribute.value : null;
    return renderClasses(value?.type === "JSXExpressionContainer" ? value.expression : value, variants);
  }
  if (rendered?.type !== "CallExpression" || rendered.callee.type !== "Identifier" || rendered.callee.name !== "useRender") return [];
  return useRenderClasses(rendered, node.body, variants);
}

function rootExpression(body: Node): Node | null {
  if (body.type !== "BlockStatement") return unwrapExpression(body);
  const statement = body.body.findLast((candidate) => candidate.type === "ReturnStatement");
  return statement?.type === "ReturnStatement" && statement.argument !== null ? unwrapExpression(statement.argument) : null;
}

function useRenderClasses(
  call: ESTree.CallExpression,
  body: Node | null,
  variants: ReadonlyMap<string, readonly string[]>,
): readonly string[] {
  const props = objectValue(call.arguments[0], "props");
  const initial = objectValue(props, "className");
  if (initial !== undefined) return renderClasses(initial, variants);
  if (body?.type !== "BlockStatement" || props?.type !== "CallExpression" ||
    props.callee.type !== "Identifier" || props.callee.name !== "mergeProps") return [];
  const [base] = props.arguments;
  if (base?.type !== "Identifier") return renderClasses(objectValue(base, "className") ?? null, variants);
  const declaration = body.body.flatMap((statement) =>
    statement.type === "VariableDeclaration" ? statement.declarations : []
  ).find(({ id }) => id.type === "Identifier" && id.name === base.name);
  return renderClasses(objectValue(declaration?.init, "className") ?? null, variants);
}

function renderClasses(
  expression: Node | null,
  variants: ReadonlyMap<string, readonly string[]>,
): readonly string[] {
  if (expression === null) return [];
  const tokens = [...unconditionalClasses(expression)];
  const node = unwrapExpression(expression);
  if (node.type !== "CallExpression") return tokens;
  const direct = namedVariantClass(node, variants);
  if (direct !== null) return [...tokens, ...direct];
  if (node.callee.type !== "Identifier" || !["cn", "clsx", "cx", "twMerge"].includes(node.callee.name)) return tokens;
  forEachOwnAstChild(node, (child) => {
    if (child.type !== "CallExpression") return;
    tokens.push(...(namedVariantClass(child, variants) ?? []));
  }, (key) => key === "arguments");
  return tokens;
}

function namedVariantClass(
  call: ESTree.CallExpression,
  variants: ReadonlyMap<string, readonly string[]>,
): readonly string[] | null {
  return call.callee.type === "Identifier" ? variants.get(call.callee.name) ?? null : null;
}
