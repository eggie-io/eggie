import { expect, test } from "vitest";
import { showsNotice } from "./localAddress";

test("the notice explains only a fallback nobody chose, until it is dismissed", () => {
  expect(showsNotice({ mode: "auto", in_use: "localhost" }, false)).toBe(true);
  expect(showsNotice({ mode: "auto", in_use: "localhost" }, true)).toBe(false);
  expect(showsNotice({ mode: "auto", in_use: "dns" }, false)).toBe(false);
  expect(showsNotice({ mode: "always", in_use: "localhost" }, false)).toBe(false);
  expect(showsNotice(undefined, false)).toBe(false);
});
