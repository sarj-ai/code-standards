export type View = "agent" | "claims" | "overview";
const queue: View[] = ["overview", "agent", "claims"];
export let enabled: readonly View[] = ["overview", "agent", "claims"];
export const take = () => queue.pop();
export const disable = () => {
  enabled = [];
};
