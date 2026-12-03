const ADMIN_HEADER = { "X-Raindrops-Admin": "1" };

export async function api(path, options = {}) {
  const method = options.method || (options.form ? "POST" : "GET");
  const headers = {};
  if (!options.form) headers["Content-Type"] = "application/json";
  if (method !== "GET") Object.assign(headers, ADMIN_HEADER);
  const body =
    options.form ??
    (options.body !== undefined ? JSON.stringify(options.body) : undefined);
  const response = await fetch(path, { method, headers, body });
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!response.ok) {
    const detail =
      data && data.detail
        ? data.detail
        : typeof data === "string"
          ? data
          : response.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}
