import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { resolve } from "node:path";
import process from "node:process";
import { URL } from "node:url";
import { parseArgs, TextEncoder } from "node:util";
import { gzipSync } from "node:zlib";

import {
  SITE_BASE_PATH,
  SITE_ORIGIN,
  siteHref,
  siteUrl,
} from "../src/lib/site.ts";
import {
  parseCatalog,
  type ThirdPartyProvider,
  type ThirdPartyRule,
} from "../src/lib/third-party-catalog.ts";
import { mapChunked } from "./_map-chunked.ts";
import { array, record, text } from "./_json.ts";

const appRoot = resolve(import.meta.dirname, "..");
const artifactPath = resolve(
  appRoot,
  "src/generated/third-party-rules.v1.json",
);
const assetRoot = resolve(appRoot, "dist");
const distRoot = resolve(assetRoot, SITE_BASE_PATH.slice(1));
const { tokens } = parseArgs({
  options: { source: { type: "boolean" }, dist: { type: "boolean" } },
  tokens: true,
  strict: false,
  allowPositionals: true,
});
const first = tokens.at(0);
const mode = first?.kind === "option" && first.value === undefined ? first.rawName : undefined;
const engineeringDestinations = new Set([
  "/engineering/",
  "/engineering/projects/lra/ui/v1/docs.css",
  "/engineering/projects/lra/ui/v1/navigation.js",
  "/engineering/projects/lra/ui/v1/sarj-logo.svg",
]);

assert.ok(
  mode === "--source" || mode === "--dist",
  "usage: node scripts/verify-third-party-catalog.ts --source|--dist",
);

const catalog = parseCatalog(
  JSON.parse(await readFile(artifactPath, "utf8")) as unknown,
);
const profiles = ["application", "standard"];
const autofixValues = new Set(["always", "available", "none", "sometimes"]);
const pageSize = 28;

function verifySource() {
  exactFields(
    catalog,
    ["profiles", "providers", "rules", "schemaVersion"],
    "catalog",
  );
  assert.equal(catalog.schemaVersion, 1);
  assert.deepEqual(catalog.profiles, profiles);
  assert.ok(catalog.providers.length > 0, "catalog must contain providers");
  assert.ok(catalog.rules.length > 0, "catalog must contain rules");

  const providerIds = new Set<string>();
  for (const [index, provider] of catalog.providers.entries()) {
    const label = `providers[${String(index)}]`;
    exactFields(
      provider,
      [
        "engine",
        "homepage",
        "id",
        "label",
        "package",
        "projectionScope",
        "version",
      ],
      label,
    );
    for (const field of [
      "engine",
      "id",
      "label",
      "package",
      "version",
    ] as const)
      nonemptyString(provider[field], `${label}.${field}`);
    assert.match(
      provider.id,
      /^[a-z0-9]+(?:-[a-z0-9]+)*$/u,
      `${label}.id must be route-safe`,
    );
    assert.ok(
      !providerIds.has(provider.id),
      `duplicate provider ${provider.id}`,
    );
    providerIds.add(provider.id);
    httpsUrl(provider.homepage, `${label}.homepage`);
    assert.ok(
      provider.projectionScope === "complete" ||
        provider.projectionScope === "config-explicit" ||
        ["provider-only"].includes(provider.projectionScope),
      `${label}.projectionScope is invalid`,
    );
  }
  assert.deepEqual(
    catalog.providers.map(({ id }) => id),
    [...providerIds].sort(),
    "providers must use canonical ID order",
  );

  const ruleKeys = new Set<string>();
  const ruleAnchors = new Set<string>();
  const ruleCounts = new Map(
    [...providerIds].map((providerId) => [providerId, 0]),
  );
  for (const [index, rule] of catalog.rules.entries()) {
    const label = `rules[${String(index)}]`;
    exactFields(
      rule,
      [
        "autofix",
        "displayId",
        "docsUrl",
        "family",
        "hasSuggestions",
        "id",
        "key",
        "profiles",
        "provider",
        "summary",
      ],
      label,
    );
    for (const field of [
      "displayId",
      "id",
      "key",
      "provider",
      "summary",
    ] as const)
      nonemptyString(rule[field], `${label}.${field}`);
    assert.ok(
      providerIds.has(rule.provider),
      `${label} references unknown provider ${rule.provider}`,
    );
    assert.equal(
      rule.key,
      `${rule.provider}:${rule.id}`,
      `${label}.key must match provider and ID`,
    );
    assert.ok(!ruleKeys.has(rule.key), `duplicate rule ${rule.key}`);
    ruleKeys.add(rule.key);
    const anchor = anchorForRule(rule);
    assert.ok(!ruleAnchors.has(anchor), `duplicate rule anchor ${anchor}`);
    ruleAnchors.add(anchor);
    httpsUrl(rule.docsUrl, `${label}.docsUrl`);
    assert.ok(rule.family === null || rule.family.length > 0);
    assert.ok(autofixValues.has(rule.autofix), `${label}.autofix is invalid`);
    assert.deepEqual(
      rule.profiles.map(({ name }) => name),
      profiles,
      `${label} must describe both profiles in canonical order`,
    );
    for (const [profileIndex, profile] of rule.profiles.entries()) {
      const profileLabel = `${label}.profiles[${String(profileIndex)}]`;
      exactFields(profile, ["contexts", "name"], profileLabel);
      assert.ok(
        profile.contexts.length > 0,
        `${profileLabel} must contain an enabled context`,
      );
      const contextIds = new Set<string>();
      for (const [contextIndex, context] of profile.contexts.entries()) {
        const contextLabel = `${profileLabel}.contexts[${String(contextIndex)}]`;
        exactFields(context, ["id", "label", "level"], contextLabel);
        nonemptyString(context.id, `${contextLabel}.id`);
        nonemptyString(context.label, `${contextLabel}.label`);
        assert.ok(
          ["error", "warning"].includes(context.level),
          `${contextLabel}.level is invalid`,
        );
        assert.ok(
          !contextIds.has(context.id),
          `${profileLabel} has duplicate context ${context.id}`,
        );
        contextIds.add(context.id);
      }
    }
    ruleCounts.set(rule.provider, (ruleCounts.get(rule.provider) ?? 0) + 1);
  }
  assert.deepEqual(
    catalog.rules.map(({ key }) => key),
    [...ruleKeys].sort(),
    "rules must use canonical key order",
  );
  const providersById = new Map(catalog.providers.map((provider) => [provider.id, provider]));
  for (const [providerId, count] of ruleCounts) {
    const provider = providersById.get(providerId);
    if (provider?.projectionScope !== "provider-only")
      assert.ok(count > 0, `${providerId} must own at least one rule`);
  }
  return ruleCounts;
}

function exactFields(value: object, expected: readonly string[], label: string) {
  assert.deepEqual(
    Object.keys(value).sort(),
    [...expected].sort(),
    `${label} has unexpected fields`,
  );
}

function httpsUrl(value: string, label: string) {
  nonemptyString(value, label);
  assert.equal(new URL(value).protocol, "https:", `${label} must use HTTPS`);
}

function nonemptyString(value: string, label: string) {
  assert.ok(value.length > 0, `${label} must not be empty`);
}

async function verifyDist(ruleCounts: Map<string, number>) {
  assert.deepEqual((await readdir(assetRoot)).sort(), [
    "_headers",
    "_redirects",
    "engineering",
  ]);
  assert.deepEqual(await readdir(resolve(assetRoot, "engineering", "projects")), [
    "code-standards",
  ]);
  const headers = await readFile(resolve(assetRoot, "_headers"), "utf8");
  assert.ok(headers.startsWith(`${siteHref("/*")}\n`));
  assert.ok(!headers.includes("\n/*\n"));
  await readFile(resolve(distRoot, "404.html"), "utf8");
  await verifyInternalLinks();
  const index = await readFile(
    resolve(distRoot, "third-party-linters/index.html"),
    "utf8",
  );
  assert.ok(
    index.includes(
      `http-equiv="refresh" content="0;url=${siteHref("/third-party-linters/ruff/")}"`,
    ),
    "index must redirect to Ruff",
  );
  const redirects = await readFile(resolve(assetRoot, "_redirects"), "utf8");
  for (const source of ["/third-party-linters", "/third-party-linters/"]) {
    assert.ok(
      redirects
        .split("\n")
        .includes(
          `${siteHref(source)} ${siteHref("/third-party-linters/ruff/")} 301`,
        ),
    );
  }
  const expectedDirectories = catalog.providers.map(({ id }) => id).sort();
  const actualDirectories = (
    await readdir(resolve(distRoot, "third-party-linters"), {
      withFileTypes: true,
    })
  )
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();
  assert.deepEqual(
    actualDirectories,
    expectedDirectories,
    "built provider routes must exactly match the catalog",
  );

  const expectedProviderOrder = providersForNavigation().map(({ id }) => id);
  const rulesIndex = await readFile(
    resolve(distRoot, "rules/index.html"),
    "utf8",
  );
  assert.ok(
    !detailsAttributesForSummary(rulesIndex, "Third party Rules").includes(
      "open",
    ),
    "Third party Rules must be closed by default outside its active routes",
  );
  const engineIds = ["python", "oxlint", "iac", "sql", "text"];
  assert.deepEqual(
    [...rulesIndex.matchAll(/data-sidebar-engine="([^"]+)"/gu)].map(
      (match) => match[1],
    ),
    engineIds,
    "the sidebar must expose one icon hook for every rendered rule engine",
  );
  const stylesheet = await readFile(
    resolve(appRoot, "src/styles/global.css"),
    "utf8",
  );
  assert.ok(
    stylesheet.includes("a[data-sidebar-engine]::before"),
    "sidebar engine marks need a shared decorative box",
  );
  for (const engineId of engineIds) {
    assert.ok(
      new RegExp(
        String.raw`data-sidebar-engine=(["'])${engineId}\1\]\s*\{\s*--sidebar-engine-mark:\s*url\(`,
        "u",
      ).test(stylesheet),
      `${engineId} must define a sidebar engine mark`,
    );
  }

  await mapChunked(catalog.providers, async (provider) =>
    verifyProviderPages(provider, expectedProviderOrder),
  );

  const sitemap = await readFile(resolve(distRoot, "sitemap-0.xml"), "utf8");
  assert.ok(
    !sitemap.includes(`<loc>${siteUrl("/third-party-linters/")}</loc>`),
  );
  for (const provider of catalog.providers) {
    const totalPages = Math.ceil((ruleCounts.get(provider.id) ?? 0) / pageSize);
    for (let pageNumber = 1; pageNumber <= totalPages; pageNumber += 1) {
      assert.ok(
        sitemap.includes(
          `<loc>${new URL(providerPageHref(provider.id, pageNumber), SITE_ORIGIN).href}</loc>`,
        ),
        `sitemap must include ${provider.id} page ${String(pageNumber)}`,
      );
    }
  }
}

async function verifyInternalLinks() {
  const files = new Set(await readdir(assetRoot, { recursive: true }));
  const pages = [...files].filter((file) => file.endsWith(".html"));
  await mapChunked(pages, async (file) => {
    verifyLinksOf(file, await readFile(resolve(assetRoot, file), "utf8"), files);
  });
}

function verifyLinksOf(file: string, document: string, files: ReadonlySet<string>) {
  for (const href of htmlHrefs(document)) {
    if (!href.startsWith("/") || href.startsWith("//")) continue;
    const path = new URL(href, SITE_ORIGIN).pathname;
    if (engineeringDestinations.has(path)) continue;
    assert.ok(
      path.startsWith(SITE_BASE_PATH),
      `${file}: link escapes project base: ${href}`,
    );
    const target = decodeURIComponent(path.slice(1));
    assert.ok(
      files.has(target) || files.has(`${target}index.html`),
      `${file}: missing link target: ${href}`,
    );
  }
}

async function verifyProviderPages(
  provider: ThirdPartyProvider,
  expectedProviderOrder: string[],
) {
  const rules = rulesForProvider(provider.id);
  const totalPages = Math.ceil(rules.length / pageSize);
  const searchIndexSource = await readFile(
    resolve(distRoot, "third-party-linters", provider.id, "rules.json"),
    "utf8",
  );
  const searchIndex = record(
    JSON.parse(searchIndexSource) as unknown,
    "search index",
  );
  const searchEntries = array(searchIndex["entries"], "search entries");
  assert.ok(
    gzipSync(searchIndexSource, { level: 9 }).byteLength <= 48_000,
    `${provider.id} compressed search index must stay at or below 48 KB`,
  );
  assert.equal(
    searchIndex["pageSize"],
    pageSize,
    `${provider.id} search index must expose the rendered page size`,
  );
  assert.equal(
    searchIndex["provider"],
    provider.id,
    `${provider.id} search index must identify its provider`,
  );
  assert.equal(
    searchEntries.length,
    rules.length,
    `${provider.id} search index must cover every rule`,
  );
  for (const [index, rule] of rules.entries()) {
    const entry = record(searchEntries[index], `search entry ${String(index)}`);
    const pageNumber = Math.floor(index / pageSize) + 1;
    exactFields(
      entry,
      ["anchor", "displayId", "family", "href", "summary"],
      `${provider.id} search entry ${String(index)}`,
    );
    assert.equal(entry["anchor"], anchorForRule(rule));
    assert.equal(entry["displayId"], rule.displayId);
    assert.equal(entry["family"], rule.family);
    assert.equal(entry["summary"], plainSearchSummary(rule.summary));
    assert.equal(
      entry["href"],
      `${providerPageHref(provider.id, pageNumber)}#${anchorForRule(rule)}`,
    );
  }
  const expectedPageDirectories = Array.from(
    { length: totalPages - 1 },
    (_, index) => String(index + 2),
  );
  const actualPageDirectories = (
    await readdir(resolve(distRoot, "third-party-linters", provider.id), {
      withFileTypes: true,
    })
  )
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort((left, right) => left.localeCompare(right, "en", { numeric: true }));
  assert.deepEqual(
    actualPageDirectories,
    expectedPageDirectories,
    `${provider.id} pagination routes must exactly match its rule count`,
  );

  const providerDocHrefs: string[] = [];
  const pages = await mapChunked(["", ...expectedPageDirectories], async (directory) =>
    readFile(
      resolve(distRoot, "third-party-linters", provider.id, directory, "index.html"),
      "utf8",
    ),
  );
  for (const [index, page] of pages.entries()) {
    const pageNumber = index + 1;
    assert.ok(
      new TextEncoder().encode(page).byteLength <= 100_000,
      `${provider.id} page ${String(pageNumber)} must stay at or below 100 KB raw HTML`,
    );
    assert.ok(
      page.includes("Third party Rules"),
      `${provider.id} page ${String(pageNumber)} must label the provider sidebar group`,
    );
    assert.ok(
      pageNumber === 1
        ? detailsAttributesForSummary(page, "Third party Rules").includes(
            "open",
          )
        : page.includes("CSS.escape(providerId)"),
      `${provider.id} page ${String(pageNumber)} must support revealing its active sidebar branch`,
    );
    const hrefs = htmlHrefs(page);
    const hrefSet = new Set(hrefs);
    assert.deepEqual(
      [...page.matchAll(/<a\b[^>]*\bdata-provider="([^"]+)"/gu)].map(
        (match) => match[1],
      ),
      expectedProviderOrder,
      `${provider.id} page ${String(pageNumber)} sidebar providers must be alphabetized by displayed label`,
    );
    const pageRules = rules.slice(
      (pageNumber - 1) * pageSize,
      pageNumber * pageSize,
    );
    assert.deepEqual(
      [
        ...page.matchAll(
          /<li id="([^"]+)" class="third-party-rule-row" data-third-party-rule(?=[ >])/gu,
        ),
      ].map((match) => match[1]),
      pageRules.map((rule) => anchorForRule(rule)),
      `${provider.id} page ${String(pageNumber)} must render its alphabetized rule slice in order`,
    );
    assert.equal(
      occurrences(page, /data-third-party-rule(?=[ >])/gu),
      pageRules.length,
      `${provider.id} page ${String(pageNumber)} must server-render its complete rule slice`,
    );
    assert.ok(
      hrefSet.has(provider.homepage),
      `${provider.id} page ${String(pageNumber)} must link to its official homepage`,
    );
    const expectedDocsUrlCounts = new Map<string, number>();
    for (const rule of pageRules) {
      expectedDocsUrlCounts.set(
        rule.docsUrl,
        (expectedDocsUrlCounts.get(rule.docsUrl) ?? 0) + 1,
      );
      assert.ok(
        page.includes(escapeHtml(rule.displayId)),
        `${rule.key} must render its rule ID`,
      );
      assert.ok(
        hrefSet.has(
          `${providerPageHref(provider.id, pageNumber)}#${anchorForRule(rule)}`,
        ),
        `${rule.key} must link permanently to its rendered page`,
      );
      assert.ok(
        summaryParts(rule.summary).every((part) =>
          page.includes(escapeHtml(part)),
        ),
        `${rule.key} must render its summary`,
      );
    }
    const hrefCounts = new Map<string, number>();
    for (const href of hrefs) {
      hrefCounts.set(href, (hrefCounts.get(href) ?? 0) + 1);
    }
    for (const [docsUrl, expectedCount] of expectedDocsUrlCounts) {
      assert.equal(
        hrefCounts.get(docsUrl) ?? 0,
        expectedCount,
        `${provider.id} page ${String(pageNumber)} must link once per rule to its official explanation`,
      );
    }
    providerDocHrefs.push(
      ...hrefs.filter((href) => expectedDocsUrlCounts.has(href)),
    );
    for (const candidate of catalog.providers) {
      assert.ok(
        hrefSet.has(siteHref(`/third-party-linters/${candidate.id}/`)),
        `${provider.id} page ${String(pageNumber)} navigation must link to ${candidate.id}`,
      );
      assert.ok(
        page.includes(`data-provider="${candidate.id}"`),
        `${provider.id} page ${String(pageNumber)} sidebar must include ${candidate.id}`,
      );
    }
    for (const targetPage of [pageNumber - 1, pageNumber + 1].filter(
      (candidate) => candidate >= 1 && candidate <= totalPages,
    )) {
      assert.ok(
        hrefSet.has(providerPageHref(provider.id, targetPage)),
        `${provider.id} page ${String(pageNumber)} pagination must link to page ${String(targetPage)}`,
      );
    }
  }
  assert.equal(
    providerDocHrefs.length,
    rules.length,
    `${provider.id} pages must cover every rule exactly once`,
  );
}

function detailsAttributesForSummary(source: string, label: string) {
  let labelIndex = source.indexOf(label);
  while (labelIndex >= 0) {
    const summaryStart = source.lastIndexOf("<summary", labelIndex);
    const summaryEnd = source.indexOf("</summary>", summaryStart);
    if (summaryStart >= 0 && summaryEnd >= labelIndex) {
      const detailsStart = source.lastIndexOf("<details", summaryStart);
      const previousDetailsEnd = source.lastIndexOf("</details>", summaryStart);
      assert.ok(
        detailsStart > previousDetailsEnd,
        `${label} summary must belong to a details element`,
      );
      return source.slice(
        detailsStart + "<details".length,
        source.indexOf(">", detailsStart),
      );
    }
    labelIndex = source.indexOf(label, labelIndex + label.length);
  }
  assert.fail(`could not find the ${label} disclosure`);
}

function anchorForRule(rule: Pick<ThirdPartyRule, "provider" | "id">) {
  const encodedId = [...new TextEncoder().encode(`${rule.provider}:${rule.id}`)]
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
  return `rule-${encodedId}`;
}

function escapeHtml(value: string) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function plainSearchSummary(value: string) {
  return value.replaceAll(/`([^`]+)`/gu, "$1");
}

function providersForNavigation() {
  return [...catalog.providers].sort((left, right) =>
    compareVisible(
      left.label,
      right.label,
      left.id.localeCompare(right.id, "en"),
    ),
  );
}

function rulesForProvider(providerId: string) {
  return catalog.rules
    .filter((rule) => rule.provider === providerId)
    .sort((left, right) =>
      compareVisible(
        left.displayId,
        right.displayId,
        left.key.localeCompare(right.key, "en"),
      ),
    );
}

function compareVisible(left: string, right: string, tieBreaker: number) {
  const visible = left.localeCompare(right, "en", { sensitivity: "base" });
  return visible === 0 ? tieBreaker : visible;
}

function summaryParts(value: string) {
  return value
    .split(/`([^`]+)`/gu)
    .map((part) => part.trim())
    .filter(Boolean);
}

function providerPageHref(providerId: string, page: number) {
  return siteHref(
    page === 1
      ? `/third-party-linters/${providerId}/`
      : `/third-party-linters/${providerId}/${String(page)}/`,
  );
}

function htmlHrefs(source: string) {
  return [...source.matchAll(/\shref="([^"]+)"/gu)].map((match) =>
    text(match[1], "HTML href").replaceAll("&amp;", "&"),
  );
}

function occurrences(source: string, pattern: RegExp) {
  return source.match(pattern)?.length ?? 0;
}

const ruleCounts = verifySource();
if (mode === "--dist") await verifyDist(ruleCounts);
process.stdout.write(
  `verified third-party catalog ${mode === "--dist" ? "build" : "source"} contract\n`,
);
