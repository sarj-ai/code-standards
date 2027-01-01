/**
 * @fileoverview no-duplicate-module-function — one function per package, imported where it is used.
 *
 * A module-level function that another module of the same package repeats has to be fixed twice. The rule looks up
 * each function's name in the package's other modules and reports a copy whose code agrees and whose module-level
 * names stand for the same things, unless it is the one exported copy.
 */

import { dirname, relative } from "node:path";

import { defineRule, type ESTree, type Node } from "../types.js";
import { isFunction } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  candidatePaths,
  DECLARATION_FILE,
  type DeclarationIndex,
  declarationIndex,
  lineOf,
  parsedCandidate,
  SOURCE_FILE,
} from "./_declaration-index.js";
import { isFrameworkEntrypoint } from "./_is-framework-entrypoint.js";
import { type ModuleBindings, moduleBindings, sameCode } from "./_module-bindings.js";
import { findPackageRoot, parseModuleSource } from "./_shadcn-project.js";
import { type FunctionNode, syntaxShape } from "./_syntax-shape.js";

const NAME = "no-duplicate-module-function";
/** A formatted module starts its own declarations at the line start, unlike those inside a function. */
const DECLARED_NAME = /^(?:export\s+)?(?:default\s+)?(?:(?:async\s+)?function\b[\s*]*|const\s+)([A-Za-z_$][\w$]*)/gmu;
const MIN_NODES = 16;
const ROUTE_CONFIG_FUNCTIONS: ReadonlySet<string> = new Set([
  "generateImageMetadata", "generateMetadata", "generateSitemaps", "generateStaticParams", "generateViewport",
  "getServerSideProps", "getStaticPaths", "getStaticProps",
]);

interface NamedFunction {
  readonly name: string;
  readonly id: Node;
  readonly node: FunctionNode;
}

interface FunctionModule extends ModuleBindings {
  readonly functions: readonly NamedFunction[];
}

interface Copy {
  readonly path: string;
  readonly line: number;
  readonly exported: boolean;
}

type FunctionIndex = DeclarationIndex<FunctionModule | null>;

const indexes = new Map<string, FunctionIndex>();
const packageRoots = new Map<string, string | null>();

function packageRootOf(filename: string): string | null {
  const directory = dirname(filename);
  let root = packageRoots.get(directory);
  if (root === undefined) {
    root = findPackageRoot(directory);
    packageRoots.set(directory, root);
  }
  return root;
}

function functionIndex(root: string): FunctionIndex {
  let index = indexes.get(root);
  if (index === undefined) {
    index = declarationIndex(root, { mayDeclare: null, eachDeclaration, nestedPackages: false });
    indexes.set(root, index);
  }
  return index;
}

function eachDeclaration(text: string, record: (kind: string, name: string) => void): void {
  for (const [, name] of text.matchAll(DECLARED_NAME)) if (name !== undefined) record("function", name);
}

/** The module-level functions with a name, without overloaded ones. */
function namedFunctions(program: ESTree.Program): NamedFunction[] {
  const found: NamedFunction[] = [];
  const overloaded = new Set<string>();
  for (const statement of program.body) {
    const declaration = statement.type === "ExportNamedDeclaration" || statement.type === "ExportDefaultDeclaration" ? statement.declaration : statement;
    if (declaration?.type === "TSDeclareFunction" && declaration.id !== null) overloaded.add(declaration.id.name);
    else if (declaration?.type === "FunctionDeclaration" && declaration.id !== null && declaration.body !== null) {
      found.push({ name: declaration.id.name, id: declaration.id, node: declaration });
    } else if (declaration?.type === "VariableDeclaration" && declaration.kind === "const") {
      for (const { id, init } of declaration.declarations) {
        if (id.type === "Identifier" && init !== null && isFunction(init)) found.push({ name: id.name, id, node: init });
      }
    }
  }
  return overloaded.size === 0 ? found : found.filter(({ name }) => !overloaded.has(name));
}

function readModule(path: string, text: string, packageRoot: string): FunctionModule | null {
  const program = parseModuleSource({ path, source: text, options: { lang: path.endsWith("x") ? "tsx" : "ts", preserveParens: false } });
  return program === null ? null : functionModule({ path, text, packageRoot, program });
}

function functionModule(module: Parameters<typeof moduleBindings>[0]): FunctionModule {
  return { ...moduleBindings(module), functions: namedFunctions(module.program) };
}

function exportedAs(module: ModuleBindings, name: string): string[] {
  return [...module.exports].flatMap(([exported, local]) => local === name ? [exported] : []);
}

function isEntryFile(path: string): boolean {
  return isFrameworkEntrypoint(path, "default") || isFrameworkEntrypoint(path, "GET");
}

function isCalledByFramework(path: string, exports: readonly string[]): boolean {
  return exports.some((name) => isFrameworkEntrypoint(path, name) || ROUTE_CONFIG_FUNCTIONS.has(name) && isEntryFile(path));
}

/** The same function in other modules, unless `own` is the one exported copy. */
function copies(own: NamedFunction, module: FunctionModule, index: FunctionIndex, paths: readonly string[]): Copy[] {
  const exports = exportedAs(module, own.name);
  if (isCalledByFramework(module.path, exports)) return [];
  const { words } = syntaxShape(own.node);
  const mayContain = (text: string): boolean => [...words].every((word) => text.includes(word));
  const others = paths.flatMap((path): Copy[] => {
    const peer = parsedCandidate(index, path, mayContain, (file, text) => readModule(file, text, index.root));
    const other = peer?.functions.find(({ name }) => name === own.name);
    if (peer == null || other === undefined || !sameCode({ node: own.node, module }, { node: other.node, module: peer })) return [];
    const names = exportedAs(peer, own.name);
    return isCalledByFramework(path, names) ? [] : [{ path, line: lineOf(peer.text, other.id.start), exported: names.length > 0 }];
  });
  return exports.length > 0 && others.every((other) => !other.exported) ? [] : others;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Write each module-level function once per package and import it, instead of copying it into another module.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      copiedFunction: "`{{name}}` is a copy of the function in {{other}}, so a fix to one leaves the other as it was. Keep one, in a module both files can import.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { cwd, filename } = context;
        const text = context.sourceCode.text;
        const file = { filename, cwd };
        if (!SOURCE_FILE.test(filename) || DECLARATION_FILE.test(filename) || !text.includes("function") && !text.includes("=>") ||
          isTestFile(file) || isStoryFile(file, ["storyTree"]) || isGeneratedFile(file, text)) return false;
        return undefined;
      },
      Program(program: ESTree.Program) {
        const path = context.filename;
        const functions = namedFunctions(program);
        const packageRoot = functions.length === 0 ? null : packageRootOf(path);
        if (packageRoot === null) return;
        const index = functionIndex(packageRoot);
        let module: FunctionModule | undefined;
        for (const own of functions) {
          const paths = candidatePaths(index, "function", own.name)
            .filter((other) => other !== path && !isStoryFile({ filename: other, cwd: packageRoot }, ["storyTree"]));
          if (paths.length === 0 || syntaxShape(own.node).size < MIN_NODES) continue;
          module ??= functionModule({ path, text: context.sourceCode.text, packageRoot, program });
          const others = copies(own, module, index, paths);
          const other = others.find((item) => item.exported) ?? others[0];
          if (other === undefined) continue;
          context.report({
            node: own.id,
            messageId: "copiedFunction",
            data: { name: own.name, other: `${relative(context.cwd, other.path)}:${String(other.line)}` },
          });
        }
      },
    };
  },
});
