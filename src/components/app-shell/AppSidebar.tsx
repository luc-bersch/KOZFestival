import Link from "next/link";
import { Plus, Sparkles } from "lucide-react";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import { NavLink } from "@/components/app-shell/NavLink";
import { FestivalNavItem } from "@/components/app-shell/FestivalNavItem";
import { UserMenu } from "@/components/app-shell/UserMenu";
import { prisma } from "@/lib/prisma";
import { festivalAccessWhere } from "@/lib/festivals/access";

export async function AppSidebar({
  userId,
  name,
  email,
}: {
  userId: string;
  name: string | null;
  email: string;
}) {
  const festivals = await prisma.festival.findMany({
    where: festivalAccessWhere(userId),
    orderBy: { createdAt: "desc" },
    take: 8,
    include: { years: { orderBy: { year: "desc" }, select: { year: true } } },
  });

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" render={<Link href="/dashboard" />}>
              <div className="flex aspect-square size-8 items-center justify-center rounded-lg bg-gradient-to-br from-primary to-accent-foreground text-primary-foreground">
                <Sparkles className="size-4" />
              </div>
              <div className="grid flex-1 text-left text-sm leading-tight">
                <span className="truncate font-semibold">Festivio</span>
                <span className="truncate text-xs text-sidebar-foreground/60">
                  Festival organisatie
                </span>
              </div>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            <SidebarMenu>
              <NavLink href="/dashboard" label="Dashboard" icon="dashboard" exact />
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        <SidebarGroup>
          <SidebarGroupLabel>Mijn festivals</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              {festivals.map((festival) => (
                <FestivalNavItem
                  key={festival.id}
                  festivalId={festival.id}
                  festivalName={festival.name}
                  years={festival.years.map((y) => y.year)}
                />
              ))}
              <SidebarMenuItem>
                <SidebarMenuButton
                  render={<Link href="/dashboard#nieuw-festival" />}
                  className="text-sidebar-foreground/70"
                >
                  <Plus />
                  <span>Nieuw festival</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter>
        <UserMenu name={name} email={email} />
      </SidebarFooter>
    </Sidebar>
  );
}
