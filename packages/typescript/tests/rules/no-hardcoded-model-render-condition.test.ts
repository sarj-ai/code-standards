import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-hardcoded-model-render-condition.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const JSX = { parserOptions: { lang: "tsx" as const } };
const flagged = [{ messageId: "noHardcodedModel" }];
const tsx = (code: string, extra: object = {}) => ({ code, languageOptions: JSX, filename: "src/a.tsx", ...extra });

ruleTester({ lang: "tsx" }).run("no-hardcoded-model-render-condition", rule, {
  valid: [
    tsx("const a = <b disabled={!model.supportsStreaming} />;"),
    tsx("const a = <b disabled={model === selected} />;"),
    tsx("const a = <b>{model.model === selected.model && <i />}</b>;"),
    tsx("const a = <b>{capabilities[model.model].supportsStreaming && <i />}</b>;"),
    tsx("const a = <b disabled={model.model === ''} />;"),
    tsx("const a = <b disabled={['', ' '].includes(model.model)} />;"),
    tsx("const a = <b disabled={viewModel.model === 'list'} />;"),
    tsx("const a = <b disabled={provider === 'x'} />;"),
    tsx("const a = <b>{provider === 'x' && <i />}</b>;"),
    tsx("const a = <b title={model === 'x' ? 'a' : 'b'} />;"),
    tsx("const a = <b>{label === 'x' && <i />}</b>;"),
    tsx("const a = <b>{model.supportsStreaming && <i />}</b>;"),
    tsx("const a = <b>{items.map((i) => i.model === 'x' ? 1 : 2)}</b>;"),
    tsx("const a = <b>{model === 'x' || <i />}</b>;"),
    tsx("const a = <b disabled={[a, b].includes(model)} />;"),
    tsx("if (model === 'x') run();"),
    tsx("const a = <b disabled={model === 'x'} />;", { filename: "src/a.test.tsx" }),
    tsx("const a = <b disabled={model === ''} />;"),
    tsx("const a = <b disabled={pricingModel === 'flat'} />;"),
    tsx("const a = <b>{viewModel === 'list' && <i />}</b>;"),
    tsx("const a = <b>{car.model === 'x' && <i />}</b>;"),
    tsx("const a = <b>{model.label === 'x' && <i />}</b>;"),
    tsx("const a = <b>{model.startsWith(prefix) && <i />}</b>;"),
    tsx("const a = <b disabled={LIST.includes(model)} />;"),
    tsx("const LIST = [first, second];\nconst a = <b disabled={LIST.includes(model)} />;"),
    tsx("const isX = count === 'x';\nconst a = <b disabled={isX} />;"),
    tsx("const a = <b onClick={() => model === 'x'} />;"),
    tsx("const a = <b>{model === 'x' && <i />}</b>;", { options: [{ names: "^engine$" }] }),
  ],
  invalid: [
    { ...tsx("const a = <b disabled={model !== 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={'x' === model} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={config.model === 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b>{model.model === 'x' && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <b disabled={['', 'x'].includes(model.model)} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={selectedModel == 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={busy || model === 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={!(model === 'x')} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={model as string === 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b hidden={modelId === 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b>{model === 'x' && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <b>{model === `x` ? <i /> : null}</b>;"), errors: flagged },
    { ...tsx("const a = <b>{ready && model === 'x' && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <b>{config['model'] === 'x' && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <b>{['x', 'y'].includes(model) && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <><b>{model === 'x' && <i />}</b></>;"), errors: flagged },
    { ...tsx("const a = <b>{ok ? <i /> : model === 'x' && <u />}</b>;"), errors: flagged },
    { ...tsx("const a = <b disabled={model.id === 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b>{model.startsWith('gpt-') && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <b>{selectedModel.name.endsWith('-mini') && <i />}</b>;"), errors: flagged },
    { ...tsx("const isX = model === 'x';\nconst a = <b disabled={isX} />;"), errors: flagged },
    { ...tsx("const isX = model === 'x';\nconst a = <b>{isX && <i />}</b>;"), errors: flagged },
    { ...tsx("const LIST = ['x', 'y'];\nconst a = <b disabled={LIST.includes(model)} />;"), errors: flagged },
    { ...tsx("const a = <b>{props.model === 'x' && <i />}</b>;"), errors: flagged },
    { ...tsx("const a = <b readOnly={model === 'x'} />;"), errors: flagged },
    { ...tsx("const a = <b disabled={provider === 'x'} />;", { options: [{ names: "^provider$" }] }), errors: flagged },
    { ...tsx("const a = <b data-x={model === 'x'} />;", { options: [{ attributes: ["data-x"] }] }), errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-hardcoded-model-render-condition"])).resolves.toBeGreaterThan(0);
});
