"use client";

import React, { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  AlertCircle,
  Database,
  Eye,
  EyeOff,
  Loader2,
  Lock,
  ShieldCheck,
  User,
} from "lucide-react";
import { sanitizeNextPath } from "@/lib/safeRedirect";

type LoginErrorKind =
  | "invalid_credentials"
  | "rate_limited"
  | "not_configured"
  | "not_enabled"
  | "missing_fields"
  | "network";

interface LoginErrorState {
  kind: LoginErrorKind;
  retryAfterSeconds?: number;
}

function getErrorCopy(error: LoginErrorState): string {
  switch (error.kind) {
    case "invalid_credentials":
      return "Invalid username or password. Please check your credentials and try again.";
    case "rate_limited":
      if (error.retryAfterSeconds && error.retryAfterSeconds > 0) {
        return `Too many attempts. Please wait ${error.retryAfterSeconds} seconds and try again.`;
      }
      return "Too many attempts. Please wait a moment and try again.";
    case "not_configured":
      return "Authentication is not configured. Please contact an administrator.";
    case "not_enabled":
      return "App login mode is not enabled in this environment.";
    case "missing_fields":
      return "Please enter both username and password.";
    case "network":
    default:
      return "Sign-in request failed. Please check your connection and try again.";
  }
}

function LoginFormCard() {
  const searchParams = useSearchParams();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<LoginErrorState | null>(null);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmedUser = username.trim();
    if (!trimmedUser || !password) {
      setError({ kind: "missing_fields" });
      return;
    }

    setSubmitting(true);
    setError(null);

    try {
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: trimmedUser,
          password,
        }),
        cache: "no-store",
      });

      if (resp.ok) {
        const nextTarget = sanitizeNextPath(searchParams.get("next"));
        window.location.assign(nextTarget);
        return;
      }

      if (resp.status === 401) {
        setError({ kind: "invalid_credentials" });
      } else if (resp.status === 429) {
        const retryHeader = resp.headers.get("Retry-After");
        const retrySecs = retryHeader ? Number(retryHeader) : undefined;
        setError({
          kind: "rate_limited",
          retryAfterSeconds:
            retrySecs && Number.isFinite(retrySecs)
              ? Math.ceil(retrySecs)
              : undefined,
        });
      } else if (resp.status === 503) {
        setError({ kind: "not_configured" });
      } else if (resp.status === 404) {
        setError({ kind: "not_enabled" });
      } else if (resp.status === 400) {
        setError({ kind: "missing_fields" });
      } else {
        setError({ kind: "network" });
      }
    } catch {
      setError({ kind: "network" });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="min-h-screen flex flex-col items-center justify-center bg-[#F7FAFB] px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-4 flex items-center justify-center">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[#DFE6EA] bg-white px-3.5 py-1 text-[11px] font-semibold text-slate-600 shadow-sm">
            <Database className="h-3.5 w-3.5 text-[#0F5C6E]" />
            <span>AlloyDB Express · PG18 · AI-Native Commerce</span>
          </span>
        </div>

        <div className="overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white shadow-xl shadow-slate-900/5">
          <div className="bg-gradient-to-r from-[#0B3F4A] to-[#0F5C6E] px-6 py-6 text-white">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/15 border border-white/20 font-black text-lg tracking-tight">
                N
                <span className="ml-0.5 h-1.5 w-1.5 rounded-full bg-[#D96B27]" />
              </div>
              <div className="flex flex-col leading-tight">
                <span className="text-lg font-extrabold tracking-tight">
                  NovaCart
                </span>
                <span className="text-xs text-nova-100">
                  AlloyDB Express · Search · Iceberg · AI Functions
                </span>
              </div>
            </div>
          </div>

          <div className="p-6 sm:p-7">
            <div className="mb-5">
              <h1 className="text-lg font-bold text-slate-900">
                Sign in to NovaCart
              </h1>
              <p className="mt-1 text-xs text-slate-500">
                Enter your authorized demo credentials to access the storefront,
                Lakehouse Radar, AI Catalog Studio, and Architect X-Ray console.
              </p>
            </div>

            {error && (
              <div
                role="alert"
                className="mb-5 flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-xs font-medium text-rose-800"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                <span>{getErrorCopy(error)}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4" noValidate>
              <div>
                <label
                  htmlFor="login-username"
                  className="mb-1.5 block text-xs font-semibold text-slate-700"
                >
                  Username
                </label>
                <div className="relative">
                  <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                  <input
                    id="login-username"
                    name="username"
                    type="text"
                    autoComplete="username"
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    required
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    disabled={submitting}
                    placeholder="Enter username"
                    className="w-full rounded-xl border border-slate-300 bg-white py-2.5 pl-9 pr-3.5 text-sm text-slate-900 placeholder:text-slate-400 transition-shadow focus:border-[#0F5C6E] focus:outline-none focus:ring-4 focus:ring-nova-100 disabled:bg-slate-50 disabled:text-slate-500"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="login-password"
                  className="mb-1.5 block text-xs font-semibold text-slate-700"
                >
                  Password
                </label>
                <div className="relative">
                  <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                  <input
                    id="login-password"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    disabled={submitting}
                    placeholder="Enter password"
                    className="w-full rounded-xl border border-slate-300 bg-white py-2.5 pl-9 pr-10 text-sm text-slate-900 placeholder:text-slate-400 transition-shadow focus:border-[#0F5C6E] focus:outline-none focus:ring-4 focus:ring-nova-100 disabled:bg-slate-50 disabled:text-slate-500"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                  >
                    {showPassword ? (
                      <EyeOff className="h-4 w-4" />
                    ) : (
                      <Eye className="h-4 w-4" />
                    )}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="mt-2 flex w-full items-center justify-center gap-2 rounded-xl bg-[#D96B27] px-4 py-2.5 text-sm font-bold text-white shadow-sm transition-colors hover:bg-[#c0581b] focus:outline-none focus:ring-4 focus:ring-coral-200 disabled:cursor-not-allowed disabled:opacity-65"
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                <span>{submitting ? "Signing in..." : "Sign In"}</span>
              </button>
            </form>

            <div className="mt-6 flex items-center justify-center gap-1.5 border-t border-slate-100 pt-4 text-[11px] text-slate-400">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
              <span>
                HttpOnly Signed Session · Fail-Closed Access Control
              </span>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <main className="min-h-screen flex items-center justify-center bg-[#F7FAFB]">
          <div className="flex items-center gap-2 text-sm text-slate-500">
            <Loader2 className="h-4 w-4 animate-spin text-[#0F5C6E]" />
            <span>Loading...</span>
          </div>
        </main>
      }
    >
      <LoginFormCard />
    </Suspense>
  );
}
