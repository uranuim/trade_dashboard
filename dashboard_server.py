# dashboard_server.py
import threading
import time
import zmq
import json
from flask import Flask, jsonify, render_template_string
import os

app = Flask(__name__)

# In-memory store of latest state per account
# structure: account_id -> { balance, equity, profit, timestamp }
account_states = {}
states_lock = threading.Lock()

ZMQ_BIND = "tcp://*:5560"

def zmq_receiver():
    ctx = zmq.Context()
    pull = ctx.socket(zmq.PULL)
    pull.bind(ZMQ_BIND)
    print(f"Dashboard ZMQ PULL bound to {ZMQ_BIND}. Waiting for updates...")
    while True:
        try:
            msg = pull.recv_json()
            acc = msg.get("account")
            if acc is None:
                continue
            with states_lock:
                account_states[int(acc)] = {
                    "balance": float(msg.get("balance", 0.0)),
                    "equity": float(msg.get("equity", 0.0)),
                    "profit": float(msg.get("profit", 0.0)),
                    "timestamp": float(msg.get("timestamp", time.time()))
                }
        except Exception as e:
            print("Error in zmq_receiver:", e)
            time.sleep(0.1)

# start receiver thread
t = threading.Thread(target=zmq_receiver, daemon=True)
t.start()

# Simple dashboard HTML (uses polling to /state)
HTML = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>MT5 Dashboard</title>
  <style>
    body { font-family: Arial, sans-serif; padding: 20px; }
    table { border-collapse: collapse; width: 800px; }
    th, td { border: 1px solid #ccc; padding: 8px; text-align: right; }
    th { background: #f0f0f0; text-align: left; }
    .profit-positive { color: green; }
    .profit-negative { color: red; }
  </style>
</head>
<body>
  <h1>Dashboard</h1>
  <p>Last update: <span id="lastUpdate">-</span></p>
  <table id="acctTable">
    <thead>
      <tr><th>Account</th><th>Balance</th><th>Equity</th><th>Floating PnL</th><th>Last Seen</th></tr>
    </thead>
    <tbody></tbody>
  </table>

<script>
async function fetchState(){
  try {
    const res = await fetch('/state');
    const data = await res.json();
    const tbody = document.querySelector('#acctTable tbody');
    tbody.innerHTML = '';
    const now = Math.floor(Date.now()/1000);
    let last = '-';
    Object.keys(data).sort().forEach(k => {
      const s = data[k];
      const tr = document.createElement('tr');
      const profitClass = (s.profit >= 0) ? 'profit-positive' : 'profit-negative';
      tr.innerHTML = `
        <td style="text-align:left">${k}</td>
        <td>${s.balance.toFixed(2)}</td>
        <td>${s.equity.toFixed(2)}</td>
        <td class="${profitClass}">${s.profit.toFixed(2)}</td>
        <td>${new Date(s.timestamp * 1000).toLocaleTimeString()}</td>
      `;
      tbody.appendChild(tr);
      last = new Date().toLocaleTimeString();
    });
    document.getElementById('lastUpdate').textContent = last;
  } catch (e) {
    console.error('fetchState error', e);
  }
}

setInterval(fetchState, 1000);
fetchState();
</script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/state")
def state():
    with states_lock:
        # convert keys to strings for JSON and return latest snapshot
        snapshot = { str(k): v for k, v in account_states.items() }
    return jsonify(snapshot)

if __name__ == "__main__":
    # Optionally set host='0.0.0.0' to allow other machines to access
    app.run(port=5001, debug=False, host="0.0.0.0")
