import { slugify } from "./slugify";

export type NameFit = "blank" | "fits" | "partly" | "nothing";

// "partly" is about lost letters and digits only: spaces and punctuation
// turning into dashes is expected and needs no warning.
export function nameFit(name: string): NameFit {
  if (name.trim() === "") return "blank";
  if (slugify(name) === "") return "nothing";
  return /(?![A-Za-z0-9])[\p{L}\p{N}]/u.test(name) ? "partly" : "fits";
}
