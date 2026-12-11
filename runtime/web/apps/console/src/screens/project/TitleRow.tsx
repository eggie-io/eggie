import { createContext, useContext, type ReactNode } from "react";
import { cx } from "@eggie/ui";
import s from "./ProjectPage.module.css";

// Set by the Overview so every state's title row carries the GitHub line under its status.
export const TitleExtra = createContext<ReactNode>(null);

// The title shares its line with the actions and is cut short rather than pushing them down;
// sub and the extra line run the full width underneath.
export function TitleRow({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  const extra = useContext(TitleExtra);
  return (
    <header className={s.head}>
      <div className={s.headGrid}>
        <h1 className={cx(s.title, actions ? s.titleOneLine : undefined)} title={actions ? title : undefined}>{title}</h1>
        {actions && <div className={s.actions}>{actions}</div>}
        {sub && <p className={s.sub}>{sub}</p>}
        {extra}
      </div>
    </header>
  );
}
