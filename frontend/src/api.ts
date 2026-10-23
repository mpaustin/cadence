export async function api<T>(
  path: string,
  token: string,
  options?: { method: "POST"; body: unknown },
): Promise<T> {
  const response = await fetch(path, {
    method: options?.method ?? "GET",
    headers: {
      Authorization: `Bearer ${token}`,
      ...(options ? { "Content-Type": "application/json" } : {}),
    },
    body: options ? JSON.stringify(options.body) : undefined,
  });
  if (!response.ok) {
    if (response.status === 401)
      throw new Error("Your session expired. Sign in again.");
    if (response.status === 404) throw new Error("Workout not found.");
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || "Could not load data from the API.");
  }
  return response.json() as Promise<T>;
}
