export async function api<T>(path: string, token: string): Promise<T> {
  const response = await fetch(path, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) {
    if (response.status === 401)
      throw new Error("Your session expired. Sign in again.");
    if (response.status === 404) throw new Error("Workout not found.");
    throw new Error("Could not load data from the API.");
  }
  return response.json() as Promise<T>;
}
