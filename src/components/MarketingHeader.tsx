import Link from "next/link";
import { Sparkles } from "lucide-react";
import { getTranslations } from "next-intl/server";
import { auth } from "@/lib/auth";
import { LinkButton } from "@/components/ui/button";
import { LocaleSwitcher } from "@/components/LocaleSwitcher";

export async function MarketingHeader() {
  const [session, t] = await Promise.all([auth(), getTranslations("common")]);

  return (
    <header className="sticky top-0 z-40 border-b border-border/60 bg-background/80 backdrop-blur-md">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
        <Link href="/" className="flex items-center gap-2">
          <div className="flex size-8 items-center justify-center rounded-lg bg-gradient-to-br from-primary to-accent-foreground text-primary-foreground">
            <Sparkles className="size-4" />
          </div>
          <span className="text-lg font-semibold tracking-tight">Festivio</span>
        </Link>
        <nav className="flex items-center gap-3">
          {session?.user ? (
            <LinkButton href="/dashboard">{t("dashboard")}</LinkButton>
          ) : (
            <>
              <LinkButton variant="ghost" href="/login">
                {t("signIn")}
              </LinkButton>
              <LinkButton href="/signup">{t("signUp")}</LinkButton>
            </>
          )}
          <LocaleSwitcher />
        </nav>
      </div>
    </header>
  );
}
