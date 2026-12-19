// Shared by the main process log sink and both JSON export paths.
const credential = /(?:api[_-]?key|token|secret|authorization|password|passwd|private[_-]?key)$/i;

export function redactText(value: string, secrets: readonly string[] = []): string {
  let text = value;
  for (const secret of secrets) {
    if (secret) text = text.replaceAll(secret, '[REDACTED]');
  }
  return text
    .replace(/\bBearer\s+[^\s,;"']+/gi, 'Bearer [REDACTED]')
    .replace(/\b(?:sk-|gh[pousr]_)[A-Za-z0-9_.-]+/gi, '[REDACTED]')
    .replace(/([a-z][\w+.-]{0,20}:\/\/)[^/\s@]+@/gi, '$1[REDACTED]@')
    .replace(
      /((?:api[_-]?key|token|secret|authorization|password|passwd|private[_-]?key)["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;]+)/gi,
      '$1[REDACTED]',
    );
}

export function diagnosticsJson(data: unknown, token?: string): string {
  return JSON.stringify(
    data,
    (key, value: unknown) => {
      if (credential.test(key) && typeof value !== 'boolean') return '[REDACTED]';
      return typeof value === 'string' ? redactText(value, token ? [token] : []) : value;
    },
    2,
  );
}
