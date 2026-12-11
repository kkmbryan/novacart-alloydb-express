import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE_NAME,
  type AuthSessionResponse,
  getSessionSecret,
  isAppLoginMode,
  parseActiveUsernames,
  verifySessionToken,
} from "@/lib/appAuth";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest): Promise<NextResponse> {
  if (!isAppLoginMode(process.env)) {
    const payload: AuthSessionResponse = {
      auth_mode: "iap",
      authenticated: true,
      username: null,
    };
    return NextResponse.json(payload, {
      status: 200,
      headers: { "Cache-Control": "no-store" },
    });
  }

  const secret = getSessionSecret(process.env);
  const activeUsers = parseActiveUsernames(process.env.APP_AUTH_USERS_JSON);
  const token = request.cookies.get(SESSION_COOKIE_NAME)?.value;
  const session =
    secret && activeUsers.size > 0
      ? await verifySessionToken(token, secret)
      : null;
  const isActiveSession = Boolean(session && activeUsers.has(session.username));

  const payload: AuthSessionResponse = {
    auth_mode: "app_login",
    authenticated: isActiveSession,
    username: isActiveSession && session ? session.username : null,
  };

  return NextResponse.json(payload, {
    status: 200,
    headers: { "Cache-Control": "no-store" },
  });
}
