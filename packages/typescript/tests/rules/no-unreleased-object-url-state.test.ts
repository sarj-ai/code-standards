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
      name: "an await confined to the other branch does not establish ordering",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show(wait: boolean) {
    if (wait) { await record(); }
    else { publish({ url: URL.createObjectURL(blob) }); }
  }`),
    },
    {
      name: "a property allocation in a deferred callback after an await is outside the boundary",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show() {
    await record();
    queueMicrotask(() => { publish({ url: URL.createObjectURL(blob) }); });
  }`),
    },
    {
      name: "an await in a different switch case does not establish ordering",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show(step: string) {
    switch (step) {
      case "prepare": await record(); break;
      case "audio": publish({ url: URL.createObjectURL(blob) }); break;
    }
  }`),
    },
    {
      name: "a shadowed URL in an asynchronous property publication",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show(URL: { createObjectURL(blob: Blob): string }) {
    await record();
    publish({ url: URL.createObjectURL(blob) });
  }`),
    },
    {
      name: "an asynchronous property publication through a custom setter",
      filename,
      code: component(`  const [playback, publish] = useCustomPlayback();
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show() {
    await record();
    publish({ url: URL.createObjectURL(blob) });
  }`),
    },
    {
      name: "an effect owns the exact URL published as a property",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => {
    const url = URL.createObjectURL(blob);
    requestAnimationFrame(() => publish({ url }));
    return () => URL.revokeObjectURL(url);
  }, [blob]);`),
    },
    {
      name: "a nested callback's await does not establish an asynchronous continuation",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  const show = async () => {
    const later = async () => await record();
    setUrl(URL.createObjectURL(blob));
  };`),
    },
    {
      name: "explicit synchronous publication in a nested callback",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  const show = async () => {
    const next = await record();
    flushSync(() => setUrl(URL.createObjectURL(next)));
  };`, `import { useEffect, useState } from "react";
import { flushSync } from "react-dom";`),
    },
    {
      name: "a URL owned independently of React state after an await",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const owner = useRef<string | null>(null);
  useEffect(() => () => { if (owner.current) URL.revokeObjectURL(owner.current); }, []);
  const show = async () => {
    const next = await record();
    const allocated = URL.createObjectURL(next);
    if (owner.current) URL.revokeObjectURL(owner.current);
    owner.current = allocated;
    setUrl(allocated);
    return () => URL.revokeObjectURL(allocated);
  };`, `import { useEffect, useState, useRef } from "react";`),
    },
    {
      name: "a ref owns the URL and a shared helper revokes it on replacement and unmount",
      filename,
      code: component(`  const [take, setTake] = useState<{ url: string } | null>(null);
  const owner = useRef<string | null>(null);
  const release = useCallback(() => {
    if (owner.current) URL.revokeObjectURL(owner.current);
    owner.current = null;
  }, []);
  useEffect(() => () => { release(); }, [release]);
  const show = async () => {
    release();
    const next = await record();
    const url = URL.createObjectURL(next);
    owner.current = url;
    setTake({ url });
  };`, `import { useCallback, useEffect, useRef, useState } from "react";`),
    },
    {
      name: "a ref owns the URL with separate replacement and unmount revocations",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const owner = useRef<string | null>(null);
  useEffect(() => () => { if (owner.current) URL.revokeObjectURL(owner.current); }, []);
  const show = () => {
    const next = URL.createObjectURL(blob);
    if (owner.current) URL.revokeObjectURL(owner.current);
    owner.current = next;
    setUrl(next);
  };`, `import { useCallback, useEffect, useRef, useState } from "react";`),
    },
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
  const show = async () => { await record(); setUrl(URL.createObjectURL(blob)); };`),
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
      name: "a ref revoked only on unmount leaks every replaced URL",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const owner = useRef<string | null>(null);
  useEffect(() => () => { if (owner.current) URL.revokeObjectURL(owner.current); }, []);
  const show = () => {
    const next = URL.createObjectURL(blob);
    owner.current = next;
    setUrl(next);
  };`, `import { useCallback, useEffect, useRef, useState } from "react";`),
      errors: [error("url")],
    },
    {
      name: "a ref helper that no effect runs leaks the last URL",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  const owner = useRef<string | null>(null);
  const release = () => { if (owner.current) URL.revokeObjectURL(owner.current); };
  const show = () => {
    const next = URL.createObjectURL(blob);
    owner.current = next;
    setUrl(next);
  };`, `import { useCallback, useEffect, useRef, useState } from "react";`),
      errors: [error("url")],
    },
    {
      name: "a guarded property publication after an await in a switch case",
      filename,
      code: component(`  const [playback, publish] = state<{ url: string; saved: boolean } | null>(null);
  effect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function advance(step: string, mounted: boolean) {
    switch (step) {
      case "audio": {
        const audio = await record();
        if (mounted) {
          publish({ url: URL.createObjectURL(audio), saved: true });
        }
        return;
      }
    }
  }`, `import { useState as state, useEffect as effect } from "react";`),
      errors: [{ messageId: "uncommittedObjectUrl" as const, data: { state: "playback" } }],
    },
    {
      name: "a property publication following a definite await in the same block",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show() {
    const audio = await record();
    publish({ url: URL.createObjectURL(audio) });
  }`),
      errors: [{ messageId: "uncommittedObjectUrl" as const, data: { state: "playback" } }],
    },
    {
      name: "a switch consequent without an extra block",
      filename,
      code: component(`  const [playback, publish] = useState<{ url: string } | null>(null);
  useEffect(() => () => { if (playback) URL.revokeObjectURL(playback.url); }, [playback]);
  async function show(step: string) {
    switch (step) {
      case "audio":
        await prepare();
        publish({ url: URL.createObjectURL(blob) });
        break;
    }
  }`),
      errors: [{ messageId: "uncommittedObjectUrl" as const, data: { state: "playback" } }],
    },
    {
      name: "renamed setter and namespace cleanup after an await expression",
      filename,
      code: component(`  const [url, publish] = state<string | null>(null);
  React.useLayoutEffect(() => () => { if (url) globalThis.URL.revokeObjectURL(url); }, [url]);
  async function show() {
    await prepare();
    publish(window.URL.createObjectURL(blob));
  }`, `import * as React from "react";
import { useState as state } from "react";`),
      errors: [{ messageId: "uncommittedObjectUrl" as const, data: { state: "url" } }],
    },
    {
      name: "an awaited result stored before commit escapes a state-keyed cleanup",
      filename,
      code: component(`  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);
  async function show(live: boolean) {
    try {
      const next = live ? await record() : await read();
      if (!next) return;
      setUrl(URL.createObjectURL(next));
    } catch {
      setUrl(null);
    }
  }`),
      errors: [{ messageId: "uncommittedObjectUrl" as const, data: { state: "url" } }],
    },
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
