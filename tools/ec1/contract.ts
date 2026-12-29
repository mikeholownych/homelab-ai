// Independent EC-1 inventory verification.
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { canonical } from './canonical.ts';

function check(ok: unknown, message: string): asserts ok {
  if (!ok) throw new Error(message);
}

// Validate the decimal token before JSON.parse can round it.
function exactNumber(token: string): void {
  check(token.length <= 256, 'numeric token length');
  const parts = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(token);
  check(parts, 'numeric token');
  const exponent = Number(parts[4] ?? 0);
  check(Number.isSafeInteger(exponent) && Math.abs(exponent) <= 256, 'numeric exponent');
  const fraction = parts[3] ?? '';
  let value = BigInt(parts[2] + fraction);
  const scale = exponent - fraction.length;
  if (scale < 0) {
    const divisor = 10n ** BigInt(-scale);
    check(value % divisor === 0n, 'numeric safe integer');
    value /= divisor;
  } else {
    value *= 10n ** BigInt(scale);
  }
  check(value <= 9007199254740991n, 'numeric safe integer');
}

// JSON.parse discards duplicate properties. Scan the grammar before parsing.
export function parseUnique(text: string): any {
  let i = 0;
  const space = () => { while (/\s/.test(text[i] ?? '') && i < text.length) i++; };
  function string(): string {
    const start = i++;
    while (i < text.length) {
      if (text[i] === '\\') { i += 2; continue; }
      if (text[i++] === '"') return JSON.parse(text.slice(start, i));
    }
    throw new Error('invalid string');
  }
  function value(depth: number): void {
    check(depth <= 64, 'depth'); space();
    if (text[i] === '"') { string(); return; }
    if (text[i] === '{') {
      i++; space(); const keys = new Set<string>();
      if (text[i] === '}') { i++; return; }
      while (true) {
        space(); check(text[i] === '"', 'key'); const key = string();
        check(!keys.has(key), 'duplicate key'); keys.add(key);
        space(); check(text[i++] === ':', 'colon'); value(depth + 1); space();
        const end = text[i++]; if (end === '}') return;
        check(end === ',', 'object separator');
      }
    }
    if (text[i] === '[') {
      i++; space(); if (text[i] === ']') { i++; return; }
      while (true) {
        value(depth + 1); space(); const end = text[i++];
        if (end === ']') return; check(end === ',', 'array separator');
      }
    }
    const match = /^(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/.exec(text.slice(i));
    check(match, 'value');
    if (/^[-0-9]/.test(match[0])) exactNumber(match[0]);
    i += match[0].length;
  }
  value(0); space(); check(i === text.length, 'trailing data');
  const result = JSON.parse(text); canonical(result); return result;
}

const fields = ['format','protocol_version','digest_algorithm','provider_source_commit','files',
  'schemas','operations','fixtures','canonical_vectors','receipt_vector','adrs','digest'];
function keys(value: any, expected: string[]) {
  check(value && !Array.isArray(value) && typeof value === 'object' &&
    JSON.stringify(Object.keys(value).sort()) === JSON.stringify([...expected].sort()), 'fields');
}
export function verifyContract(m: any, pin?: string): string {
  keys(m, fields);
  check(m.format === 'EC-1-byte-inventory-v2' && m.digest_algorithm === 'sha256', 'schema');
  check(typeof m.protocol_version === 'string' && /^\d+\.\d+\.\d+$/.test(m.protocol_version), 'version');
  check(typeof m.provider_source_commit === 'string' && /^[0-9a-f]{40}$/.test(m.provider_source_commit), 'revision');
  const path = (p: any) => typeof p === 'string' && !p.includes('\\') &&
    p.split('/').every((x: string) => x !== '' && x !== '.' && x !== '..');
  const ordered = (a: string[]) => JSON.stringify(a) === JSON.stringify([...new Set(a)].sort());
  check(Array.isArray(m.files) && m.files.length, 'files');
  const paths = m.files.map((f: any) => {
    keys(f, ['path','bytes','sha256']);
    check(path(f.path) && Number.isSafeInteger(f.bytes) && f.bytes >= 0 &&
      typeof f.sha256 === 'string' && /^[0-9a-f]{64}$/.test(f.sha256), 'file');
    return f.path as string;
  });
  check(ordered(paths), 'file ordering');
  for (const field of ['schemas','adrs']) {
    check(Array.isArray(m[field]) && m[field].every((p: string) => path(p) && paths.includes(p)) &&
      ordered(m[field]), field);
  }
  check(m.operations && typeof m.operations === 'object' && !Array.isArray(m.operations) &&
    Object.keys(m.operations).length && Object.values(m.operations).every((v: any) =>
      typeof v === 'string' && m.schemas.includes(v.split('#')[0])), 'operations');
  check(Array.isArray(m.fixtures), 'fixtures');
  const fixtures = m.fixtures.map((f: any) => {
    keys(f, ['path','scenario']);
    check(paths.includes(f.path) && typeof f.scenario === 'string' && f.scenario, 'fixture');
    return f.path;
  });
  check(ordered(fixtures) && paths.includes(m.canonical_vectors) && paths.includes(m.receipt_vector), 'vectors');
  const { digest, ...body } = m;
  const actual = 'sha256:' + createHash('sha256').update(canonical(body)).digest('hex');
  check(digest === actual, 'digest'); check(pin === undefined || pin === actual, 'obsolete pin');
  return actual;
}

if (process.argv[1]?.endsWith('/contract.ts')) {
  const vectors = parseUnique(readFileSync(process.argv[2], 'utf8'));
  for (const vector of vectors) {
    let result: string | undefined;
    try {
      const value = parseUnique(vector.raw);
      result = verifyContract(value, vector.pin);
    } catch { /* invalid vector */ }
    check(result === (vector.expected ?? undefined), 'vector mismatch: ' + vector.name);
  }
  if (process.argv[3]) console.log(verifyContract(parseUnique(readFileSync(process.argv[3], 'utf8'))));
  console.log(vectors.length + ' contract vectors passed');
}
