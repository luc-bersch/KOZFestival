"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LayoutDashboard, PartyPopper } from "lucide-react";
import {
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";

// Icons are resolved here (client-side) rather than passed in as component
// references from a Server Component — lucide icons are forwardRef
// components, and even a pre-rendered element still carries a
// non-serializable `type` across the RSC boundary. A plain string key is
// serializable, so that's what crosses the boundary instead.
const icons = {
  dashboard: LayoutDashboard,
  festival: PartyPopper,
} as const;

export function NavLink({
  href,
  label,
  icon,
  exact,
}: {
  href: string;
  label: string;
  icon: keyof typeof icons;
  exact?: boolean;
}) {
  const pathname = usePathname();
  const isActive = exact ? pathname === href : pathname.startsWith(href);
  const Icon = icons[icon];

  return (
    <SidebarMenuItem>
      <SidebarMenuButton render={<Link href={href} />} isActive={isActive} tooltip={label}>
        <Icon />
        <span>{label}</span>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
