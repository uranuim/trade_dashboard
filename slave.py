# slave.py
import MetaTrader5 as mt5
import zmq
import json
import sys
import time
import traceback
import logging
import os

# --- Parse account config first so we can name the log file ---
if len(sys.argv) < 2:
    print("Usage: python slave.py '<json_slave_config>'")
    raise SystemExit

SLAVE_ACCOUNT = json.loads(sys.argv[1])
ACCOUNT_ID = SLAVE_ACCOUNT["account"]
SCALE = float(SLAVE_ACCOUNT.get("scale", 1.0))
SLEEP = 0.1

# --- Configure per-account log file ---
log_file = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    f"slave_{ACCOUNT_ID}.log"
)
logging.basicConfig(
    level=logging.INFO,
    format=f"%(asctime)s [%(levelname)s] [Account: {ACCOUNT_ID}] %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        logging.StreamHandler()
    ]
)

# --- Connect to MT5 ---
if not mt5.initialize(SLAVE_ACCOUNT["path"],
                      login=SLAVE_ACCOUNT["account"],
                      password=SLAVE_ACCOUNT["password"],
                      server=SLAVE_ACCOUNT["server"]):
    logging.error("❌ Slave login failed: %s", mt5.last_error())
    raise SystemExit

logging.info("✅ Slave %s connected", ACCOUNT_ID)

# ZeroMQ: subscribe to master's PUB (existing) and also PUSH to dashboard
ctx = zmq.Context()

# Subscriber to master (existing)
sub = ctx.socket(zmq.SUB)
sub.connect("tcp://localhost:5555")
sub.subscribe("")  # subscribe to all

# PUSH socket to dashboard server (new)
push = ctx.socket(zmq.PUSH)
push.connect("tcp://localhost:5560")  # dashboard_server binds this address

# use a Poller to multiplex
poller = zmq.Poller()
poller.register(sub, zmq.POLLIN)

# helpers (unchanged except logging)
def find_position_by_master_ticket(master_ticket):
    try:
        positions = mt5.positions_get() or []
        for p in positions:
            if (p.comment or "").strip() == str(master_ticket):
                return p
    except Exception:
        logging.error("find_position error:\n%s", traceback.format_exc())
    return None

def find_order_by_master_ticket(master_ticket):
    try:
        orders = mt5.orders_get() or []
        for o in orders:
            if (o.comment or "").strip() == str(master_ticket):
                return o
    except Exception:
        logging.error("find_order error:\n%s", traceback.format_exc())
    return None

def place_market_from_master(symbol, order_type, master_volume, sl, tp, master_ticket):
    scaled = round(master_volume * SCALE, 2)
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        logging.warning("No tick info for %s", symbol)
        return
    price = tick.ask if order_type == mt5.ORDER_TYPE_BUY else tick.bid
    req = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": scaled,
        "type": order_type,
        "price": price,
        "sl": sl,
        "tp": tp,
        "magic": 123456,
        "comment": str(master_ticket)
    }
    res = mt5.order_send(req)
    return res

def place_pending_from_master(symbol, order_type, master_volume, price, sl, tp, master_ticket):
    scaled = round(master_volume * SCALE, 2)
    req = {
        "action": mt5.TRADE_ACTION_PENDING,
        "symbol": symbol,
        "volume": scaled,
        "type": order_type,
        "price": price,
        "sl": sl,
        "tp": tp,
        "magic": 123456,
        "comment": str(master_ticket)
    }
    res = mt5.order_send(req)
    return res

def modify_market_position_by_master(master_ticket, new_sl, new_tp, new_volume=None):
    pos = find_position_by_master_ticket(master_ticket)
    if not pos:
        return None
    try:
        req = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": int(pos.ticket),
            "sl": new_sl,
            "tp": new_tp
        }
        res = mt5.order_send(req)
        return res
    except Exception:
        logging.error("modify_market_position error:\n%s", traceback.format_exc())
        return None

def close_market_position_by_master(master_ticket):
    pos = find_position_by_master_ticket(master_ticket)
    if not pos:
        return None
    try:
        tick = mt5.symbol_info_tick(pos.symbol)
        if tick is None:
            logging.warning("No tick info when closing %s", pos.symbol)
            return None
        close_price = tick.bid if pos.type == mt5.ORDER_TYPE_BUY else tick.ask
        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": float(pos.volume),
            "type": mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY,
            "price": close_price,
            "position": int(pos.ticket),
            "magic": 123456,
            "comment": f"close_{master_ticket}"
        }
        res = mt5.order_send(req)
        return res
    except Exception:
        logging.error("close_market_position error:\n%s", traceback.format_exc())
        return None

def modify_pending_order_by_master(master_ticket, price, sl, tp, volume=None):
    ord_ = find_order_by_master_ticket(master_ticket)
    if not ord_:
        return None
    try:
        req = {
            "action": mt5.TRADE_ACTION_MODIFY,
            "order": int(ord_.ticket),
            "price": price,
            "sl": sl,
            "tp": tp,
        }
        res = mt5.order_send(req)
        return res
    except Exception:
        logging.error("modify_pending_order error:\n%s", traceback.format_exc())
        return None

def cancel_pending_by_master(master_ticket):
    ord_ = find_order_by_master_ticket(master_ticket)
    if not ord_:
        return None
    try:
        req = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": int(ord_.ticket)
        }
        res = mt5.order_send(req)
        return res
    except Exception:
        logging.error("cancel_pending_order error:\n%s", traceback.format_exc())
        return None

def get_account_state():
    """
    Returns a dict with the latest account info we want to send to dashboard.
    """
    try:
        info = mt5.account_info()
        if not info:
            return None
        return {
            "account": ACCOUNT_ID,
            "balance": float(info.balance),
            "equity": float(info.equity),
            # account_info().profit returns floating PnL; include it
            "profit": float(info.profit) if hasattr(info, "profit") and info.profit is not None else 0.0,
            "timestamp": time.time()
        }
    except Exception:
        logging.error("get_account_state error:\n%s", traceback.format_exc())
        return None

# main loop
logging.info("Slave listening for messages and pushing account updates...")
LAST_PUSH = 0.0
PUSH_INTERVAL = float(SLAVE_ACCOUNT.get("dashboard_interval", 1.0))  # seconds, default 1.0

while True:
    try:
        socks = dict(poller.poll(100))  # 100ms
        if sub in socks and socks[sub] == zmq.POLLIN:
            try:
                data = sub.recv_json(flags=zmq.NOBLOCK)
            except zmq.Again:
                data = None

            if data:
                cat = data.get("category")
                action = data.get("action")
                ticket = data.get("ticket")

                if cat == "market":
                    if action == "open":
                        res = place_market_from_master(data["symbol"], int(data["type"]), float(data["volume"]), data.get("sl"), data.get("tp"), ticket)
                        logging.info("OPEN result: %s", res)
                    elif action == "modify":
                        res = modify_market_position_by_master(ticket, data.get("sl"), data.get("tp"), data.get("volume"))
                        logging.info("MODIFY result: %s", res)
                    elif action == "close":
                        res = close_market_position_by_master(ticket)
                        logging.info("CLOSE result: %s", res)

                elif cat == "pending":
                    if action == "open":
                        res = place_pending_from_master(data["symbol"], int(data["type"]), float(data["volume"]), float(data["price"]), data.get("sl"), data.get("tp"), ticket)
                        logging.info("PENDING OPEN result: %s", res)
                    elif action == "modify":
                        res = modify_pending_order_by_master(ticket, data.get("price"), data.get("sl"), data.get("tp"), data.get("volume"))
                        logging.info("PENDING MODIFY result: %s", res)
                    elif action == "cancel":
                        res = cancel_pending_by_master(ticket)
                        logging.info("PENDING CANCEL result: %s", res)

        # Periodically push account state to dashboard
        now = time.time()
        if now - LAST_PUSH >= PUSH_INTERVAL:
            LAST_PUSH = now
            state = get_account_state()
            if state:
                try:
                    push.send_json(state, flags=zmq.NOBLOCK)
                    logging.debug("Pushed account state to dashboard: %s", state)
                except zmq.Again:
                    logging.warning("Dashboard push would block; skipping this cycle.")

    except Exception:
        logging.error("Error in slave main loop:\n%s", traceback.format_exc())
        time.sleep(0.5)
