// API base is deployment configuration, not user input.
const BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
export type Obj = Record<string, unknown>;
export type Message = { role: "user" | "assistant"; text: string };
export type Revision = { cart_id: string | null; version: number };
export type Line = {
  item_id: string; dish_id: string; dish_name: string | null;
  quantity: number; unit_price_paise: number | null; line_subtotal_paise: number | null;
  issues: { code: string; message: string }[];
};
export type Cart = {
  revision: Revision; items: Line[]; subtotal_paise: number | null;
  total_quantity: number; delivery_city: string | null;
  default_budget_paise: number | null; has_blocked_items: boolean;
  issues: { code: string; message: string }[];
};
export type Profile = { city: string | null; diet: string | null; allergens: string[];
  default_budget_paise: number | null; display_name: string | null };
export type Address = { id: string; label: string | null; address: string; city: string; is_default: boolean };
export type Dish = {
  id: string; name: string; restaurant_id: string; price_paise: number;
  veg_type: string; allergens: string[]; allergen_metadata_status: string;
  prep_minutes: number; spice_level: number; rating: string | number;
  delivery_estimate?: { eta_minutes: number } | null;
  ranking?: { reasons: string[]; total_score: string | number } | null;
};
export type Restaurant = { id: string; name: string; city: string; cuisine: string; rating: string | number;
  min_matching_price_paise: number | null; delivery_estimate?: { eta_minutes: number } | null;
  availability: { is_open: boolean }; ranking?: { reasons: string[] } | null };
export type Snapshot = {
  dish_name: string; quantity: number; line_subtotal_paise: number;
};
export type Quote = {
  confirmation_id: string; quote_hash: string; total_paise: number;
  subtotal_paise: number; delivery_fee_paise: number; cart_id: string; cart_version: number;
  requires_additional_approval: boolean; over_default_budget: boolean | null;
  approved_at: string | null; additional_approved_at: string | null;
  expires_at: string; eta_minutes: number; items: Snapshot[];
  destination: { city: string; evaluation_city_only: boolean };
};
export type Order = { id: string; status: string; total_paise: number; items: Snapshot[];
  events: { sequence: number; new_status: string; occurred_at: string }[] };
export type ToolResult = { ok: true; data: Obj } | { ok: false; error: { code: string; message: string } };
export type ChatEvent =
  | { type: "status"; text: string }
  | { type: "tool_start"; name: string }
  | { type: "tool_result"; name: string; result: ToolResult; arguments: Obj }
  | { type: "suggestion"; dish: Dish; quantity: number }
  | { type: "message"; text: string }
  | { type: "error"; message: string }
  | { type: "done"; tool_calls: number };

export const money = (paise: number | null | undefined) =>
  paise == null ? "Unavailable" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(paise / 100);

export function paise(raw: string): number | null {
  if (!raw.trim()) return null;
  if (!/^\d{1,8}(?:\.\d{1,2})?$/.test(raw)) throw Error("Enter a valid INR amount with at most two decimals.");
  const [rupees, fraction = ""] = raw.split(".");
  return Number(rupees) * 100 + Number(fraction.padEnd(2, "0"));
}

export async function api<T>(
  path: string, token: string | null, method = "GET", body?: unknown,
): Promise<T> {
  const response = await fetch(BASE + path, {
    method, headers: {
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(token ? { Authorization: "Bearer " + token } : {}),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    cache: "no-store",
    redirect: "error",
  });
  if (!response.ok) {
    const value = await response.json().catch(() => null);
    throw Error(value?.error?.message || "Request failed (" + response.status + ").");
  }
  return response.json() as Promise<T>;
}

export async function action<T>(token: string, name: string, args: Obj = {}): Promise<T> {
  const result = await api<ToolResult>("/api/genie/action", token, "POST", {
    name, arguments: args,
  });
  if (!result.ok) throw Error(result.error.message);
  return result.data as unknown as T;
}

export async function streamChat(token: string, messages: Message[], onEvent: (e: ChatEvent) => void) {
  const response = await fetch(BASE + "/api/genie/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
    body: JSON.stringify({ messages }),
    cache: "no-store", redirect: "error",
  });
  if (!response.ok || !response.body) {
    const data = await response.json().catch(() => null);
    throw Error(data?.error?.message || "Genie is unavailable.");
  }
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = "", doneEvent = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      if (buffer.length > 2_000_000) throw Error("Genie response exceeded the processing limit.");
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line) as ChatEvent;
        if (event.type === "done") doneEvent = true;
        onEvent(event);
        if (event.type === "error") throw Error(event.message);
      }
      if (done) break;
    }
    if (buffer.trim() || !doneEvent) throw Error("Genie stream ended early.");
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
