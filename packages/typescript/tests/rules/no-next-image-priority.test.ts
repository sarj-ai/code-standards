import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-next-image-priority.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "next-image-priority-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  writeFileSync(join(directory, "package.json"), manifest);
  return directory;
}

const NEXT_16_APP = project("next16-app", '{ "dependencies": { "next": "16.5.3" } }');
const NEXT_16_CARET = project("next16-caret", '{ "dependencies": { "next": "^16.0.0" } }');
const NEXT_16_RANGE = project("next16-range", '{ "dependencies": { "next": ">=16.0.0 <17.0.0" } }');
const NEXT_16_HYPHEN = project("next16-hyphen", '{ "dependencies": { "next": "16.0.0 - 16.5.3" } }');
const NEXT_15_APP = project("next15-app", '{ "dependencies": { "next": "^15.5.31" } }');
const DUAL_PEER_LIB = project("dual-peer-lib", '{ "peerDependencies": { "next": "^15.0.0 || ^16.0.0" }, "devDependencies": { "next": "16.5.3" } }');
const PRERELEASE_16 = project("prerelease-16", '{ "dependencies": { "next": "16.0.0-canary.1" } }');
const NON_NEXT_APP = project("non-next-app", '{ "dependencies": { "react": "19.0.0" } }');
const WILDCARD_APP = project("wildcard-app", '{ "dependencies": { "next": "latest" } }');
const MALFORMED_RANGE = project("malformed-range", '{ "dependencies": { "next": "16.0.0 <foo" } }');

const FILE_16 = join(NEXT_16_APP, "app/hero.tsx");
const FILE_15 = join(NEXT_15_APP, "app/hero.tsx");

const silent = (name: string, code: string, filename = FILE_16) => ({ name, code, filename });

ruleTester().run("no-next-image-priority", rule, {
  valid: [
    silent("uses preload prop on Next 16", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} preload src="/a.png" width={40} />;'),
    silent("uses loading eager and fetchPriority", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" fetchPriority="high" height={40} loading="eager" src="/a.png" width={40} />;'),
    silent("Next 15 app keeps priority because preload does not exist", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;', FILE_15),
    silent("library supporting Next 15 and 16 via peerDependencies", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;', join(DUAL_PEER_LIB, "src/hero.tsx")),
    silent("Next 16.0.0 prerelease is below 16.0.0", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;', join(PRERELEASE_16, "app/hero.tsx")),
    silent("non-Next package", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;', join(NON_NEXT_APP, "src/hero.tsx")),
    silent("unbounded latest tag stays conservative", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;', join(WILDCARD_APP, "app/hero.tsx")),
    silent("malformed upper-bound token stays conservative", 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;', join(MALFORMED_RANGE, "app/hero.tsx")),
    silent("lowercase intrinsic SVG image tag is never a JS binding", 'import image from "next/image";\nexport const keep = image;\nexport const Icon = () => <svg><image priority /></svg>;'),
    silent("custom Image component not imported from next/image", 'import { Image } from "@/components/image";\nexport const Hero = () => <Image alt="logo" priority src="/a.png" />;'),
    silent("next/legacy/image is out of scope", 'import Image from "next/legacy/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;'),
    silent("shadowed local Image component inside function", 'import Image from "next/image";\nexport function Hero() { const Image = (_props: { priority?: boolean }) => null; return <Image priority />; }'),
    silent("type-only import paired with local Image component", 'import type Image from "next/image";\nfunction Image(_props: { priority?: boolean }) { return null; }\nexport const Hero = () => <Image priority />;'),
    silent("getImageProps without priority", 'import { getImageProps } from "next/image";\nexport const props = getImageProps({ alt: "logo", height: 40, preload: true, src: "/a.png", width: 40 });'),
    silent("unrelated getImageProps function", 'function getImageProps(opts: { priority: boolean }) { return opts; }\nexport const props = getImageProps({ priority: true });'),
    silent("shadowed getImageProps", 'import { getImageProps } from "next/image";\nexport function build() { const getImageProps = (opts: { priority: boolean }) => opts; return getImageProps({ priority: true }); }'),
  ],
  invalid: [
    {
      name: "boolean shorthand priority prop",
      filename: FILE_16,
      code: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;',
      output: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} preload src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "expression priority prop",
      filename: FILE_16,
      code: 'import Image from "next/image";\nexport const Hero = ({ eager }: { eager: boolean }) => <Image alt="logo" height={40} priority={eager} src="/a.png" width={40} />;',
      output: 'import Image from "next/image";\nexport const Hero = ({ eager }: { eager: boolean }) => <Image alt="logo" height={40} preload={eager} src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "explicit priority={false}",
      filename: FILE_16,
      code: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority={false} src="/a.png" width={40} />;',
      output: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} preload={false} src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "aliased default import",
      filename: join(NEXT_16_CARET, "app/hero.tsx"),
      code: 'import NextImage from "next/image";\nexport const Hero = () => <NextImage alt="logo" height={40} priority src="/a.png" width={40} />;',
      output: 'import NextImage from "next/image";\nexport const Hero = () => <NextImage alt="logo" height={40} preload src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "named default specifier import",
      filename: join(NEXT_16_RANGE, "app/hero.tsx"),
      code: 'import { default as Img } from "next/image";\nexport const Hero = () => <Img alt="logo" height={40} priority src="/a.png" width={40} />;',
      output: 'import { default as Img } from "next/image";\nexport const Hero = () => <Img alt="logo" height={40} preload src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "namespace import default JSX member",
      filename: join(NEXT_16_HYPHEN, "app/hero.tsx"),
      code: 'import * as NextImage from "next/image";\nexport const Hero = () => <NextImage.default alt="logo" height={40} priority src="/a.png" width={40} />;',
      output: 'import * as NextImage from "next/image";\nexport const Hero = () => <NextImage.default alt="logo" height={40} preload src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "both priority and preload skips autofix",
      filename: FILE_16,
      code: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} preload priority src="/a.png" width={40} />;',
      errors: [{ messageId: "priorityWithPreload" }],
    },
    {
      name: "spread attribute skips autofix",
      filename: FILE_16,
      code: 'import Image from "next/image";\nexport const Hero = (props: Record<string, unknown>) => <Image alt="logo" height={40} priority src="/a.png" width={40} {...props} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "getImageProps with priority property",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps } from "next/image";\nexport const img = getImageProps({ alt: "logo", height: 40, priority: true, src: "/a.png", width: 40 });',
      output: 'import { getImageProps } from "next/image";\nexport const img = getImageProps({ alt: "logo", height: 40, preload: true, src: "/a.png", width: 40 });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "getImageProps with shorthand priority property",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps } from "next/image";\nexport const build = (priority: boolean) => getImageProps({ alt: "logo", height: 40, priority, src: "/a.png", width: 40 });',
      output: 'import { getImageProps } from "next/image";\nexport const build = (priority: boolean) => getImageProps({ alt: "logo", height: 40, preload: priority, src: "/a.png", width: 40 });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "getImageProps with string literal key",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps as imageProps } from "next/image";\nexport const img = imageProps({ alt: "logo", height: 40, "priority": true, src: "/a.png", width: 40 });',
      output: 'import { getImageProps as imageProps } from "next/image";\nexport const img = imageProps({ alt: "logo", height: 40, "preload": true, src: "/a.png", width: 40 });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "namespace getImageProps with both priority and preload skips autofix",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import * as NextImage from "next/image";\nexport const img = NextImage.getImageProps({ alt: "logo", height: 40, preload: true, priority: true, src: "/a.png", width: 40 });',
      errors: [{ messageId: "priorityWithPreload" }],
    },
    {
      name: "getImageProps with spread skips autofix",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps } from "next/image";\nexport const build = (extra: Record<string, unknown>) => getImageProps({ alt: "logo", height: 40, priority: true, src: "/a.png", width: 40, ...extra });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "getImageProps with dynamic computed key skips autofix",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps } from "next/image";\nexport const build = (k: string) => getImageProps({ alt: "logo", height: 40, priority: true, [k]: false, src: "/a.png", width: 40 });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "getImageProps with preload getter skips autofix and reports conflict",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps } from "next/image";\nexport const img = getImageProps({ alt: "logo", height: 40, get preload() { return true; }, priority: true, src: "/a.png", width: 40 });',
      errors: [{ messageId: "priorityWithPreload" }],
    },
    {
      name: "getImageProps with priority getter reports without autofix",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import { getImageProps } from "next/image";\nexport const img = getImageProps({ alt: "logo", height: 40, get priority() { return true; }, src: "/a.png", width: 40 });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "parenthesized optional chain on namespace getImageProps",
      filename: join(NEXT_16_APP, "app/hero.ts"),
      code: 'import * as NextImage from "next/image";\nexport const img = (NextImage?.getImageProps)({ alt: "logo", height: 40, priority: true, src: "/a.png", width: 40 });',
      output: 'import * as NextImage from "next/image";\nexport const img = (NextImage?.getImageProps)({ alt: "logo", height: 40, preload: true, src: "/a.png", width: 40 });',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "local type alias does not shadow imported Image value",
      filename: FILE_16,
      code: 'import Image from "next/image";\nexport function Hero() { type Image = { x: number }; return <Image alt="logo" height={40} priority src="/a.png" width={40} />; }',
      output: 'import Image from "next/image";\nexport function Hero() { type Image = { x: number }; return <Image alt="logo" height={40} preload src="/a.png" width={40} />; }',
      errors: [{ messageId: "deprecatedPriority" }],
    },
    {
      name: "JSX file with .jsx extension",
      filename: join(NEXT_16_APP, "app/hero.jsx"),
      code: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} priority src="/a.png" width={40} />;',
      output: 'import Image from "next/image";\nexport const Hero = () => <Image alt="logo" height={40} preload src="/a.png" width={40} />;',
      errors: [{ messageId: "deprecatedPriority" }],
    },
  ],
});
