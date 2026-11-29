import type { ReactNode } from "react";

/** Estado vazio: ícone ou ilustração opcional, título, descrição curta e ação principal. */
export function EmptyState({
  icon,
  title,
  description,
  action,
  titleAs: Title = "h2",
}: {
  icon?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  titleAs?: "h2" | "h3" | "p";
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-3 border border-dashed border-border-2 bg-surface-container-2 px-6 py-10 text-center">
      {icon && (
        <div aria-hidden="true" className="text-on-surface-3 [&>svg]:size-10">
          {icon}
        </div>
      )}
      <Title className="text-section-title">{title}</Title>
      {description && <p className="text-body-sm max-w-md">{description}</p>}
      {action && <div className="pt-2">{action}</div>}
    </div>
  );
}
