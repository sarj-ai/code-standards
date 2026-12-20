import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unreleased-object-url-state.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/recorder.tsx";
const error = (state: string) => ({ messageId: "noUnreleasedObjectUrlState" as const, data: { state } });

const component = (body: string, imports = `import { useEffect, useState } from "react";`) => `${imports}

export function Recorder({ blob }: { blob: Blob }) {
${body}
  return null;
}
`;

ruleTester().run("no-unreleased-object-url-state", rule, {
  valid: [
    {
      name: "a cleanup keyed on the URL state revokes it",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);
  const show = () => setUrl(URL.createObjectURL(blob));`),
    },
    {
      name: "a cleanup keyed on the object state revokes the same property",
      filename,
      code: component(`  const [playback, setPlayback] = useState<{ url: string; saved: boolean } | null>(null);
  useLayoutEffect(() => () => {
    if (playback) URL.revokeObjectURL(playback.url);
  }, [playback]);
  const show = () => setPlayback({ url: URL.createObjectURL(blob), saved: false });`,
      `import { useLayoutEffect, useState } from "react";`),
    },
    {
      name: "the URL is created and revoked inside one effect",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    const next = URL.createObjectURL(blob);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, []);`),
    },
    {
      name: "a shadowed URL binding",
      filename,
      code: component(`  const URL = { createObjectURL: (value: Blob) => String(value.size) };
  const [url, setUrl] = useState<string | null>(null);
  const show = () => setUrl(URL.createObjectURL(blob));`),
    },
    {
      name: "a setter that is not from useState",
      filename,
      code: component(`  const [url, setUrl] = useCustomUrl();
  const show = () => setUrl(URL.createObjectURL(blob));`,
      `import { useCustomUrl } from "./use-custom-url";\nimport { useState } from "react";`),
    },
    {
      name: "a URL passed to a non-setter call",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const show = () => window.open(URL.createObjectURL(blob));`),
    },
    {
      name: "a computed property key",
      filename,
      code: component(`  const [take, setTake] = useState<Record<string, string>>({});
  const show = (key: string) => setTake({ [key]: URL.createObjectURL(blob) });`),
    },
    {
      name: "test files are skipped",
      filename: "src/components/recorder.test.tsx",
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const show = () => setUrl(URL.createObjectURL(blob));`),
    },
    {
      name: "modules that do not import React are skipped",
      filename: "src/lib/recorder.ts",
      code: `export function show(setUrl: (url: string) => void, blob: Blob) {
  setUrl(URL.createObjectURL(blob));
}
`,
    },
  ],
  invalid: [
    {
      name: "the URL is stored with the take and revoked only after a save",
      filename,
      code: component(`  const [take, setTake] = useState<{ blob: Blob; url: string } | null>(null);
  const stop = () => setTake({ blob, url: URL.createObjectURL(blob) });
  const submit = () => {
    if (take) URL.revokeObjectURL(take.url);
  };`),
      errors: [error("take")],
    },
    {
      name: "the URL is stored directly with no release",
      filename,
      code: component(`  const [preview, setPreview] = useState<string | null>(null);
  const choose = (file: File) => setPreview(URL.createObjectURL(file));`),
      errors: [error("preview")],
    },
    {
      name: "an unkeyed cleanup only revokes the first URL",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, []);
  const show = () => setUrl(URL.createObjectURL(blob));`),
      errors: [error("url")],
    },
    {
      name: "the cleanup revokes a different property",
      filename,
      code: component(`  const [take, setTake] = useState<{ url: string; other: string } | null>(null);
  useEffect(() => () => {
    if (take) URL.revokeObjectURL(take.other);
  }, [take]);
  const show = () => setTake({ url: URL.createObjectURL(blob), other: "" });`),
      errors: [error("take")],
    },
    {
      name: "the cleanup revokes another state",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const [old, setOld] = useState<string | null>(null);
  useEffect(() => () => {
    if (old) URL.revokeObjectURL(old);
  }, [old, url]);
  const show = () => setUrl(URL.createObjectURL(blob));`),
      errors: [error("url")],
    },
    {
      name: "renamed and namespace React imports",
      filename,
      code: `import * as React from "react";
import { useState as useLocalState } from "react";

export function Recorder({ blob }: { blob: Blob }) {
  const [first, setFirst] = useLocalState<string | null>(null);
  const [second, setSecond] = React.useState<string | null>(null);
  const show = () => {
    setFirst(URL.createObjectURL(blob));
    setSecond((URL.createObjectURL(blob) as string));
  };
  return null;
}
`,
      errors: [error("first"), error("second")],
    },
    {
      name: "window.URL.createObjectURL stored with no release",
      filename,
      code: component(`  const [preview, setPreview] = useState<string | null>(null);
  const choose = (file: File) => setPreview(window.URL.createObjectURL(file));`),
      errors: [error("preview")],
    },
    {
      name: "globalThis.URL.createObjectURL via intermediate const binding with no release",
      filename,
      code: component(`  const [preview, setPreview] = useState<string | null>(null);
  const choose = (file: File) => {
    const nextUrl = globalThis.URL.createObjectURL(file);
    setPreview(nextUrl);
  };`),
      errors: [error("preview")],
    },
    {
      name: "intermediate const binding stored as object property with no release",
      filename,
      code: component(`  const [take, setTake] = useState<{ url: string } | null>(null);
  const choose = (file: File) => {
    const url = URL.createObjectURL(file);
    setTake({ url });
  };`),
      errors: [error("take")],
    },
    {
      name: "computed URL['createObjectURL'] and window['URL']['createObjectURL'] stored with no release",
      filename,
      code: component(`  const [first, setFirst] = useState<string | null>(null);
  const [second, setSecond] = useState<string | null>(null);
  const choose = (file: File) => {
    setFirst(URL["createObjectURL"](file));
    setSecond(window["URL"]["createObjectURL"](file));
  };`),
      errors: [error("first"), error("second")],
    },
    {
      name: "lazy useState initializer storing URL.createObjectURL with no release",
      filename,
      code: component(`  const [preview] = useState(() => URL.createObjectURL(blob));`),
      errors: [error("preview")],
    },
    {
      name: "updater callback storing URL.createObjectURL in object property with no release",
      filename,
      code: component(`  const [take, setTake] = useState<{ url: string } | null>(null);
  const choose = (file: File) => setTake((prev) => ({ ...prev, url: URL.createObjectURL(file) }));`),
      errors: [error("take")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unreleased-object-url-state"])).resolves.toBeGreaterThan(0);
});
