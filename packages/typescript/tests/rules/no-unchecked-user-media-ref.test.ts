import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unchecked-user-media-ref.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/use-microphone.ts";
const error = (ref: string) => ({ messageId: "noUncheckedUserMediaRef" as const, data: { ref } });

const RELEASE = `  function release() {
    for (const track of streamRef.current?.getTracks() ?? []) track.stop();
    streamRef.current = null;
  }
  useEffect(() => release, []);`;

const hook = (body: string, imports = `import { useEffect, useRef } from "react";`) => `${imports}

export function useMicrophone() {
  const streamRef = useRef<MediaStream | null>(null);
${body}
}
`;

ruleTester().run("no-unchecked-user-media-ref", rule, {
  valid: [
    {
      name: "an attempt token is compared after the await",
      filename,
      code: hook(`  const attempt = useRef(0);
${RELEASE}
  useEffect(() => () => {
    attempt.current += 1;
  }, []);
  async function start() {
    attempt.current += 1;
    const mine = attempt.current;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (attempt.current !== mine) {
      for (const track of stream.getTracks()) track.stop();
      return;
    }
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "no unmount cleanup releases the ref",
      filename,
      code: hook(`  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "the cleanup releases another ref",
      filename,
      code: hook(`  const otherRef = useRef<MediaStream | null>(null);
  useEffect(() => () => {
    for (const track of otherRef.current?.getTracks() ?? []) track.stop();
  }, []);
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "the cleanup reads the ref but does not stop tracks",
      filename,
      code: hook(`  useEffect(() => () => {
    streamRef.current = null;
  }, []);
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "a local navigator shadows the browser API",
      filename,
      code: hook(`${RELEASE}
  async function start(navigator: { mediaDevices: { getUserMedia(constraints: object): Promise<MediaStream> } }) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "a local window shadows window.navigator.mediaDevices.getUserMedia",
      filename,
      code: hook(`${RELEASE}
  async function start(window: { navigator: { mediaDevices: { getUserMedia(constraints: object): Promise<MediaStream> } } }) {
    const stream = await window.navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "the stream is published from a promise callback, not after await",
      filename,
      code: hook(`${RELEASE}
  function start() {
    void navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      streamRef.current = stream;
    });
  }
  return start;`),
    },
    {
      name: "the stream is stored before the await",
      filename,
      code: hook(`${RELEASE}
  async function start(stream: MediaStream) {
    streamRef.current = stream;
    await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "a ref that is not from React useRef",
      filename,
      code: hook(`  const holder = { current: null as MediaStream | null };
  useEffect(() => () => {
    for (const track of holder.current?.getTracks() ?? []) track.stop();
  }, []);
  async function start() {
    holder.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "files without a React import are skipped",
      filename,
      code: `const streamRef = { current: null as MediaStream | null };
export async function start() {
  streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
}
`,
    },
    {
      name: "test files are skipped",
      filename: "src/components/use-microphone.test.ts",
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
  ],
  invalid: [
    {
      name: "the stream is stored right after the await and a returned function releases it",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "a session object built from the stream after another await, with inline cleanup",
      filename,
      code: hook(`  const capture = useRef<{ stream: MediaStream; context: AudioContext } | null>(null);
  useEffect(() => () => {
    const active = capture.current;
    if (!active) return;
    for (const track of active.stream.getTracks()) track.stop();
    void active.context.close();
  }, []);
  async function open(stream: MediaStream) {
    return { stream, context: new AudioContext() };
  }
  async function start() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      capture.current = await open(stream);
    } catch {
      return;
    }
  }
  return start;`),
      errors: [error("capture")],
    },
    {
      name: "cleanup delegated through useCallback functions and a later assignment",
      filename,
      code: hook(`  const teardownAudio = useCallback(() => {
    for (const track of streamRef.current?.getTracks() ?? []) track.stop();
    streamRef.current = null;
  }, []);
  const teardown = useCallback(() => {
    teardownAudio();
  }, [teardownAudio]);
  useEffect(() => () => teardown(), [teardown]);
  async function start() {
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      return;
    }
    streamRef.current = stream;
    streamRef.current = stream;
  }
  return start;`, `import { useCallback, useEffect, useRef } from "react";`),
      errors: [error("streamRef")],
    },
    {
      name: "renamed and namespace React imports",
      filename,
      code: `import * as React from "react";
import { useRef as useBox } from "react";

export function useMicrophone() {
  const streamRef = useBox<MediaStream | null>(null);
  React.useLayoutEffect(() => {
    return () => streamRef.current?.getTracks().forEach((track) => track.stop());
  }, []);
  return async () => {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  };
}
`,
      errors: [error("streamRef")],
    },
    {
      name: "window.navigator.mediaDevices.getUserMedia without a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    const stream = await window.navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "globalThis.navigator.mediaDevices.getUserMedia without a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await globalThis.navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "self.navigator.mediaDevices.getUserMedia without a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await self.navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
      errors: [error("streamRef")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unchecked-user-media-ref"])).resolves.toBeGreaterThan(0);
});
