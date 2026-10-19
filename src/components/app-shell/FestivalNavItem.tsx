"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  CalendarClock,
  CalendarRange,
  ClipboardList,
  Database,
  ListChecks,
  Music,
  ScrollText,
  PartyPopper,
  Package,
  Receipt,
  Settings2,
  Ticket,
} from "lucide-react";
import {
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
} from "@/components/ui/sidebar";

const FESTIVAL_MODULES = [
  { path: "taken", label: "Taken", icon: ListChecks },
  { path: "vergaderingen", label: "Vergaderingen", icon: CalendarClock },
  { path: "leveranciers", label: "Leveranciers", icon: Package },
  { path: "instellingen", label: "Team & categorieën", icon: Settings2 },
] as const;

const YEAR_MODULES = [
  { path: "gegevens", label: "Festivalgegevens", icon: Database },
  { path: "programma", label: "Programma", icon: Music },
  { path: "draaiboek", label: "Draaiboek", icon: ScrollText },
  { path: "tickets", label: "Tickets", icon: Ticket },
  { path: "kosten", label: "Offertes & kosten", icon: Receipt },
  { path: "vergunningen", label: "Vergunningen", icon: ClipboardList },
] as const;

const OTHER_YEAR_PATHS: string[] = YEAR_MODULES.filter((m) => m.path !== "vergunningen").map((m) => m.path);

export function FestivalNavItem({
  festivalId,
  festivalName,
  years,
}: {
  festivalId: string;
  festivalName: string;
  years: number[];
}) {
  const pathname = usePathname();
  const festivalHref = `/festivals/${festivalId}`;
  const isInFestival = pathname === festivalHref || pathname.startsWith(`${festivalHref}/`);
  const isFestivalActive = pathname === festivalHref;

  return (
    <SidebarMenuItem>
      <SidebarMenuButton render={<Link href={festivalHref} />} isActive={isFestivalActive} tooltip={festivalName}>
        <PartyPopper />
        <span>{festivalName}</span>
      </SidebarMenuButton>
      {isInFestival && (
        <SidebarMenuSub>
          {FESTIVAL_MODULES.map(({ path, label, icon: Icon }) => {
            const href = `${festivalHref}/${path}`;
            return (
              <SidebarMenuSubItem key={path}>
                <SidebarMenuSubButton render={<Link href={href} />} isActive={pathname.startsWith(href)}>
                  <Icon />
                  <span>{label}</span>
                </SidebarMenuSubButton>
              </SidebarMenuSubItem>
            );
          })}
          {years.map((year) => {
            const yearHref = `${festivalHref}/${year}`;
            const isYearOpen = pathname === yearHref || pathname.startsWith(`${yearHref}/`);
            return (
              <SidebarMenuSubItem key={year}>
                <SidebarMenuSubButton render={<Link href={yearHref} />} isActive={pathname === yearHref}>
                  <CalendarRange />
                  <span>Editie {year}</span>
                </SidebarMenuSubButton>
                {isYearOpen && (
                  <SidebarMenuSub>
                    {YEAR_MODULES.map(({ path, label, icon: Icon }) => {
                      const href = `${yearHref}/${path}`;
                      // The permit forms live under /vergunningen and /<formKey>.
                      const segment = pathname.startsWith(`${yearHref}/`)
                        ? pathname.slice(yearHref.length + 1).split("/")[0]
                        : "";
                      const isActive =
                        path === "vergunningen"
                          ? segment !== "" && !OTHER_YEAR_PATHS.includes(segment)
                          : segment === path;
                      return (
                        <SidebarMenuSubItem key={path}>
                          <SidebarMenuSubButton render={<Link href={href} />} isActive={isActive} size="sm">
                            <Icon />
                            <span>{label}</span>
                          </SidebarMenuSubButton>
                        </SidebarMenuSubItem>
                      );
                    })}
                  </SidebarMenuSub>
                )}
              </SidebarMenuSubItem>
            );
          })}
        </SidebarMenuSub>
      )}
    </SidebarMenuItem>
  );
}
