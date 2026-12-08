import type { ReactNode } from 'react';

import { cn } from '@/lib/utils';
import { Card, CardContent } from '@/components/ui/card';

/**
 * One stat tile: a sentence-case label, a semibold value in proportional
 * figures (auto-compacted by the caller's formatter), and an optional context
 * line in secondary ink. `—` is the explicit no-data value.
 */
export function StatTile({
  label,
  value,
  context,
  className,
}: {
  label: string;
  value: ReactNode;
  context?: ReactNode;
  className?: string;
}) {
  return (
    <Card className={cn('min-w-0', className)}>
      <CardContent className="p-5">
        <p className="text-sm text-muted-foreground">{label}</p>
        <p className="mt-2 truncate text-3xl font-semibold tracking-tight">{value}</p>
        {context && <p className="mt-1 text-xs text-muted-foreground">{context}</p>}
      </CardContent>
    </Card>
  );
}
