const API_URL = process.env.NEXT_PUBLIC_ADMIN_API_URL ?? "/admin-api";

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const token = typeof window === "undefined" ? "" : window.sessionStorage.getItem("falconest-admin-token") ?? "";
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      ...(options?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...options?.headers,
    },
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail ?? `请求失败 (${response.status})`);
  }
  return response.json() as Promise<T>;
}

export { API_URL };

