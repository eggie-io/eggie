import { describe, expect, it } from "vitest";
import { nameFit } from "./nameFit";

describe("nameFit", () => {
  it.each(["my new project", "tax_stuff 2024", "My App!", "shop — v2"])("says nothing about %j: spaces and punctuation only become dashes", (name) => {
    expect(nameFit(name)).toBe("fits");
  });

  it.each(["мій новий проектf", "Émile's Café", "shop 二", "app ٣"])("notices the letters and digits %j would lose", (name) => {
    expect(nameFit(name)).toBe("partly");
  });

  it.each(["мій новий проект", "!!!"])("notices when nothing of %j is left", (name) => {
    expect(nameFit(name)).toBe("nothing");
  });

  it("does not call an untouched field a bad name", () => {
    expect(nameFit("  ")).toBe("blank");
  });
});
