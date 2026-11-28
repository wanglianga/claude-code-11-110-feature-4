// 与后端 schemas 对齐的前端类型；行情视图不含他人限价
export interface TokenInfo {
  access_token: string;
  token_type: string;
  wallet_id: number;
  name: string;
  is_host: boolean;
}

export interface ClockInfo {
  now_virtual: string;
  paused: boolean;
  rate: number;
}

export interface BidView {
  bid_id: number;
  wallet_id: number;
  wallet_name: string;
  accept_seq: number;
  status: string;
  is_mine: boolean;
  max_price: number | null; // 仅本人可见
}

export interface ItemInfo {
  id: number;
  title: string;
  description: string;
  start_price: number;
  increment: number;
  deadline: string;
  status: string;
  version: number;
  leading_price: number | null;
  leader_wallet_id: number | null;
  leader_name: string | null;
  active_bid_count: number;
  winner_wallet_id: number | null;
  winner_name: string | null;
  sale_price: number | null;
  settled_at: string | null;
  bids: BidView[];
}

export interface BidInfo {
  id: number;
  item_id: number;
  wallet_id: number;
  max_price: number;
  accept_seq: number;
  status: string;
  frozen_amount: number;
  version: number;
  filled_price: number | null;
  filled_at: string | null;
}

export interface WalletInfo {
  id: number;
  name: string;
  balance: number;
  frozen_total: number;
  available: number;
  is_host: boolean;
}

export interface FrozenRow {
  item_id: number;
  item_title: string;
  bid_id: number;
  frozen_amount: number;
  accept_seq: number;
  status: string;
}

export interface TradeInfo {
  item_id: number;
  item_title: string;
  bid_id: number;
  wallet_id: number;
  wallet_name: string;
  sale_price: number;
  filled_at: string;
  settlement_attempt_id: number;
}

// ---------------- 打包交付站 ----------------
export interface PackingWallet {
  id: number;
  name: string;
}

export interface PackingSettledTrade {
  item_id: number;
  item_title: string;
  wallet_id: number;
  wallet_name: string;
  sale_price: number;
  filled_at: string;
  registered: boolean;
}

export interface PackingItemInfo {
  id: number;
  item_no: string;
  auction_item_id: number;
  auction_title: string | null;
  sale_price: number | null;
  wallet_id: number;
  wallet_name: string;
  width: number;
  height: number;
  status: string;
  version: number;
  prev_width: number | null;
  prev_height: number | null;
  box_no: string | null;
}

export interface FreeRect {
  x: number;
  y: number;
  w: number;
  h: number;
  area: number;
}

export interface PackingPlacementInfo {
  item_no: string;
  x: number;
  y: number;
  w: number;
  h: number;
  scanned: boolean;
  scanned_at: string | null;
}

export interface PackingBoxInfo {
  id: number;
  box_no: string;
  wallet_id: number;
  wallet_name: string;
  status: string;
  price: number;
  box_width: number;
  box_height: number;
  version: number;
  manifest_hash: string | null;
  sealed_at: string | null;
  shipped_at: string | null;
  placements: PackingPlacementInfo[];
  free: FreeRect[];
  scanned_count: number;
  total_count: number;
}

export interface PlanPlacement {
  key: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface PlanBox {
  index: number;
  placements: PlanPlacement[];
  free: FreeRect[];
}

export interface PackingPlanInfo {
  id: number;
  wallet_id: number;
  wallet_name: string;
  strategy: string;
  box_count: number;
  cost: number;
  candidates: number;
  feasible: boolean;
  reason: string | null;
  status: string;
  order: string[];
  boxes: PlanBox[];
  created_at: string;
}

export interface PackingEventInfo {
  id: number;
  kind: string;
  wallet_id: number;
  box_id: number | null;
  packing_item_id: number | null;
  detail: string;
  created_at: string;
}
