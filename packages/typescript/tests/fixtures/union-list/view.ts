export type View = "agent" | "claims" | "overview";
type Chosen = View;
export default Chosen;
export type { View as Tab };
export type Wide = View | "help";
export type Arabic = "عام" | "وكيل" | "https://sarj.ai"; // what a user can open
export type Commented =
  | "agent" // answers calls
  | "claims"
  | "overview";
export type Choice<T = never> = "agent" | "claims" | "overview" | T;
