import type {
  BidInfo,
  ClockInfo,
  FrozenRow,
  ItemInfo,
  PackingBoxInfo,
  PackingEventInfo,
  PackingItemInfo,
  PackingPlanInfo,
  PackingSettledTrade,
  PackingWallet,
  TokenInfo,
  TradeInfo,
  WalletInfo,
} from "./types";

const TOKEN_KEY = "auction_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const resp = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : null;
  if (!resp.ok) {
    throw new ApiError(resp.status, data?.detail ?? `请求失败（${resp.status}）`);
  }
  return data as T;
}

// 前端生成幂等键：重复提交/网络重试只产生一次受理
export function newIdemKey(): string {
  if (typeof window.crypto?.randomUUID === "function") {
    return `fe-${crypto.randomUUID().replaceAll("-", "")}`;
  }
  return `fe-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export const api = {
  login: (username: string, password: string) =>
    request<TokenInfo>("POST", "/api/auth/login", { username, password }),
  clock: () => request<ClockInfo>("GET", "/api/clock"),
  advance: (seconds: number) => request<ClockInfo>("POST", "/api/clock/advance", { seconds }),
  pause: (paused: boolean) => request<ClockInfo>("POST", "/api/clock/pause", { paused }),

  items: () => request<ItemInfo[]>("GET", "/api/items"),
  item: (id: number) => request<ItemInfo>("GET", `/api/items/${id}`),
  createItem: (payload: {
    title: string;
    description: string;
    start_price: number;
    increment: number;
    duration_seconds: number;
    idem_key: string;
  }) => request<ItemInfo>("POST", "/api/items", payload),
  updateItem: (id: number, payload: Record<string, unknown>) =>
    request<ItemInfo>("PATCH", `/api/items/${id}`, payload),

  placeBid: (item_id: number, max_price: number, expected_item_version: number | null) =>
    request<BidInfo>("POST", "/api/bids", {
      item_id,
      max_price,
      idem_key: newIdemKey(),
      expected_item_version: expected_item_version,
    }),
  raiseBid: (bid_id: number, new_max_price: number, expected_bid_version: number) =>
    request<BidInfo>("POST", "/api/bids/raise", {
      bid_id,
      new_max_price,
      idem_key: newIdemKey(),
      expected_bid_version,
    }),
  withdrawBid: (bid_id: number, expected_bid_version: number) =>
    request<BidInfo>("POST", "/api/bids/withdraw", {
      bid_id,
      idem_key: newIdemKey(),
      expected_bid_version,
    }),
  myBids: () => request<BidInfo[]>("GET", "/api/bids/mine"),

  wallet: () => request<WalletInfo>("GET", "/api/wallet"),
  frozen: () => request<FrozenRow[]>("GET", "/api/wallet/frozen"),
  myTrades: () => request<TradeInfo[]>("GET", "/api/wallet/trades"),
  allTrades: () => request<TradeInfo[]>("GET", "/api/wallet/all-trades"),

  // ---------------- 打包交付站 ----------------
  packingWallets: () => request<PackingWallet[]>("GET", "/api/packing/wallets"),
  packingSettledTrades: () =>
    request<PackingSettledTrade[]>("GET", "/api/packing/settled-trades"),
  packingItems: (walletId?: number) =>
    request<PackingItemInfo[]>(
      "GET",
      walletId != null ? `/api/packing/items?wallet_id=${walletId}` : "/api/packing/items"
    ),
  packingBoxes: (walletId?: number) =>
    request<PackingBoxInfo[]>(
      "GET",
      walletId != null ? `/api/packing/boxes?wallet_id=${walletId}` : "/api/packing/boxes"
    ),
  packingPlans: (walletId?: number) =>
    request<PackingPlanInfo[]>(
      "GET",
      walletId != null ? `/api/packing/plans?wallet_id=${walletId}` : "/api/packing/plans"
    ),
  packingEvents: (walletId?: number) =>
    request<PackingEventInfo[]>(
      "GET",
      walletId != null ? `/api/packing/events?wallet_id=${walletId}` : "/api/packing/events"
    ),
  packingRegister: (payload: {
    auction_item_id: number;
    item_no: string;
    width: number;
    height: number;
  }) => request<PackingItemInfo>("POST", "/api/packing/items", { ...payload, idem_key: newIdemKey() }),
  packingCorrect: (
    itemId: number,
    width: number,
    height: number,
    expectedVersion: number
  ) =>
    request<PackingItemInfo>("PATCH", `/api/packing/items/${itemId}`, {
      width,
      height,
      expected_version: expectedVersion,
      idem_key: newIdemKey(),
    }),
  packingPlan: (walletId: number, strategy: string) =>
    request<PackingPlanInfo>("POST", "/api/packing/plans", {
      wallet_id: walletId,
      strategy,
    }),
  packingApply: (planId: number) =>
    request<{ plan_id: number; boxes: { box_no: string; index: number }[] }>(
      "POST",
      `/api/packing/plans/${planId}/apply`,
      { idem_key: newIdemKey() }
    ),
  packingScan: (boxNo: string, itemNo: string, x?: number, y?: number) =>
    request<Record<string, unknown>>("POST", "/api/packing/scan", {
      box_no: boxNo,
      item_no: itemNo,
      x: x ?? null,
      y: y ?? null,
      idem_key: newIdemKey(),
    }),
  packingRemove: (boxNo: string, itemNo: string) =>
    request<Record<string, unknown>>("POST", "/api/packing/remove", {
      box_no: boxNo,
      item_no: itemNo,
      idem_key: newIdemKey(),
    }),
  packingSeal: (boxNo: string) =>
    request<Record<string, unknown>>("POST", `/api/packing/boxes/${boxNo}/seal`, {
      idem_key: newIdemKey(),
    }),
  packingUnseal: (boxNo: string) =>
    request<Record<string, unknown>>("POST", `/api/packing/boxes/${boxNo}/unseal`),
  packingShip: (boxNo: string) =>
    request<Record<string, unknown>>("POST", `/api/packing/boxes/${boxNo}/ship`, {
      idem_key: newIdemKey(),
    }),
  packingDemo: () => request<{ wallet_id: number; items: PackingItemInfo[] }>(
    "POST",
    "/api/packing/demo"
  ),
};
