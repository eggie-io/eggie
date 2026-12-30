export interface LocalAddress {
  mode: "auto" | "always";
  in_use: "dns" | "localhost";
}

// Someone who chose `always` in the desktop app knows why the addresses changed.
export function showsNotice(view: LocalAddress | undefined, dismissed: boolean): boolean {
  return view?.mode === "auto" && view.in_use === "localhost" && !dismissed;
}
