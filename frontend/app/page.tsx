"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import { Button, Card, Badge } from "../components/ui";
import { ChatText } from "../components/chat-text";
import { api, action, money, paise, streamChat } from "../lib/api";
import type { Address, Cart, ChatEvent, Dish, Message, Order, Profile, Quote, Restaurant } from "../lib/api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const PROMPTS = [
  "Find spicy vegetarian meals under ₹300 within 30 minutes, no peanuts.",
  "Show me budget-friendly options that match my profile.",
  "Find the quickest open restaurants nearby.",
];

export default function Home() {
  const [token, setToken] = useState<string | null>(null);
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [cart, setCart] = useState<Cart | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [addresses, setAddresses] = useState<Address[]>([]);
  const [profileOpen, setProfileOpen] = useState(false);
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("");
  const [street, setStreet] = useState("");
  const [quoteBudget, setQuoteBudget] = useState("");
  const [quote, setQuote] = useState<Quote | null>(null);
  const [approvalPassword, setApprovalPassword] = useState("");
  const [retryKey, setRetryKey] = useState("");
  const [orders, setOrders] = useState<Order[]>([]);
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [dishes, setDishes] = useState<Dish[]>([]);
  const [menuFilters, setMenuFilters] = useState<Record<string, unknown>>({});
  const [historyOpen, setHistoryOpen] = useState(false);
  const [status, setStatus] = useState("");

  function displayProfile(value: Profile) {
    setProfile(value); setCity(value.city || "Bengaluru");
    setDiet(value.diet || "veg"); setAllergens(value.allergens);
    setBudget(value.default_budget_paise == null ? "" : String(value.default_budget_paise / 100));
  }

  async function refreshCart(identity: string) {
    const value = await action<Cart>(identity, "view_cart");
    setCart(value);
    return value;
  }

  async function perform(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setNotice("");
    try { await fn(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Request failed."); }
    finally { setBusy(false); }
  }

  function resetSession() {
    setToken(null); setPassword(""); setApprovalPassword(""); setMessages([]);
    setEvents([]); setCart(null); setProfile(null); setAddresses([]); setQuote(null);
    setOrders([]); setSelectedOrder(null); setRestaurants([]); setDishes([]); setMenuFilters({}); setHistoryOpen(false);
    setInput(""); setNotice(""); setStatus(""); setRetryKey(""); setStreet("");
    setProfileOpen(false); setCity("Bengaluru"); setDiet("veg"); setAllergens([]);
    setBudget(""); setQuoteBudget("");
  }

  async function authenticate(e: FormEvent) {
    e.preventDefault();
    await perform(async () => {
      let response: { access_token: string };
      try {
        response = await api("/api/auth/" + mode, null, "POST", { email, password });
      } finally { setPassword(""); }
      const identity = response.access_token;
      setToken(identity);
      const [p, a, c] = await Promise.all([
        api<Profile>("/api/profile", identity),
        api<Address[]>("/api/addresses", identity),
        action<Cart>(identity, "view_cart"),
      ]);
      displayProfile(p); setAddresses(a); setCart(c);
      setProfileOpen(!p.city || !p.diet);
    });
  }

  async function saveProfile(e: FormEvent) {
    e.preventDefault();
    if (!token) return;
    await perform(async () => {
      const p = await api<Profile>("/api/profile", token, "PATCH", {
        city, diet, allergens, default_budget_paise: paise(budget),
      });
      displayProfile(p); setQuote(null); setRestaurants([]); setDishes([]); setEvents([]); setMenuFilters({});
      await refreshCart(token); setNotice("Preferences saved. Guardian checks them on every action.");
    });
  }

  async function saveAddress(e: FormEvent) {
    e.preventDefault();
    if (!token) return;
    await perform(async () => {
      await api("/api/addresses", token, "POST", {
        city, address: street, label: "Delivery", is_default: true,
      });
      setAddresses(await api<Address[]>("/api/addresses", token));
      setStreet(""); setQuote(null); setNotice("Default delivery address saved.");
      await refreshCart(token);
    });
  }

  async function send(text = input) {
    const prompt = text.trim();
    if (!token || !prompt || busy) return;
    const history = [...messages.slice(-14), { role: "user" as const, text: prompt }];
    // Only retain a valid user/assistant round history, including after an error.
    while (history.length > 1 && history[0].role !== "user") history.shift();
    const conversation: Message[] = [];
    for (const message of history) {
      if (conversation.at(-1)?.role === message.role) conversation.pop();
      conversation.push(message);
    }
    setInput(""); setMessages(conversation); setEvents([]); setRestaurants([]); setDishes([]); setMenuFilters({});
    setStatus("Thinking…");
    let received = false;
    await perform(async () => {
      try {
        await streamChat(token, conversation, (event) => {
          setEvents(previous => [
            ...(event.type === "tool_start" && ["search_restaurants","get_menu"].includes(event.name)
              ? previous.filter(e => e.type !== "suggestion") : previous), event,
          ]);
          if (event.type === "status") setStatus(event.text);
          if (event.type === "tool_start") {
            setStatus("Running " + event.name.replaceAll("_", " ") + "…");
            if (event.name === "get_menu") setDishes([]);
            if (event.name === "search_restaurants") { setRestaurants([]); setDishes([]); }
          }
          if (event.type === "tool_result" && event.result.ok) {
            const result = event.result.data;
            if (event.name === "search_restaurants") {
              setRestaurants(result.items as Restaurant[]);
              setDishes([]);
              const filterKeys = ["city", "diet", "exclude_allergens", "max_price_paise", "min_spice_level", "max_eta_minutes", "ranking_mode"];
              setMenuFilters(Object.fromEntries(Object.entries(event.arguments).filter(([key]) => filterKeys.includes(key))));
            }
            if (event.name === "get_menu") {
              setDishes(result.items as Dish[]);
              const filterKeys = ["city", "diet", "exclude_allergens", "max_price_paise", "min_spice_level", "max_eta_minutes", "ranking_mode"];
              setMenuFilters(previous => ({...previous, ...Object.fromEntries(Object.entries(event.arguments).filter(([key]) => filterKeys.includes(key)))}));
            }
            if (event.name === "view_cart") setCart(result as unknown as Cart);
            if (event.name === "track_order") setSelectedOrder(result as unknown as Order);
          }
          if (event.type === "message") {
            received = true;
            setMessages([...conversation, { role: "assistant", text: event.text }]);
          }
        });
      } finally {
        setStatus("");
        if (!received) setMessages([
          ...conversation, { role: "assistant", text: "I couldn't complete that request. Please try again." },
        ]);
      }
    });
  }

  async function showMenu(id: string) {
    if (!token) return;
    await perform(async () => {
      const result = await action<{ items: Dish[] }>(token, "get_menu", {
        ...menuFilters, restaurant_id: id, limit: 12,
      });
      setDishes(result.items);
    });
  }

  async function addDish(dish: Dish, quantity: number) {
    if (!token || !cart) return;
    await perform(async () => {
      // Submit the displayed exact cart revision rather than silently refreshing it.
      setQuote(null);
      try {
        setCart(await action<Cart>(token, "add_to_cart", {
          expected: cart.revision, dish_id: dish.id, quantity,
        }));
        setNotice("Cart updated.");
      } catch (error) {
        await refreshCart(token); throw error;
      }
    });
  }

  async function editLine(itemId: string, quantity: number) {
    if (!token || !cart || !cart.revision.cart_id) return;
    await perform(async () => {
      setQuote(null);
      try {
        const path = "/api/cart/items/" + encodeURIComponent(itemId);
        if (quantity === 0) {
          const query = new URLSearchParams({
            cart_id: cart.revision.cart_id!, version: String(cart.revision.version),
          });
          setCart(await api<Cart>(path + "?" + query, token, "DELETE"));
        } else {
          setCart(await api<Cart>(path, token, "PATCH", { expected: cart.revision, quantity }));
        }
      } catch (error) { await refreshCart(token); throw error; }
    });
  }

  async function preview() {
    if (!token || !cart) return;
    await perform(async () => {
      const value = await action<Quote>(token, "preview_order", {
        expected: cart.revision, max_total_paise: paise(quoteBudget),
      });
      setQuote(value); setRetryKey(crypto.randomUUID()); setApprovalPassword("");
    });
  }

  function quoteReference(value: Quote) {
    return { confirmation_id: value.confirmation_id, quote_hash: value.quote_hash,
      total_paise: value.total_paise };
  }

  async function approve(e: FormEvent) {
    e.preventDefault();
    if (!token || !quote) return;
    await perform(async () => {
      const stage = quote.approved_at ? "additional" : "first";
      const secret = approvalPassword;
      setApprovalPassword("");
      // Password never enters chat history, model context or MCP tool arguments.
      const updated = await api<Quote>("/api/orders/approve", token, "POST", {
        ...quoteReference(quote), confirmed: true, stage, password: secret,
      });
      setQuote(updated);
      setNotice(stage === "first" && updated.requires_additional_approval
        ? "First approval recorded. Additional approval is required."
        : "Approval recorded. You can place this reviewed simulated order.");
    });
  }

  async function place() {
    if (!token || !quote || !retryKey) return;
    await perform(async () => {
      const order = await action<Order>(token, "place_order", {
        ...quoteReference(quote), idempotency_key: retryKey,
      });
      setSelectedOrder(order); setQuote(null); setRetryKey(""); setApprovalPassword("");
      await refreshCart(token); setNotice("Simulated order placed.");
    });
  }

  async function loadOrders() {
    if (!token) return;
    await perform(async () => { setOrders(await api<Order[]>("/api/orders", token)); setHistoryOpen(true); });
  }

  async function track(id: string, cancel = false) {
    if (!token) return;
    if (cancel && !window.confirm("Cancel this simulated order?")) return;
    await perform(async () => {
      const order = await action<Order>(token, cancel ? "cancel_order" : "track_order", { order_id: id });
      setSelectedOrder(order); setOrders(previous => previous.map(x => x.id === id ? order : x));
      setNotice(cancel ? "Order cancellation confirmed." : "");
    });
  }

  const ready = quote && quote.approved_at && (!quote.requires_additional_approval || quote.additional_approved_at);

  if (!token) return <main className="login-shell">
    <section className="intro">
      <div className="brand"><span className="brand-icon">G</span> Twiggy Genie</div>
      <h1>Good food.<br />Your rules.</h1>
      <p>A personal food concierge that respects your preferences, finds eligible meals and keeps you in control of every order.</p>
      <div className="intro-features"><Badge>Guardian safety</Badge><Badge>SmartRank</Badge><Badge>Explicit consent</Badge></div>
      <small>Competition prototype · All orders are simulated.</small>
    </section>
    <Card className="login-card">
      <h2>{mode === "login" ? "Welcome back" : "Create your account"}</h2>
      <form className="form" onSubmit={authenticate}>
        <label>Email<input type="email" required value={email} onChange={e => setEmail(e.target.value)} autoComplete="email" /></label>
        <label>Password<input type="password" required minLength={mode === "signup" ? 12 : 1} maxLength={128} value={password} onChange={e => setPassword(e.target.value)} autoComplete={mode === "signup" ? "new-password" : "current-password"} /></label>
        <Button disabled={busy} type="submit">{busy ? "Connecting…" : mode === "login" ? "Sign in" : "Create account"}</Button>
      </form>
      {notice && <p className="notice" role="alert">{notice}</p>}
      <Button className="outline" disabled={busy} onClick={() => { setMode(mode === "login" ? "signup" : "login"); setPassword(""); }}>
        {mode === "login" ? "Create an account" : "Back to sign in"}
      </Button>
    </Card>
  </main>;

  return <div className="shell">
    <header className="topbar">
      <div className="brand"><span className="brand-icon">G</span> Twiggy Genie</div>
      <div className="top-actions"><span className="location">{profile?.city || "Choose city"}</span>
        <Button className="outline" disabled={busy} onClick={() => setProfileOpen(!profileOpen)}>Preferences</Button>
        <Button className="outline mobile-history" disabled={busy} onClick={loadOrders}>Orders</Button>
        <Button className="ghost" disabled={busy} onClick={resetSession}>Sign out</Button></div>
    </header>
    {notice && <div className="global-notice" role="status">{notice}<Button className="ghost small" onClick={() => setNotice("")}>Dismiss</Button></div>}
    <div className="workspace">
      <aside className="sidebar">
        <h3>Your Genie</h3><Button className="outline" disabled={busy} onClick={() => { setMessages([]); setEvents([]); setRestaurants([]); setDishes([]); setMenuFilters({}); setInput(""); }}>New conversation</Button>
        <div className="divider" />
        <h4>Preferences</h4>
        <div className="chips"><Badge>{profile?.diet || "Diet not set"}</Badge>{profile?.allergens.map(a => <Badge key={a}>Exclude {a.replaceAll("_", " ")}</Badge>)}</div>
        <p className="muted">Budget: {money(profile?.default_budget_paise)}</p>
        <h4>Delivery</h4>
        <p className="muted">{addresses.find(a => a.is_default)?.label || "No default address"}</p>
        <Button className="outline" disabled={busy} onClick={() => setProfileOpen(true)}>Manage profile</Button>
        <div className="divider" />
        <Button className="outline" disabled={busy} onClick={loadOrders}>Order history</Button>
        {orders.map(o => <button key={o.id} className="order-link" disabled={busy} onClick={() => track(o.id)}><span>{o.id.slice(0, 8)}</span><Badge>{o.status.replaceAll("_", " ")}</Badge></button>)}
        <a href="/evaluation" target="_blank" rel="noreferrer">Evaluation dashboard</a>
        <p className="footnote">Catalog declarations do not verify ingredient absence or cross-contact.</p>
      </aside>
      <main className="chat">
        {profileOpen && <Card className="settings">
          <div className="section-head"><h2>Preferences & delivery</h2><Button className="ghost small" onClick={() => setProfileOpen(false)}>Close</Button></div>
          <form className="form" onSubmit={saveProfile}>
            <div className="two"><label>City<select value={city} onChange={e => setCity(e.target.value)}>{CITIES.map(c => <option key={c}>{c}</option>)}</select></label>
            <label>Diet<select value={diet} onChange={e => setDiet(e.target.value)}>{["veg", "jain", "eggetarian", "nonveg"].map(d => <option key={d}>{d}</option>)}</select></label></div>
            <label>Default budget (INR)<input value={budget} inputMode="decimal" onChange={e => setBudget(e.target.value)} placeholder="Optional" /></label>
            <fieldset><legend>Exclude declared allergens</legend><div className="chips">{ALLERGENS.map(a => <label className="check" key={a}><input type="checkbox" checked={allergens.includes(a)} onChange={e => setAllergens(old => e.target.checked ? [...old, a] : old.filter(x => x !== a))} />{a}</label>)}</div></fieldset>
            <Button disabled={busy} type="submit">Save preferences</Button>
          </form>
          <form className="form" onSubmit={saveAddress}>
            <label>Default delivery address ({city})<input value={street} required minLength={5} maxLength={1000} onChange={e => setStreet(e.target.value)} placeholder="Street and building" /></label>
            <p className="muted">Without coordinates, delivery uses a city-center estimate.</p>
            <Button className="outline" type="submit" disabled={busy}>Save default address</Button>
          </form>
          {addresses.filter(a => a.is_default).map(a => <p className="muted" key={a.id}>{a.city} · {a.address}</p>)}
        </Card>}
        {messages.length === 0 && <div className="welcome">
          <Badge>AI food concierge</Badge>
          <h1>What sounds good today?</h1>
          <p>Tell Genie what you're craving, your budget, and what you want to avoid.</p>
          <div className="prompt-grid">{PROMPTS.map(prompt => <button className="prompt" disabled={busy} onClick={() => send(prompt)} key={prompt}>{prompt}<span>↗</span></button>)}</div>
        </div>}
        <div className="conversation" aria-live="polite">{messages.map((m, index) => <article className={"message " + m.role} key={index}><span className="message-label">{m.role === "user" ? "You" : "Genie"}</span><p>{m.role === "user" ? m.text : <ChatText text={m.text} />}</p></article>)}</div>
        {status && <div role="status" className="thinking"><span className="pulse" />{status}</div>}
        {events.some(e => e.type === "tool_start") && <details className="trace" open><summary>Tool activity</summary>
          {events.map((event, index) => event.type === "tool_start" ? <p key={index}>↳ {event.name.replaceAll("_", " ")} · requested</p> :
            event.type === "tool_result" ? <p key={index}>{event.result.ok ? "✓" : "!"} {event.name.replaceAll("_", " ")} · {event.result.ok ? "result received" : event.result.error.message}</p> : null)}
        </details>}
        {events.filter((e): e is Extract<ChatEvent, {type:"suggestion"}> => e.type === "suggestion").map((suggest, i) =>
          <Card key={i}><h3>Genie suggests</h3><p>{suggest.quantity} × {suggest.dish.name} · {money(suggest.dish.price_paise * suggest.quantity)}</p>
            <Button disabled={busy || !cart} onClick={() => addDish(suggest.dish, suggest.quantity)}>Add to cart</Button></Card>)}
        {restaurants.length > 0 && <section><h3>Matching restaurants</h3><div className="result-grid">
          {restaurants.map(r => <Card key={r.id}><div className="section-head"><Badge>{r.availability.is_open ? "Open" : "Closed"}</Badge><span>★ {r.rating}</span></div><h3>{r.name}</h3><p className="muted">{r.city} · {r.cuisine}</p><p>From {money(r.min_matching_price_paise)}{r.delivery_estimate ? " · " + r.delivery_estimate.eta_minutes + " min est." : ""}</p>
          {r.ranking?.reasons.slice(0,2).map(reason => <p className="reason" key={reason}>{reason}</p>)}<Button className="outline" disabled={busy} onClick={() => showMenu(r.id)}>View menu</Button></Card>)}
        </div></section>}
        {dishes.length > 0 && <section><h3>Matching meals</h3><p className="muted">Allergens shown are catalog declarations, not verified ingredient absence. Confirm with the restaurant if you have an allergy.</p><div className="result-grid">
          {dishes.map(d => <Card key={d.id}><div className="section-head"><Badge>{d.veg_type}</Badge><span>★ {d.rating}</span></div><h3>{d.name}</h3><p>{money(d.price_paise)} · {d.delivery_estimate?.eta_minutes || d.prep_minutes} min {d.delivery_estimate ? "est." : "prep"}</p>
            <p className="muted">Spice {d.spice_level} · {d.allergen_metadata_status === "unknown" ? "Allergens unknown" : d.allergens.length ? "Declared: " + d.allergens.join(", ") : "No declared allergens"}</p>
            <Button className="outline" disabled={busy || !cart} onClick={() => addDish(d, 1)}>Add one</Button></Card>)}
        </div></section>}
        <form className="composer" onSubmit={e => { e.preventDefault(); void send(); }}>
          <label className="sr-only" htmlFor="chat-input">Message Genie</label>
          <textarea id="chat-input" value={input} onChange={e => setInput(e.target.value)} maxLength={4000} placeholder="Ask Genie for food recommendations…" rows={2} disabled={busy}/>
          <Button disabled={busy || !input.trim()} type="submit">Send ↑</Button>
          <p className="privacy">Chat text and relevant catalog/cart tool results go to Gemini. Never enter passwords or payment details here.</p>
        </form>
      </main>
      <aside className="cart-panel">
        {historyOpen && <Card className="mobile-order-list"><div className="section-head"><h3>Order history</h3><Button className="ghost small" onClick={() => setHistoryOpen(false)}>Close</Button></div>
          {orders.length === 0 && <p className="muted">No orders yet.</p>}
          {orders.map(o => <button key={o.id} className="order-link" disabled={busy} onClick={() => track(o.id)}><span>{o.id.slice(0,8)}</span><Badge>{o.status.replaceAll("_"," ")}</Badge></button>)}</Card>}
        <div className="section-head"><h2>Your cart</h2><Badge>{cart?.total_quantity || 0} items</Badge></div>
        {!cart && <Button className="outline" disabled={busy} onClick={() => token && perform(async () => { await refreshCart(token); })}>Load cart</Button>}
        {cart && !cart.items.length && <div className="cart-empty"><span className="basket">◫</span><h3>Nothing in your cart yet</h3><p>Explore a menu and add a meal you like.</p></div>}
        {cart?.items.map(line => <div className="line" key={line.item_id}><strong>{line.dish_name || line.dish_id}</strong><span>{money(line.line_subtotal_paise)}</span>
          <div className="quantity"><Button className="outline small" disabled={busy} onClick={() => editLine(line.item_id,line.quantity-1)}>−</Button>{line.quantity}<Button className="outline small" disabled={busy || line.quantity >= 99} onClick={() => editLine(line.item_id,line.quantity+1)}>+</Button><Button className="ghost small" disabled={busy} onClick={() => editLine(line.item_id,0)}>Remove</Button></div>
          {line.issues.map(issue => <p className="warning" key={issue.code}>{issue.message}</p>)}</div>)}
        {cart && cart.items.length > 0 && <><div className="section-head subtotal"><span>Merchandise subtotal</span><strong>{money(cart.subtotal_paise)}</strong></div>
          {cart.has_blocked_items && <p className="warning">Resolve blocked items before checkout.</p>}
          <label>Maximum order total (INR)<input value={quoteBudget} onChange={e => setQuoteBudget(e.target.value)} placeholder="Optional hard limit" inputMode="decimal" /></label>
          <Button disabled={busy || cart.has_blocked_items} onClick={preview}>Preview order</Button></>}
        {quote && <Card className="quote"><div className="section-head"><h3>Review your quote</h3><Button className="ghost small" disabled={busy} onClick={() => setQuote(null)}>Close</Button></div>
          {quote.items.map((item,i) => <div className="section-head" key={i}><span>{item.quantity} × {item.dish_name}</span><span>{money(item.line_subtotal_paise)}</span></div>)}
          <div className="section-head"><span>Subtotal</span><span>{money(quote.subtotal_paise)}</span></div>
          <div className="section-head"><span>Delivery</span><span>{money(quote.delivery_fee_paise)}</span></div>
          <div className="section-head total"><strong>Total</strong><strong>{money(quote.total_paise)}</strong></div>
          <p className="muted">{quote.destination.city} · {quote.eta_minutes} min estimated</p>
          <p className="muted">Expires {new Date(quote.expires_at).toLocaleTimeString()}</p>
          {quote.over_default_budget && <p className="warning">Above your profile budget.</p>}
          {!ready ? <form className="form" onSubmit={approve}>
            <label>{quote.approved_at ? "Additional approval password" : "Re-enter password to approve"}<input type="password" value={approvalPassword} onChange={e => setApprovalPassword(e.target.value)} required maxLength={128} autoComplete="current-password" /></label>
            <Button type="submit" disabled={busy}>{quote.approved_at ? "Approve additional stage" : "I approve this exact quote"}</Button>
          </form> : <Button onClick={place} disabled={busy}>Place simulated order</Button>}
        </Card>}
        {selectedOrder && <Card className="tracking"><h3>Order {selectedOrder.id.slice(0,8)}</h3><Badge>{selectedOrder.status.replaceAll("_", " ")}</Badge><p>{money(selectedOrder.total_paise)}</p><ol>{selectedOrder.events.map(event => <li key={event.sequence}>{event.new_status.replaceAll("_", " ")} <small>{new Date(event.occurred_at).toLocaleTimeString()}</small></li>)}</ol>
          <Button className="outline" disabled={busy} onClick={() => track(selectedOrder.id)}>Refresh status</Button>
          {["placed","accepted"].includes(selectedOrder.status) && <Button className="ghost" disabled={busy} onClick={() => track(selectedOrder.id,true)}>Cancel order</Button>}</Card>}
        <p className="footnote">Simulated orders only. No payment or real dispatch.</p>
      </aside>
    </div>
  </div>;
}
