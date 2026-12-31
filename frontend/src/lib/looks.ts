/** What a coworker in the office looks like. Colours are CSS colours. */
export interface Look {
  hairstyle: "short" | "long" | "bun" | "curly";
  hair: string;
  skin: string;
  shirt: string;
  trousers: string;
}

const HAIRSTYLES = ["short", "long", "bun", "curly"] as const;
const HAIR = ["#2b2024", "#4a3024", "#7a4a2a", "#a8602f", "#d9b25f", "#8d8f99", "#5b2f3f"] as const;
const SKIN = ["#f3cfb0", "#e2ad84", "#c68a5e", "#96623f", "#6b432c"] as const;
/** One per team. No amber: that colour means "needs you". */
const SHIRTS = [
  "#c8553d",
  "#2f9c8c",
  "#5a6fd8",
  "#8b5fbf",
  "#5c9e4f",
  "#c9567f",
  "#3f86b8",
  "#7d6a58",
] as const;
const TROUSERS = ["#2c3550", "#4a4038", "#3b3f46", "#5a4a63"] as const;

/** A small, stable number for a text (FNV-1a), so that looks survive a reload. */
const hashOf = (text: string): number =>
  [...text].reduce((hash, char) => Math.imul(hash ^ (char.codePointAt(0) ?? 0), 0x01000193) >>> 0, 0x811c9dc5);

const pick = <Item>(items: readonly [Item, ...Item[]], seed: string): Item =>
  items[hashOf(seed) % items.length] ?? items[0];

/**
 * Dress an agent: the person is its own, the shirt is that of its team.
 *
 * @param id - The agent; the same one always looks the same.
 * @param crew - What it works for, usually a folder. Everyone there wears the same colour.
 */
export const lookOf = (id: string, crew: string): Look => ({
  hairstyle: pick(HAIRSTYLES, `style ${id}`),
  hair: pick(HAIR, `hair ${id}`),
  skin: pick(SKIN, `skin ${id}`),
  shirt: pick(SHIRTS, `shirt ${crew.toLowerCase()}`),
  trousers: pick(TROUSERS, `trousers ${id}`),
});
