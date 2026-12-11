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
      onClick={(event) => {
        event.preventDefault();
        openExternal(url);
      }}
    >
      <Badge icon="branch">GitHub · {repo}</Badge>
    </a>
  );
}
