/**
 * @fileoverview no-duplicate-module-function — one function per package, imported where it is used.
 *
 * A module-level function that another module of the same package repeats has to be fixed twice. The rule looks up
 * each function's name in the package's other modules and reports a copy whose code agrees and whose module-level
 * names stand for the same things, unless it is the one exported copy.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { isFunction } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFrameworkEntrypoint } from "./_is-framework-entrypoint.js";
import { type ModuleBindings, moduleBindings } from "./_module-bindings.js";
import {
  copiesInPackage,
  isPackageSource,
  type ModuleCopy,
  modulesDeclaring,
  type PackageIndex,
  packageIndex,
  packageRootOf,
  placeOfCopy,
} from "./_package-modules.js";
import { type FunctionNode, syntaxShape } from "./_syntax-shape.js";

const NAME = "no-duplicate-module-function";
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

function isEntryFile(path: string): boolean {
  return isFrameworkEntrypoint(path, "default") || isFrameworkEntrypoint(path, "GET");
}

function isCalledByFramework(path: string, exports: readonly string[]): boolean {
  return exports.some((name) => isFrameworkEntrypoint(path, name) || ROUTE_CONFIG_FUNCTIONS.has(name) && isEntryFile(path));
}

/** The same function in other modules, unless `own` is the one exported copy. */
function copies(own: NamedFunction, module: ModuleBindings, index: PackageIndex, paths: readonly string[]): ModuleCopy[] {
  const { words } = syntaxShape(own.node);
  return copiesInPackage(own, {
    module,
    index,
    paths,
    mayContain: (text) => [...words].every((word) => text.includes(word)),
    declared: (peer) => namedFunctions(peer.program).find(({ name }) => name === own.name),
    isCalledByFramework,
  });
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
        const text = context.sourceCode.text;
        return (text.includes("function") || text.includes("=>")) && isPackageSource(context) ? undefined : false;
      },
      Program(program: ESTree.Program) {
        const path = context.filename;
        const functions = namedFunctions(program);
        const packageRoot = functions.length === 0 ? null : packageRootOf(path);
        if (packageRoot === null) return;
        const index = packageIndex(packageRoot);
        let module: ModuleBindings | undefined;
        for (const own of functions) {
          const paths = modulesDeclaring(index, own.name, path);
          if (paths.length === 0 || syntaxShape(own.node).size < MIN_NODES) continue;
          module ??= moduleBindings({ path, text: context.sourceCode.text, packageRoot, program });
          const other = placeOfCopy(copies(own, module, index, paths), context.cwd);
          if (other !== null) context.report({ node: own.id, messageId: "copiedFunction", data: { name: own.name, other } });
        }
      },
    };
  },
});
