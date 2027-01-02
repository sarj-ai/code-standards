import * as fs from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, posix as path } from "node:path";
import type * as Compiler from "typescript";

interface CachedModule {
  readonly error: string | null;
  readonly references: readonly string[];
  readonly commonJsReferences: readonly string[];
}

interface ParsedInput {
  readonly paths: readonly string[];
  readonly sources: ReadonlyMap<string, string>;
  readonly cached: ReadonlyMap<string, CachedModule>;
  readonly roots: readonly string[] | null;
  readonly structured: boolean;
}

interface ModuleOutput {
  readonly error: string | null;
  readonly imports: readonly {
    readonly specifier: string;
    readonly resolved: string | null;
  }[];
  readonly commonJsReferences?: readonly string[];
}

const require = createRequire(import.meta.url);
const compilerArgument = process.argv[2];
if (compilerArgument === undefined) throw new Error("TypeScript compiler path is required");
const compilerPath = fs.realpathSync(compilerArgument);
const compilerPackage = require(join(dirname(compilerPath), "../package.json")) as {
  readonly version?: unknown;
};
const ts = require(compilerPath) as typeof Compiler;
if (
  process.version !== process.argv[3] ||
  compilerPackage.version !== process.argv[4] ||
  ts.version !== process.argv[5]
) {
  throw new Error(
    "Rule comparison parser does not match documented preinstalled Node/compiler package/runtime pins",
  );
}

const structuredMode = process.argv[6] === "--structured";
const virtualRoot = "/snapshot";
const absolute = (name: string) => path.join(virtualRoot, name);

function readObjectEntries(value: unknown, label: string): Map<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value))
    throw new Error(`${label} must be an object`);
  return new Map(Object.entries(value));
}

function readStringArray(value: unknown, label: string): readonly string[] {
  if (!Array.isArray(value)) throw new Error(`${label} must be an array of strings`);
  const items: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") throw new Error(`${label} must be an array of strings`);
    items.push(item);
  }
  return items;
}

function readStringMap(value: unknown, label: string): Map<string, string> {
  const entries = readObjectEntries(value, label);
  const result = new Map<string, string>();
  for (const [name, source] of entries) {
    if (typeof source !== "string") throw new Error(`${label} values must be strings`);
    result.set(name, source);
  }
  return result;
}

function readCachedMap(value: unknown): Map<string, CachedModule> {
  const entries = readObjectEntries(value, "TypeScript cache map");
  const result = new Map<string, CachedModule>();
  for (const [name, rawEntry] of entries) {
    const entry = readObjectEntries(rawEntry, "TypeScript cache entry");
    const errorValue = entry.get("error");
    if (errorValue !== null && typeof errorValue !== "string")
      throw new Error("TypeScript cache error must be a string or null");
    result.set(name, {
      error: errorValue,
      references: readStringArray(entry.get("references"), "TypeScript cache references"),
      commonJsReferences: readStringArray(
        entry.get("commonJsReferences"),
        "TypeScript cache commonJsReferences",
      ),
    });
  }
  return result;
}

function parseInput(decoded: unknown): ParsedInput {
  if (!structuredMode) {
    const sources = readStringMap(decoded, "TypeScript source map");
    return {
      paths: [...sources.keys()],
      sources,
      cached: new Map(),
      roots: null,
      structured: false,
    };
  }
  const fields = readObjectEntries(decoded, "TypeScript structured input");
  return {
    paths: readStringArray(fields.get("paths"), "TypeScript paths"),
    sources: readStringMap(fields.get("sources"), "TypeScript source map"),
    cached: readCachedMap(fields.get("cached")),
    roots: readStringArray(fields.get("roots"), "TypeScript roots"),
    structured: true,
  };
}

function assignedNames(node: Compiler.Node, targets: Compiler.Identifier[]): void {
  if (ts.isIdentifier(node)) targets.push(node);
  else if (ts.isParenthesizedExpression(node)) assignedNames(node.expression, targets);
  else if (ts.isArrayLiteralExpression(node))
    node.elements.forEach((element) => assignedNames(element, targets));
  else if (ts.isSpreadElement(node) || ts.isSpreadAssignment(node))
    assignedNames(node.expression, targets);
  else if (ts.isObjectLiteralExpression(node))
    node.properties.forEach((property) => {
      if (ts.isShorthandPropertyAssignment(property)) targets.push(property.name);
      else if (ts.isPropertyAssignment(property)) assignedNames(property.initializer, targets);
      else if (ts.isSpreadAssignment(property)) assignedNames(property.expression, targets);
    });
  else if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken)
    assignedNames(node.left, targets);
}

function createNativeRequireChecker(
  name: string,
  file: Compiler.SourceFile,
  host: Compiler.ModuleResolutionHost,
): (candidate: Compiler.Identifier) => boolean {
  const bindingOptions = {
    allowJs: true,
    noLib: true,
    noResolve: true,
    noEmit: true,
  };
  const bindingHost: Compiler.CompilerHost = {
    ...host,
    getCurrentDirectory: () => virtualRoot,
    getSourceFile: (target) => (target === name || target === absolute(name) ? file : undefined),
    getDefaultLibFileName: () => "",
    writeFile: () => {},
    getCanonicalFileName: (value) => value,
    useCaseSensitiveFileNames: () => true,
    getNewLine: () => "\n",
  };
  const resolver = ts.createProgram([name], bindingOptions, bindingHost).getTypeChecker();
  const writes: Compiler.Identifier[] = [];
  let dynamicScope = false;
  function collectWrites(current: Compiler.Node): void {
    if (
      ts.isCallExpression(current) &&
      !current.questionDotToken &&
      ts.isIdentifier(current.expression) &&
      current.expression.text === "eval" &&
      !resolver.getSymbolAtLocation(current.expression)?.declarations?.length
    )
      dynamicScope = true;
    if (
      ts.isBinaryExpression(current) &&
      current.operatorToken.kind >= ts.SyntaxKind.FirstAssignment &&
      current.operatorToken.kind <= ts.SyntaxKind.LastAssignment
    )
      assignedNames(current.left, writes);
    if (
      (ts.isPrefixUnaryExpression(current) || ts.isPostfixUnaryExpression(current)) &&
      (current.operator === ts.SyntaxKind.PlusPlusToken ||
        current.operator === ts.SyntaxKind.MinusMinusToken)
    )
      assignedNames(current.operand, writes);
    ts.forEachChild(current, collectWrites);
  }
  collectWrites(file);
  return (candidate) => {
    const symbol = resolver.getSymbolAtLocation(candidate);
    return (
      !dynamicScope &&
      symbol !== undefined &&
      !symbol.declarations?.length &&
      !writes.some((write) => {
        const binding = ts.isShorthandPropertyAssignment(write.parent)
          ? resolver.getShorthandAssignmentValueSymbol(write.parent)
          : resolver.getSymbolAtLocation(write);
        return write.text === "require" && !binding?.declarations?.length;
      })
    );
  };
}

function isTypeOnlyImportOrExport(
  node: Compiler.ImportDeclaration | Compiler.ExportDeclaration,
): boolean {
  if (ts.isExportDeclaration(node)) {
    return Boolean(
      node.isTypeOnly ||
      (node.exportClause &&
        ts.isNamedExports(node.exportClause) &&
        node.exportClause.elements.length &&
        node.exportClause.elements.every((element) => element.isTypeOnly)),
    );
  }
  const clause = node.importClause;
  const bindings = clause && clause.namedBindings;
  return Boolean(
    clause &&
    (clause.isTypeOnly ||
      (!clause.name &&
        bindings &&
        ts.isNamedImports(bindings) &&
        bindings.elements.length &&
        bindings.elements.every((element) => element.isTypeOnly))),
  );
}

function extractModuleReferences(
  name: string,
  source: string,
  host: Compiler.ModuleResolutionHost,
): CachedModule {
  const file = ts.createSourceFile(name, source, ts.ScriptTarget.Latest, true);
  if (
    "parseDiagnostics" in file &&
    Array.isArray(file.parseDiagnostics) &&
    file.parseDiagnostics.length
  ) {
    return {
      error: `Malformed TypeScript source: ${name}`,
      references: [],
      commonJsReferences: [],
    };
  }
  const references: string[] = [];
  const commonJsReferences = new Set<string>();
  let nativeRequire: ((candidate: Compiler.Identifier) => boolean) | undefined;

  function isNativeRequire(node: Compiler.Node): boolean {
    // Only .cjs has a native wrapper binding without package-type provenance.
    if (!name.endsWith(".cjs") || !ts.isIdentifier(node) || node.text !== "require") return false;
    for (let parent = node.parent; parent; parent = parent.parent)
      if (ts.isWithStatement(parent)) return false;
    nativeRequire ??= createNativeRequireChecker(name, file, host);
    return nativeRequire(node);
  }

  function visit(node: Compiler.Node): void {
    if (
      (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) &&
      node.moduleSpecifier &&
      ts.isStringLiteral(node.moduleSpecifier)
    ) {
      if (!isTypeOnlyImportOrExport(node)) references.push(node.moduleSpecifier.text);
    } else if (
      ts.isImportEqualsDeclaration(node) &&
      ts.isExternalModuleReference(node.moduleReference) &&
      node.moduleReference.expression !== undefined &&
      ts.isStringLiteral(node.moduleReference.expression)
    ) {
      if (!node.isTypeOnly) references.push(node.moduleReference.expression.text);
    } else if (
      ts.isCallExpression(node) &&
      node.arguments.length === 1 &&
      node.arguments[0] !== undefined &&
      ts.isStringLiteral(node.arguments[0]) &&
      node.arguments[0].text.startsWith(".") &&
      [".js", ".mjs", ".cjs", ".ts", ".json"].includes(path.extname(node.arguments[0].text)) &&
      isNativeRequire(node.expression)
    ) {
      references.push(node.arguments[0].text);
      commonJsReferences.add(node.arguments[0].text);
    } else if (
      ts.isCallExpression(node) &&
      node.expression.kind === ts.SyntaxKind.ImportKeyword &&
      node.arguments.length >= 1 &&
      node.arguments.length <= 2 &&
      node.arguments[0] !== undefined &&
      ts.isStringLiteral(node.arguments[0])
    ) {
      references.push(node.arguments[0].text);
    }
    ts.forEachChild(node, visit);
  }

  visit(file);
  return {
    error: null,
    references: [...new Set(references)].sort(),
    commonJsReferences: [...commonJsReferences].sort(),
  };
}

const parsedInput = parseInput(JSON.parse(fs.readFileSync(0, "utf8")));
const output: Record<string, ModuleOutput> = {};
const fileSet = new Set(parsedInput.paths.map(absolute));
const sourceByAbsolute = new Map(
  [...parsedInput.sources.entries()].map(([name, source]) => [absolute(name), source]),
);
const directories = new Set<string>();
for (const name of fileSet) {
  for (let directory = path.dirname(name); directory !== "/"; directory = path.dirname(directory))
    directories.add(directory);
}
const options: Compiler.CompilerOptions = {
  moduleResolution: ts.ModuleResolutionKind.NodeNext,
  module: ts.ModuleKind.NodeNext,
  allowJs: true,
};
const host: Compiler.ModuleResolutionHost = {
  fileExists: (name) => fileSet.has(name),
  readFile: (name) => sourceByAbsolute.get(name),
  directoryExists: (name) => directories.has(name),
  getCurrentDirectory: () => virtualRoot,
  getDirectories: (name) =>
    [...directories]
      .filter((value) => path.dirname(value) === name)
      .map((value) => path.basename(value)),
};
const cache = ts.createModuleResolutionCache(virtualRoot, (value) => value, options);

function resolveModule(name: string, extracted: CachedModule): ModuleOutput {
  if (extracted.error !== null) {
    return parsedInput.structured
      ? { error: extracted.error, imports: [], commonJsReferences: [] }
      : { error: extracted.error, imports: [] };
  }
  const cjsSet = new Set(extracted.commonJsReferences);
  const imports = extracted.references.map((reference) => {
    if (!reference.startsWith(".")) return { specifier: reference, resolved: null };
    if (path.extname(reference) === ".json") {
      // Exact JSON filenames are bounded immutable data leaves, not code modules.
      return {
        specifier: reference,
        resolved: path.relative(virtualRoot, path.join(path.dirname(absolute(name)), reference)),
      };
    }
    if (cjsSet.has(reference)) {
      // Native require loads explicit code filenames without TypeScript extension substitution.
      const target = path.join(path.dirname(absolute(name)), reference);
      return {
        specifier: reference,
        resolved: fileSet.has(target) ? path.relative(virtualRoot, target) : null,
      };
    }
    const result = ts.resolveModuleName(
      reference,
      absolute(name),
      options,
      host,
      cache,
    ).resolvedModule;
    return {
      specifier: reference,
      resolved: result ? path.relative(virtualRoot, result.resolvedFileName) : null,
    };
  });
  return parsedInput.structured
    ? {
        error: null,
        imports,
        commonJsReferences: extracted.commonJsReferences,
      }
    : { error: null, imports };
}

function loadExtracted(name: string): CachedModule | undefined {
  const cached = parsedInput.cached.get(name);
  if (cached !== undefined) return cached;
  const source = parsedInput.sources.get(name);
  if (source === undefined) return undefined;
  return extractModuleReferences(name, source, host);
}

if (parsedInput.roots === null) {
  for (const name of parsedInput.paths) {
    const extracted = loadExtracted(name);
    if (extracted !== undefined) output[name] = resolveModule(name, extracted);
  }
} else {
  const pending = [...parsedInput.roots];
  const visited = new Set<string>();
  while (pending.length > 0) {
    const name = pending.pop();
    if (name === undefined || visited.has(name)) continue;
    visited.add(name);
    const extracted = loadExtracted(name);
    if (extracted === undefined) continue;
    const resolved = resolveModule(name, extracted);
    output[name] = resolved;
    for (const item of resolved.imports) {
      if (
        item.resolved !== null &&
        path.extname(item.resolved) !== ".json" &&
        !visited.has(item.resolved)
      ) {
        pending.push(item.resolved);
      }
    }
  }
}

process.stdout.write(JSON.stringify(output));
