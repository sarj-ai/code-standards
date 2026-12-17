import rule from "../../src/rules/no-swap-prone-positional-parameters.js";
import { ruleTester } from "./_tester.js";

const SOURCE_TARGET = "function copy(sourcePath: string, targetPath: string) {}";
const ERROR = { messageId: "swapProne" } as const;

ruleTester().run("no-swap-prone-positional-parameters", rule, {
  valid: [
    "function load(sourcePath: string = '') {}",
    "function copy(paths: { source: string; target: string }) {}",
    "function copy(sourcePath: SourcePath, targetPath: TargetPath) {}",
    "function move(sourceId: string, targetId: string) {}",
    "function move(sourcePath: string, targetPort: number) {}",
    "function compare(token1: string, token2: string) {}",
    "function show(width: number, total: number) {}",
    "function isKeyword(token: string, previous: string, keyword: string) { return token === keyword && previous !== '.'; }",
    "register((sourcePath: string, targetPath: string) => []);",
    "function copy(sourcePath: string, targetPath: string): void; function copy(sourcePath: string, targetPath: string) {}",
    "class Store extends BaseStore { copy(sourcePath: string, targetPath: string) {} }",
    "class Store implements Copier { copy(sourcePath: string, targetPath: string) {} }",
    SOURCE_TARGET + " register(copy);",
    { filename: "src/copy.test.ts", code: SOURCE_TARGET },
    { filename: "src/generated/copy.ts", code: SOURCE_TARGET },
  ],
  invalid: [
    { code: SOURCE_TARGET, errors: [ERROR] },
    { code: "function compare(expected: number, actual: number) {}", errors: [ERROR] },
    { code: "const compare = (expected: number, message: string, actual: number) => [expected, actual];", errors: [ERROR] },
    { code: "class Copier { copy(sourcePath: string, targetPath: string = '') {} }", errors: [ERROR] },
    { code: "function connect(serverURL: string, accessToken: string, basePath: string) {}", errors: [ERROR] },
    { code: "function transition(previous: string, next: string) {}", errors: [ERROR] },
  ],
});
