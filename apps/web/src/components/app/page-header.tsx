import type { ReactNode } from "react";

/** The top of every page: what you are looking at, and the actions that belong
 *  to the whole of it.
 *
 *  The design sets this at 26px/700 with -0.02em tracking over a muted line,
 *  with the actions pushed to the right and baseline-aligned with the title —
 *  which is why this is `items-end` rather than `items-start`.
 */
export function PageHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-end gap-4 px-4 sm:px-8 pt-7 pb-1">
      <div className="min-w-0 flex flex-col gap-1">
        <h1 className="text-[1.8125rem] font-bold tracking-[-0.03em]">{title}</h1>
        {description && (
          <p className="max-w-prose leading-relaxed text-muted-foreground">
            {description}
          </p>
        )}
      </div>
      {action && <div className="ml-auto flex flex-wrap gap-2">{action}</div>}
    </header>
  );
}
