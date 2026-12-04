import { apiFetch } from "./client";
import type { TokenResponse, UserResponse } from "./types";

export async function loginWithPassword(
  username: string,
  password: string,
): Promise<TokenResponse> {
  const body = new URLSearchParams({ username, password });
  return apiFetch<TokenResponse>("/api/v1/auth/token", {
    method: "POST",
    skipAuth: true,
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: body.toString(),
  });
}

export async function fetchCurrentUser(): Promise<UserResponse> {
  return apiFetch<UserResponse>("/api/v1/auth/me");
}
