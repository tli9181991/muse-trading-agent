# ChatGPT compatibility

Checked on December 12, 2026. The application uses the MCP Python SDK 1.30.0 and the MCP Apps TypeScript SDK 2.0.4. The MCP Apps specification and OpenAI's MCP tool guide were reachable. OpenAI's Apps SDK and Help Center pages returned HTTP 403 from this cloud environment, which prevented current verification of account entitlements and product-specific scheduling. No ChatGPT account, Desktop installation, or hosted registration was tested.

| Capability | Status | Evidence or remaining check |
| --- | --- | --- |
| Local MCP | Verified for MCP clients that launch stdio servers | Official Python SDK client listed and called all 13 read tools. Local stdio support inside ChatGPT itself requires product verification. |
| Remote MCP | Streamable HTTP verified locally | Official SDK clients used the HTTP `/mcp` endpoint. ChatGPT requires an endpoint it can reach. Test one over HTTPS in the target account. |
| ChatGPT Plus installation | Requires account-specific testing | Check for developer mode and app creation under the account's Apps settings. Plus alone does not establish installation, workspace policy, or tool permissions. |
| ChatGPT Desktop | Requires client-specific testing | Verify that the installed app is visible, can call the remote connector, and renders the UI in the target Desktop build. |
| Interactive UI | MCP Apps protocol verified locally | Chromium rendered the discovered `ui://` resource in a sandboxed test host. It received structured tool results and used a host-mediated tool call to refresh candles. Verify the same flow inside ChatGPT. |
| Scheduled tasks | External polling implemented. ChatGPT scheduling unverified | The separate Python monitor polls every five minutes. The app does not rely on ChatGPT Tasks to call tools in the background. |
| Event-triggered tasks | Persistent event queue verified. ChatGPT invocation unsupported by this implementation | The monitor writes deduplicated tasks. A user opens ChatGPT to request analysis. There is no mechanism in this app to trigger ChatGPT through a subscription from another service. |
| Write tools | Verified on local stdio with explicit opt-in | Remote prototype exposes the 13 read-only tools. Remote HTTP requires OAuth by default and restricts access to one configured subject. The hosted ChatGPT sign-in flow still requires testing with a real OAuth provider. |
| Brokerage connectivity | Prototype verified with mock data | Existing Gateway adapter uses read-only historical requests through `ib_async`. Official IBKR MCP and Futu/Moomoo capabilities and credentials were not verified here. |

## Official references

- [OpenAI Apps SDK quickstart](https://developers.openai.com/apps-sdk/quickstart)
- [Connect an MCP server to ChatGPT](https://developers.openai.com/apps-sdk/deploy/connect-chatgpt)
- [Developer mode and MCP apps in ChatGPT](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt)
- [Tasks in ChatGPT](https://help.openai.com/en/articles/10291617-tasks-in-chatgpt)
- [OpenAI Cookbook MCP tool guide](https://github.com/openai/openai-cookbook/blob/main/examples/mcp/mcp_tool_guide.ipynb)
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [MCP Apps SDK and specification](https://github.com/modelcontextprotocol/ext-apps)
