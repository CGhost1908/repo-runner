import test from "node:test";
import assert from "node:assert/strict";
import { commandsOf } from "./commands.js";

test("commandsOf keeps enabled tiers' non-blank commands in order", () => {
  const services = [
    { enabled: true, install_command: "npm install", run_command: "npm start" },
    { enabled: false, install_command: "sudo x", run_command: "y" },
    { enabled: true, install_command: "  ", run_command: null },
  ];
  assert.deepEqual(commandsOf(services), ["npm install", "npm start"]);
});

test("commandsOf tolerates missing input", () => {
  assert.deepEqual(commandsOf(undefined), []);
  assert.deepEqual(commandsOf([null]), []);
});
