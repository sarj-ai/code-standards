import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-state-update-before-transition-await.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/test-modal.tsx";
const error = (setter: string) => ({ messageId: "noStateUpdateBeforeTransitionAwait" as const, data: { setter } });

ruleTester().run("no-state-update-before-transition-await", rule, {
  valid: [
    {
      name: "resets before starting the Transition",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [result, setResult] = useState(null);
  const [isPending, startTransition] = useTransition();
  const submit = () => {
    setResult(null);
    startTransition(async () => {
      setResult(await send());
    });
  };
  return <button disabled={isPending} onClick={submit}>{result ? "Again" : "Send"}</button>;
}`,
    },
    {
      name: "a synchronous Transition commits its updates together",
      filename,
      code: `import { useState, useTransition } from "react";
export function Tabs() {
  const [tab, setTab] = useState("a");
  const [, startTransition] = useTransition();
  return <button onClick={() => startTransition(() => { setTab("b"); })}>{tab}</button>;
}`,
    },
    {
      name: "an Action without an await is not held",
      filename,
      code: `import { useState, useTransition } from "react";
export function Tabs() {
  const [tab, setTab] = useState("a");
  const [, startTransition] = useTransition();
  return <button onClick={() => startTransition(async () => { setTab("b"); })}>{tab}</button>;
}`,
    },
    {
      name: "conditional, nested and post-await writes are left alone",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send, reset }) {
  const [result, setResult] = useState(null);
  const [elapsed, setElapsed] = useState(0);
  const [, startTransition] = useTransition();
  const submit = () => startTransition(async () => {
    if (reset) setResult(null);
    const timer = setInterval(() => setElapsed((value) => value + 100), 100);
    setResult(await send());
    clearInterval(timer);
  });
  return <button onClick={submit}>{String(result)}{elapsed}</button>;
}`,
    },
    {
      name: "startTransition and useState from another library",
      filename,
      code: `import { useState } from "react";
import { startTransition, useState as useLocalState } from "./scheduler";
export function Modal({ send }) {
  const [result, setResult] = useLocalState(null);
  const [, setOther] = useState(0);
  const submit = () => startTransition(async () => {
    setResult(null);
    setOther(1);
    setResult(await send());
  });
  return <button onClick={submit}>{String(result)}</button>;
}`,
    },
    {
      name: "a shadowed setter is not the state setter",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [result, setResult] = useState(null);
  const [, startTransition] = useTransition();
  const submit = (setResult) => startTransition(async () => {
    setResult(null);
    await send();
  });
  return <button onClick={() => submit(console.log)}>{String(result)}</button>;
}`,
    },
    {
      name: "an indirect or reassigned starter is left alone",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [result, setResult] = useState(null);
  let [, startTransition] = useTransition();
  startTransition = (action) => action();
  const [, start] = useTransition();
  const run = async () => { setResult(null); await send(); };
  return <button onClick={() => { start(run); startTransition(async () => { setResult(null); await send(); }); }}>{String(result)}</button>;
}`,
    },
    {
      name: "the first element of useTransition is not the starter",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [result, setResult] = useState(null);
  const [isPending] = useTransition();
  return <button onClick={() => isPending(async () => { setResult(null); await send(); })}>{String(result)}</button>;
}`,
    },
    {
      name: "void-prefixed reset after await is left alone",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [result, setResult] = useState(null);
  const [, startTransition] = useTransition();
  const submit = () => startTransition(async () => {
    const data = await send();
    void setResult(data);
  });
  return <button onClick={submit}>{String(result)}</button>;
}`,
    },
  ],
  invalid: [
    {
      name: "resets a response and its timer inside the Action",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [result, setResult] = useState(null);
  const [elapsed, setElapsed] = useState(0);
  const [isPending, startTransition] = useTransition();
  const submit = () => startTransition(async () => {
    setResult(null);
    setElapsed(0);
    const start = performance.now();
    try {
      setResult(await send());
    } finally {
      setElapsed(performance.now() - start);
    }
  });
  return <button disabled={isPending} onClick={submit}>{String(result)}{elapsed}</button>;
}`,
      errors: [error("setResult"), error("setElapsed")],
    },
    {
      name: "namespace React hooks",
      filename,
      code: `import * as React from "react";
export function Modal({ send }) {
  const [error, setError] = React.useState(null);
  const [, startTransition] = React.useTransition();
  const submit = () => startTransition(async function () {
    setError(null);
    await send();
  });
  return <button onClick={submit}>{String(error)}</button>;
}`,
      errors: [error("setError")],
    },
    {
      name: "renamed imports and the standalone starter",
      filename,
      code: `import { startTransition as begin, useState as useSlot } from "react";
export function Modal({ send }) {
  const [rows, setRows] = useSlot([]);
  const reload = () => begin(async () => {
    setRows([]);
    for await (const row of send()) setRows((current) => [...current, row]);
  });
  return <button onClick={reload}>{rows.length}</button>;
}`,
      errors: [error("setRows")],
    },
    {
      name: "a leading reset in a try block inside an effect",
      filename,
      code: `import { useEffect, useState, useTransition } from "react";
export function Insights({ id, load }) {
  const [failed, setFailed] = useState(false);
  const [result, setResult] = useState(null);
  const [, startTransition] = useTransition();
  useEffect(() => {
    startTransition(async () => {
      try {
        setFailed(false);
        setResult(await load(id));
      } catch {
        setFailed(true);
      }
    });
  }, [id, load]);
  return <p>{failed ? "Failed" : String(result)}</p>;
}`,
      errors: [error("setFailed")],
    },
    {
      name: "useReducer dispatch before first await in async transition",
      filename,
      code: `import { useReducer, useTransition } from "react";
export function Modal({ send }) {
  const [state, dispatch] = useReducer((s, a) => a, null);
  const [, startTransition] = useTransition();
  const submit = () => startTransition(async () => {
    dispatch({ type: "reset" });
    dispatch({ type: "loaded", data: await send() });
  });
  return <button onClick={submit}>{String(state)}</button>;
}`,
      errors: [error("dispatch")],
    },
    {
      name: "void-prefixed setter before first await in async transition",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [error, setError] = useState(null);
  const [, startTransition] = useTransition();
  const submit = () => startTransition(async () => {
    void setError(null);
    await send();
  });
  return <button onClick={submit}>{String(error)}</button>;
}`,
      errors: [error("setError")],
    },
    {
      name: "nested try and block statements before first await",
      filename,
      code: `import { useState, useTransition } from "react";
export function Modal({ send }) {
  const [error, setError] = useState(null);
  const [data, setData] = useState(null);
  const [, startTransition] = useTransition();
  const submit = () => startTransition(async () => {
    try {
      {
        setError(null);
      }
      try {
        setData(null);
        await send();
      } catch {
        setError("inner");
      }
    } catch {
      setError("outer");
    }
  });
  return <button onClick={submit}>{String(error)}{String(data)}</button>;
}`,
      errors: [error("setError"), error("setData")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-state-update-before-transition-await"])).resolves.toBeGreaterThan(0);
});
