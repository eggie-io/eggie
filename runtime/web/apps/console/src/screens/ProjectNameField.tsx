import type { ReactNode } from "react";
import { TextField } from "@eggie/ui";
import { nameFit } from "../projects/nameFit";
import { slugify } from "../projects/slugify";

const RULE = "Use Latin letters (a-z) and numbers.";

export function ProjectNameField({
  label,
  value,
  onChange,
  preview,
  error,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  preview: (slug: string) => ReactNode;
  error?: string;
}) {
  const fit = nameFit(value);
  const shown = preview(slugify(value));
  return (
    <TextField
      label={label}
      value={value}
      onChange={onChange}
      autoFocus
      error={error ?? (fit === "nothing" ? `Nothing in this name can be used. ${RULE}` : undefined)}
      warning={fit === "partly" ? <>{shown}. Other letters are left out. {RULE}</> : undefined}
      hint={fit === "blank" ? RULE : shown}
    />
  );
}
