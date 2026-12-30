// ESLint flat config with zero external package imports so it runs cleanly offline.
const baseRules = {
  eqeqeq: "error",
  "prefer-const": "error",
  "no-var": "error",
  "no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
  "no-undef": "error",
};

const textSafety = {
  "no-restricted-syntax": [
    "error",
    {
      selector:
        "AssignmentExpression > MemberExpression.left[property.name=/^(innerHTML|outerHTML)$/]",
      message: "Set textContent, never innerHTML or outerHTML.",
    },
    {
      selector:
        "CallExpression[callee.property.name=/^(insertAdjacentHTML|createContextualFragment|writeln|parseFromString|setHTMLUnsafe)$/]",
      message:
        "Build DOM nodes and set textContent; never parse text as markup.",
    },
  ],
};

const browserGlobals = {
  window: "readonly",
  document: "readonly",
  navigator: "readonly",
  HTMLElement: "readonly",
  HTMLInputElement: "readonly",
  HTMLSelectElement: "readonly",
  HTMLTextAreaElement: "readonly",
  HTMLButtonElement: "readonly",
  HTMLFormElement: "readonly",
  setTimeout: "readonly",
  clearTimeout: "readonly",
  crypto: "readonly",
};

export default [
  {
    files: [
      "app.js",
      "clipboard.js",
      "devices_panel.js",
      "devices_rows.js",
      "devices_state.js",
      "setup_panel.js",
      "setup_state.js",
      "slow_calls.js",
      "triage_panels.js",
      "triage_state.js",
    ],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: browserGlobals,
    },
    rules: { ...baseRules, ...textSafety },
  },
  {
    files: [
      "app.test.js",
      "clipboard.test.js",
      "devices_fakes.js",
      "devices.test.js",
      "devices_messages.test.js",
      "devices_panel.test.js",
      "setup_panel.test.js",
      "setup_state.test.js",
      "slow_calls.test.js",
      "eslint.config.mjs",
    ],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
    },
    rules: baseRules,
  },
];
