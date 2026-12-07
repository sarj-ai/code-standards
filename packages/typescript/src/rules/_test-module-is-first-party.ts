/** @fileoverview _test-module-is-first-party — recognize relative imports and conventional local alias prefixes. */

const LOCAL_PREFIXES = ["./", "../", "@/", "~/", "#"] as const;

export function testModuleIsFirstParty(source: string, additional: readonly string[] = []): boolean {
  return LOCAL_PREFIXES.some(prefix => source.startsWith(prefix)) ||
    additional.some(prefix => source.startsWith(prefix));
}
