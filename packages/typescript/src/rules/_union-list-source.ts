/**
 * @fileoverview _union-list-source — what type information says about a list of all members of a union: whether the
 * union's module can hold the list, or has it already.
 */

import { isBuiltin } from "node:module";
import { dirname, resolve } from "node:path";

import type { BindingName, ExportDeclaration, IndexedAccessTypeNode, NoSubstitutionTemplateLiteral, PropertySignatureDeclaration, SourceFile, StringLiteral, TypeAliasDeclaration, TypeNode, VariableDeclaration } from "tsrs/ast";
import type { Program, Symbol as TsSymbol, Type } from "tsrs/sync";

import { declarationNode, type NativeAst, type NativeTypes, type TsNode, unionMembers } from "../utils/checked-native-source.js";
import { isGeneratedFile } from "../utils/paths.js";

const TEXT = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`/gu;
const ZOD_OUTPUT = /^(?:\w+\.)?(?:infer|output|TypeOf)$/u;
const ZOD_METADATA_METHODS: ReadonlySet<string> = new Set(["describe", "meta"]);
const MAX_SHARE_MODULES = 64;
const FRAMEWORK_ENTRYPOINT =
  /(?:^|[\\/])(?:(?:src[\\/])?app[\\/](?:.*[\\/])?(?:page|layout|route|loading|error|not-found|template|default|global-error|forbidden|unauthorized|sitemap|robots|manifest|opengraph-image|twitter-image|icon|apple-icon)\.[cm]?[jt]sx?|(?:src[\\/])?(?:middleware|proxy|instrumentation)\.[cm]?[jt]s)$/u;
const SERVER_RUNTIME_SPECIFIER =
  /^(?:(?:cloudflare|bun):|next\/(?:headers|cookies|cache|server|og|dist\/server)(?:\/|$)|@opennextjs\/cloudflare(?:\/|$))/u;

export interface Advice {
  readonly messageId: "derive" | "hoist" | "field" | "fieldRenamed" | "share" | "shareRenamed" | "reuse";
  readonly union: string;
  /** The list or the options that hold the members already. */
  readonly source?: string;
  /** Suggested constant name when hoisting or placing a colliding list name. */
  readonly target?: string;
}

export interface Union {
  /** `View`, or `Claim["benefit"]` for a field. */
  readonly name: string;
  readonly type: TypeNode;
  readonly declaration: PropertySignatureDeclaration | TypeAliasDeclaration;
}

interface TypedList {
  readonly name: string;
  readonly entries: ReadonlySet<string>;
  readonly order: readonly string[];
  readonly isTopLevel: boolean;
  /** Comments may say why the list is written again. */
  readonly hasComment: boolean;
}

/** How to replace a list of a union of another module, of a field, or of one that is derived, when it holds all members. */
export function typedAdvice({ name: listName, entries, order, isTopLevel, hasComment }: TypedList, union: Union | undefined, native: NativeTypes, cwd: string): Advice | null {
  const { ast, checker } = native;
  if (!union) return null;
  const { name, declaration } = union;
  const type = unwrapTsType(union.type, ast);
  const file = declaration.getSourceFile();
  const owner = ast.findAncestor(declaration, (node) => ast.isTypeAliasDeclaration(node) || ast.isInterfaceDeclaration(node));
  if (owner?.parent !== file || owner.typeParameters || !canShare(file, native, cwd)) return null;
  const members = unionMembers(checker.getTypeAtLocation(type)).map((member) => member.isStringLiteralType() ? member.value : null);
  if (!isSame(entries, new Set(members))) return null;
  const isWritten = ast.isUnionTypeNode(type);
  const origin = originOf(type, native);
  if (isWritten ? !isLiteralUnion(type, ast) : !origin) return null;
  const sources = [...origin ? [origin] : [], ...file === native.source ? [] : listsIn(file, type, native)]
    .map((source) => ({ ...source, texts: sourceTexts(source, native) }))
    .filter(({ texts }) => texts.length === entries.size && isSame(entries, new Set(texts)));
  if (isWritten && sources.length === 0) {
    const start = declaration.type?.pos ?? declaration.name.end;
    if (hasMemberComment(file.text, start, declaration.end)) return null;
    return writtenAdvice(declaration, owner, file, native, isTopLevel, listName, name);
  }
  // In another order, the list may be a ranking, which no source can replace.
  const same = sources.find(({ texts }) => sameOrder(texts, order));
  return !same || hasComment || !canShare(same.declaration.getSourceFile(), native, cwd) ? null : { messageId: "reuse", union: name, source: same.name };
}

function writtenAdvice(
  declaration: PropertySignatureDeclaration | TypeAliasDeclaration,
  owner: TsNode,
  file: SourceFile,
  native: NativeTypes,
  isTopLevel: boolean,
  listName: string,
  union: string,
): Advice {
  if (declaration !== owner) {
    if (file === native.source || !hasTopLevelValueBinding(file, listName, native.ast)) return { messageId: "field", union };
    return { messageId: "fieldRenamed", union, target: freeFileListName(file, native.ast) };
  }
  if (file !== native.source) {
    return { messageId: hasTopLevelValueBinding(file, listName, native.ast) ? "shareRenamed" : "share", union };
  }
  return { messageId: isTopLevel ? "derive" : "hoist", union };
}

function freeFileListName(file: SourceFile, ast: NativeAst): string {
  if (!hasTopLevelValueBinding(file, "LIST", ast)) return "LIST";
  for (let suffix = 2; ; suffix++) {
    const candidate = `LIST_${suffix}`;
    if (!hasTopLevelValueBinding(file, candidate, ast)) return candidate;
  }
}

function hasTopLevelValueBinding(file: SourceFile, name: string, ast: NativeAst): boolean {
  return file.statements.some((statement) => statementBindsValue(statement, name, ast));
}

function statementBindsValue(statement: TsNode, name: string, ast: NativeAst): boolean {
  if (ast.isVariableStatement(statement)) {
    return statement.declarationList.declarations.some((decl) => bindingNameHas(decl.name, name, ast));
  }
  if (ast.isFunctionDeclaration(statement) || ast.isClassDeclaration(statement) || ast.isEnumDeclaration(statement)) {
    return statement.name?.text === name;
  }
  if (ast.isModuleDeclaration(statement)) return ast.isIdentifier(statement.name) && statement.name.text === name;
  if (ast.isImportEqualsDeclaration(statement)) return !statement.isTypeOnly && statement.name.text === name;
  if (ast.isExportDeclaration(statement)) return exportStatementBindsValue(statement, name, ast);
  if (!ast.isImportDeclaration(statement) || statement.importClause?.phaseModifier === ast.SyntaxKind.TypeKeyword) return false;
  const { name: defaultName, namedBindings } = statement.importClause ?? {};
  if (defaultName?.text === name) return true;
  if (!namedBindings) return false;
  if (ast.isNamespaceImport(namedBindings)) return namedBindings.name.text === name;
  return ast.isNamedImports(namedBindings) && namedBindings.elements.some((el) => !el.isTypeOnly && el.name.text === name);
}

function exportStatementBindsValue(statement: ExportDeclaration, name: string, ast: NativeAst): boolean {
  const { exportClause } = statement;
  if (statement.isTypeOnly || exportClause === undefined) return false;
  if (ast.isNamespaceExport(exportClause)) return exportClause.name.text === name;
  return ast.isNamedExports(exportClause) && exportClause.elements.some((el) => !el.isTypeOnly && el.name.text === name);
}

function bindingNameHas(binding: BindingName, name: string, ast: NativeAst): boolean {
  if (ast.isIdentifier(binding)) return binding.text === name;
  return binding.elements.some((el) => ast.isBindingElement(el) && el.name !== undefined && bindingNameHas(el.name, name, ast));
}

interface Source {
  readonly name: string;
  readonly declaration: VariableDeclaration;
  readonly isZod?: boolean;
}

function originOf(type: TypeNode, native: NativeTypes): Source | null {
  const { ast, checker } = native;
  const isZod = ast.isTypeReferenceNode(type) && ZOD_OUTPUT.test(type.typeName.getText());
  let query = isZod ? type.typeArguments?.[0] : undefined;
  if (ast.isIndexedAccessTypeNode(type) && unwrapTsType(type.indexType, ast).kind === ast.SyntaxKind.NumberKeyword) query = type.objectType;
  while (query && ast.isParenthesizedTypeNode(query)) query = query.type;
  if (!query || !ast.isTypeQueryNode(query) || !ast.isIdentifier(query.exprName)) return null;
  const name = query.exprName;
  const declaration = declarationsOf(name, native).find(ast.isVariableDeclaration);
  if (!declaration) return null;
  if (isZod) {
    const options = checker.getTypeAtLocation(name).getProperty("options");
    if (!options || !isStringArrayOrTuple(checker.getTypeOfSymbolAtLocation(options, name), native)) return null;
  }
  const sourceName = ast.isIdentifier(declaration.name) ? declaration.name.text : name.text;
  return { name: isZod ? `${sourceName}.options` : sourceName, declaration, isZod };
}

function isStringArrayOrTuple(type: Type, { checker, sync }: NativeTypes): boolean {
  if (!checker.isArrayType(type) && !checker.isTupleType(type)) return false;
  const element = checker.getIndexTypeOfType(type, sync.IndexKind.Number);
  return element !== undefined && unionMembers(element).every((member) => (member.flags & sync.TypeFlags.StringLike) !== 0);
}

function listsIn(file: SourceFile, target: TypeNode, native: NativeTypes): readonly Source[] {
  const { ast } = native;
  const otherOrigins = otherUnionOrigins(file, target, native);
  return file.statements
    .flatMap((statement) => ast.isVariableStatement(statement) && (statement.declarationList.flags & ast.NodeFlags.Const) !== 0
      ? [...statement.declarationList.declarations] : [])
    .flatMap((declaration) => {
      if (!ast.isIdentifier(declaration.name)) return [];
      const element = listElementOf(declaration, native);
      const isMatchingList = element !== null && unionOf(element, native)?.type === target ||
        !declaration.type && declaration.initializer !== undefined && !otherOrigins.has(declaration) &&
        isUnannotatedConstList(declaration.initializer, native);
      return isMatchingList ? [{ name: declaration.name.text, declaration }] : [];
    });
}

function otherUnionOrigins(file: SourceFile, target: TypeNode, native: NativeTypes): ReadonlySet<VariableDeclaration> {
  const { ast } = native;
  const origins = new Set<VariableDeclaration>();
  const visit = (node: TsNode): void => {
    if (ast.isTypeAliasDeclaration(node) || ast.isPropertySignatureDeclaration(node)) {
      const declared = node.type ? unwrapTsType(node.type, ast) : undefined;
      if (declared && declared !== target) {
        const origin = originOf(declared, native);
        if (origin) origins.add(origin.declaration);
      }
    }
    node.forEachChild(visit);
  };
  file.forEachChild(visit);
  return origins;
}

function isUnannotatedConstList(initializer: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  const node = unwrapTsExpr(initializer, ast);
  const frozen = frozenArgument(node, native);
  const target = frozen ? unwrapTsExpr(frozen, ast) : node;
  return (ast.isAsExpression(target) || ast.isTypeAssertion(target)) &&
    ast.isConstTypeReference(target.type) &&
    ast.isArrayLiteralExpression(unwrapTsExpr(target.expression, ast));
}

function listElementOf(declaration: VariableDeclaration, native: NativeTypes): TypeNode | null {
  const { ast } = native;
  if (!declaration.initializer) return null;
  const init = unwrapTsExpr(declaration.initializer, ast);
  if (!hasArrayInitializer(init, native)) return null;
  if (declaration.type) {
    if (!isTsReadonlyType(declaration.type, native)) return null;
    const element = tsElementOf(declaration.type, native);
    return element && isFieldOrName(element, ast) ? element : null;
  }
  const frozen = frozenArgument(init, native);
  const candidate = frozen ? unwrapTsExpr(frozen, ast) : init;
  if (!ast.isSatisfiesExpression(candidate)) return null;
  const isReadonly = frozen !== null || isTsReadonlyType(candidate.type, native) &&
    (isTsConstAssertion(candidate.expression, ast) || frozenArgument(candidate.expression, native) !== null);
  if (!isReadonly) return null;
  const element = tsElementOf(candidate.type, native);
  return element && isFieldOrName(element, ast) ? element : null;
}

function unwrapTsExpr(node: TsNode, ast: NativeAst): TsNode {
  let current = node;
  while (ast.isParenthesizedExpression(current)) current = current.expression;
  return current;
}

function frozenArgument(node: TsNode, native: NativeTypes): TsNode | null {
  const { ast } = native;
  const current = unwrapTsExpr(node, ast);
  return ast.isCallExpression(current) && ast.isPropertyAccessExpression(current.expression) &&
    isGlobalType(current.expression.expression, "Object", native) &&
    current.expression.name.text === "freeze" && current.arguments[0] !== undefined
    ? current.arguments[0] : null;
}

function isTsConstAssertion(node: TsNode, ast: NativeAst): boolean {
  const current = unwrapTsExpr(node, ast);
  return (ast.isAsExpression(current) || ast.isTypeAssertion(current)) && ast.isConstTypeReference(current.type);
}

function hasArrayInitializer(node: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  let current: TsNode | undefined = node;
  while (current) {
    if (ast.isAsExpression(current) || ast.isSatisfiesExpression(current) ||
      ast.isParenthesizedExpression(current) || ast.isTypeAssertion(current)) {
      current = current.expression;
      continue;
    }
    const frozen = frozenArgument(current, native);
    if (frozen) {
      current = frozen;
      continue;
    }
    return ast.isArrayLiteralExpression(current);
  }
  return false;
}

function isGlobalType(name: TsNode, expected: string, native: NativeTypes): boolean {
  const { ast, program } = native;
  return ast.isIdentifier(name) && name.text === expected &&
    declarationsOf(name, native).some((decl) => program.isSourceFileDefaultLibrary(decl.getSourceFile()));
}

function isTsReadonlyType(type: TypeNode, native: NativeTypes): boolean {
  const { ast } = native;
  const node = unwrapTsType(type, ast);
  if (ast.isTypeOperatorNode(node)) return node.operator === ast.SyntaxKind.ReadonlyKeyword;
  return ast.isTypeReferenceNode(node) &&
    (isGlobalType(node.typeName, "Readonly", native) || isGlobalType(node.typeName, "ReadonlyArray", native));
}

function tsElementOf(type: TypeNode, native: NativeTypes): TypeNode | null {
  const { ast } = native;
  const node = unwrapTsType(type, ast);
  if (ast.isArrayTypeNode(node)) return unwrapTsType(node.elementType, ast);
  if (ast.isTypeOperatorNode(node)) return node.operator === ast.SyntaxKind.ReadonlyKeyword ? tsElementOf(node.type, native) : null;
  const argument = ast.isTypeReferenceNode(node) ? node.typeArguments?.[0] : undefined;
  if (!ast.isTypeReferenceNode(node) || !argument) return null;
  if (isGlobalType(node.typeName, "Readonly", native)) return tsElementOf(argument, native);
  return isGlobalType(node.typeName, "Array", native) || isGlobalType(node.typeName, "ReadonlyArray", native)
    ? unwrapTsType(argument, ast) : null;
}

function unwrapTsType(type: TypeNode, ast: NativeAst): TypeNode {
  let current = type;
  while (ast.isParenthesizedTypeNode(current)) current = current.type;
  return current;
}

function stringTextOf(node: TsNode, ast: NativeAst): string | null {
  return ast.isStringLiteral(node) || ast.isNoSubstitutionTemplateLiteral(node) ? node.text : null;
}

function isLiteralUnion(type: TypeNode, ast: NativeAst): boolean {
  const node = unwrapTsType(type, ast);
  if (ast.isUnionTypeNode(node)) return node.types.every((member) => isLiteralUnion(member, ast));
  return ast.isLiteralTypeNode(node) && stringTextOf(node.literal, ast) !== null;
}

function isFieldOrName(type: TypeNode, ast: NativeAst): boolean {
  const node = unwrapTsType(type, ast);
  if (ast.isTypeReferenceNode(node)) return ast.isIdentifier(node.typeName) && !node.typeArguments;
  if (!ast.isIndexedAccessTypeNode(node)) return false;
  const index = unwrapTsType(node.indexType, ast);
  return ast.isLiteralTypeNode(index) && stringTextOf(index.literal, ast) !== null && isFieldOrName(node.objectType, ast);
}

function unwrapTsValue(node: TsNode, ast: NativeAst): TsNode {
  let current = node;
  while (ast.isAsExpression(current) || ast.isSatisfiesExpression(current) ||
    ast.isParenthesizedExpression(current) || ast.isTypeAssertion(current) || ast.isNonNullExpression(current)) {
    current = current.expression;
  }
  return current;
}

function sourceTexts(source: Source, native: NativeTypes): readonly string[] {
  if (source.isZod) {
    const arg = zodEnumArgument(source.declaration.initializer, native);
    return arg ? writtenTexts(arg, native) : [];
  }
  return writtenTexts(source.declaration.initializer, native);
}

function zodEnumArgument(value: TsNode | undefined, native: NativeTypes): TsNode | null {
  const { ast } = native;
  let current = value;
  while (current) {
    current = unwrapTsValue(current, ast);
    if (!ast.isCallExpression(current) || !ast.isPropertyAccessExpression(current.expression)) return null;
    const method = current.expression.name.text;
    if (method === "enum") return current.arguments[0] ?? null;
    if (!ZOD_METADATA_METHODS.has(method)) return null;
    current = current.expression.expression;
  }
  return null;
}

function writtenTexts(value: TsNode | undefined, native: NativeTypes, hops = 1): readonly string[] {
  const { ast } = native;
  if (!value) return [];
  const node = unwrapTsValue(value, ast);
  if (ast.isArrayLiteralExpression(node)) {
    const texts: string[] = [];
    for (const element of node.elements) {
      const text = stringTextOf(element, ast);
      if (text === null) return [];
      texts.push(text);
    }
    return texts;
  }
  const frozen = frozenArgument(node, native);
  if (frozen) return writtenTexts(frozen, native, hops);
  if (hops === 0 || !ast.isIdentifier(node)) return [];
  return writtenTexts(declarationsOf(node, native).find(ast.isVariableDeclaration)?.initializer, native, hops - 1);
}

function canShare(file: SourceFile, native: NativeTypes, cwd: string): boolean {
  if (file === native.source) return true;
  if (/[\\/]node_modules[\\/]/u.test(file.fileName) || isGeneratedFile({ filename: file.fileName, cwd }, file.text) ||
    FRAMEWORK_ENTRYPOINT.test(file.fileName)) return false;
  const isBrowser = isBrowserFile(native.source, native);
  const visited = new Set<SourceFile>([file]);
  const queue: SourceFile[] = [file];
  for (let index = 0; index < queue.length; index++) {
    const mod = queue[index];
    if (mod && !inspectShareModule(mod, isBrowser, native, visited, queue)) return false;
  }
  return true;
}

function inspectShareModule(
  mod: SourceFile,
  isBrowser: boolean,
  native: NativeTypes,
  visited: Set<SourceFile>,
  queue: SourceFile[],
): boolean {
  const { ast } = native;
  if (hasDirective(mod, "use server", ast) || !isBrowser && hasDirective(mod, "use client", ast)) return false;
  for (const ref of runtimeImportSpecifiers(mod, native)) {
    if (isServerOnlySpecifier(ref.specifier.text, isBrowser) || !enqueueRuntimeTargets(ref, mod, native, visited, queue)) {
      return false;
    }
  }
  return true;
}

type ModuleSpecifierLiteral = StringLiteral | NoSubstitutionTemplateLiteral;

interface RuntimeImportRef {
  readonly specifier: ModuleSpecifierLiteral;
  readonly isDynamic: boolean;
}

function runtimeImportSpecifiers(mod: SourceFile, native: NativeTypes): readonly RuntimeImportRef[] {
  const { ast } = native;
  const found: RuntimeImportRef[] = [];
  for (const statement of mod.statements) {
    const specifier = runtimeImport(statement, native);
    if (specifier) found.push({ specifier, isDynamic: false });
  }
  const visit = (node: TsNode): void => {
    if (ast.isCallExpression(node)) {
      const isDynamic = node.expression.kind === ast.SyntaxKind.ImportKeyword ||
        ast.isIdentifier(node.expression) && node.expression.text === "require";
      const first = node.arguments[0];
      if (isDynamic && first !== undefined && (ast.isStringLiteral(first) || ast.isNoSubstitutionTemplateLiteral(first))) {
        found.push({ specifier: first, isDynamic: true });
      }
    }
    node.forEachChild(visit);
  };
  mod.forEachChild(visit);
  return found;
}

function enqueueRuntimeTargets(
  ref: RuntimeImportRef,
  mod: SourceFile,
  native: NativeTypes,
  visited: Set<SourceFile>,
  queue: SourceFile[],
): boolean {
  const { ast } = native;
  const targets = resolvedTargetsOf(ref, mod, native);
  if (targets === null) return false;
  for (const decl of targets) {
    if (decl === native.source) return false;
    if (!ast.isSourceFile(decl) || decl.isDeclarationFile || /[\\/]node_modules[\\/]/u.test(decl.fileName) || visited.has(decl)) continue;
    if (visited.size >= MAX_SHARE_MODULES) return false;
    visited.add(decl);
    queue.push(decl);
  }
  return true;
}

function resolvedTargetsOf(ref: RuntimeImportRef, mod: SourceFile, native: NativeTypes): readonly TsNode[] | null {
  const direct = declarationsOf(ref.specifier, native);
  if (direct.length > 0) return direct;
  const text = ref.specifier.text;
  if (!text.startsWith(".")) return [];
  const relative = resolveRelativeSourceFile(mod.fileName, text, native.program);
  if (relative) return [relative];
  return ref.isDynamic ? null : [];
}

function resolveRelativeSourceFile(fromFile: string, specifier: string, program: Program): SourceFile | undefined {
  const base = resolve(dirname(fromFile), specifier);
  for (const candidate of relativeSourceCandidates(base)) {
    const found = program.getSourceFile(candidate);
    if (found) return found;
  }
  return undefined;
}

function relativeSourceCandidates(base: string): readonly string[] {
  const stem = base.replace(/\.[cm]?jsx?$/u, "");
  const mapped = stem !== base ? [`${stem}.ts`, `${stem}.tsx`, `${stem}.mts`, `${stem}.cts`] : [];
  return [
    base,
    ...mapped,
    `${base}.ts`,
    `${base}.tsx`,
    `${base}.mts`,
    `${base}.cts`,
    `${base}.js`,
    `${base}.jsx`,
    `${base}/index.ts`,
    `${base}/index.tsx`,
    `${base}/index.mts`,
    `${base}/index.js`,
  ];
}

function hasDirective({ statements }: SourceFile, directive: string, ast: NativeAst): boolean {
  for (const statement of statements) {
    if (!ast.isExpressionStatement(statement) || !ast.isStringLiteral(statement.expression)) break;
    if (statement.expression.text === directive) return true;
  }
  return false;
}

function isBrowserFile(source: SourceFile, native: NativeTypes): boolean {
  return hasDirective(source, "use client", native.ast) ||
    source.statements.some((statement) => runtimeImport(statement, native)?.text === "client-only");
}

function isServerOnlySpecifier(specifier: string, isBrowser: boolean): boolean {
  if (specifier === "server-only") return true;
  if (specifier === "client-only") return !isBrowser;
  return isBrowser && (isBuiltin(specifier) || SERVER_RUNTIME_SPECIFIER.test(specifier));
}

function runtimeImport(statement: TsNode, { ast }: NativeTypes): StringLiteral | null {
  if (!ast.isImportDeclaration(statement) && !ast.isExportDeclaration(statement)) return null;
  const { moduleSpecifier } = statement;
  if (!moduleSpecifier || !ast.isStringLiteral(moduleSpecifier)) return null;
  if (ast.isExportDeclaration(statement)) {
    const { exportClause } = statement;
    const isType = statement.isTypeOnly ||
      exportClause !== undefined && ast.isNamedExports(exportClause) &&
      exportClause.elements.length > 0 && exportClause.elements.every((element) => element.isTypeOnly);
    return isType ? null : moduleSpecifier;
  }
  const { name, namedBindings, phaseModifier } = statement.importClause ?? {};
  const isType = phaseModifier === ast.SyntaxKind.TypeKeyword ||
    !name && namedBindings && ast.isNamedImports(namedBindings) &&
    namedBindings.elements.length > 0 && namedBindings.elements.every((element) => element.isTypeOnly);
  return isType ? null : moduleSpecifier;
}

/** The alias or the field that writes or derives a union, behind imports, `type Tab = View` and `benefit: Benefit`. */
export function unionOf(node: TsNode, native: NativeTypes, seen: ReadonlySet<TsNode> = new Set()): Union | undefined {
  const { ast, checker } = native;
  let name = node;
  while (ast.isParenthesizedTypeNode(name)) name = name.type;
  const declaration = ast.isIndexedAccessTypeNode(name) ? fieldOf(name, native)
    : ast.isTypeReferenceNode(name) ? declarationsOf(name.typeName, native).find(ast.isTypeAliasDeclaration) : undefined;
  const raw = declaration?.type;
  if (!raw || seen.has(declaration)) return undefined;
  const type = unwrapTsType(raw, ast);
  if (isFieldOrName(type, ast) && checker.getTypeAtLocation(type).isUnionType()) {
    return unionOf(type, native, new Set([...seen, declaration]));
  }
  const canonical = ast.isTypeAliasDeclaration(declaration) ? declaration.name.text : fieldPathOf(declaration, native);
  return canonical === null ? undefined : { name: canonical, type, declaration };
}

function fieldOf(access: IndexedAccessTypeNode, native: NativeTypes): PropertySignatureDeclaration | undefined {
  const { ast, checker } = native;
  const index = unwrapTsType(access.indexType, ast);
  const key = ast.isLiteralTypeNode(index) ? stringTextOf(index.literal, ast) : null;
  if (key === null) return undefined;
  const [field, second] = nodesOf(checker.getTypeAtLocation(access.objectType).getProperty(key), native);
  // The type differs when the field is optional, or when a mapped type changes it.
  return field && !second && ast.isPropertySignatureDeclaration(field) && !field.postfixToken && field.type &&
    checker.getTypeAtLocation(field.type) === checker.getTypeAtLocation(access) ? field : undefined;
}

function fieldPathOf(declaration: PropertySignatureDeclaration, native: NativeTypes): string | null {
  const { ast } = native;
  const keys: string[] = [];
  let current: TsNode | undefined = declaration;
  while (current) {
    if (ast.isInterfaceDeclaration(current) || ast.isTypeAliasDeclaration(current)) {
      return `${current.name.text}${keys.reverse().map((key) => `[${JSON.stringify(key)}]`).join("")}`;
    }
    if (ast.isPropertySignatureDeclaration(current)) {
      if (current.postfixToken) return null;
      const key = propertyKeyOf(current.name, ast);
      if (key === null) return null;
      keys.push(key);
    } else if (!isTransparentFieldParent(current, native)) {
      return null;
    }
    current = current.parent;
  }
  return null;
}

function isTransparentFieldParent(node: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  if (ast.isTypeLiteralNode(node) || ast.isParenthesizedTypeNode(node) || ast.isIntersectionTypeNode(node)) return true;
  return ast.isTypeReferenceNode(node) && isGlobalType(node.typeName, "Readonly", native);
}

function propertyKeyOf(name: TsNode, ast: NativeAst): string | null {
  return ast.isIdentifier(name) || ast.isStringLiteral(name) || ast.isNoSubstitutionTemplateLiteral(name) ? name.text : null;
}

function declarationsOf(name: TsNode, native: NativeTypes): readonly TsNode[] {
  const { checker, sync } = native;
  const symbol = checker.getSymbolAtLocation(name);
  return nodesOf(symbol && (symbol.flags & sync.SymbolFlags.Alias) !== 0 ? checker.getAliasedSymbol(symbol) : symbol, native);
}

function nodesOf(symbol: TsSymbol | undefined, native: NativeTypes): readonly TsNode[] {
  return symbol?.declarations.map((handle) => declarationNode(native, handle)).filter((node) => node !== undefined) ?? [];
}

/** Whether a member of the union at this range has a comment, which has no place left when the union is derived. */
export function hasMemberComment(text: string, start: number, end: number): boolean {
  const union = text.slice(start, end);
  const tail = union.includes("\n") ? /^.*/u.exec(text.slice(end))?.[0] : "";
  return /\/[/*]/u.test(`${union}${tail}`.replace(TEXT, ""));
}

export function isSame(left: ReadonlySet<unknown>, right: ReadonlySet<unknown>): boolean {
  return left.size === right.size && left.isSubsetOf(right);
}

export function sameOrder(left: readonly string[], right: readonly string[]): boolean {
  return left.length === right.length && left.every((entry, index) => entry === right[index]);
}
