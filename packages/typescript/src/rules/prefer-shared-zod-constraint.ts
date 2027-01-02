/**
 * @fileoverview prefer-shared-zod-constraint — name and reuse repeated constrained primitive Zod schemas.
 *
 * Within one module, repeating the same multi-bound, regex, piped, constant-bound, or custom-message
 * primitive Zod schema inline hides a shared domain contract and lets field constraints drift.
 * Across modules of the same package, repeating a high-specificity constrained schema (a specific
 * regular expression, a shared imported binding, or a custom validation message) creates silent copies
 * of the same contract.
 */

import { relative } from "node:path";

import { type Context, defineRule, type ESTree, type Identifier, type Node } from "../types.js";
import { forEachOwnAstChild, isErasedExpression, isFunction, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { HONO_ZOD_OPENAPI } from "../utils/module-names.js";
import { isStoryFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { candidatePaths, type DeclarationIndex, declarationIndex, lineOf, parsedCandidate } from "./_declaration-index.js";
import { importTarget, type ModuleBindings, moduleBindings } from "./_module-bindings.js";
import { isPackageSource, packageRootOf } from "./_package-modules.js";
import { parseModuleSource } from "./_shadcn-project.js";
import { type FunctionNode, patternNames } from "./_syntax-shape.js";
import { NON_SCHEMA_METHODS, ZOD_FIELD_WRAPPERS } from "./_zod-schema.js";

const NAME = "prefer-shared-zod-constraint";
const MIN_INLINE_REPEATS = 3;
const MIN_CROSS_FILE_REGEX_LENGTH = 10;
const MIN_CUSTOM_MESSAGE_LENGTH = 8;
const STATEFUL_REGEX_FLAGS = /[gy]/u;
const STORY_GATES = ["storyTree"] as const;

const TRAILING_WRAPPERS: ReadonlySet<string> = new Set(
  [...ZOD_FIELD_WRAPPERS].filter((method) => method !== "brand"),
);

const NAMESPACED_ZOD_FACTORIES: ReadonlySet<string> = new Set(["coerce", "iso"]);

const PRIMITIVE_ZOD_FACTORIES: ReadonlySet<string> = new Set([
  "base64",
  "base64url",
  "bigint",
  "coerce.bigint",
  "coerce.date",
  "coerce.number",
  "coerce.string",
  "date",
  "email",
  "float32",
  "float64",
  "hash",
  "hex",
  "httpUrl",
  "int",
  "int32",
  "iso.date",
  "iso.datetime",
  "iso.duration",
  "iso.time",
  "number",
  "string",
  "uint32",
  "url",
  "uuid",
  "uuidv4",
  "uuidv6",
  "uuidv7",
]);

const PURE_ZOD_CHECKS: ReadonlySet<string> = new Set([
  "endsWith",
  "finite",
  "gt",
  "gte",
  "includes",
  "int",
  "length",
  "lt",
  "lte",
  "maxLength",
  "maximum",
  "minLength",
  "minimum",
  "multipleOf",
  "negative",
  "nonnegative",
  "nonpositive",
  "normalize",
  "positive",
  "regex",
  "safe",
  "startsWith",
  "step",
  "toLowerCase",
  "toUpperCase",
  "trim",
]);

const CONSTRAINT_METHODS: ReadonlySet<string> = new Set([
  "check",
  "endsWith",
  "finite",
  "gt",
  "gte",
  "includes",
  "int",
  "length",
  "lt",
  "lte",
  "max",
  "min",
  "multipleOf",
  "negative",
  "nonempty",
  "nonnegative",
  "nonpositive",
  "normalize",
  "pipe",
  "positive",
  "regex",
  "safe",
  "startsWith",
  "step",
  "toLowerCase",
  "toUpperCase",
  "trim",
]);

const ZERO_ARG_GENERIC_METHODS: ReadonlySet<string> = new Set([
  "finite",
  "int",
  "negative",
  "nonnegative",
  "nonpositive",
  "normalize",
  "positive",
  "safe",
  "toLowerCase",
  "toUpperCase",
  "trim",
]);

const NUMERIC_FLAG_METHODS: ReadonlySet<string> = new Set(["finite", "int", "safe"]);

const INTEGER_TYPE_FACTORIES: ReadonlySet<string> = new Set([
  "bigint",
  "coerce.bigint",
  "coerce.number",
  "float32",
  "float64",
  "int",
  "int32",
  "number",
  "uint32",
]);

const MESSAGE_BEARING_METHODS: ReadonlySet<string> = new Set([
  "endsWith",
  "gt",
  "gte",
  "includes",
  "length",
  "lt",
  "lte",
  "max",
  "min",
  "multipleOf",
  "regex",
  "startsWith",
  "step",
]);

const MUTATING_MEMBER_METHODS: ReadonlySet<string> = new Set([
  "add",
  "clear",
  "copyWithin",
  "delete",
  "fill",
  "pop",
  "push",
  "reverse",
  "set",
  "shift",
  "sort",
  "splice",
  "unshift",
]);

const SKIPPED_WALK_KEYS: ReadonlySet<string> = new Set([
  "returnType",
  "typeAnnotation",
  "typeArguments",
  "typeParameters",
]);

type LiteralNode = Extract<Node, { type: "Literal" }>;
type UnaryNode = Extract<Node, { type: "UnaryExpression" }>;
type MemberNode = Extract<Node, { type: "MemberExpression" }>;
type ObjectNode = Extract<Node, { type: "ObjectExpression" }>;

interface RuntimeImport {
  readonly source: string;
  readonly imported: string;
}

interface AnalyzedValue {
  readonly key: string;
  readonly maxRegexLength: number;
  readonly hasRegex: boolean;
  readonly hasImported: boolean;
  readonly hasLocalRef: boolean;
  readonly hasConstantRef: boolean;
  readonly maxMessageLength: number;
}

interface CoreMethod {
  readonly name: string;
  readonly argKeys: readonly string[];
  readonly isNumericFlag: boolean;
  readonly hasRegex: boolean;
  readonly maxRegexLength: number;
  readonly hasImported: boolean;
  readonly hasLocalRef: boolean;
  readonly hasConstantRef: boolean;
  readonly maxMessageLength: number;
}

interface ConstraintSpecificity {
  readonly withinFileSpecific: boolean;
  readonly bypassSpecific: boolean;
  readonly crossFileSpecific: boolean;
}

interface ConstraintSite {
  readonly node: ESTree.CallExpression;
  readonly line: number;
  readonly signature: string;
  readonly withinFileSpecific: boolean;
  readonly bypassSpecific: boolean;
  readonly crossFileSpecific: boolean;
  readonly canonicalConstName: string | null;
  readonly isExportedCanonical: boolean;
  readonly shadowedNames: ReadonlySet<string>;
}

interface PeerSiteSummary {
  readonly line: number;
  readonly signature: string;
  readonly isExportedCanonical: boolean;
}

interface PeerModuleConstraints {
  readonly path: string;
  readonly bySignature: ReadonlyMap<string, readonly PeerSiteSummary[]>;
}

interface PeerMatch {
  readonly path: string;
  readonly line: number;
  readonly isExportedCanonical: boolean;
}

interface ZodMethodCall {
  readonly name: string;
  readonly call: ESTree.CallExpression;
}

interface ZodChain {
  readonly factory: string;
  readonly base: ESTree.CallExpression;
  readonly methods: readonly ZodMethodCall[];
}

interface ModuleContext {
  readonly module: ModuleBindings;
  readonly runtimeImports: ReadonlyMap<string, RuntimeImport>;
  readonly mutatedTopNames: ReadonlySet<string>;
  readonly statefulRegexTopNames: ReadonlySet<string>;
}

interface AnalyzedConstraint extends ConstraintSpecificity {
  readonly reportNode: ESTree.CallExpression;
  readonly signature: string;
  readonly hasTrailingWrappers: boolean;
}

type ConstraintIndex = DeclarationIndex<PeerModuleConstraints | null>;

const packageConstraintIndexes = new Map<string, ConstraintIndex>();

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Name and reuse repeated constrained primitive Zod schemas instead of copying constraints inline or across modules.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      repeatInline:
        "Name this repeated constrained Zod schema at module scope and reuse it instead of repeating the constraints inline.",
      reuseNamed:
        "Reuse module-level schema `{{name}}` instead of repeating these Zod constraints inline.",
      sharedInPackage:
        "Reuse the constrained Zod schema exported in {{other}} instead of repeating it here.",
      duplicatedInPackage:
        "This constrained Zod schema also appears in {{other}}. Extract and reuse one shared schema.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return isPackageSource(context) && context.sourceCode.text.includes("zod") ? undefined : false;
      },
      "Program:exit"(program) {
        const packageRoot = packageRootOf(context.filename) ?? context.cwd;
        const module = moduleBindings({
          path: context.filename,
          text: context.sourceCode.text,
          packageRoot,
          program,
        });
        const sites = extractModuleConstraints(module);
        if (sites.length === 0) return;

        const reported = new Set<Node>();
        const bySignature = Map.groupBy(sites, (site) => site.signature);
        const peerOwnedSignatures = reportAcrossPackage(sites, bySignature, context, reported);
        reportWithinFile(bySignature, peerOwnedSignatures, context, reported);
      },
    };
  },
});

function reportAcrossPackage(
  sites: readonly ConstraintSite[],
  bySignature: ReadonlyMap<string, readonly ConstraintSite[]>,
  context: Context,
  reported: Set<Node>,
): Set<string> {
  const peerOwnedSignatures = new Set<string>();
  const crossSignatures = new Set(
    sites.filter((site) => site.crossFileSpecific).map((site) => site.signature),
  );
  if (crossSignatures.size === 0) return peerOwnedSignatures;

  const root = packageRootOf(context.filename);
  if (root === null) return peerOwnedSignatures;
  const index = constraintIndex(root);
  const peerPaths = packageZodFiles(index, context.filename);
  if (peerPaths.length === 0) return peerOwnedSignatures;

  const peerMatches = findPeerMatches(index, peerPaths, crossSignatures);
  for (const [signature, peers] of peerMatches) {
    const ownSites = bySignature.get(signature) ?? [];
    if (reportCrossSignature(ownSites, peers, context, reported)) {
      peerOwnedSignatures.add(signature);
    }
  }
  return peerOwnedSignatures;
}

function reportCrossSignature(
  ownSites: readonly ConstraintSite[],
  peers: readonly PeerMatch[],
  context: Context,
  reported: Set<Node>,
): boolean {
  const other = selectOtherPlace(peers, context.cwd);
  if (ownSites.length === 0 || other === null) return false;

  const ownExportedCount = ownSites.filter((site) => site.isExportedCanonical).length;
  const peerExportedFiles = new Set(peers.filter((peer) => peer.isExportedCanonical).map((peer) => peer.path));
  const singleOwnerHere = ownExportedCount === 1 && peerExportedFiles.size === 0;
  const singleOwnerInPeer = ownExportedCount === 0 && peerExportedFiles.size === 1;
  const messageId = singleOwnerInPeer ? "sharedInPackage" : "duplicatedInPackage";

  for (const site of ownSites) {
    if (reported.has(site.node) || (singleOwnerHere && site.isExportedCanonical)) continue;
    reported.add(site.node);
    context.report({ node: site.node, messageId, data: { other } });
  }
  return singleOwnerInPeer;
}

function reportWithinFile(
  bySignature: ReadonlyMap<string, readonly ConstraintSite[]>,
  peerOwnedSignatures: ReadonlySet<string>,
  context: Context,
  reported: Set<Node>,
): void {
  for (const [signature, group] of bySignature) {
    if (peerOwnedSignatures.has(signature)) continue;
    const first = group[0];
    const inlines = group.filter((site) => site.canonicalConstName === null && !reported.has(site.node));
    if (first === undefined || inlines.length === 0) continue;

    const canonicals = group.filter((site) => site.canonicalConstName !== null);
    if (first.bypassSpecific && canonicals.length >= 1) {
      reportBypassGroup(canonicals, inlines, context, reported);
      continue;
    }

    if (first.withinFileSpecific && inlines.length >= MIN_INLINE_REPEATS) {
      reportInlineRepeats(inlines, context, reported);
    }
  }
}

function reportBypassGroup(
  canonicals: readonly ConstraintSite[],
  inlines: readonly ConstraintSite[],
  context: Context,
  reported: Set<Node>,
): void {
  const remaining: ConstraintSite[] = [];
  for (const inline of inlines) {
    const name = reusableCanonicalName(canonicals, inline);
    if (name !== null) {
      reported.add(inline.node);
      context.report({ node: inline.node, messageId: "reuseNamed", data: { name } });
    } else {
      remaining.push(inline);
    }
  }
  if (remaining.length >= MIN_INLINE_REPEATS) {
    reportInlineRepeats(remaining, context, reported);
  }
}

function reusableCanonicalName(
  canonicals: readonly ConstraintSite[],
  inline: ConstraintSite,
): string | null {
  for (const canonical of canonicals) {
    const name = canonical.canonicalConstName;
    if (name !== null && !inline.shadowedNames.has(name) && canonical.node.start < inline.node.start) {
      return name;
    }
  }
  return null;
}

function reportInlineRepeats(
  inlines: readonly ConstraintSite[],
  context: Context,
  reported: Set<Node>,
): void {
  for (const inline of inlines) {
    reported.add(inline.node);
    context.report({ node: inline.node, messageId: "repeatInline" });
  }
}

function constraintIndex(root: string): ConstraintIndex {
  let index = packageConstraintIndexes.get(root);
  if (index === undefined) {
    index = declarationIndex(root, {
      mayDeclare: null,
      eachDeclaration(text, record) {
        if (text.includes("zod")) record("zod", "*");
      },
      nestedPackages: false,
    });
    packageConstraintIndexes.set(root, index);
  }
  return index;
}

function packageZodFiles(index: ConstraintIndex, currentPath: string): readonly string[] {
  return candidatePaths(index, "zod", "*").filter(
    (other) => other !== currentPath && !isStoryFile({ filename: other, cwd: index.root }, STORY_GATES),
  );
}

function findPeerMatches(
  index: ConstraintIndex,
  peerPaths: readonly string[],
  signatures: ReadonlySet<string>,
): Map<string, PeerMatch[]> {
  const matches = new Map<string, PeerMatch[]>();
  for (const peerPath of peerPaths) {
    const peer = parsedCandidate(
      index,
      peerPath,
      (text) => text.includes("zod"),
      (file, text) => parsePeerConstraints(file, text, index.root),
    );
    if (peer == null) continue;
    recordPeerSignatures(peer, signatures, matches);
  }
  return matches;
}

function recordPeerSignatures(
  peer: PeerModuleConstraints,
  signatures: ReadonlySet<string>,
  matches: Map<string, PeerMatch[]>,
): void {
  for (const signature of signatures) {
    const peerSites = peer.bySignature.get(signature);
    if (peerSites === undefined || peerSites.length === 0) continue;
    const list = matches.get(signature) ?? [];
    for (const site of peerSites) {
      list.push({ path: peer.path, line: site.line, isExportedCanonical: site.isExportedCanonical });
    }
    matches.set(signature, list);
  }
}

function parsePeerConstraints(path: string, text: string, packageRoot: string): PeerModuleConstraints | null {
  const program = parseModuleSource({
    path,
    source: text,
    options: { lang: path.endsWith("x") ? "tsx" : "ts", preserveParens: false },
  });
  if (program === null) return null;
  const module = moduleBindings({ path, text, packageRoot, program });
  const crossSites = extractModuleConstraints(module)
    .filter((site) => site.crossFileSpecific)
    .map((site): PeerSiteSummary => ({
      line: site.line,
      signature: site.signature,
      isExportedCanonical: site.isExportedCanonical,
    }));
  return { path, bySignature: Map.groupBy(crossSites, (site) => site.signature) };
}

function selectOtherPlace(peers: readonly PeerMatch[], cwd: string): string | null {
  if (peers.length === 0) return null;
  const exported = peers.filter((peer) => peer.isExportedCanonical);
  const pool = exported.length > 0 ? exported : peers;
  const sorted = [...pool].toSorted((left, right) => {
    const pathOrder = relative(cwd, left.path).localeCompare(relative(cwd, right.path));
    return pathOrder !== 0 ? pathOrder : left.line - right.line;
  });
  const chosen = sorted[0];
  return chosen === undefined ? null : `${relative(cwd, chosen.path)}:${String(chosen.line)}`;
}

function extractModuleConstraints(module: ModuleBindings): ConstraintSite[] {
  const ctx: ModuleContext = {
    module,
    runtimeImports: collectRuntimeImports(module.program),
    mutatedTopNames: collectMutatedTopNames(module.program),
    statefulRegexTopNames: collectStatefulRegexTopNames(module),
  };
  const topCanonicalInit = collectTopCanonicalInits(module);
  const sites: ConstraintSite[] = [];

  function visit(node: Node, shadowed: ReadonlySet<string>, inFunction: boolean): void {
    const nextInFunction = inFunction || isFunction(node);
    const nextShadowed = extendShadowed(shadowed, scopeBindings(node));

    if (node.type === "CallExpression" && !node.optional) {
      const chain = extractZodChain(node, ctx, nextShadowed);
      if (chain !== null && PRIMITIVE_ZOD_FACTORIES.has(chain.factory)) {
        const analyzed = analyzeZodConstraint(node, chain, ctx, nextShadowed);
        if (analyzed !== null) {
          const topInfo = !nextInFunction && !analyzed.hasTrailingWrappers ? topCanonicalInit.get(node) : undefined;
          sites.push({
            node: analyzed.reportNode,
            line: lineOf(module.text, analyzed.reportNode.start),
            signature: analyzed.signature,
            withinFileSpecific: analyzed.withinFileSpecific,
            bypassSpecific: analyzed.bypassSpecific,
            crossFileSpecific: analyzed.crossFileSpecific,
            canonicalConstName: topInfo?.name ?? null,
            isExportedCanonical: topInfo?.exported ?? false,
            shadowedNames: nextShadowed,
          });
        }
        // Do not walk down the primitive Zod chain spine (avoids double-counting inner prefixes
        // or matching the unbranded/untransformed prefix of a `.brand()`/`.transform()` chain).
        return;
      }
    }

    if (isErasedExpression(node)) {
      visit(node.expression, nextShadowed, nextInFunction);
      return;
    }

    forEachOwnAstChild(
      node,
      (child) => {
        visit(child, nextShadowed, nextInFunction);
      },
      (key) => !SKIPPED_WALK_KEYS.has(key),
    );
  }

  visit(module.program, new Set(), false);
  return sites;
}

function collectTopCanonicalInits(
  module: ModuleBindings,
): Map<Node, { readonly name: string; readonly exported: boolean }> {
  const exportedLocals = collectRuntimeExportedLocals(module.program);
  const topCanonicalInit = new Map<Node, { readonly name: string; readonly exported: boolean }>();
  for (const statement of module.program.body) {
    const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") continue;
    for (const declarator of declaration.declarations) {
      if (declarator.id.type !== "Identifier" || declarator.init === null) continue;
      const init = unwrapExpression(declarator.init);
      if (init.type === "CallExpression") {
        topCanonicalInit.set(init, {
          name: declarator.id.name,
          exported: exportedLocals.has(declarator.id.name),
        });
      }
    }
  }
  return topCanonicalInit;
}

function collectRuntimeExportedLocals(program: ESTree.Program): Set<string> {
  const exported = new Set<string>();
  for (const statement of program.body) {
    if (statement.type === "ExportDefaultDeclaration") {
      if (statement.declaration.type === "Identifier") exported.add(statement.declaration.name);
      continue;
    }
    if (statement.type !== "ExportNamedDeclaration" || statement.exportKind === "type" || statement.source !== null) {
      continue;
    }
    if (statement.declaration?.type === "VariableDeclaration") {
      for (const name of variableDeclarationNames(statement.declaration)) exported.add(name);
      continue;
    }
    for (const specifier of statement.specifiers) {
      if (specifier.exportKind !== "type" && specifier.local.type === "Identifier") {
        exported.add(specifier.local.name);
      }
    }
  }
  return exported;
}

function collectRuntimeImports(program: ESTree.Program): Map<string, RuntimeImport> {
  const result = new Map<string, RuntimeImport>();
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || statement.importKind === "type") continue;
    for (const specifier of statement.specifiers) {
      const imported = runtimeImportedName(specifier);
      if (imported !== null) result.set(specifier.local.name, { source: statement.source.value, imported });
    }
  }
  return result;
}

function runtimeImportedName(specifier: ESTree.ImportDeclaration["specifiers"][number]): string | null {
  switch (specifier.type) {
    case "ImportSpecifier":
      return specifier.importKind === "type" ? null : importSpecifierName(specifier);
    case "ImportDefaultSpecifier":
      return "default";
    case "ImportNamespaceSpecifier":
      return "*";
  }
}

function collectStatefulRegexTopNames(module: ModuleBindings): Set<string> {
  const result = new Set<string>();
  for (const [name, binding] of module.byName) {
    if (binding.kind !== "constant") continue;
    if (containsStatefulRegex(binding.node)) result.add(name);
  }
  return result;
}

function containsStatefulRegex(input: Node): boolean {
  const node = unwrapExpression(input);
  if (node.type === "Literal" && "regex" in node) return STATEFUL_REGEX_FLAGS.test(node.regex.flags);
  if (
    (node.type === "NewExpression" || node.type === "CallExpression") &&
    node.callee.type === "Identifier" &&
    node.callee.name === "RegExp"
  ) {
    const flagsArg = node.arguments[1];
    const flags = flagsArg === undefined ? null : staticString(flagsArg);
    return flags === null ? flagsArg !== undefined : STATEFUL_REGEX_FLAGS.test(flags);
  }
  if (node.type === "ObjectExpression") {
    return node.properties.some(
      (property) => property.type === "Property" && containsStatefulRegex(property.value),
    );
  }
  return false;
}

function collectMutatedTopNames(program: ESTree.Program): Set<string> {
  const mutated = new Set<string>();
  const stack: Node[] = [program];
  for (let current = stack.pop(); current !== undefined; current = stack.pop()) {
    for (const target of mutatedIdentifierNames(current)) mutated.add(target);
    forEachOwnAstChild(
      current,
      (child) => {
        stack.push(child);
      },
      (key) => !SKIPPED_WALK_KEYS.has(key),
    );
  }
  return mutated;
}

function mutatedIdentifierNames(node: Node): readonly string[] {
  if (node.type === "AssignmentExpression") return writeTargetRootNames(node.left);
  if (node.type === "ForInStatement" || node.type === "ForOfStatement") {
    return node.left.type === "VariableDeclaration" ? [] : writeTargetRootNames(node.left);
  }
  if (node.type === "UpdateExpression" || (node.type === "UnaryExpression" && node.operator === "delete")) {
    const name = rootIdentifierName(node.argument);
    return name === null ? [] : [name];
  }
  if (node.type === "CallExpression" && node.callee.type === "MemberExpression") {
    return mutatingCallTargetNames(node.callee, node.arguments);
  }
  return [];
}

function mutatingCallTargetNames(
  callee: MemberNode,
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
): readonly string[] {
  const method = getPropertyName(callee);
  if (method === null) return [];
  if (MUTATING_MEMBER_METHODS.has(method)) {
    const name = rootIdentifierName(callee.object);
    return name === null ? [] : [name];
  }
  const receiver = unwrapExpression(callee.object);
  const [firstArg] = args;
  if (
    receiver.type === "Identifier" &&
    receiver.name === "Object" &&
    (method === "assign" || method === "defineProperty" || method === "defineProperties") &&
    firstArg !== undefined
  ) {
    const name = rootIdentifierName(firstArg);
    return name === null ? [] : [name];
  }
  return [];
}

function writeTargetRootNames(input: Node): string[] {
  const node = unwrapExpression(input);
  if (node.type === "Identifier" || node.type === "MemberExpression") {
    const name = rootIdentifierName(node);
    return name === null ? [] : [name];
  }
  if (node.type === "ArrayPattern") {
    return node.elements.flatMap((element) => (element === null ? [] : writeTargetRootNames(element)));
  }
  if (node.type === "ObjectPattern") {
    return node.properties.flatMap((property) =>
      property.type === "RestElement" ? writeTargetRootNames(property.argument) : writeTargetRootNames(property.value),
    );
  }
  if (node.type === "AssignmentPattern") return writeTargetRootNames(node.left);
  if (node.type === "RestElement") return writeTargetRootNames(node.argument);
  return [];
}

function rootIdentifierName(node: Node): string | null {
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression") current = unwrapExpression(current.object);
  return current.type === "Identifier" ? current.name : null;
}

function scopeBindings(node: Node): readonly string[] {
  switch (node.type) {
    case "BlockStatement":
    case "StaticBlock":
      return statementBindings(node.body);
    case "SwitchStatement":
      return statementBindings(node.cases.flatMap((entry) => entry.consequent));
    case "FunctionDeclaration":
    case "FunctionExpression":
    case "ArrowFunctionExpression":
      return functionScopeBindings(node);
    case "CatchClause":
      return node.param === null ? [] : patternNames(node.param);
    case "ForStatement":
      return variableDeclarationNames(node.init);
    case "ForInStatement":
    case "ForOfStatement":
      return variableDeclarationNames(node.left);
    case "ClassDeclaration":
    case "ClassExpression":
      return node.id === null ? [] : [node.id.name];
    default:
      return [];
  }
}

function functionScopeBindings(node: FunctionNode): string[] {
  const names = node.params.flatMap(parameterBindingNames);
  if (node.type !== "ArrowFunctionExpression" && node.id !== null) names.push(node.id.name);
  if (node.body !== null) names.push(...hoistedVarNames(node.body));
  return names;
}

function parameterBindingNames(param: Node): readonly string[] {
  return param.type === "TSParameterProperty" ? patternNames(param.parameter) : patternNames(param);
}

function hoistedVarNames(root: Node): string[] {
  const names: string[] = [];
  const stack: Node[] = [root];
  for (let current = stack.pop(); current !== undefined; current = stack.pop()) {
    if (current !== root && (isFunction(current) || current.type === "StaticBlock")) continue;
    if (current.type === "VariableDeclaration" && current.kind === "var") {
      names.push(...variableDeclarationNames(current));
    }
    forEachOwnAstChild(
      current,
      (child) => {
        stack.push(child);
      },
      (key) => !SKIPPED_WALK_KEYS.has(key),
    );
  }
  return names;
}

function statementBindings(statements: readonly ESTree.Statement[]): string[] {
  const names: string[] = [];
  for (const statement of statements) {
    if (statement.type === "VariableDeclaration") {
      names.push(...variableDeclarationNames(statement));
    } else if (
      (statement.type === "FunctionDeclaration" || statement.type === "ClassDeclaration") &&
      statement.id !== null
    ) {
      names.push(statement.id.name);
    }
  }
  return names;
}

function variableDeclarationNames(node: Node | null): string[] {
  return node?.type === "VariableDeclaration"
    ? node.declarations.flatMap((declarator) => patternNames(declarator.id))
    : [];
}

function extendShadowed(shadowed: ReadonlySet<string>, added: readonly string[]): ReadonlySet<string> {
  if (added.length === 0) return shadowed;
  const next = new Set(shadowed);
  for (const name of added) next.add(name);
  return next;
}

function extractZodChain(
  input: ESTree.CallExpression,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): ZodChain | null {
  let current: Node = input;
  const methods: ZodMethodCall[] = [];
  while (current.type === "CallExpression" && !current.optional) {
    const factory = resolveZodFactory(current.callee, ctx, shadowed);
    if (factory !== null) return { factory, base: current, methods: methods.reverse() };
    const callee = unwrapExpression(current.callee);
    if (callee.type !== "MemberExpression" || callee.optional) return null;
    const name = getPropertyName(callee);
    if (name === null || NON_SCHEMA_METHODS.has(name)) return null;
    methods.push({ name, call: current });
    current = unwrapExpression(callee.object);
  }
  return null;
}

function resolveZodFactory(
  input: Node,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): string | null {
  const callee = unwrapExpression(input);
  if (callee.type === "Identifier") return resolveZodImport(callee, ctx, shadowed);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  if (method === null) return null;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "MemberExpression") {
    const imported = resolveZodImport(receiver, ctx, shadowed);
    if (imported === "z") return method;
    return imported !== null && NAMESPACED_ZOD_FACTORIES.has(imported) ? `${imported}.${method}` : null;
  }
  if (receiver.optional || resolveZodImport(receiver.object, ctx, shadowed) !== "z") return null;
  const namespace = getPropertyName(receiver);
  return namespace !== null && NAMESPACED_ZOD_FACTORIES.has(namespace) ? `${namespace}.${method}` : null;
}

function resolveZodImport(
  node: Node,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): string | null {
  const id = unwrapExpression(node);
  if (id.type !== "Identifier" || shadowed.has(id.name)) return null;
  const binding = ctx.runtimeImports.get(id.name);
  if (binding === undefined) return null;
  if (binding.source === HONO_ZOD_OPENAPI) return binding.imported === "z" ? "z" : null;
  if (!isZodModule(binding.source)) return null;
  return binding.imported === "default" || binding.imported === "*" ? "z" : binding.imported;
}

function analyzeZodConstraint(
  node: ESTree.CallExpression,
  chain: ZodChain,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): AnalyzedConstraint | null {
  const coreEnd = trailingCoreEnd(chain.methods);
  const coreRaw = chain.methods.slice(0, coreEnd);
  if (coreEnd === 0 || !coreRaw.every((method) => CONSTRAINT_METHODS.has(method.name))) return null;

  const baseArgs = analyzeCallArguments(chain.base.arguments, ctx, shadowed, "none");
  if (baseArgs === null) return null;

  const coreMethods: CoreMethod[] = [];
  for (const method of coreRaw) {
    const analyzed = analyzeCoreMethod(method, ctx, shadowed);
    if (analyzed === null) return null;
    coreMethods.push(analyzed);
  }

  if (
    coreMethods.every((method) => ZERO_ARG_GENERIC_METHODS.has(method.name) && method.argKeys.length === 0) ||
    isStockNonEmptyString(chain.factory, coreMethods) ||
    isStockNumericLowerBound(chain.factory, coreMethods)
  ) {
    return null;
  }

  const flags = summarizeConstraintSpecificity(baseArgs, coreMethods);
  if (!flags.withinFileSpecific && !flags.crossFileSpecific) return null;

  const signature = `z.${chain.factory}(${baseArgs.map((arg) => arg.key).join(",")}).${coreMethods
    .map((method) => `${method.name}(${method.argKeys.join(",")})`)
    .join(".")}`;

  return {
    reportNode: coreRaw[coreRaw.length - 1]?.call ?? node,
    signature,
    withinFileSpecific: flags.withinFileSpecific,
    bypassSpecific: flags.bypassSpecific,
    crossFileSpecific: flags.crossFileSpecific,
    hasTrailingWrappers: coreEnd < chain.methods.length,
  };
}

function trailingCoreEnd(methods: readonly ZodMethodCall[]): number {
  let coreEnd = methods.length;
  while (coreEnd > 0) {
    const method = methods[coreEnd - 1];
    if (method === undefined || !TRAILING_WRAPPERS.has(method.name)) break;
    coreEnd -= 1;
  }
  return coreEnd;
}

type NestedZodCallMode = "check" | "none" | "pipe";

function analyzeCoreMethod(
  method: ZodMethodCall,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): CoreMethod | null {
  const mode: NestedZodCallMode = method.name === "check" ? "check" : method.name === "pipe" ? "pipe" : "none";
  const analyzedArgs = analyzeCallArguments(method.call.arguments, ctx, shadowed, mode);
  if (analyzedArgs === null) return null;

  const maxRegexLength = Math.max(0, ...analyzedArgs.map((arg) => arg.maxRegexLength));
  const maxMessageLength = methodMessageLength(method.name, analyzedArgs);
  const isNumericFlag =
    (NUMERIC_FLAG_METHODS.has(method.name) && analyzedArgs.length === 0) ||
    (method.name === "check" &&
      analyzedArgs.length === 1 &&
      (analyzedArgs[0]?.key === "z.int()" || analyzedArgs[0]?.key === "z.finite()" || analyzedArgs[0]?.key === "z.safe()"));

  return {
    name: method.name,
    argKeys: analyzedArgs.map((arg) => arg.key),
    isNumericFlag,
    hasRegex: analyzedArgs.some((arg) => arg.hasRegex),
    maxRegexLength,
    hasImported: analyzedArgs.some((arg) => arg.hasImported),
    hasLocalRef: analyzedArgs.some((arg) => arg.hasLocalRef),
    hasConstantRef: analyzedArgs.some((arg) => arg.hasConstantRef),
    maxMessageLength,
  };
}

function methodMessageLength(methodName: string, args: readonly AnalyzedValue[]): number {
  if (methodName === "check") return Math.max(0, ...args.map((arg) => arg.maxMessageLength));
  if (!MESSAGE_BEARING_METHODS.has(methodName) || args.length < 2) return 0;
  return Math.max(0, ...args.slice(1).map((arg) => arg.maxMessageLength));
}

function summarizeConstraintSpecificity(
  baseArgs: readonly AnalyzedValue[],
  coreMethods: readonly CoreMethod[],
): ConstraintSpecificity {
  const hasRegex = coreMethods.some((method) => method.hasRegex);
  const maxRegexLength = Math.max(0, ...coreMethods.map((method) => method.maxRegexLength));
  const hasPipe = coreMethods.some((method) => method.name === "pipe");
  const hasImported = baseArgs.some((arg) => arg.hasImported) || coreMethods.some((method) => method.hasImported);
  const hasLocalRef = baseArgs.some((arg) => arg.hasLocalRef) || coreMethods.some((method) => method.hasLocalRef);
  const hasConstantRef = baseArgs.some((arg) => arg.hasConstantRef) || coreMethods.some((method) => method.hasConstantRef);
  const maxMessageLength = Math.max(0, ...coreMethods.map((method) => method.maxMessageLength));
  const effectiveCount = coreMethods.filter((method) => !method.isNumericFlag).length;

  const bypassSpecific = hasRegex || hasPipe || maxMessageLength >= MIN_CUSTOM_MESSAGE_LENGTH || hasConstantRef;
  const withinFileSpecific = bypassSpecific || effectiveCount >= 2;
  const crossFileSpecific =
    !hasLocalRef &&
    (maxRegexLength >= MIN_CROSS_FILE_REGEX_LENGTH ||
      hasImported ||
      maxMessageLength >= MIN_CUSTOM_MESSAGE_LENGTH);
  return { withinFileSpecific, bypassSpecific, crossFileSpecific };
}

function analyzeCallArguments(
  callArguments: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
  mode: NestedZodCallMode,
): AnalyzedValue[] | null {
  const analyzed: AnalyzedValue[] = [];
  for (const argument of callArguments) {
    if (argument.type === "SpreadElement") return null;
    const item = analyzeValue(argument, ctx, shadowed, mode);
    if (item === null) return null;
    analyzed.push(item);
  }
  return analyzed;
}

function plainValue(key: string, extras: Partial<Omit<AnalyzedValue, "key">> = {}): AnalyzedValue {
  return {
    key,
    maxRegexLength: extras.maxRegexLength ?? 0,
    hasRegex: extras.hasRegex ?? false,
    hasImported: extras.hasImported ?? false,
    hasLocalRef: extras.hasLocalRef ?? false,
    hasConstantRef: extras.hasConstantRef ?? false,
    maxMessageLength: extras.maxMessageLength ?? 0,
  };
}

function analyzeValue(
  input: Node,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
  mode: NestedZodCallMode,
): AnalyzedValue | null {
  const node = unwrapExpression(input);
  if (node.type === "ParenthesizedExpression") return analyzeValue(node.expression, ctx, shadowed, mode);
  const text = staticString(node);
  if (text !== null) return plainValue(JSON.stringify(text), { maxMessageLength: text.length });
  if (node.type === "Literal") return analyzeLiteral(node);
  if (node.type === "UnaryExpression") return analyzeUnary(node);
  if (node.type === "Identifier") return analyzeIdentifier(node, ctx, shadowed);
  if (node.type === "MemberExpression") return analyzeMember(node, ctx, shadowed);
  if (node.type === "ObjectExpression") return analyzeObject(node, ctx, shadowed);
  if (mode !== "none" && node.type === "CallExpression" && !node.optional) {
    return analyzeNestedZodCall(node, ctx, shadowed, mode);
  }
  return null;
}

function analyzeLiteral(node: LiteralNode): AnalyzedValue | null {
  if ("regex" in node) {
    if (STATEFUL_REGEX_FLAGS.test(node.regex.flags)) return null;
    const flags = [...node.regex.flags].toSorted().join("");
    return plainValue(`/${node.regex.pattern}/${flags}`, {
      hasRegex: true,
      maxRegexLength: node.regex.pattern.length,
    });
  }
  if (typeof node.value === "number") return plainValue(normalizeNumber(node.value));
  if (typeof node.value === "boolean") return plainValue(String(node.value));
  return null;
}

function analyzeUnary(node: UnaryNode): AnalyzedValue | null {
  if (!node.prefix || (node.operator !== "-" && node.operator !== "+")) return null;
  const operand = unwrapExpression(node.argument);
  if (operand.type !== "Literal" || typeof operand.value !== "number") return null;
  return plainValue(normalizeNumber(node.operator === "-" ? -operand.value : operand.value));
}

function analyzeIdentifier(
  node: Identifier,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): AnalyzedValue | null {
  if (shadowed.has(node.name) || ctx.mutatedTopNames.has(node.name)) return null;
  const imported = ctx.runtimeImports.get(node.name);
  if (imported !== undefined) {
    const target = importTarget(ctx.module, imported.source);
    return plainValue(`imp:${target}#${imported.imported}`, { hasImported: true, hasConstantRef: true });
  }
  const local = ctx.module.byName.get(node.name);
  if (local?.kind === "constant" && !ctx.statefulRegexTopNames.has(node.name)) {
    return plainValue(`local:${node.name}`, { hasLocalRef: true, hasConstantRef: true });
  }
  return null;
}

function analyzeMember(
  node: MemberNode,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): AnalyzedValue | null {
  if (node.optional) return null;
  const property = getPropertyName(node);
  const object = unwrapExpression(node.object);
  if (property === null || object.type !== "Identifier" || shadowed.has(object.name) || ctx.mutatedTopNames.has(object.name)) {
    return null;
  }
  const imported = ctx.runtimeImports.get(object.name);
  if (imported !== undefined) {
    const target = importTarget(ctx.module, imported.source);
    return plainValue(`imp:${target}#${imported.imported}.${property}`, { hasImported: true, hasConstantRef: true });
  }
  const local = ctx.module.byName.get(object.name);
  if (local?.kind === "constant" && !ctx.statefulRegexTopNames.has(object.name)) {
    return plainValue(`local:${object.name}.${property}`, { hasLocalRef: true, hasConstantRef: true });
  }
  if (local === undefined && object.name === "Number" && property === "MAX_SAFE_INTEGER") {
    return plainValue("Number.MAX_SAFE_INTEGER");
  }
  return null;
}

function analyzeObject(
  node: ObjectNode,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
): AnalyzedValue | null {
  const entries: string[] = [];
  let maxMessageLength = 0;
  let hasImported = false;
  let hasLocalRef = false;
  let hasConstantRef = false;
  for (const property of node.properties) {
    if (property.type !== "Property" || property.kind !== "init" || property.method) return null;
    const key = getPropertyName(property);
    if (key === null) return null;
    const value = analyzeValue(property.value, ctx, shadowed, "none");
    if (value === null) return null;
    if ((key === "message" || key === "error") && value.maxMessageLength > maxMessageLength) {
      maxMessageLength = value.maxMessageLength;
    }
    hasImported ||= value.hasImported;
    hasLocalRef ||= value.hasLocalRef;
    hasConstantRef ||= value.hasConstantRef;
    entries.push(`${key}:${value.key}`);
  }
  entries.sort();
  return plainValue(`{${entries.join(",")}}`, { hasImported, hasLocalRef, hasConstantRef, maxMessageLength });
}

function analyzeNestedZodCall(
  node: ESTree.CallExpression,
  ctx: ModuleContext,
  shadowed: ReadonlySet<string>,
  mode: Exclude<NestedZodCallMode, "none">,
): AnalyzedValue | null {
  const inner = extractZodChain(node, ctx, shadowed);
  if (inner === null || inner.methods.length > 0) return null;
  const allowed = mode === "check" ? PURE_ZOD_CHECKS : PRIMITIVE_ZOD_FACTORIES;
  if (!allowed.has(inner.factory)) return null;
  const args = analyzeCallArguments(inner.base.arguments, ctx, shadowed, "none");
  if (args === null) return null;
  return plainValue(`z.${inner.factory}(${args.map((arg) => arg.key).join(",")})`, {
    hasRegex: args.some((arg) => arg.hasRegex),
    maxRegexLength: Math.max(0, ...args.map((arg) => arg.maxRegexLength)),
    hasImported: args.some((arg) => arg.hasImported),
    hasLocalRef: args.some((arg) => arg.hasLocalRef),
    hasConstantRef: args.some((arg) => arg.hasConstantRef),
    maxMessageLength: Math.max(0, ...args.slice(1).map((arg) => arg.maxMessageLength)),
  });
}

function normalizeNumber(value: number): string {
  return Object.is(value, -0) ? "0" : String(value);
}

function isStockNonEmptyString(factory: string, coreMethods: readonly CoreMethod[]): boolean {
  if (factory !== "string") return false;
  const [first, second, third] = coreMethods;
  if (first !== undefined && second === undefined) return isMinimumOneMethod(first);
  return (
    first?.name === "trim" &&
    first.argKeys.length === 0 &&
    second !== undefined &&
    third === undefined &&
    isMinimumOneMethod(second)
  );
}

function isMinimumOneMethod(method: CoreMethod): boolean {
  return (
    (method.name === "nonempty" && method.argKeys.length === 0) ||
    (method.name === "min" && method.argKeys.length === 1 && method.argKeys[0] === "1") ||
    (method.name === "check" && method.argKeys.length === 1 && method.argKeys[0] === "z.minLength(1)")
  );
}

function isStockNumericLowerBound(factory: string, coreMethods: readonly CoreMethod[]): boolean {
  if (!INTEGER_TYPE_FACTORIES.has(factory)) return false;
  const effective = coreMethods.filter((method) => !method.isNumericFlag);
  const [only, extra] = effective;
  if (only === undefined) return true;
  if (extra !== undefined || only.hasConstantRef || only.maxMessageLength > 0) return false;
  if (ZERO_ARG_GENERIC_METHODS.has(only.name) && only.argKeys.length === 0) return true;
  if (only.argKeys.length !== 1) return false;
  const [bound] = only.argKeys;
  return (
    ((only.name === "min" || only.name === "gte") && (bound === "0" || bound === "1")) ||
    (only.name === "gt" && bound === "0") ||
    (only.name === "check" && (bound === "z.minimum(0)" || bound === "z.minimum(1)"))
  );
}
