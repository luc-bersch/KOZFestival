"use client";

import { useActionState } from "react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { Sparkles } from "lucide-react";
import { signupAction, type SignupState } from "@/app/(marketing)/signup/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export function SignupForm() {
  const t = useTranslations("auth");
  const [state, formAction, isPending] = useActionState<SignupState, FormData>(
    signupAction,
    null
  );

  return (
    <Card className="w-full max-w-sm border-border/60 shadow-lg shadow-primary/5">
      <CardHeader className="items-center text-center">
        <div className="mb-2 flex size-10 items-center justify-center rounded-xl bg-gradient-to-br from-primary to-accent-foreground text-primary-foreground">
          <Sparkles className="size-5" />
        </div>
        <CardTitle className="text-xl">{t("signupTitle")}</CardTitle>
        <CardDescription>Gratis aan de slag in minder dan een minuut.</CardDescription>
      </CardHeader>
      <CardContent>
        <form action={formAction} className="flex flex-col gap-4">
          {state?.error === "emailTaken" && (
            <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
              {t("emailTaken")}
            </p>
          )}
          {state?.error === "invalidInput" && (
            <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
              {t("invalidCredentials")}
            </p>
          )}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="name">{t("name")}</Label>
            <Input id="name" name="name" type="text" required />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email">{t("email")}</Label>
            <Input id="email" name="email" type="email" required />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="password">{t("password")}</Label>
            <Input id="password" name="password" type="password" minLength={8} required />
          </div>
          <Button type="submit" disabled={isPending} className="mt-2 w-full">
            {isPending ? "..." : t("signupButton")}
          </Button>
          <p className="text-center text-sm text-muted-foreground">
            {t("haveAccount")}{" "}
            <Link href="/login" className="font-medium text-primary hover:underline">
              {t("loginTitle")}
            </Link>
          </p>
        </form>
      </CardContent>
    </Card>
  );
}
