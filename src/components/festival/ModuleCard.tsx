import Link from "next/link";
import { ArrowRight, type LucideIcon } from "lucide-react";
import { Progress } from "@/components/ui/progress";

export function ModuleCard({
  href,
  icon: Icon,
  title,
  summary,
  progress,
  meta,
}: {
  href: string;
  icon: LucideIcon;
  title: string;
  summary: React.ReactNode;
  progress?: number;
  meta?: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      className="group flex flex-col gap-3 rounded-xl border border-border/60 bg-card p-4 transition-all hover:border-primary/40 hover:shadow-md"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex size-10 items-center justify-center rounded-xl bg-accent text-accent-foreground">
          <Icon className="size-5" />
        </div>
        <ArrowRight className="size-4 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
      </div>
      <div>
        <p className="font-medium">{title}</p>
        <p className="mt-0.5 text-sm text-muted-foreground">{summary}</p>
      </div>
      {progress !== undefined && <Progress value={progress} className="h-1.5" />}
      {meta && <div className="text-xs text-muted-foreground">{meta}</div>}
    </Link>
  );
}
