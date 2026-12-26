// Browser sign-in. The Python SDK has no sign-in call, so this uses the
// JavaScript SDK bundled inside it. The key goes to stdout, which the Python
// process reads through a pipe. It is not saved to disk here (store: null).
import { pathToFileURL } from "node:url";

const { Cursor } = await import(pathToFileURL(process.argv[2]).href);

try {
  const result = await Cursor.auth.login({
    store: null,
    openBrowser: true,
    apiKeyName: "My Buddy",
    onLoginUrl: () => {},
  });
  process.stdout.write(
    JSON.stringify({
      apiKey: result.apiKey,
      expiresAtMs: result.apiKeyExpiresAtMs,
    }),
  );
} catch (error) {
  process.stderr.write(String(error?.message ?? error));
  process.exit(1);
}
