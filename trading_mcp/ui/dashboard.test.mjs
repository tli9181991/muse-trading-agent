import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { chromium } from "playwright-core";

test("dashboard renders real MCP data and changes candles through the host", { timeout: 30000 }, async () => {
  const directory = await mkdtemp(join(tmpdir(), "trading-dashboard-"));
  const listener = createServer();
  await new Promise(resolve => listener.listen(0, "127.0.0.1", resolve));
  const { port } = listener.address();
  await new Promise(resolve => listener.close(resolve));
  const server = spawn(process.env.PYTHON || ".venv/bin/python", [
    "-m", "trading_mcp.server", "--transport", "streamable-http", "--local-http", "--port", String(port),
  ], {
    cwd: new URL("../../", import.meta.url), stdio: ["ignore", "ignore", "inherit"],
    env: { ...process.env, TRADING_MCP_DATABASE_URL: `sqlite:///${directory}/ui.db` },
  });
  const url = new URL(`http://127.0.0.1:${port}/mcp`);
  let browser;
  const client = new Client({ name: "dashboard-test-host", version: "1.0.0" });
  try {
    const deadline = Date.now() + 10000;
    while (true) {
      try {
        await fetch(url);
        break;
      } catch (error) {
        if (Date.now() > deadline || server.exitCode !== null) throw error;
        await new Promise(resolve => setTimeout(resolve, 100));
      }
    }
    await client.connect(new StreamableHTTPClientTransport(url));
    const tools = await client.listTools();
    const overviewTool = tools.tools.find(tool => tool.name === "get_market_overview");
    const { contents } = await client.readResource({ uri: overviewTool._meta.ui.resourceUri });
    const overview = await client.callTool({ name: overviewTool.name });
    browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium",
      args: ["--no-sandbox", "--disable-dev-shm-usage"] });
    const page = await browser.newPage();
    await page.exposeFunction("callTool", params => client.callTool(params));
    await page.evaluate(({ html, result }) => {
      const frame = document.createElement("iframe");
      frame.title = "Trading dashboard";
      frame.sandbox = "allow-scripts";
      frame.srcdoc = html;
      window.addEventListener("message", async ({ data, source }) => {
        if (source !== frame.contentWindow || data?.jsonrpc !== "2.0") return;
        const send = content => source.postMessage({ jsonrpc: "2.0", ...content }, "*");
        if (data.method === "ui/initialize") {
          send({ id: data.id, result: { protocolVersion: data.params.protocolVersion,
            hostInfo: { name: "Browser test host", version: "1.0.0" },
            hostCapabilities: { serverTools: {} }, hostContext: {} } });
        } else if (data.method === "ui/notifications/initialized") {
          send({ method: "ui/notifications/tool-input", params: { arguments: {} } });
          send({ method: "ui/notifications/tool-result", params: result });
        } else if (data.method === "tools/call") {
          send({ id: data.id, result: await window.callTool(data.params) });
        }
      });
      document.body.append(frame);
    }, { html: contents[0].text, result: overview });
    const ui = page.frameLocator("iframe");
    await ui.getByText("SIMULATED DATA · PAPER TRADING").waitFor();
    for (const name of ["Market", "Themes", "Watchlist", "Signals", "Portfolio", "Events", "Plans", "Candles"]) {
      await ui.getByRole("button", { name, exact: true }).click();
      await ui.getByRole("heading", { name, exact: true }).waitFor();
    }
    await ui.getByLabel("Symbol").selectOption("MSFT");
    await ui.getByLabel("Interval").selectOption("5m");
    const candle = ui.getByRole("img", { name: /MSFT · 5m · 6 candles/ });
    await candle.waitFor();
    assert.equal(await candle.count(), 1);
  } finally {
    await browser?.close();
    await client.close();
    if (server.exitCode === null) {
      const exited = new Promise(resolve => server.once("exit", resolve));
      server.kill();
      await exited;
    }
    await rm(directory, { recursive: true, force: true });
  }
});
