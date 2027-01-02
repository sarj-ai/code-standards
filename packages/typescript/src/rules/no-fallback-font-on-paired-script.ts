/**
 * @fileoverview no-fallback-font-on-paired-script — Latin next/font calls paired with a non-Latin script font must disable metric-adjusted system fallback.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsReference, type TsVariable } from "../types.js";
import { isNullish, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { behindConstants, typeOnlyReference } from "../utils/stable-value-binding.js";
import {
  findVariable,
  getPropertyName,
  scopedStaticString,
  staticPropertyName,
  staticValue,
} from "../utils/static-string.js";
import { isProductCode } from "./_server-reads.js";

const NAME = "no-fallback-font-on-paired-script";
const NEXT_FONT_IMPORT_RE = /["']next\/font\/(?:google|local)["']/u;
const GOOGLE_FONT_MODULE = "next/font/google";
const LOCAL_FONT_MODULE = "next/font/local";
const LATIN_SUBSET_RE = /^(?:latin(?:-ext)?|vietnamese)$/iu;
const NON_SCRIPT_SUBSET_RE = /^(?:braille|emoji|math|mayan-numerals|menu|music|signwriting|symbols2?)$/iu;
const UNICODE_RANGE_RE = /U\+(?<start>[0-9A-Fa-f?]+)(?:-(?<end>[0-9A-Fa-f]+))?/gu;
const FONT_EXT_RE = /\.(?:woff2?|otf|ttf|eot)$/iu;
const CJK_FAMILY_SUFFIX_RE = /^(?:Noto|IBM_Plex)_.*_(?<tag>SC|TC|HK|JP|KR)$/iu;
const MONOSPACE_GOOGLE_NAME_RE = /(?:^|_)(?:Mono|Code)(?:$|_)/iu;
const MONOSPACE_SLOT_RE = /(?:^|[-_])mono(?:$|[-_])|--font-mono\b/iu;
const MIN_SCRIPT_UNICODE_POINTS = 4;
const LATIN_LETTER_START = 0x0041;
const LATIN_LETTER_END = 0x007A;

const NON_LATIN_UNICODE_BLOCKS: readonly (readonly [number, number, string])[] = [
  [0x0370, 0x03FF, "greek"],
  [0x0400, 0x052F, "cyrillic"],
  [0x0530, 0x058F, "armenian"],
  [0x0590, 0x05FF, "hebrew"],
  [0x0600, 0x06FF, "arabic"],
  [0x0700, 0x074F, "syriac"],
  [0x0750, 0x077F, "arabic"],
  [0x0780, 0x07BF, "thaana"],
  [0x07C0, 0x086F, "non-latin"],
  [0x0870, 0x08FF, "arabic"],
  [0x0900, 0x097F, "devanagari"],
  [0x0980, 0x09FF, "bengali"],
  [0x0A00, 0x0A7F, "gurmukhi"],
  [0x0A80, 0x0AFF, "gujarati"],
  [0x0B00, 0x0B7F, "oriya"],
  [0x0B80, 0x0BFF, "tamil"],
  [0x0C00, 0x0C7F, "telugu"],
  [0x0C80, 0x0CFF, "kannada"],
  [0x0D00, 0x0D7F, "malayalam"],
  [0x0D80, 0x0DFF, "sinhala"],
  [0x0E00, 0x0E7F, "thai"],
  [0x0E80, 0x0EFF, "lao"],
  [0x0F00, 0x0FFF, "tibetan"],
  [0x1000, 0x109F, "myanmar"],
  [0x10A0, 0x10FF, "georgian"],
  [0x1100, 0x18AF, "non-latin"],
  [0x1F00, 0x1FFF, "greek"],
  [0x3000, 0x9FFF, "cjk"],
  [0xAC00, 0xD7AF, "korean"],
  [0xF900, 0xFAFF, "cjk"],
  [0xFB1D, 0xFB4F, "hebrew"],
  [0xFB50, 0xFDFF, "arabic"],
  [0xFE70, 0xFEFC, "arabic"],
];

const MONOSPACE_GOOGLE_FONTS: ReadonlySet<string> = new Set([
  "anonymous_pro",
  "azeret_mono",
  "b612_mono",
  "chivo_mono",
  "commit_mono",
  "courier_prime",
  "cutive_mono",
  "dm_mono",
  "fira_code",
  "fira_mono",
  "fragment_mono",
  "geist_mono",
  "ibm_plex_mono",
  "inconsolata",
  "jetbrains_mono",
  "martian_mono",
  "nova_mono",
  "overpass_mono",
  "oxygen_mono",
  "pt_mono",
  "red_hat_mono",
  "roboto_mono",
  "share_tech_mono",
  "sono",
  "source_code_pro",
  "space_mono",
  "spline_sans_mono",
  "ubuntu_mono",
  "victor_mono",
  "vt323",
  "xanh_mono",
]);

const SCRIPT_TOKEN_TO_FAMILY: ReadonlyMap<string, string> = new Map([
  ["almarai", "arabic"],
  ["amiri", "arabic"],
  ["arabic", "arabic"],
  ["armenian", "armenian"],
  ["bengali", "bengali"],
  ["cjk", "cjk"],
  ["cyrillic", "cyrillic"],
  ["devanagari", "devanagari"],
  ["ethiopic", "ethiopic"],
  ["farsi", "arabic"],
  ["georgian", "georgian"],
  ["greek", "greek"],
  ["gujarati", "gujarati"],
  ["gurmukhi", "gurmukhi"],
  ["hangul", "korean"],
  ["hanzi", "cjk"],
  ["hebrew", "hebrew"],
  ["hindi", "devanagari"],
  ["japanese", "cjk"],
  ["kanji", "cjk"],
  ["kannada", "kannada"],
  ["khmer", "khmer"],
  ["korean", "korean"],
  ["kufi", "arabic"],
  ["lao", "lao"],
  ["malayalam", "malayalam"],
  ["mongolian", "mongolian"],
  ["myanmar", "myanmar"],
  ["naskh", "arabic"],
  ["nastaliq", "arabic"],
  ["oriya", "oriya"],
  ["persian", "arabic"],
  ["rtl", "non-latin"],
  ["ruqaa", "arabic"],
  ["scheherazade", "arabic"],
  ["sinhala", "sinhala"],
  ["syriac", "syriac"],
  ["tajawal", "arabic"],
  ["tamil", "tamil"],
  ["telugu", "telugu"],
  ["thaana", "thaana"],
  ["thai", "thai"],
  ["tibetan", "tibetan"],
  ["urdu", "arabic"],
  ["vazirmatn", "arabic"],
]);

const KNOWN_CJK_GOOGLE_FONTS: ReadonlyMap<string, string> = new Map([
  ["biz_udgothic", "cjk"],
  ["biz_udmincho", "cjk"],
  ["biz_udpgothic", "cjk"],
  ["gowun_batang", "korean"],
  ["gowun_dodum", "korean"],
  ["kiwi_maru", "cjk"],
  ["klee_one", "cjk"],
  ["kosugi", "cjk"],
  ["kosugi_maru", "cjk"],
  ["m_plus_1p", "cjk"],
  ["m_plus_2", "cjk"],
  ["m_plus_rounded_1c", "cjk"],
  ["nanum_gothic", "korean"],
  ["nanum_myeongjo", "korean"],
  ["sawarabi_gothic", "cjk"],
  ["sawarabi_mincho", "cjk"],
  ["shippori_mincho", "cjk"],
  ["zen_kaku_gothic_new", "cjk"],
  ["zen_maru_gothic", "cjk"],
  ["zen_old_mincho", "cjk"],
]);

const KNOWN_MULTI_SCRIPT_GOOGLE_FONTS: ReadonlyMap<string, readonly string[]> = new Map([
  ["handjet", ["arabic", "hebrew", "cyrillic", "greek", "armenian"]],
  ["rubik", ["arabic", "hebrew", "cyrillic"]],
]);

const KNOWN_NON_LATIN_GOOGLE_FONTS: ReadonlyMap<string, string> = new Map([
  ["alef", "hebrew"],
  ["alexandria", "arabic"],
  ["almarai", "arabic"],
  ["amiri", "arabic"],
  ["amiri_quran", "arabic"],
  ["aref_ruqaa", "arabic"],
  ["aref_ruqaa_ink", "arabic"],
  ["assistant", "hebrew"],
  ["baloo_bhaijaan_2", "arabic"],
  ["beiruti", "arabic"],
  ["cairo", "arabic"],
  ["cairo_play", "arabic"],
  ["changa", "arabic"],
  ["david_libre", "hebrew"],
  ["el_messiri", "arabic"],
  ["frank_ruhl_libre", "hebrew"],
  ["fustat", "arabic"],
  ["gulzar", "arabic"],
  ["harmattan", "arabic"],
  ["heebo", "hebrew"],
  ["katibeh", "arabic"],
  ["kufam", "arabic"],
  ["lalezar", "arabic"],
  ["lateef", "arabic"],
  ["lemonada", "arabic"],
  ["mada", "arabic"],
  ["marhey", "arabic"],
  ["markazi_text", "arabic"],
  ["miriam_libre", "hebrew"],
  ["mirza", "arabic"],
  ["parastoo", "arabic"],
  ["qahiri", "arabic"],
  ["rakkas", "arabic"],
  ["readex_pro", "arabic"],
  ["reem_kufi", "arabic"],
  ["reem_kufi_fun", "arabic"],
  ["reem_kufi_ink", "arabic"],
  ["scheherazade", "arabic"],
  ["scheherazade_new", "arabic"],
  ["secular_one", "hebrew"],
  ["suez_one", "hebrew"],
  ["tajawal", "arabic"],
  ["vazirmatn", "arabic"],
  ["zain", "arabic"],
]);

const TRAILING_SHORT_SCRIPT_CODES: ReadonlyMap<string, string> = new Map([
  ["ar", "arabic"],
  ["jp", "cjk"],
  ["kr", "korean"],
]);

const FONT_STYLE_SUFFIX_TOKENS: ReadonlySet<string> = new Set([
  "black",
  "bold",
  "extrabold",
  "extralight",
  "italic",
  "light",
  "medium",
  "oblique",
  "regular",
  "semibold",
  "thin",
  "variable",
]);

type FontLoaderTarget =
  | { readonly kind: "google"; readonly fontName: string }
  | { readonly kind: "local" };

type FontScriptProfile =
  | { readonly kind: "non-script" }
  | {
      readonly kind: "scripted";
      readonly hasLatin: boolean;
      readonly providedNonLatinScripts: ReadonlySet<string>;
      readonly coveredNonLatinScripts: ReadonlySet<string>;
    };

interface UnicodeRangeAnalysis {
  readonly hasUnicodeRange: boolean;
  readonly coversLatinLetters: boolean;
  readonly nonLatinScripts: ReadonlySet<string>;
}

interface FontCallClassification {
  readonly call: ESTree.CallExpression;
  readonly script: FontScriptProfile;
  readonly disablesFallback: boolean;
  readonly isComposable: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Require `adjustFontFallback: false` on Latin-only `next/font` calls paired with a non-Latin script font.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingAdjustFontFallbackFalse:
        "This Latin font is loaded alongside a non-Latin script font without `adjustFontFallback: false`. When it precedes the paired font in a CSS `font-family` stack, Next.js's metric-adjusted system fallback (such as Arial or Times New Roman) has no `unicode-range` and intercepts non-Latin glyphs before the paired script font is reached. Add `adjustFontFallback: false` to this font's options so non-Latin glyphs fall through to the paired font.",
    },
  },
  createOnce(context) {
    let fontCalls: FontCallClassification[] = [];

    return {
      before() {
        fontCalls = [];
        return NEXT_FONT_IMPORT_RE.test(context.sourceCode.text) && isProductCode(context);
      },
      CallExpression(node: ESTree.CallExpression) {
        const classified = classifyFontCall(node, context.sourceCode);
        if (classified !== null) fontCalls.push(classified);
      },
      "Program:exit"() {
        const fileNonLatinScripts = collectFileNonLatinScripts(fontCalls);
        if (fileNonLatinScripts.size > 0) {
          for (const entry of fontCalls) {
            if (shouldReportFontCall(entry, fileNonLatinScripts)) {
              context.report({ node: entry.call, messageId: "missingAdjustFontFallbackFalse" });
            }
          }
        }
        fontCalls = [];
      },
    };
  },
});

function collectFileNonLatinScripts(fontCalls: readonly FontCallClassification[]): ReadonlySet<string> {
  const scripts = new Set<string>();
  for (const entry of fontCalls) {
    if (entry.script.kind !== "scripted") continue;
    for (const script of entry.script.providedNonLatinScripts) scripts.add(script);
  }
  return scripts;
}

function shouldReportFontCall(
  entry: FontCallClassification,
  fileNonLatinScripts: ReadonlySet<string>,
): boolean {
  if (entry.script.kind !== "scripted" || !entry.script.hasLatin || entry.disablesFallback || !entry.isComposable) {
    return false;
  }
  for (const script of fileNonLatinScripts) {
    if (!entry.script.coveredNonLatinScripts.has(script)) return true;
  }
  return false;
}

function classifyFontCall(call: ESTree.CallExpression, source: SourceCode): FontCallClassification | null {
  const target = fontLoaderTarget(call, source);
  if (target === null) return null;
  const [optionsArg] = call.arguments;
  const props = optionsArg !== undefined && optionsArg.type !== "SpreadElement"
    ? collectObjectProps(optionsArg, source, new Set())
    : new Map<string, Node>();
  const rawScript = target.kind === "google"
    ? classifyGoogleFont(target.fontName, props, source)
    : classifyLocalFont(call, props, source);
  const script = rawScript.kind === "scripted" &&
    rawScript.providedNonLatinScripts.size === 0 &&
    rawScript.coveredNonLatinScripts.size === 0 &&
    isMonospaceFontCall(target, call, props, source)
    ? { kind: "non-script" as const }
    : rawScript;
  return {
    call,
    script,
    disablesFallback: hasDisabledFallback(props, source),
    isComposable: isComposableFont(call, props, source),
  };
}

function fontLoaderTarget(call: ESTree.CallExpression, source: SourceCode): FontLoaderTarget | null {
  const callee = behindConstants(call.callee, source);
  if (callee.type === "Identifier") return identifierFontTarget(callee, source);
  if (callee.type === "MemberExpression") return memberFontTarget(callee, source);
  return null;
}

function identifierFontTarget(id: Identifier, source: SourceCode): FontLoaderTarget | null {
  const binding = importBindingFor(id, source);
  if (binding === null) return null;
  if (binding.moduleName === GOOGLE_FONT_MODULE && binding.specifier.type === "ImportSpecifier") {
    return { kind: "google", fontName: importSpecifierName(binding.specifier) };
  }
  const isLocalDefault =
    binding.moduleName === LOCAL_FONT_MODULE &&
    (binding.specifier.type === "ImportDefaultSpecifier" ||
      binding.specifier.type === "ImportSpecifier" && importSpecifierName(binding.specifier) === "default");
  return isLocalDefault ? { kind: "local" } : null;
}

function memberFontTarget(member: ESTree.MemberExpression, source: SourceCode): FontLoaderTarget | null {
  const object = behindConstants(member.object, source);
  if (object.type !== "Identifier") return null;
  const binding = importBindingFor(object, source);
  if (binding === null || binding.specifier.type !== "ImportNamespaceSpecifier") return null;
  const property = staticPropertyName(member, source);
  if (property === null) return null;
  if (binding.moduleName === GOOGLE_FONT_MODULE) return { kind: "google", fontName: property };
  return property === "default" ? { kind: "local" } : null;
}

function importBindingFor(id: Identifier, source: SourceCode): {
  readonly moduleName: string;
  readonly specifier: Node;
} | null {
  const variable = findVariable(source.getScope(id), id.name);
  const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (definition?.type !== "ImportBinding") return null;
  const declaration = parentOf(definition.node);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type") return null;
  const moduleName = declaration.source.value;
  if (moduleName !== GOOGLE_FONT_MODULE && moduleName !== LOCAL_FONT_MODULE) return null;
  return { moduleName, specifier: definition.node };
}

function isMonospaceFontCall(
  target: FontLoaderTarget,
  call: ESTree.CallExpression,
  props: ReadonlyMap<string, Node>,
  source: SourceCode,
): boolean {
  if (
    target.kind === "google" &&
    (MONOSPACE_GOOGLE_FONTS.has(target.fontName.toLowerCase()) || MONOSPACE_GOOGLE_NAME_RE.test(target.fontName))
  ) {
    return true;
  }
  const variableNode = props.get("variable");
  const variableText = variableNode === undefined ? null : scopedStaticString(variableNode, source);
  if (variableText !== null && MONOSPACE_SLOT_RE.test(variableText)) return true;
  const bindingId = localBindingIdentifier(call);
  return bindingId !== null && splitIdentifierTokens(bindingId.name).includes("mono");
}

function classifyGoogleFont(
  fontName: string,
  props: ReadonlyMap<string, Node>,
  source: SourceCode,
): FontScriptProfile {
  const subsetsNode = props.get("subsets");
  if (subsetsNode !== undefined) {
    const subsets = collectStaticStringArray(subsetsNode, source, new Set());
    if (subsets !== null && subsets.values.length > 0) {
      return profileFromGoogleSubsets(subsets.values, subsets.complete, fontName);
    }
  }
  return profileFromGoogleFontName(fontName);
}

function profileFromGoogleSubsets(
  values: readonly string[],
  complete: boolean,
  fontName: string,
): FontScriptProfile {
  let hasLatin = false;
  let hasScriptSubset = false;
  const nonLatinScripts = new Set<string>();
  const cjkScript = cjkScriptFromGoogleFontName(fontName);
  if (cjkScript !== null) {
    hasScriptSubset = true;
    nonLatinScripts.add(cjkScript);
  }
  for (const subset of values) {
    if (NON_SCRIPT_SUBSET_RE.test(subset)) continue;
    hasScriptSubset = true;
    if (LATIN_SUBSET_RE.test(subset)) {
      hasLatin = true;
    } else {
      nonLatinScripts.add(normalizeGoogleSubset(subset));
    }
  }
  if (!hasScriptSubset && complete) return { kind: "non-script" };
  if (nonLatinScripts.size > 0 || complete) {
    return {
      kind: "scripted",
      hasLatin,
      providedNonLatinScripts: nonLatinScripts,
      coveredNonLatinScripts: nonLatinScripts,
    };
  }
  return profileFromGoogleFontName(fontName);
}

function normalizeGoogleSubset(subset: string): string {
  const lower = subset.toLowerCase();
  if (lower.startsWith("chinese") || lower === "japanese") return "cjk";
  return lower.replace(/-ext$/u, "");
}

function profileFromGoogleFontName(fontName: string): FontScriptProfile {
  const cjkScript = cjkScriptFromGoogleFontName(fontName);
  if (cjkScript !== null) {
    const scripts = new Set([cjkScript]);
    return { kind: "scripted", hasLatin: false, providedNonLatinScripts: scripts, coveredNonLatinScripts: scripts };
  }
  const lower = fontName.toLowerCase();
  const known = KNOWN_NON_LATIN_GOOGLE_FONTS.get(lower);
  if (known !== undefined) {
    const scripts = new Set([known]);
    return { kind: "scripted", hasLatin: false, providedNonLatinScripts: scripts, coveredNonLatinScripts: scripts };
  }
  const multi = KNOWN_MULTI_SCRIPT_GOOGLE_FONTS.get(lower);
  if (multi !== undefined) {
    return {
      kind: "scripted",
      hasLatin: true,
      providedNonLatinScripts: new Set(),
      coveredNonLatinScripts: new Set(multi),
    };
  }
  const tokens = splitIdentifierTokens(fontName);
  const nonLatinScripts = new Set<string>();
  for (const token of tokens) {
    const family = SCRIPT_TOKEN_TO_FAMILY.get(token);
    if (family !== undefined) nonLatinScripts.add(family);
  }
  if (nonLatinScripts.size > 0) {
    return {
      kind: "scripted",
      hasLatin: false,
      providedNonLatinScripts: nonLatinScripts,
      coveredNonLatinScripts: nonLatinScripts,
    };
  }
  return { kind: "scripted", hasLatin: true, providedNonLatinScripts: new Set(), coveredNonLatinScripts: new Set() };
}

function cjkScriptFromGoogleFontName(fontName: string): string | null {
  const known = KNOWN_CJK_GOOGLE_FONTS.get(fontName.toLowerCase());
  if (known !== undefined) return known;
  const cjkMatch = CJK_FAMILY_SUFFIX_RE.exec(fontName);
  const cjkTag = cjkMatch?.groups?.["tag"]?.toLowerCase();
  if (cjkTag !== undefined) return cjkTag === "kr" ? "korean" : "cjk";
  const trailing = splitIdentifierTokens(fontName).at(-1);
  if (trailing === "jp") return "cjk";
  return trailing === "kr" ? "korean" : null;
}

function classifyLocalFont(
  call: ESTree.CallExpression,
  props: ReadonlyMap<string, Node>,
  source: SourceCode,
): FontScriptProfile {
  const rangeAnalysis = analyzeDeclarationUnicodeRanges(props, source);
  const nonLatinScripts = new Set<string>(rangeAnalysis.nonLatinScripts);
  const srcNode = props.get("src");
  if (srcNode !== undefined) {
    for (const srcPath of collectLocalSrcPaths(srcNode, source, new Set())) {
      const normalized = srcPath.replaceAll("\\", "/");
      const basename = normalized.slice(normalized.lastIndexOf("/") + 1).replace(FONT_EXT_RE, "");
      collectTokenScripts(normalized, false, nonLatinScripts);
      collectTokenScripts(basename, true, nonLatinScripts);
    }
  }
  const variableNode = props.get("variable");
  const variableText = variableNode === undefined ? null : scopedStaticString(variableNode, source);
  if (variableText !== null) collectTokenScripts(variableText, true, nonLatinScripts);
  const bindingId = localBindingIdentifier(call);
  if (bindingId !== null) collectTokenScripts(bindingId.name, true, nonLatinScripts);
  if (nonLatinScripts.size > 0) {
    return {
      kind: "scripted",
      hasLatin: false,
      providedNonLatinScripts: nonLatinScripts,
      coveredNonLatinScripts: nonLatinScripts,
    };
  }
  if (rangeAnalysis.hasUnicodeRange && !rangeAnalysis.coversLatinLetters) return { kind: "non-script" };
  return { kind: "scripted", hasLatin: true, providedNonLatinScripts: new Set(), coveredNonLatinScripts: new Set() };
}

function analyzeDeclarationUnicodeRanges(
  props: ReadonlyMap<string, Node>,
  source: SourceCode,
): UnicodeRangeAnalysis {
  const declarationsNode = props.get("declarations");
  const empty: UnicodeRangeAnalysis = {
    hasUnicodeRange: false,
    coversLatinLetters: false,
    nonLatinScripts: new Set(),
  };
  if (declarationsNode === undefined) return empty;
  const rangeTexts: string[] = [];
  for (const element of collectArrayElements(declarationsNode, source, new Set())) {
    const entryProps = collectObjectProps(element, source, new Set());
    const propNode = entryProps.get("prop");
    const valueNode = entryProps.get("value");
    if (propNode === undefined || valueNode === undefined) continue;
    const propName = scopedStaticString(propNode, source);
    if (propName === null || propName.toLowerCase() !== "unicode-range") continue;
    const rangeValue = scopedStaticString(valueNode, source);
    if (rangeValue !== null) rangeTexts.push(rangeValue);
  }
  if (rangeTexts.length === 0) return empty;
  return parseUnicodeRangeTexts(rangeTexts);
}

function parseUnicodeRangeTexts(rangeTexts: readonly string[]): UnicodeRangeAnalysis {
  let coversLatinLetters = false;
  const pointsByFamily = new Map<string, Set<number>>();
  const qualifiedFamilies = new Set<string>();
  for (const rangeText of rangeTexts) {
    for (const [start, end] of extractUnicodeCodepointIntervals(rangeText)) {
      if (start <= LATIN_LETTER_END && end >= LATIN_LETTER_START) coversLatinLetters = true;
      recordNonLatinInterval(start, end, pointsByFamily, qualifiedFamilies);
    }
  }
  for (const [family, points] of pointsByFamily) {
    if (points.size >= MIN_SCRIPT_UNICODE_POINTS) qualifiedFamilies.add(family);
  }
  return { hasUnicodeRange: true, coversLatinLetters, nonLatinScripts: qualifiedFamilies };
}

function extractUnicodeCodepointIntervals(rangeText: string): readonly (readonly [number, number])[] {
  const intervals: [number, number][] = [];
  for (const match of rangeText.matchAll(UNICODE_RANGE_RE)) {
    const startRaw = match.groups?.["start"];
    if (startRaw === undefined) continue;
    const endRaw = match.groups?.["end"];
    const start = Number.parseInt(startRaw.replaceAll("?", "0"), 16);
    const end = endRaw !== undefined
      ? Number.parseInt(endRaw, 16)
      : Number.parseInt(startRaw.replaceAll("?", "F"), 16);
    if (!Number.isNaN(start) && !Number.isNaN(end) && start <= end) intervals.push([start, end]);
  }
  return intervals;
}

function recordNonLatinInterval(
  start: number,
  end: number,
  pointsByFamily: Map<string, Set<number>>,
  qualifiedFamilies: Set<string>,
): void {
  for (const [blockStart, blockEnd, family] of NON_LATIN_UNICODE_BLOCKS) {
    if (qualifiedFamilies.has(family)) continue;
    const ovStart = Math.max(start, blockStart);
    const ovEnd = Math.min(end, blockEnd);
    if (ovStart > ovEnd) continue;
    if (ovEnd - ovStart + 1 >= MIN_SCRIPT_UNICODE_POINTS) {
      qualifiedFamilies.add(family);
      continue;
    }
    const points = pointsByFamily.get(family) ?? new Set<number>();
    for (let code = ovStart; code <= ovEnd; code += 1) points.add(code);
    pointsByFamily.set(family, points);
  }
}

function collectLocalSrcPaths(srcNode: Node, source: SourceCode, visited: Set<Node>): readonly string[] {
  const resolved = resolveValueNode(srcNode, source);
  if (visited.has(resolved)) return [];
  visited.add(resolved);
  const direct = scopedStaticString(resolved, source);
  if (direct !== null) return [direct];
  if (resolved.type !== "ArrayExpression") return [];
  const paths: string[] = [];
  for (const element of resolved.elements) {
    if (element === null) continue;
    if (element.type === "SpreadElement") {
      paths.push(...collectLocalSrcPaths(element.argument, source, visited));
      continue;
    }
    const itemString = scopedStaticString(element, source);
    if (itemString !== null) {
      paths.push(itemString);
      continue;
    }
    const pathNode = collectObjectProps(element, source, new Set()).get("path");
    const pathText = pathNode === undefined ? null : scopedStaticString(pathNode, source);
    if (pathText !== null) paths.push(pathText);
  }
  return paths;
}

function collectTokenScripts(text: string, allowTrailingShortCode: boolean, into: Set<string>): void {
  const tokens = splitIdentifierTokens(text);
  for (const token of tokens) {
    const family = SCRIPT_TOKEN_TO_FAMILY.get(token);
    if (family !== undefined) into.add(family);
  }
  if (!allowTrailingShortCode || tokens.includes("latin")) return;
  const trailing = effectiveTrailingToken(tokens);
  const shortFamily = trailing === undefined ? undefined : TRAILING_SHORT_SCRIPT_CODES.get(trailing);
  if (shortFamily !== undefined) into.add(shortFamily);
}

function effectiveTrailingToken(tokens: readonly string[]): string | undefined {
  let index = tokens.length - 1;
  while (index > 0 && FONT_STYLE_SUFFIX_TOKENS.has(tokens[index] ?? "")) index -= 1;
  return tokens[index];
}

function hasDisabledFallback(props: ReadonlyMap<string, Node>, source: SourceCode): boolean {
  const value = props.get("adjustFontFallback");
  if (value === undefined) return false;
  const resolved = resolveValueNode(value, source);
  const evaluated = staticValue(resolved);
  return evaluated !== null && evaluated.value === false;
}

function isComposableFont(
  call: ESTree.CallExpression,
  props: ReadonlyMap<string, Node>,
  source: SourceCode,
): boolean {
  if (hasNonEmptyVariableOption(props, source)) return true;
  const outer = outerExpression(call);
  const parent = parentOf(outer);
  if (parent?.type === "VariableDeclarator" && parent.init === outer) {
    if (parent.id.type === "ObjectPattern") return !isClassNameOnlyPattern(parent.id, source);
    if (parent.id.type === "Identifier") return isComposableIdentifierBinding(parent.id, source);
  }
  return !isClassNameMemberRead(call);
}

function hasNonEmptyVariableOption(props: ReadonlyMap<string, Node>, source: SourceCode): boolean {
  const variableNode = props.get("variable");
  if (variableNode === undefined) return false;
  const resolved = resolveValueNode(variableNode, source);
  if (isNullish(resolved)) return false;
  const text = scopedStaticString(resolved, source);
  return text === null || text.trim().length > 0;
}

function isClassNameOnlyPattern(pattern: ESTree.ObjectPattern, source: SourceCode): boolean {
  return pattern.properties.length > 0 && pattern.properties.every((entry) => {
    if (entry.type !== "Property") return false;
    const name = getPropertyName(entry) ?? (entry.computed ? scopedStaticString(entry.key, source) : null);
    return name === "className";
  });
}

function isComposableIdentifierBinding(bindingId: ESTree.BindingIdentifier, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(bindingId), bindingId.name);
  if (variable === null || isExportedVariable(variable)) return true;
  const reads = variable.references.filter(isReadReference);
  if (reads.length === 0) return true;
  return !reads.every((reference) => isClassNameMemberRead(reference.identifier));
}

function isExportedVariable(variable: TsVariable): boolean {
  const definition = variable.defs[0]?.node;
  const declaration = definition?.type === "VariableDeclarator" ? parentOf(definition) : definition;
  if (declaration != null && /^Export/u.test(parentOf(declaration)?.type ?? "")) return true;
  return variable.references.some(({ identifier }) => /^Export/u.test(parentOf(identifier)?.type ?? ""));
}

function isReadReference(reference: TsReference): boolean {
  return !reference.isWrite() && !typeOnlyReference(reference);
}

function isClassNameMemberRead(node: Node): boolean {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  return parent?.type === "MemberExpression" &&
    parent.object === outer &&
    getPropertyName(parent) === "className";
}

function localBindingIdentifier(call: ESTree.CallExpression): ESTree.BindingIdentifier | null {
  const outer = outerExpression(call);
  const parent = parentOf(outer);
  if (parent?.type !== "VariableDeclarator" || parent.init !== outer || parent.id.type !== "Identifier") {
    return null;
  }
  return parent.id;
}

function collectStaticStringArray(
  input: Node,
  source: SourceCode,
  visited: Set<Node>,
): { readonly values: readonly string[]; readonly complete: boolean } | null {
  const resolved = resolveValueNode(input, source);
  if (resolved.type !== "ArrayExpression" || visited.has(resolved)) return null;
  visited.add(resolved);
  const values: string[] = [];
  let complete = true;
  for (const element of resolved.elements) {
    if (element === null) {
      complete = false;
      continue;
    }
    if (element.type === "SpreadElement") {
      const spread = collectStaticStringArray(element.argument, source, visited);
      if (spread === null) {
        complete = false;
      } else {
        values.push(...spread.values);
        if (!spread.complete) complete = false;
      }
      continue;
    }
    const text = scopedStaticString(element, source);
    if (text === null) complete = false;
    else values.push(text);
  }
  return { values, complete };
}

function collectArrayElements(input: Node, source: SourceCode, visited: Set<Node>): readonly Node[] {
  const resolved = resolveValueNode(input, source);
  if (resolved.type !== "ArrayExpression" || visited.has(resolved)) return [];
  visited.add(resolved);
  const elements: Node[] = [];
  for (const element of resolved.elements) {
    if (element === null) continue;
    if (element.type === "SpreadElement") {
      elements.push(...collectArrayElements(element.argument, source, visited));
    } else {
      elements.push(element);
    }
  }
  return elements;
}

function collectObjectProps(
  input: Node,
  source: SourceCode,
  visited: Set<Node>,
): Map<string, Node> {
  const props = new Map<string, Node>();
  const resolved = resolveValueNode(input, source);
  if (visited.has(resolved)) return props;
  const assignArgs = unwrapObjectAssignArgs(resolved);
  if (assignArgs !== null) {
    visited.add(resolved);
    for (const arg of assignArgs) {
      for (const [key, value] of collectObjectProps(arg, source, visited)) props.set(key, value);
    }
    return props;
  }
  if (resolved.type !== "ObjectExpression") return props;
  visited.add(resolved);
  for (const entry of resolved.properties) {
    if (entry.type === "SpreadElement") {
      for (const [key, value] of collectObjectProps(entry.argument, source, visited)) props.set(key, value);
    } else if (entry.type === "Property") {
      const key = staticPropertyName(entry, source);
      if (key !== null) props.set(key, entry.value);
    }
  }
  return props;
}

function unwrapObjectAssignArgs(node: Node): readonly Node[] | null {
  if (node.type !== "CallExpression" || node.arguments.length === 0 || !isObjectStaticMethod(node.callee, "assign")) {
    return null;
  }
  return node.arguments.filter((arg) => arg.type !== "SpreadElement");
}

function splitIdentifierTokens(text: string): readonly string[] {
  return text
    .replaceAll(/([a-z\d])(?=[A-Z])|([A-Z]+)(?=[A-Z][a-z])/gu, "$1$2 ")
    .toLowerCase()
    .split(/[^a-z\d]+/u)
    .filter((token) => token.length > 0);
}

function resolveValueNode(input: Node, source: SourceCode): Node {
  let current = behindConstants(input, source);
  for (let depth = 0; depth < 4; depth += 1) {
    const frozen = unwrapObjectFreeze(current);
    if (frozen === null) break;
    current = behindConstants(frozen, source);
  }
  return current;
}

function unwrapObjectFreeze(node: Node): Node | null {
  if (node.type !== "CallExpression" || node.arguments.length === 0 || !isObjectStaticMethod(node.callee, "freeze")) {
    return null;
  }
  const [first] = node.arguments;
  return first !== undefined && first.type !== "SpreadElement" ? first : null;
}

function isObjectStaticMethod(callee: Node, method: "assign" | "freeze"): boolean {
  return callee.type === "MemberExpression" &&
    !callee.computed &&
    callee.object.type === "Identifier" &&
    callee.object.name === "Object" &&
    callee.property.type === "Identifier" &&
    callee.property.name === method;
}
