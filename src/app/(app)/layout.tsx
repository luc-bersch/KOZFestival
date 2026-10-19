import { redirect } from "next/navigation";
import { auth } from "@/lib/auth";
import { festivalAccessWhere, linkMembershipsByEmail } from "@/lib/festivals/access";
import { prisma } from "@/lib/prisma";
import { HeaderSearch } from "@/components/app-shell/HeaderSearch";
import { AppSidebar } from "@/components/app-shell/AppSidebar";
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar";
import { Separator } from "@/components/ui/separator";

export default async function AppGroupLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const session = await auth();
  if (!session?.user) {
    redirect("/login");
  }

  await linkMembershipsByEmail(session.user.id, session.user.email ?? "");
  const festivals = await prisma.festival.findMany({
    where: festivalAccessWhere(session.user.id),
    orderBy: { createdAt: "desc" },
    select: { id: true, name: true },
  });

  return (
    <SidebarProvider>
      <AppSidebar
        userId={session.user.id}
        name={session.user.name ?? null}
        email={session.user.email ?? ""}
      />
      <SidebarInset>
        <header className="sticky top-0 z-40 flex h-14 shrink-0 items-center gap-2 border-b bg-background/80 px-4 backdrop-blur-sm">
          <SidebarTrigger />
          <Separator orientation="vertical" className="h-4" />
          <span className="text-sm font-medium text-muted-foreground">Festivio</span>
          <HeaderSearch festivals={festivals} />
        </header>
        <main className="flex min-w-0 flex-1 flex-col bg-muted/30">{children}</main>
      </SidebarInset>
    </SidebarProvider>
  );
}
