import asyncio
import json
import logging
import os
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Literal, Optional, Tuple

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from motor.motor_asyncio import AsyncIOMotorClient
from passlib.context import CryptContext
from pydantic import BaseModel, Field

import websockets

load_dotenv()

logger = logging.getLogger("trader2026")
logging.basicConfig(level=logging.INFO)

MONGO_URL = os.environ.get("MONGO_URL")
if not MONGO_URL:
    logger.warning("MONGO_URL not set; MongoDB features may not work.")

DERIV_APP_ID = os.environ.get("DERIV_APP_ID", "")
DERIV_API_TOKEN = os.environ.get("DERIV_API_TOKEN", "")

JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_EXPIRE_MINUTES = int(os.environ.get("JWT_EXPIRE_MINUTES", "720"))
if not JWT_SECRET:
    logger.warning("JWT_SECRET not set; auth tokens will not be stable across restarts.")

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
http_bearer = HTTPBearer(auto_error=False)

# -------------------------
# Models
# -------------------------

DurationUnit = Literal["t", "s", "m"]
Direction = Literal["CALL", "PUT"]
StakeMode = Literal["percent_balance", "fixed"]
ExtremeKind = Literal["oversold", "overbought", "none"]


class DerivCredentials(BaseModel):
    id: str = Field(default_factory=lambda: "creds_default")
    app_id: str = ""
    api_token: str = ""
    account_type: Literal["demo", "real"] = "demo"


class StrategySettings(BaseModel):
    id: str = Field(default_factory=lambda: "settings_default")

    # Market
    symbol: str = "R_75"

    # Stake
    stake_mode: StakeMode = "percent_balance"
    stake_percent: float = 1.0  # % of balance
    stake_fixed_amount: float = 1.0  # fixed stake in account currency

    # Contract duration
    duration: int = 5
    duration_unit: DurationUnit = "t"

    # Williams %R
    wr_period_ticks: int = 50
    oversold_level: float = -80.0
    overbought_level: float = -20.0
    neutral_level: float = -50.0

    # Trend / filters
    trend_window_ticks: int = 60

    # Probabilistic / adaptive filters
    # Default requested by user: 75%
    prob_threshold: float = 0.75  # 0..1
    min_trades_for_prob: int = 5

    # Dwell filter: trade only after current dwell >= avg_dwell * multiplier
    min_dwell_multiplier: float = 0.8

    # Risk control
    cooldown_seconds: int = 60


class BotStatus(BaseModel):
    running: bool
    connected: bool
    symbol: str
    last_price: Optional[float] = None
    last_tick_epoch: Optional[int] = None

    wr: Optional[float] = None
    trend: Optional[Literal["down", "up", "flat"]] = None

    in_extreme: Optional[Literal["oversold", "overbought", "none"]] = "none"
    extreme_seconds: float = 0.0
    avg_extreme_seconds: float = 0.0

    reversal_probability: Optional[float] = None
    last_signal: Optional[str] = None

    active_contract_id: Optional[int] = None
    active_contract_status: Optional[str] = None

    last_error: Optional[str] = None


class StartBotRequest(BaseModel):
    symbol: Optional[str] = None


class TradeRecord(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    created_at_ms: int = Field(default_factory=lambda: int(time.time() * 1000))

    symbol: str
    direction: Direction
    stake: float
    duration: int
    duration_unit: DurationUnit

    proposal_id: Optional[str] = None
    contract_id: Optional[int] = None

    status: str = "opened"  # opened|settled|error
    profit: Optional[float] = None
    buy_price: Optional[float] = None
    payout: Optional[float] = None

    raw: Dict[str, Any] = Field(default_factory=dict)


class BotState(BaseModel):
    id: str = Field(default_factory=lambda: "bot_state_default")
    updated_at_ms: int = Field(default_factory=lambda: int(time.time() * 1000))

    should_run: bool = False
    settings_snapshot: StrategySettings = Field(default_factory=StrategySettings)

    prices: List[float] = Field(default_factory=list)
    tick_times: List[int] = Field(default_factory=list)

    # Backward compatible fields (old versions)
    extreme_durations: List[float] = Field(default_factory=list)
    stats_successes: int = 0
    stats_total: int = 0

    # New: per-symbol + per-extreme stats
    # {"R_75": {"oversold": {"durations": [...], "successes": 1, "total": 3}, "overbought": {...}}}
    stats_by_symbol: Dict[str, Any] = Field(default_factory=dict)

    last_trade_at: float = 0.0
    active_contract_id: Optional[int] = None
    active_trade_id: Optional[str] = None


# -------------------------
# Auth models
# -------------------------


class RegisterRequest(BaseModel):
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserPublic(BaseModel):
    id: str
    email: str
    created_at_ms: int


# -------------------------
# Utilities
# -------------------------


def _safe_float(x: Any) -> Optional[float]:
    try:
        return float(x)
    except Exception:
        return None


def williams_r(prices: List[float]) -> Optional[float]:
    # Williams %R = -100 * (HH - Close) / (HH - LL)
    if not prices:
        return None
    hh = max(prices)
    ll = min(prices)
    close = prices[-1]
    if hh == ll:
        return 0.0
    return -100.0 * (hh - close) / (hh - ll)


def trend_direction(prices: List[float], flat_threshold: float = 0.0005) -> Optional[str]:
    if len(prices) < 2:
        return None
    first = prices[0]
    last = prices[-1]
    if first == 0:
        return None
    change = (last - first) / first
    if abs(change) < flat_threshold:
        return "flat"
    return "up" if change > 0 else "down"


# -------------------------
# Auth helpers
# -------------------------


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _hash_password(password: str) -> str:
    return pwd_context.hash(password)


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        return pwd_context.verify(password, password_hash)
    except Exception:
        return False


def _create_access_token(*, sub: str, email: str) -> str:
    if not JWT_SECRET:
        raise RuntimeError("JWT_SECRET is missing")
    now = int(time.time())
    exp = now + int(JWT_EXPIRE_MINUTES) * 60
    payload = {"sub": sub, "email": email, "iat": now, "exp": exp}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


async def _get_user_by_email(db, email: str) -> Optional[Dict[str, Any]]:
    if db is None:
        return None
    return await db.users.find_one({"email": _normalize_email(email)})


async def _get_user_by_id(db, user_id: str) -> Optional[Dict[str, Any]]:
    if db is None:
        return None
    return await db.users.find_one({"_id": user_id})


async def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(http_bearer),
) -> Dict[str, Any]:
    if creds is None or not creds.credentials:
        raise HTTPException(401, "Missing bearer token")
    token = creds.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(401, "Invalid token")
    except JWTError:
        raise HTTPException(401, "Invalid token")

    user = await _get_user_by_id(mongo_db, str(user_id))
    if not user:
        raise HTTPException(401, "User not found")

    # remove sensitive fields
    user.pop("password_hash", None)
    user.pop("_id", None)
    return user


# -------------------------
# Deriv WS Client
# -------------------------


class DerivWS:
    def __init__(self, app_id: str, token: str):
        self.app_id = app_id
        self.token = token
        self.ws: Optional[websockets.WebSocketClientProtocol] = None

    @property
    def url(self) -> str:
        return f"wss://ws.derivws.com/websockets/v3?app_id={self.app_id}"

    async def connect(self) -> None:
        if not self.app_id:
            raise RuntimeError("Missing DERIV_APP_ID")
        self.ws = await websockets.connect(self.url, ping_interval=20, ping_timeout=20)

    async def close(self) -> None:
        if self.ws:
            await self.ws.close()
        self.ws = None

    async def send(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.ws:
            raise RuntimeError("WebSocket not connected")
        await self.ws.send(json.dumps(payload))
        msg = await self.ws.recv()
        return json.loads(msg)

    async def recv(self) -> Dict[str, Any]:
        if not self.ws:
            raise RuntimeError("WebSocket not connected")
        msg = await self.ws.recv()
        return json.loads(msg)

    async def authorize(self) -> Dict[str, Any]:
        if not self.token:
            raise RuntimeError("Missing DERIV_API_TOKEN")
        resp = await self.send({"authorize": self.token})
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message", "authorize failed"))
        return resp

    async def get_balance(self) -> Tuple[float, str]:
        resp = await self.send({"balance": 1, "subscribe": 0})
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message", "balance failed"))
        bal = _safe_float(resp.get("balance", {}).get("balance"))
        cur = resp.get("balance", {}).get("currency")
        if bal is None or not cur:
            raise RuntimeError("Could not parse balance")
        return bal, cur

    async def subscribe_ticks(self, symbol: str) -> None:
        resp = await self.send({"ticks": symbol, "subscribe": 1})
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message", "tick subscribe failed"))

    async def proposal(
        self,
        *,
        symbol: str,
        amount: float,
        basis: str,
        contract_type: Direction,
        currency: str,
        duration: int,
        duration_unit: DurationUnit,
    ) -> Dict[str, Any]:
        payload = {
            "proposal": 1,
            "amount": round(float(amount), 2),
            "basis": basis,
            "contract_type": contract_type,
            "currency": currency,
            "duration": int(duration),
            "duration_unit": duration_unit,
            "symbol": symbol,
        }
        resp = await self.send(payload)
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message", "proposal failed"))
        return resp

    async def buy(self, *, proposal_id: str, price: float) -> Dict[str, Any]:
        resp = await self.send({"buy": proposal_id, "price": round(float(price), 2)})
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message", "buy failed"))
        return resp

    async def subscribe_open_contract(self, contract_id: int) -> None:
        resp = await self.send({"proposal_open_contract": 1, "contract_id": contract_id, "subscribe": 1})
        if resp.get("error"):
            raise RuntimeError(resp["error"].get("message", "subscribe contract failed"))


@dataclass
class ExtremeStats:
    durations: Deque[float] = field(default_factory=lambda: deque(maxlen=50))

    # trade outcomes observed while in this extreme kind
    successes: int = 0
    total: int = 0

    def avg(self) -> float:
        if not self.durations:
            return 0.0
        return sum(self.durations) / len(self.durations)

    def probability(self, min_trades: int = 5) -> Optional[float]:
        if self.total < int(min_trades):
            return None
        return self.successes / self.total


@dataclass
class SymbolExtremeStats:
    oversold: ExtremeStats = field(default_factory=ExtremeStats)
    overbought: ExtremeStats = field(default_factory=ExtremeStats)

    def for_kind(self, kind: ExtremeKind) -> ExtremeStats:
        if kind == "oversold":
            return self.oversold
        if kind == "overbought":
            return self.overbought
        # fallback (shouldn't be used for trading)
        return self.oversold


class BotRunner:
    def __init__(self, db):
        self.db = db
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()

        self._status = BotStatus(
            running=False,
            connected=False,
            symbol="",
            in_extreme="none",
            extreme_seconds=0.0,
            avg_extreme_seconds=0.0,
        )

        self._last_trade_at = 0.0

        # stats are tracked per symbol + per extreme kind (oversold/overbought)
        self._stats_by_symbol: Dict[str, SymbolExtremeStats] = {}

        self._extreme_started_at: Optional[float] = None
        self._extreme_kind: ExtremeKind = "none"

        self._prices: Deque[float] = deque(maxlen=500)
        self._tick_times: Deque[int] = deque(maxlen=500)

        self._active_trade_id: Optional[str] = None
        self._active_trade_extreme_kind: ExtremeKind = "none"
        self._save_state_every_s = 10.0
        self._last_state_save_at = 0.0

        # reconnect handling
        self._reconnect_backoff_s = 2.0
        self._reconnect_backoff_max_s = 30.0

    def _get_symbol_stats(self, symbol: str) -> SymbolExtremeStats:
        if symbol not in self._stats_by_symbol:
            self._stats_by_symbol[symbol] = SymbolExtremeStats()
        return self._stats_by_symbol[symbol]

    def status(self) -> BotStatus:
        st = self._status.model_copy(deep=True)

        symbol = st.symbol or ""
        in_extreme = st.in_extreme or "none"

        avg = 0.0
        prob = None
        if symbol and in_extreme in ("oversold", "overbought"):
            stats = self._get_symbol_stats(symbol).for_kind(in_extreme)  # type: ignore[arg-type]
            avg = stats.avg()
            prob = stats.probability()

        st.avg_extreme_seconds = avg
        st.reversal_probability = prob
        return st

    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def hydrate_from_state(self) -> Optional[BotState]:
        if self.db is None:
            return None
        doc = await self.db.bot_state.find_one({"_id": "bot_state_default"})
        if not doc:
            return None
        doc.pop("_id", None)
        state = BotState(**doc)

        # hydrate buffers (best-effort)
        self._prices.clear()
        for p in state.prices:
            if isinstance(p, (int, float)):
                self._prices.append(float(p))

        self._tick_times.clear()
        for t in state.tick_times:
            if isinstance(t, (int, float)):
                self._tick_times.append(int(t))

        # hydrate stats (new format)
        self._stats_by_symbol = {}
        if isinstance(state.stats_by_symbol, dict) and state.stats_by_symbol:
            for sym, payload in state.stats_by_symbol.items():
                if not isinstance(sym, str) or not isinstance(payload, dict):
                    continue
                se = SymbolExtremeStats()
                for kind in ("oversold", "overbought"):
                    kpl = payload.get(kind, {}) if isinstance(payload.get(kind), dict) else {}
                    st = se.oversold if kind == "oversold" else se.overbought
                    durs = kpl.get("durations")
                    if isinstance(durs, list):
                        for d in durs:
                            if isinstance(d, (int, float)):
                                st.durations.append(float(d))
                    if isinstance(kpl.get("successes"), (int, float)):
                        st.successes = int(kpl.get("successes"))
                    if isinstance(kpl.get("total"), (int, float)):
                        st.total = int(kpl.get("total"))
                self._stats_by_symbol[sym] = se

        # backward compatibility: if no stats_by_symbol, read legacy fields into current symbol
        if not self._stats_by_symbol:
            # legacy global stats apply to whatever symbol we resume with later
            legacy = SymbolExtremeStats()
            for d in state.extreme_durations:
                if isinstance(d, (int, float)):
                    legacy.oversold.durations.append(float(d))
            legacy.oversold.successes = int(state.stats_successes)
            legacy.oversold.total = int(state.stats_total)
            # store under current settings symbol snapshot
            sym = (state.settings_snapshot.symbol or "R_75") if state.settings_snapshot else "R_75"
            self._stats_by_symbol[sym] = legacy

        self._last_trade_at = float(state.last_trade_at)
        self._active_trade_id = state.active_trade_id
        self._status.active_contract_id = state.active_contract_id

        return state

    async def _save_bot_state(self, *, should_run: bool, settings_snapshot: StrategySettings) -> None:
        if self.db is None:
            return

        # serialize stats_by_symbol
        stats_by_symbol: Dict[str, Any] = {}
        for sym, se in self._stats_by_symbol.items():
            stats_by_symbol[sym] = {
                "oversold": {
                    "durations": list(se.oversold.durations),
                    "successes": int(se.oversold.successes),
                    "total": int(se.oversold.total),
                },
                "overbought": {
                    "durations": list(se.overbought.durations),
                    "successes": int(se.overbought.successes),
                    "total": int(se.overbought.total),
                },
            }

        state = BotState(
            should_run=bool(should_run),
            settings_snapshot=settings_snapshot,
            prices=list(self._prices),
            tick_times=list(self._tick_times),
            # keep legacy fields populated (best-effort) for older UI; map to current symbol oversold
            extreme_durations=list(self._get_symbol_stats(settings_snapshot.symbol).oversold.durations),
            stats_successes=int(self._get_symbol_stats(settings_snapshot.symbol).oversold.successes),
            stats_total=int(self._get_symbol_stats(settings_snapshot.symbol).oversold.total),
            stats_by_symbol=stats_by_symbol,
            last_trade_at=float(self._last_trade_at),
            active_contract_id=self._status.active_contract_id,
            active_trade_id=self._active_trade_id,
        )
        doc = state.model_dump()
        doc["_id"] = state.id
        await self.db.bot_state.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True)

    async def start(self, settings: StrategySettings, creds: DerivCredentials, *, resume: bool = True) -> None:
        if self.running():
            return

        # resume buffers/stats if available
        if resume:
            try:
                await self.hydrate_from_state()
            except Exception:
                logger.exception("Failed to hydrate state; starting fresh")

        self._stop_event = asyncio.Event()
        await self._save_bot_state(should_run=True, settings_snapshot=settings)
        self._task = asyncio.create_task(self._run(settings, creds))

    async def stop(self) -> None:
        if not self.running():
            # still persist stop intent
            settings = await get_settings()
            await self._save_bot_state(should_run=False, settings_snapshot=settings)
            return

        self._stop_event.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except asyncio.TimeoutError:
                self._task.cancel()
        self._task = None

        settings = await get_settings()
        await self._save_bot_state(should_run=False, settings_snapshot=settings)

    async def _save_trade(self, trade: TradeRecord) -> None:
        if self.db is None:
            return
        doc = trade.model_dump()
        doc["_id"] = doc["id"]
        await self.db.trades.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True)

    async def _update_trade(self, trade_id: str, patch: Dict[str, Any]) -> None:
        if self.db is None:
            return
        if not trade_id:
            return
        await self.db.trades.update_one({"_id": trade_id}, {"$set": patch})

    def _update_extreme_state(self, now: float, wr: float, settings: StrategySettings) -> None:
        kind: ExtremeKind
        if wr <= settings.oversold_level:
            kind = "oversold"
        elif wr >= settings.overbought_level:
            kind = "overbought"
        else:
            kind = "none"

        if kind != self._extreme_kind:
            # closing previous extreme episode: record duration to previous kind stats
            if self._extreme_kind in ("oversold", "overbought") and self._extreme_started_at is not None:
                dur = max(0.0, now - self._extreme_started_at)
                symbol = settings.symbol
                self._get_symbol_stats(symbol).for_kind(self._extreme_kind).durations.append(dur)

            # starting new
            self._extreme_kind = kind
            self._extreme_started_at = now if kind != "none" else None

        if self._extreme_kind != "none" and self._extreme_started_at is not None:
            self._status.in_extreme = self._extreme_kind
            self._status.extreme_seconds = now - self._extreme_started_at
        else:
            self._status.in_extreme = "none"
            self._status.extreme_seconds = 0.0

    def _can_trade(self, now: float, settings: StrategySettings) -> bool:
        if now - self._last_trade_at < float(settings.cooldown_seconds):
            return False
        if self._status.active_contract_id is not None:
            return False
        return True

    def _compute_signal(self, settings: StrategySettings) -> Optional[Tuple[Direction, str]]:
        # Selective signal (high-assertiveness):
        # 1) Trend aligned
        # 2) In extreme + dwell vs learned average
        # 3) WR starting to revert
        # 4) Historical win-rate (probabilistic filter) >= threshold
        if self._status.wr is None or self._status.trend is None:
            return None

        symbol = settings.symbol
        in_extreme: ExtremeKind = self._status.in_extreme or "none"  # type: ignore[assignment]
        if in_extreme not in ("oversold", "overbought"):
            return None

        stats = self._get_symbol_stats(symbol).for_kind(in_extreme)
        avg_dwell = stats.avg()
        min_dwell = avg_dwell * float(settings.min_dwell_multiplier) if avg_dwell > 0 else 20.0

        # Probabilistic filter
        prob = stats.probability(min_trades=settings.min_trades_for_prob)
        if prob is not None and prob < float(settings.prob_threshold):
            return None

        # Oversold -> look for CALL
        if in_extreme == "oversold" and self._status.trend == "down":
            if self._status.extreme_seconds >= min_dwell:
                if len(self._prices) >= settings.wr_period_ticks + 3:
                    w1 = williams_r(list(self._prices)[-settings.wr_period_ticks - 2 : -2])
                    w2 = williams_r(list(self._prices)[-settings.wr_period_ticks :])
                    if w1 is not None and w2 is not None and (w2 > w1) and (w2 > settings.oversold_level):
                        ptxt = "—" if prob is None else f"{prob*100:.0f}%"
                        return "CALL", f"Oversold + downtrend + dwell + WR rising (prob {ptxt})"

        # Overbought -> look for PUT
        if in_extreme == "overbought" and self._status.trend == "up":
            if self._status.extreme_seconds >= min_dwell:
                if len(self._prices) >= settings.wr_period_ticks + 3:
                    w1 = williams_r(list(self._prices)[-settings.wr_period_ticks - 2 : -2])
                    w2 = williams_r(list(self._prices)[-settings.wr_period_ticks :])
                    if w1 is not None and w2 is not None and (w2 < w1) and (w2 < settings.overbought_level):
                        ptxt = "—" if prob is None else f"{prob*100:.0f}%"
                        return "PUT", f"Overbought + uptrend + dwell + WR falling (prob {ptxt})"

        return None

    async def _run(self, settings: StrategySettings, creds: DerivCredentials) -> None:
        self._status.running = True
        self._status.connected = False
        self._status.symbol = settings.symbol
        self._status.last_error = None

        backoff = self._reconnect_backoff_s

        while not self._stop_event.is_set():
            ws = DerivWS(creds.app_id, creds.api_token)
            try:
                await ws.connect()
                # authorize can intermittently fail; retry a few times before reconnect cycle
                authed = False
                auth_err: Optional[str] = None
                for _ in range(3):
                    try:
                        await ws.authorize()
                        authed = True
                        break
                    except Exception as e:
                        auth_err = str(e)
                        await asyncio.sleep(0.8)
                if not authed:
                    raise RuntimeError(auth_err or "authorize failed")

                self._status.connected = True
                backoff = self._reconnect_backoff_s

                await ws.subscribe_ticks(settings.symbol)

                # if resuming and we had an active contract, subscribe to it again
                if self._status.active_contract_id is not None:
                    try:
                        await ws.subscribe_open_contract(int(self._status.active_contract_id))
                    except Exception:
                        logger.exception("Failed to re-subscribe open contract")

                while not self._stop_event.is_set():
                    msg = await ws.recv()

                    if msg.get("msg_type") == "tick":
                        tick = msg.get("tick", {})
                        quote = _safe_float(tick.get("quote"))
                        epoch = tick.get("epoch")
                        if quote is None or epoch is None:
                            continue

                        self._prices.append(float(quote))
                        self._tick_times.append(int(epoch))

                        self._status.last_price = float(quote)
                        self._status.last_tick_epoch = int(epoch)

                        # compute indicators
                        if len(self._prices) >= settings.wr_period_ticks:
                            wr = williams_r(list(self._prices)[-settings.wr_period_ticks :])
                            self._status.wr = wr
                            if wr is not None:
                                self._update_extreme_state(time.time(), wr, settings)

                        if len(self._prices) >= settings.trend_window_ticks:
                            tr = trend_direction(list(self._prices)[-settings.trend_window_ticks :])
                            self._status.trend = tr

                        # compute signal
                        if self._can_trade(time.time(), settings):
                            sig = self._compute_signal(settings)
                            if sig:
                                direction, reason = sig
                                self._status.last_signal = reason
                                await self._execute_trade(ws, settings, direction)

                        # periodic state persistence
                        now = time.time()
                        if now - self._last_state_save_at >= self._save_state_every_s:
                            self._last_state_save_at = now
                            await self._save_bot_state(should_run=True, settings_snapshot=settings)

                    # handle contract updates
                    if msg.get("msg_type") == "proposal_open_contract":
                        poc = msg.get("proposal_open_contract", {})
                        contract_id = poc.get("contract_id")
                        if contract_id and self._status.active_contract_id == contract_id:
                            status = poc.get("status")
                            self._status.active_contract_status = str(status) if status else None
                            if poc.get("is_sold") or poc.get("is_expired"):
                                profit = _safe_float(poc.get("profit"))
                                self._status.active_contract_id = None
                                self._status.active_contract_status = None

                                # update stats based on outcome (probabilistic learning)
                                self._get_symbol_stats(settings.symbol).for_kind(self._active_trade_extreme_kind).total += 1
                                if profit is not None and profit > 0:
                                    self._get_symbol_stats(settings.symbol).for_kind(self._active_trade_extreme_kind).successes += 1

                                # persist
                                await self._update_trade(
                                    self._active_trade_id or "",
                                    {
                                        "status": "settled",
                                        "profit": profit,
                                        "buy_price": _safe_float(poc.get("buy_price")),
                                        "payout": _safe_float(poc.get("payout")),
                                        "raw": poc,
                                    },
                                )

                                await self._save_bot_state(should_run=True, settings_snapshot=settings)

            except Exception as e:
                # keep should_run=True so it can auto-resume and also reconnect automatically
                logger.exception("Bot error (will reconnect if should_run)")
                self._status.last_error = str(e)
                self._status.connected = False
                # make sure we don't show stale contract after reconnect
                self._status.active_contract_id = self._status.active_contract_id
                try:
                    await self._save_bot_state(should_run=True, settings_snapshot=settings)
                except Exception:
                    pass

                # backoff before reconnect
                if not self._stop_event.is_set():
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 1.8, self._reconnect_backoff_max_s)

            finally:
                try:
                    await ws.close()
                except Exception:
                    pass
                self._status.connected = False

        self._status.running = False

    async def _execute_trade(self, ws: DerivWS, settings: StrategySettings, direction: Direction) -> None:
        try:
            bal, currency = await ws.get_balance()

            if settings.stake_mode == "fixed":
                stake = float(settings.stake_fixed_amount)
            else:
                stake = bal * (float(settings.stake_percent) / 100.0)

            # Deriv often has a minimum stake; keep a small floor to avoid rejection
            stake = max(0.35, float(stake))

            trade = TradeRecord(
                symbol=settings.symbol,
                direction=direction,
                stake=stake,
                duration=settings.duration,
                duration_unit=settings.duration_unit,
                status="opened",
            )
            self._active_trade_id = trade.id
            # remember which extreme kind triggered this trade for probabilistic learning
            self._active_trade_extreme_kind = self._status.in_extreme or "none"  # type: ignore[assignment]
            await self._save_trade(trade)

            prop = await ws.proposal(
                symbol=settings.symbol,
                amount=stake,
                basis="stake",
                contract_type=direction,
                currency=currency,
                duration=settings.duration,
                duration_unit=settings.duration_unit,
            )
            proposal = prop.get("proposal", {})
            proposal_id = proposal.get("id")
            if not proposal_id:
                raise RuntimeError("Missing proposal id")

            await self._update_trade(trade.id, {"proposal_id": proposal_id, "raw": prop})

            buy = await ws.buy(proposal_id=proposal_id, price=stake)
            buy_info = buy.get("buy", {})
            contract_id = buy_info.get("contract_id")
            if not contract_id:
                raise RuntimeError("Missing contract id")

            self._status.active_contract_id = int(contract_id)
            self._status.active_contract_status = "open"
            self._last_trade_at = time.time()

            await self._update_trade(trade.id, {"contract_id": int(contract_id), "raw": buy})
            await self._save_bot_state(should_run=True, settings_snapshot=settings)

            await ws.subscribe_open_contract(int(contract_id))

        except Exception as e:
            self._status.last_error = str(e)
            if self._active_trade_id:
                await self._update_trade(self._active_trade_id, {"status": "error", "raw": {"error": str(e)}})
            logger.exception("Trade execution failed")


# -------------------------
# App + DB
# -------------------------

fastapi_app = FastAPI(title="Trader2026")

fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

mongo_client: Optional[AsyncIOMotorClient] = None
mongo_db = None

bot_runner: Optional[BotRunner] = None


@fastapi_app.on_event("startup")
async def _startup() -> None:
    global mongo_client, mongo_db, bot_runner
    if MONGO_URL:
        mongo_client = AsyncIOMotorClient(MONGO_URL)
        mongo_db = mongo_client.get_default_database()
        if mongo_db is None:
            mongo_db = mongo_client["trader2026"]

        await mongo_db.settings.create_index("_id")
        await mongo_db.credentials.create_index("_id")
        await mongo_db.trades.create_index("created_at_ms")
        await mongo_db.users.create_index("email", unique=True)
        await mongo_db.bot_state.create_index("_id")

    bot_runner = BotRunner(mongo_db)

    # seed defaults
    await upsert_settings(StrategySettings())
    await upsert_credentials(DerivCredentials(app_id=DERIV_APP_ID, api_token=DERIV_API_TOKEN, account_type="demo"))

    # auto-resume if it was running
    if mongo_db is not None:
        doc = await mongo_db.bot_state.find_one({"_id": "bot_state_default"})
        if doc and doc.get("should_run"):
            try:
                st = doc.get("settings_snapshot") or {}
                settings = StrategySettings(**{k: v for k, v in st.items() if k != "id"})
                settings.id = "settings_default"
                creds = await get_credentials()
                await bot_runner.start(settings, creds, resume=True)
                logger.info("Auto-resume: bot started")
            except Exception:
                logger.exception("Auto-resume failed")


@fastapi_app.on_event("shutdown")
async def _shutdown() -> None:
    global mongo_client, bot_runner
    if bot_runner:
        await bot_runner.stop()
    if mongo_client:
        mongo_client.close()


async def upsert_settings(settings: StrategySettings) -> None:
    if mongo_db is None:
        return
    doc = settings.model_dump()
    doc["_id"] = doc["id"]
    await mongo_db.settings.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True)


async def get_settings() -> StrategySettings:
    if mongo_db is None:
        return StrategySettings()
    doc = await mongo_db.settings.find_one({"_id": "settings_default"})
    if not doc:
        return StrategySettings()
    doc.pop("_id", None)
    return StrategySettings(**doc)


async def upsert_credentials(creds: DerivCredentials) -> None:
    if mongo_db is None:
        return
    doc = creds.model_dump()
    doc["_id"] = doc["id"]
    await mongo_db.credentials.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True)


async def get_credentials() -> DerivCredentials:
    if mongo_db is None:
        return DerivCredentials(app_id=DERIV_APP_ID, api_token=DERIV_API_TOKEN, account_type="demo")
    doc = await mongo_db.credentials.find_one({"_id": "creds_default"})
    if not doc:
        return DerivCredentials(app_id=DERIV_APP_ID, api_token=DERIV_API_TOKEN, account_type="demo")
    doc.pop("_id", None)
    return DerivCredentials(**doc)


async def get_bot_state() -> BotState:
    if mongo_db is None:
        return BotState()
    doc = await mongo_db.bot_state.find_one({"_id": "bot_state_default"})
    if not doc:
        return BotState()
    doc.pop("_id", None)
    return BotState(**doc)


# -------------------------
# API Routes (ALL prefixed with /api)
# -------------------------


@fastapi_app.get("/api/health")
async def health() -> Dict[str, Any]:
    return {"ok": True, "time": int(time.time())}


@fastapi_app.get("/api/markets")
async def markets() -> Dict[str, Any]:
    items = [
        {"symbol": "R_10", "name": "Volatility 10 Index"},
        {"symbol": "R_25", "name": "Volatility 25 Index"},
        {"symbol": "R_50", "name": "Volatility 50 Index"},
        {"symbol": "R_75", "name": "Volatility 75 Index"},
        {"symbol": "R_100", "name": "Volatility 100 Index"},
    ]
    return {"items": items}


# --- Auth ---


@fastapi_app.post("/api/auth/register", response_model=UserPublic)
async def auth_register(req: RegisterRequest) -> UserPublic:
    if mongo_db is None:
        raise HTTPException(500, "MongoDB not available")

    email = _normalize_email(req.email)
    if not email or "@" not in email:
        raise HTTPException(400, "Invalid email")
    if not req.password or len(req.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")

    existing = await _get_user_by_email(mongo_db, email)
    if existing:
        raise HTTPException(409, "Email already registered")

    user_id = uuid.uuid4().hex
    doc = {
        "_id": user_id,
        "id": user_id,
        "email": email,
        "password_hash": _hash_password(req.password),
        "created_at_ms": int(time.time() * 1000),
    }
    await mongo_db.users.insert_one(doc)
    return UserPublic(id=user_id, email=email, created_at_ms=doc["created_at_ms"])


@fastapi_app.post("/api/auth/login", response_model=TokenResponse)
async def auth_login(req: LoginRequest) -> TokenResponse:
    if mongo_db is None:
        raise HTTPException(500, "MongoDB not available")

    email = _normalize_email(req.email)
    user = await _get_user_by_email(mongo_db, email)
    if not user:
        raise HTTPException(401, "Invalid credentials")

    if not _verify_password(req.password, user.get("password_hash", "")):
        raise HTTPException(401, "Invalid credentials")

    token = _create_access_token(sub=user.get("_id"), email=user.get("email"))
    return TokenResponse(access_token=token)


@fastapi_app.get("/api/auth/me", response_model=UserPublic)
async def auth_me(user: Dict[str, Any] = Depends(get_current_user)) -> UserPublic:
    return UserPublic(id=user.get("id"), email=user.get("email"), created_at_ms=user.get("created_at_ms"))


# --- Protected: settings/credentials/bot/trades ---


@fastapi_app.get("/api/settings", response_model=StrategySettings)
async def api_get_settings(_: Dict[str, Any] = Depends(get_current_user)) -> StrategySettings:
    return await get_settings()


@fastapi_app.put("/api/settings", response_model=StrategySettings)
async def api_put_settings(settings: StrategySettings, _: Dict[str, Any] = Depends(get_current_user)) -> StrategySettings:
    # stake validation
    if settings.stake_mode not in ("percent_balance", "fixed"):
        raise HTTPException(400, "stake_mode must be percent_balance or fixed")

    if settings.stake_mode == "percent_balance":
        if settings.stake_percent <= 0 or settings.stake_percent > 50:
            raise HTTPException(400, "stake_percent must be between 0 and 50")
    else:
        if settings.stake_fixed_amount <= 0:
            raise HTTPException(400, "stake_fixed_amount must be > 0")

    # duration validation
    if settings.duration <= 0:
        raise HTTPException(400, "duration must be > 0")

    # indicator validation
    if settings.wr_period_ticks < 5 or settings.wr_period_ticks > 500:
        raise HTTPException(400, "wr_period_ticks out of range")

    # probability validation
    if settings.prob_threshold < 0 or settings.prob_threshold > 1:
        raise HTTPException(400, "prob_threshold must be between 0 and 1")
    if settings.min_trades_for_prob < 0 or settings.min_trades_for_prob > 200:
        raise HTTPException(400, "min_trades_for_prob out of range")

    await upsert_settings(settings)
    return settings


@fastapi_app.get("/api/credentials", response_model=DerivCredentials)
async def api_get_credentials(_: Dict[str, Any] = Depends(get_current_user)) -> DerivCredentials:
    creds = await get_credentials()
    masked = creds.model_copy(deep=True)
    if masked.api_token:
        masked.api_token = masked.api_token[:4] + "..." + masked.api_token[-3:]
    return masked


@fastapi_app.put("/api/credentials", response_model=DerivCredentials)
async def api_put_credentials(creds: DerivCredentials, _: Dict[str, Any] = Depends(get_current_user)) -> DerivCredentials:
    if creds.account_type != "demo":
        raise HTTPException(400, "For now only demo is enabled")
    if not creds.app_id:
        raise HTTPException(400, "Missing app_id")
    if not creds.api_token:
        raise HTTPException(400, "Missing api_token")
    await upsert_credentials(creds)
    return creds


@fastapi_app.get("/api/bot/state", response_model=BotState)
async def api_bot_state(_: Dict[str, Any] = Depends(get_current_user)) -> BotState:
    return await get_bot_state()


@fastapi_app.get("/api/bot/status", response_model=BotStatus)
async def api_bot_status(_: Dict[str, Any] = Depends(get_current_user)) -> BotStatus:
    if not bot_runner:
        raise HTTPException(500, "bot not initialized")
    st = bot_runner.status()
    if not st.symbol:
        settings = await get_settings()
        st.symbol = settings.symbol
    return st


@fastapi_app.post("/api/bot/start")
async def api_bot_start(req: StartBotRequest, _: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if not bot_runner:
        raise HTTPException(500, "bot not initialized")
    settings = await get_settings()
    if req.symbol:
        settings.symbol = req.symbol
        await upsert_settings(settings)

    creds = await get_credentials()
    if not creds.app_id or not creds.api_token:
        raise HTTPException(400, "Missing Deriv credentials")

    await bot_runner.start(settings, creds, resume=True)
    return {"ok": True}


@fastapi_app.post("/api/bot/resume")
async def api_bot_resume(_: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if not bot_runner:
        raise HTTPException(500, "bot not initialized")
    state = await get_bot_state()
    creds = await get_credentials()
    if not creds.app_id or not creds.api_token:
        raise HTTPException(400, "Missing Deriv credentials")
    await bot_runner.start(state.settings_snapshot, creds, resume=True)
    return {"ok": True}


@fastapi_app.post("/api/bot/stop")
async def api_bot_stop(_: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if not bot_runner:
        raise HTTPException(500, "bot not initialized")
    await bot_runner.stop()
    return {"ok": True}


@fastapi_app.get("/api/trades")
async def api_trades(limit: int = 50, _: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if mongo_db is None:
        return {"items": []}
    limit = max(1, min(int(limit), 200))
    cursor = mongo_db.trades.find({}, {"_id": 0}).sort("created_at_ms", -1).limit(limit)
    items = [doc async for doc in cursor]
    return {"items": items}


# IMPORTANT: supervisor runs `uvicorn server:app`
app = fastapi_app
