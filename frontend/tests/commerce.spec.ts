import { test, expect } from "@playwright/test";

// Browser contract fixtures only. The separate isolated PostgreSQL suite tests
// actual business logic. This test never calls Neon or Gemini.
test("review, explicit two-stage approval and order tracking", async ({ page }) => {
  const password = "disposable-fixture-password";
  const token = "synthetic-fixture-token";
  const revision = { cart_id: "fixture-cart", version: 2 };
  const dish = {
    id: "D-fixture", name: "Fixture biryani", restaurant_id: "R-fixture",
    price_paise: 220000, veg_type: "veg", allergens: [],
    allergen_metadata_status: "known", prep_minutes: 15, spice_level: 3,
    rating: 4.5,
  };
  const empty = {
    revision: { cart_id: null, version: 0 }, items: [], subtotal_paise: 0,
    total_quantity: 0, delivery_city: "Bengaluru", default_budget_paise: null,
    has_blocked_items: false, issues: [],
  };
  const filled = {
    ...empty, revision, total_quantity: 1, subtotal_paise: dish.price_paise,
    items: [{
      item_id: "fixture-line", dish_id: dish.id, dish_name: dish.name, quantity: 1,
      unit_price_paise: dish.price_paise, line_subtotal_paise: dish.price_paise,
      issues: [],
    }],
  };
  const quote = {
    confirmation_id: "fixture-confirmation", quote_hash: "fixture-hash",
    total_paise: 225000, subtotal_paise: dish.price_paise, delivery_fee_paise: 5000,
    cart_id: revision.cart_id, cart_version: revision.version,
    requires_additional_approval: true, over_default_budget: false,
    approved_at: null as string | null, additional_approved_at: null as string | null,
    expires_at: "2099-01-01T00:00:00Z", eta_minutes: 25,
    items: [{ dish_name: dish.name, quantity: 1, line_subtotal_paise: dish.price_paise }],
    destination: { city: "Bengaluru", evaluation_city_only: false },
  };
  const order = {
    id: "fixture-order", status: "placed", total_paise: quote.total_paise,
    items: quote.items, events: [{
      sequence: 1, new_status: "placed", occurred_at: "2026-12-24T00:00:00Z",
    }],
  };
  let currentCart: unknown = empty;
  let placed = 0;
  let approvalStages: string[] = [];
  const traffic: { path: string; body: string }[] = [];
  await page.route("http://127.0.0.1:8000/**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const headers = {
      "Access-Control-Allow-Origin": "http://127.0.0.1:3000",
      "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
      "Access-Control-Allow-Headers": "Authorization, Content-Type",
    };
    if (req.method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers });
      return;
    }
    const bodyText = req.postData() || "";
    traffic.push({ path, body: bodyText });
    const body = bodyText ? JSON.parse(bodyText) : {};
    const json = (value: unknown) => route.fulfill({
      status: 200, headers, contentType: "application/json", body: JSON.stringify(value),
    });
    const ok = (data: unknown) => json({ ok: true, data });
    if (path === "/api/auth/login") {
      expect(body.password).toBe(password);
      await json({ access_token: token });
      return;
    }
    expect(await req.headerValue("authorization")).toBe("Bearer " + token);
    if (path === "/api/profile") {
      await json({ city: "Bengaluru", diet: "veg", allergens: ["peanut"],
        default_budget_paise: null, display_name: null });
    } else if (path === "/api/addresses") {
      await json([{ id: "fixture-address", label: "Home", address: "Fixture address",
        city: "Bengaluru", is_default: true }]);
    } else if (path === "/api/genie/chat") {
      const events = [
        { type: "status", text: "Reviewing" },
        { type: "tool_start", name: "get_menu" },
        { type: "tool_result", name: "get_menu", arguments: { diet: "veg" },
          result: { ok: true, data: { items: [dish] } } },
        { type: "message", text: "Review the **matching meal**. <img src=x onerror=alert(1)>" },
        { type: "done", tool_calls: 1 },
      ];
      await route.fulfill({ status: 200, headers, contentType: "application/x-ndjson",
        body: events.map(event => JSON.stringify(event)).join("\n") + "\n" });
    } else if (path === "/api/genie/action") {
      if (body.name === "view_cart") await ok(currentCart);
      else if (body.name === "add_to_cart") {
        expect(body.arguments.expected).toEqual(empty.revision);
        expect(body.arguments.dish_id).toBe(dish.id);
        currentCart = filled;
        await ok(currentCart);
      } else if (body.name === "preview_order") {
        expect(body.arguments.expected).toEqual(revision);
        await ok(quote);
      } else if (body.name === "place_order") {
        expect(approvalStages).toEqual(["first", "additional"]);
        expect(body.arguments.confirmation_id).toBe(quote.confirmation_id);
        expect(body.arguments.quote_hash).toBe(quote.quote_hash);
        expect(body.arguments.total_paise).toBe(quote.total_paise);
        expect(body.arguments.idempotency_key).toBeTruthy();
        placed++;
        currentCart = empty;
        await ok(order);
      } else if (body.name === "track_order") {
        expect(body.arguments.order_id).toBe(order.id);
        await ok({ ...order, status: "preparing" });
      } else {
        throw Error("Unexpected action in browser fixture");
      }
    } else if (path === "/api/orders/approve") {
      expect(body.password).toBe(password);
      expect(body.confirmed).toBe(true);
      expect(body.total_paise).toBe(quote.total_paise);
      approvalStages = [...approvalStages, body.stage];
      if (body.stage === "first") quote.approved_at = "2026-12-24T00:00:00Z";
      else if (body.stage === "additional") quote.additional_approved_at = "2026-12-24T00:00:01Z";
      else throw Error("Unexpected approval stage");
      await json(quote);
    } else {
      throw Error("Unexpected API route in browser fixture: " + path);
    }
  });
  await page.goto("/");
  await page.getByLabel("Email").fill("fixture@example.invalid");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: "Your cart" }).waitFor();
  await page.getByLabel("Message Genie").fill("Find a vegetarian meal");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Tool activity")).toBeVisible();
  await expect(page.locator(".message strong")).toHaveText("matching meal");
  await expect(page.locator(".message").filter({ hasText: "<img src=x onerror=alert(1)>" })).toBeVisible();
  await expect(page.locator(".message img")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: dish.name })).toBeVisible();
  await page.getByRole("button", { name: "Add one" }).click();
  await expect(page.getByRole("button", { name: "Preview order" })).toBeEnabled();
  await page.getByRole("button", { name: "Preview order" }).click();
  await expect(page.getByRole("heading", { name: "Review your quote" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Place simulated order" })).toHaveCount(0);
  await page.getByLabel("Re-enter password to approve").fill(password);
  await page.getByRole("button", { name: "I approve this exact quote" }).click();
  await expect(page.getByRole("button", { name: "Place simulated order" })).toHaveCount(0);
  await page.getByLabel("Additional approval password").fill(password);
  await page.getByRole("button", { name: "Approve additional stage" }).click();
  await expect(page.getByRole("button", { name: "Place simulated order" })).toBeEnabled();
  expect(placed).toBe(0);
  await page.getByRole("button", { name: "Place simulated order" }).click();
  await expect(page.getByText("Simulated order placed.")).toBeVisible();
  expect(placed).toBe(1);
  await page.getByRole("button", { name: "Refresh status" }).click();
  await expect(page.getByText("preparing", { exact: true })).toBeVisible();
  for (const request of traffic.filter(x => x.path.startsWith("/api/genie/"))) {
    expect(request.body).not.toContain(password);
  }
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
});

test("benchmark dashboard distinguishes incomplete streams from task success", async ({ page }) => {
  await page.goto("/evaluation");
  const json = { summary: { cases_run: 2, streams_completed: 1, task_success_rate: null },
    cases: [{ id: "1", stream_completed: true }, { id: "2", stream_completed: false }] };
  await page.getByLabel("Evaluation JSON").setInputFiles({
    name: "synthetic-report.json", mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(json)),
  });
  await expect(page.getByText("1 · Completed", { exact: true })).toBeVisible();
  await expect(page.getByText("2 · Incomplete", { exact: true })).toBeVisible();
  await expect(page.getByText("Stream completion is not task success.", { exact: false })).toBeVisible();
});
