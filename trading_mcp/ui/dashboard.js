import { App } from "@modelcontextprotocol/ext-apps";

const app = new App({ name: "Trading Research", version: "0.1.0" }, {});
const panel = document.querySelector("section");
const nav = document.querySelector("nav");
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const pct = value => value.toFixed(2) + "%";
let overview;
let selected = "Market";
let chartTicker = "NVDA";
let chartInterval = "1d";
let chartRequest = 0;

function add(parent, tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  parent.append(element);
  return element;
}

function table(columns, rows, empty = "No records yet.") {
  if (!rows.length) {
    add(panel, "p", empty);
    return;
  }
  const grid = add(panel, "table", "");
  const head = add(grid.createTHead(), "tr", "");
  for (const column of columns) add(head, "th", column).scope = "col";
  const body = grid.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) add(line, "td", value ?? "—");
  }
}

function draw(canvas, bars) {
  const context = canvas.getContext("2d");
  const min = Math.min(...bars.map(bar => bar.low));
  const max = Math.max(...bars.map(bar => bar.high));
  const y = price => 20 + (max - price) / (max - min || 1) * 206;
  const spacing = 645 / bars.length;
  context.clearRect(0, 0, 720, 260);
  context.font = "13px system-ui";
  context.fillStyle = getComputedStyle(document.body).color;
  context.fillText(usd.format(max), 664, 23);
  context.fillText(usd.format(min), 664, 228);
  context.fillText(bars[0].timestamp.slice(0, 10), 10, 252);
  context.fillText(bars.at(-1).timestamp.slice(0, 10), 580, 252);
  bars.forEach((bar, index) => {
    const x = 12 + spacing * (index + 0.5);
    context.fillStyle = context.strokeStyle = bar.close >= bar.open ? "#168f76" : "#dc5b5b";
    context.beginPath();
    context.moveTo(x, y(bar.high));
    context.lineTo(x, y(bar.low));
    context.stroke();
    context.fillRect(x - spacing / 4, Math.min(y(bar.open), y(bar.close)), spacing / 2,
      Math.max(2, Math.abs(y(bar.close) - y(bar.open))));
  });
}

function chart() {
  const tickerLabel = add(panel, "label", "Symbol ");
  const ticker = add(tickerLabel, "select", "");
  for (const item of overview.watchlist) add(ticker, "option", item.ticker).value = item.ticker;
  ticker.value = chartTicker;
  const interval = add(add(panel, "label", " Interval "), "select", "");
  for (const value of ["1d", "5m", "15m"]) add(interval, "option", value).value = value;
  interval.value = chartInterval;
  const status = add(panel, "p", "");
  const canvas = add(panel, "canvas", "");
  canvas.width = 720;
  canvas.height = 260;
  canvas.setAttribute("role", "img");
  function renderBars(bars) {
    status.textContent = bars.length ? `${chartTicker} · ${chartInterval} · ${bars.length} candles · Last close ${usd.format(bars.at(-1).close)}` : "No completed candles.";
    canvas.setAttribute("aria-label", status.textContent);
    canvas.hidden = !bars.length;
    if (bars.length) draw(canvas, bars);
  }
  async function load() {
    const request = ++chartRequest;
    chartTicker = ticker.value;
    chartInterval = interval.value;
    canvas.hidden = true;
    status.textContent = "Loading candles…";
    try {
      const result = await app.callServerTool({ name: "get_historical_bars",
        arguments: { ticker: chartTicker, interval: chartInterval, limit: 40 } });
      if (request !== chartRequest || !panel.contains(canvas)) return;
      if (!result.structuredContent?.bars || result.isError) throw new Error("Missing candles");
      renderBars(result.structuredContent.bars);
    } catch {
      if (request === chartRequest && panel.contains(canvas)) status.textContent = "Candles could not be loaded.";
    }
  }
  ticker.onchange = interval.onchange = load;
  if (chartTicker === overview.chart.ticker && chartInterval === "1d") renderBars(overview.chart.bars);
  else void load();
}

const views = {
  Market() {
    add(panel, "p", `QQQ regime: ${overview.regime.regime}`);
    table(["Symbol", "Price", "5m change"], overview.watchlist.map(row => [row.ticker, usd.format(row.price), pct(row.change_pct)]));
  },
  Themes() {
    table(["Theme", "Sector ETF", "20-day relative strength", "Watchlist"], overview.themes.map(row =>
      [row.theme, row.sector, pct(row.rs20 * 100), row.tickers.join(", ")]));
  },
  Watchlist() {
    table(["Symbol", "Sector", "Relative strength", "Volume confirmed"], overview.candidates.map(row =>
      [row.ticker, row.sector, pct(row.relative_strength_20d * 100), row.volume_confirmed ? "Yes" : "No"]));
  },
  Candles: chart,
  Signals() {
    table(["Symbol", "Setup", "Strategies", "Relative volume"], overview.candidates.map(row =>
      [row.ticker, row.setups.join(", ") || "None", row.signals.map(signal => signal.strategy_name).join(", ") || "None", row.relative_volume.toFixed(2)]));
  },
  Portfolio() {
    add(panel, "p", `Equity ${usd.format(overview.portfolio.equity)} · Cash ${usd.format(overview.portfolio.cash)}`);
    table(["Symbol", "Quantity", "Mark"], overview.portfolio.positions.map(row => [row.ticker, row.quantity, usd.format(row.mark)]), "No open paper positions.");
  },
  Events() {
    table(["Event", "Symbol", "Status"], overview.events.map(row => [row.title || row.event_id, row.ticker, row.status]), "No pending research events.");
  },
  Plans() {
    table(["Plan", "Symbol", "Status"], overview.plans.map(row => [row.id, row.ticker, row.status]), "No paper trading plans.");
  },
};

function render() {
  if (!overview) return;
  nav.replaceChildren();
  panel.replaceChildren();
  for (const name of Object.keys(views)) {
    const button = add(nav, "button", name);
    button.setAttribute("aria-pressed", String(name === selected));
    button.onclick = () => {
      selected = name;
      render();
      [...nav.children].find(item => item.textContent === name)?.focus();
    };
  }
  add(panel, "h2", selected);
  views[selected]();
}

app.ontoolresult = result => {
  if (result.isError || !result.structuredContent?.watchlist) {
    panel.textContent = "Market overview could not be loaded.";
    return;
  }
  overview = result.structuredContent;
  document.querySelector("#as-of").textContent = "Replay time · " + new Date(overview.as_of).toUTCString();
  render();
};
app.connect().catch(() => { panel.textContent = "Dashboard host connection failed."; });
