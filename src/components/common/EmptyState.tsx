import { Card, CardContent } from "@/components/ui/card";

export function EmptyState({
  children,
  action,
}: {
  children: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <Card className="border-dashed border-border/60 bg-transparent shadow-none">
      <CardContent className="flex flex-col items-center gap-3 py-8 text-center text-sm text-muted-foreground">
        <div>{children}</div>
        {action}
      </CardContent>
    </Card>
  );
}
