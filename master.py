import MetaTrader5 as mt5
import zmq
import time
import traceback
import logging
import os

# Configure logging
log_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "master_log.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        logging.StreamHandler()
    ]
)

MASTER_ACCOUNT = {
    "account": 269635275,
    "password": "##############",
    "server": "Exness-MT5Trial17",
    "path": r"C:\Program Files\MT5_Master\terminal64.exe"
}

# Initialize MT5
if not mt5.initialize(MASTER_ACCOUNT["path"],
                      login=MASTER_ACCOUNT["account"],
                      password=MASTER_ACCOUNT["password"],
                      server=MASTER_ACCOUNT["server"]):
    logging.error("❌ Master login failed: %s", mt5.last_error())
    raise SystemExit

logging.info("✅ Master connected")

# ZeroMQ publisher
ctx = zmq.Context()
pub = ctx.socket(zmq.PUB)
pub.bind("tcp://*:5555")

# State storage
known_market_tickets = {}
known_pending_tickets = {}

SLEEP = 0.5

def send(msg: dict):
    try:
        pub.send_json(msg)
        logging.info("📤 Sent %s", msg)
    except Exception:
        logging.error("Error sending message:\n%s", traceback.format_exc())

logging.info("Master loop started.")
while True:
    try:
        # --- Market positions ---
        positions = mt5.positions_get() or []
        current_market = set()

        for p in positions:
            ticket = int(p.ticket)
            current_market.add(ticket)
            sl = float(p.sl) if p.sl is not None else 0.0
            tp = float(p.tp) if p.tp is not None else 0.0
            volume = float(p.volume)
            price_open = float(p.price_open) if hasattr(p, "price_open") and p.price_open is not None else 0.0

            if ticket not in known_market_tickets:
                msg = {
                    "category": "market",
                    "action": "open",
                    "ticket": ticket,
                    "symbol": p.symbol,
                    "type": int(p.type),
                    "volume": volume,
                    "price_open": price_open,
                    "sl": sl,
                    "tp": tp
                }
                send(msg)
                known_market_tickets[ticket] = {"sl": sl, "tp": tp, "volume": volume, "price_open": price_open}
            else:
                prev = known_market_tickets[ticket]
                if prev["sl"] != sl or prev["tp"] != tp or prev["volume"] != volume:
                    msg = {
                        "category": "market",
                        "action": "modify",
                        "ticket": ticket,
                        "symbol": p.symbol,
                        "sl": sl,
                        "tp": tp,
                        "volume": volume
                    }
                    send(msg)
                    known_market_tickets[ticket] = {"sl": sl, "tp": tp, "volume": volume, "price_open": price_open}

        # Detect closed market positions
        for t in list(known_market_tickets.keys()):
            if t not in current_market:
                msg = {
                    "category": "market",
                    "action": "close",
                    "ticket": t
                }
                send(msg)
                known_market_tickets.pop(t, None)

        # --- Pending orders ---
        orders = mt5.orders_get() or []
        current_pending = set()
        for o in orders:
            ticket = int(o.ticket)
            current_pending.add(ticket)
            price = float(o.price_open) if o.price_open is not None else float(o.price_current if hasattr(o, "price_current") else 0.0)
            sl = float(o.sl) if o.sl is not None else 0.0
            tp = float(o.tp) if o.tp is not None else 0.0
            volume = float(o.volume_initial if hasattr(o, "volume_initial") and o.volume_initial is not None else o.volume)
            o_type = int(o.type)

            if ticket not in known_pending_tickets:
                msg = {
                    "category": "pending",
                    "action": "open",
                    "ticket": ticket,
                    "symbol": o.symbol,
                    "type": o_type,
                    "volume": volume,
                    "price": price,
                    "sl": sl,
                    "tp": tp
                }
                send(msg)
                known_pending_tickets[ticket] = {"price": price, "sl": sl, "tp": tp, "volume": volume, "type": o_type}
            else:
                prev = known_pending_tickets[ticket]
                if prev["price"] != price or prev["sl"] != sl or prev["tp"] != tp or prev["volume"] != volume:
                    msg = {
                        "category": "pending",
                        "action": "modify",
                        "ticket": ticket,
                        "symbol": o.symbol,
                        "type": o_type,
                        "volume": volume,
                        "price": price,
                        "sl": sl,
                        "tp": tp
                    }
                    send(msg)
                    known_pending_tickets[ticket] = {"price": price, "sl": sl, "tp": tp, "volume": volume, "type": o_type}

        # Detect canceled pending orders
        for t in list(known_pending_tickets.keys()):
            if t not in current_pending:
                msg = {
                    "category": "pending",
                    "action": "cancel",
                    "ticket": t
                }
                send(msg)
                known_pending_tickets.pop(t, None)

    except Exception:
        logging.error("Error in master loop:\n%s", traceback.format_exc())

    time.sleep(SLEEP)
