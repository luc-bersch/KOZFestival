import { CheckCircle2, CircleDashed, PenLine } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export type FormStatus = "not-started" | "draft" | "ready";

const config: Record<FormStatus, { label: string; className: string; icon: typeof CheckCircle2 }> = {
  "not-started": {
    label: "Nog niet gestart",
    className: "border-border text-muted-foreground",
    icon: CircleDashed,
  },
  draft: {
    label: "Concept",
    className:
      "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-400",
    icon: PenLine,
  },
  ready: {
    label: "Gereed",
    className:
      "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400",
    icon: CheckCircle2,
  },
};

export function StatusBadge({ status }: { status: FormStatus }) {
  const { label, className, icon: Icon } = config[status];
  return (
    <Badge variant="outline" className={cn("gap-1", className)}>
      <Icon className="size-3" />
      {label}
    </Badge>
  );
}
