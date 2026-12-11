import { Badge } from "@eggie/ui";
import { openExternal } from "../../desktop/desktop";
import { repoUrl } from "../../github/publish";
import s from "./GitHubModal.module.css";

export function RepoBadge({ repo }: { repo: string }) {
  const url = repoUrl(repo);
  return (
    <a
      className={s.badgeLink}
      href={url}
      aria-label={`Open ${repo} on GitHub`}
      title={repo}
      onClick={(event) => {
        event.preventDefault();
        openExternal(url);
      }}
    >
      <Badge icon="github" className={s.badge}>
        <span className={s.badgeText}>GitHub · {repo}</span>
      </Badge>
    </a>
  );
}
