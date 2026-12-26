// Minimal VS Code client for `polyglot lsp`.
// The grammar and snippets work without this file. The client only starts
// when the user opens a .poly file and has the language server command.

const path = require("path");
const vscode = require("vscode");

let client = null;

function serverCommand() {
  const config = vscode.workspace.getConfiguration("polyglot");
  return config.get("lsp.command", "polyglot");
}

async function startClient(context) {
  if (client) return;
  let LanguageClient;
  let TransportKind;
  try {
    ({ LanguageClient, TransportKind } = require("vscode-languageclient/node"));
  } catch (error) {
    vscode.window.showWarningMessage(
      "Polyglot LSP client needs `npm install` in editors/vscode to load vscode-languageclient."
    );
    return;
  }
  const command = serverCommand();
  const serverOptions = {
    command,
    args: ["lsp"],
    transport: TransportKind.stdio,
  };
  const clientOptions = {
    documentSelector: [{ scheme: "file", language: "polyglot" }],
  };
  client = new LanguageClient(
    "polyglot-lsp",
    "Polyglot Language Server",
    serverOptions,
    clientOptions
  );
  context.subscriptions.push(client);
  await client.start();
}

async function stopClient() {
  if (!client) return;
  await client.stop();
  client = null;
}

function activate(context) {
  context.subscriptions.push(
    vscode.commands.registerCommand("polyglot.restartLsp", async () => {
      await stopClient();
      await startClient(context);
    })
  );
  context.subscriptions.push(
    vscode.commands.registerCommand("polyglot.startLsp", async () => {
      await startClient(context);
    })
  );
  const enabled = vscode.workspace.getConfiguration("polyglot").get("lsp.enabled", true);
  if (enabled) {
    startClient(context);
  }
}

function deactivate() {
  return stopClient();
}

module.exports = { activate, deactivate };
