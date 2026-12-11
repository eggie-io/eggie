import { createContext, useContext, type ReactNode } from "react";
import s from "./ProjectPage.module.css";

// Set by the Overview so every state's title row carries the GitHub line under its status.
export const TitleExtra = createContext<ReactNode>(null);

export function TitleRow({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  const extra = useContext(TitleExtra);
  return (
    <header className={s.head}>
      <div className={s.heading}>
        <h1 className={s.title}>{title}</h1>
        {sub && <p className={s.sub}>{sub}</p>}
        {extra}
      </div>
      {actions && <div className={s.actions}>{actions}</div>}
    </header>
  );
}
