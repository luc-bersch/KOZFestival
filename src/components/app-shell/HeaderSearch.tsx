"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { Search } from "lucide-react";
import { Input } from "@/components/ui/input";

// Global search in the app header. Searches the festival you're currently
// in (or your most recent one from the dashboard). Press "/" to focus.
export function HeaderSearch({ festivals }: { festivals: { id: string; name: string }[] }) {
  const router = useRouter();
  const pathname = usePathname();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");

  const activeId = /^\/festivals\/([^/]+)/.exec(pathname)?.[1];
  const target = festivals.find((f) => f.id === activeId) ?? festivals[0];

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const el = event.target as HTMLElement | null;
      const typing = el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
      if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        inputRef.current?.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (!target) return null;

  return (
    <form
      className="relative ml-auto w-full max-w-xs"
      onSubmit={(event) => {
        event.preventDefault();
        const q = query.trim();
        if (!q) return;
        router.push(`/festivals/${target.id}/zoeken?q=${encodeURIComponent(q)}`);
        inputRef.current?.blur();
      }}
    >
      <Search className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
      <Input
        ref={inputRef}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={`Zoek in ${target.name}   ( / )`}
        aria-label="Zoeken"
        className="h-8 bg-muted/50 pl-8"
      />
    </form>
  );
}
