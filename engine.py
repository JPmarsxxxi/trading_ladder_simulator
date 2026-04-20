import math
import random
from dataclasses import dataclass

FILL_RATE = 0.08   # expected fills/second per resting quote at market


@dataclass
class Quote:
    instrument:  str
    strike:      float
    option_type: str
    side:        str          # "bid" | "ask"
    price:       float
    qty:         float
    order_type:  str   = "limit"  # limit | gtc | ioc | fok | market
    multiplier:  float = 1.0      # 1 for Deribit BTC, 100 for equity options


class Engine:
    def __init__(self):
        self.quotes:        dict[tuple[str, str], Quote] = {}
        self.net_qty:       dict[str, float] = {}
        self.avg_cost:      dict[str, float] = {}   # weighted avg fill price
        self.avg_theo:      dict[str, float] = {}   # weighted avg theo at fill
        self.multipliers:   dict[str, float] = {}
        self.turnover:      dict[float, dict] = {}
        self.realized_pnl:  float = 0.0
        self.edge_realized: float = 0.0  # edge captured on closed trades

    # ------------------------------------------------------------------
    # Record fill — core position + P&L accounting
    # ------------------------------------------------------------------

    def _record_fill(self, instrument: str, strike: float, option_type: str,
                     side: str, price: float, qty: float,
                     theo: float, multiplier: float = 1.0) -> dict:

        sign      = 1.0 if side == "bid" else -1.0
        prev_qty  = self.net_qty.get(instrument, 0.0)
        prev_cost = self.avg_cost.get(instrument, price)
        prev_theo = self.avg_theo.get(instrument, theo)

        self.multipliers[instrument] = multiplier

        # ---- realized P&L on closing portion ----
        if prev_qty != 0 and (sign * prev_qty < 0):
            close = min(abs(qty), abs(prev_qty))
            trade_pnl = close * (price - prev_cost) * (-sign) * multiplier
            self.realized_pnl  += trade_pnl
            # edge portion of realized: how far avg_cost was from avg_theo
            edge_portion = close * (prev_theo - prev_cost) * (-sign) * multiplier
            self.edge_realized += edge_portion

        new_qty = prev_qty + sign * qty

        # ---- update avg_cost and avg_theo ----
        if new_qty == 0:
            self.avg_cost.pop(instrument, None)
            self.avg_theo.pop(instrument, None)

        elif sign * prev_qty < 0 and abs(qty) > abs(prev_qty):
            # position flipped — excess opens new position at current price/theo
            self.avg_cost[instrument] = price
            self.avg_theo[instrument] = theo

        elif prev_qty == 0 or (sign * prev_qty > 0):
            # adding to existing position — weighted average
            total = abs(prev_qty) + qty
            self.avg_cost[instrument] = (abs(prev_qty) * prev_cost + qty * price) / total
            self.avg_theo[instrument] = (abs(prev_qty) * prev_theo + qty * theo)  / total

        # when partially closing, avg_cost/theo stay the same (correct)

        self.net_qty[instrument] = new_qty

        # ---- turnover ----
        t = self.turnover.setdefault(strike, {"to": 0.0, "pto": 0.0})
        if option_type == "call":
            t["to"] += qty
        else:
            t["pto"] += qty

        return {
            "instrument":  instrument,
            "strike":      strike,
            "option_type": option_type,
            "side":        side,
            "price":       price,
            "qty":         qty,
        }

    # ------------------------------------------------------------------
    # Immediate fill (IOC / FOK / Market)
    # ------------------------------------------------------------------

    def _fill_immediate(self, q: Quote, mkt: dict) -> list[dict]:
        if q.side == "bid":
            fill_price = mkt["ask"]           # always fill at market ask
            avail_qty  = mkt["ask_qty"]
            if q.order_type != "market" and fill_price > q.price:
                return []                      # ask above limit — no fill
        else:
            fill_price = mkt["bid"]
            avail_qty  = mkt["bid_qty"]
            if q.order_type != "market" and fill_price < q.price:
                return []

        if q.order_type == "fok":
            if avail_qty < q.qty:
                return []
            fill_qty = q.qty
        elif q.order_type == "ioc":
            fill_qty = min(q.qty, avail_qty)
            if fill_qty <= 0:
                return []
        else:  # market
            fill_qty = q.qty

        fill_qty = round(fill_qty, 1)
        theo     = mkt.get("theo", fill_price)
        return [self._record_fill(
            q.instrument, q.strike, q.option_type,
            q.side, fill_price, fill_qty, theo, q.multiplier
        )]

    # ------------------------------------------------------------------
    # Place order
    # ------------------------------------------------------------------

    def place(self, q: Quote, market: dict[str, dict] | None = None) -> list[dict]:
        if q.order_type in ("limit", "gtc"):
            self.quotes[(q.instrument, q.side)] = q
            return []
        if market is None:
            return []
        mkt = market.get(q.instrument)
        if not mkt:
            return []
        return self._fill_immediate(q, mkt)

    # ------------------------------------------------------------------
    # Cancel
    # ------------------------------------------------------------------

    def cancel(self, instrument: str, side: str):
        self.quotes.pop((instrument, side), None)

    def has_quote(self, instrument: str, side: str) -> bool:
        return (instrument, side) in self.quotes

    # ------------------------------------------------------------------
    # Passive fill simulation for resting quotes
    # ------------------------------------------------------------------

    def tick(self, market: dict[str, dict], dt: float = 0.5) -> list[dict]:
        fills     = []
        exhausted = []

        for (instrument, side), q in self.quotes.items():
            mkt = market.get(instrument)
            if not mkt:
                continue

            spread = max(mkt["ask"] - mkt["bid"], 0.01)
            edge   = (q.price - mkt["bid"]) if side == "bid" else (mkt["ask"] - q.price)
            rate   = FILL_RATE * (1 + max(edge, 0) / spread)
            prob   = 1 - math.exp(-rate * dt)

            if random.random() >= prob:
                continue

            fill_qty = round(min(q.qty, max(0.1, q.qty * random.uniform(0.5, 1.0))), 1)
            theo     = mkt.get("theo", q.price)
            fills.append(self._record_fill(
                instrument, q.strike, q.option_type,
                side, q.price, fill_qty, theo, q.multiplier
            ))

            q.qty -= fill_qty
            if q.qty <= 0.05:
                exhausted.append((instrument, side))

        for key in exhausted:
            self.quotes.pop(key, None)

        return fills

    # ------------------------------------------------------------------
    # P&L breakdown
    # ------------------------------------------------------------------

    def pnl_breakdown(self, market: dict[str, dict]) -> dict:
        """
        Edge P&L    : profit from filling at prices better/worse than theo at fill time.
                      Positive = you quoted with edge (sold above theo / bought below theo).
        Inventory P&L: mark-to-market movement of open positions since fill.
                      Driven by delta, gamma, vega, theta.
        Realized    : total locked-in P&L from closed trades.
        Total       : realized + unrealized (edge + inventory).
        """
        edge_unreal      = 0.0
        inventory_unreal = 0.0

        for instrument, qty in self.net_qty.items():
            if qty == 0:
                continue
            mult      = self.multipliers.get(instrument, 1.0)
            theo_now  = market.get(instrument, {}).get("theo", 0)
            avg_cost  = self.avg_cost.get(instrument, theo_now)
            avg_theo  = self.avg_theo.get(instrument, avg_cost)

            # edge = how much better than theo we filled (locked in at fill time)
            edge_unreal      += (avg_theo - avg_cost) * qty * mult

            # inventory = theo has moved since we filled
            inventory_unreal += (theo_now - avg_theo)  * qty * mult

        total_unreal = edge_unreal + inventory_unreal

        return {
            "edge_realized":      round(self.edge_realized,   2),
            "edge_unrealized":    round(edge_unreal,          2),
            "inventory":          round(inventory_unreal,     2),
            "realized":           round(self.realized_pnl,    2),
            "unrealized":         round(total_unreal,         2),
            "total":              round(self.realized_pnl + total_unreal, 2),
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def tpos(self, strike: float) -> float:
        key = f"-{int(strike)}-"
        return sum(qty for inst, qty in self.net_qty.items() if key in inst)

    def get_turnover(self, strike: float) -> dict:
        return self.turnover.get(strike, {"to": 0.0, "pto": 0.0})

    def active_quotes(self) -> dict:
        return {
            f"{k[0]}:{k[1]}": {"price": q.price, "qty": q.qty, "order_type": q.order_type}
            for k, q in self.quotes.items()
        }
