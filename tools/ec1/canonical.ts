// Independent EC-1 RFC 8785 subset implementation.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
const isMain = process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1]);

export function canonical(value: unknown): string {
  if (value === null || typeof value === 'boolean') return JSON.stringify(value);
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value)) throw new Error('unsafe number');
    return JSON.stringify(value);
  }
  if (typeof value === 'string') {
    if (!value.isWellFormed()) throw new Error('invalid Unicode');
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (typeof value === 'object' && value !== null) {
    const obj = value as Record<string, unknown>;
    return '{' + Object.keys(obj).sort().map(k => canonical(k) + ':' + canonical(obj[k])).join(',') + '}';
  }
  throw new Error('unsupported value');
}

if (isMain && process.argv[2]) {
  const vectors = JSON.parse(readFileSync(process.argv[2], 'utf8'));
  for (const vector of vectors) {
    const bytes = Buffer.from(canonical(vector.input), 'utf8');
    const digest = 'sha256:' + createHash('sha256').update(bytes).digest('hex');
    if (bytes.toString('hex') !== vector.hex || digest !== vector.digest) throw new Error('vector mismatch');
  }
  console.log(vectors.length + ' vectors passed');
}

import { createPublicKey, verify } from 'node:crypto';
if (isMain && process.argv[3]) {
  const vector = JSON.parse(readFileSync(process.argv[3], 'utf8'));
  const r = vector.receipt;
  const fields = ['receipt_id','job_id','worker_id','protocol_version','operation','profile',
    'exit_code','started_at','completed_at','observed_at','output_digest',
    'candidate_manifest_digest','lease_id','fencing_token','limits',
    'issued_at','signature_algorithm','signature_key_id'];
  const bytes = Buffer.from(canonical(Object.fromEntries(fields.map(k => [k, r[k]]))));
  const key = createPublicKey({key: Buffer.from('302a300506032b6570032100' + vector.public_key_hex, 'hex'),
    format: 'der', type: 'spki'});
  if (bytes.toString('hex') !== vector.preimage_hex ||
      'sha256:' + createHash('sha256').update(bytes).digest('hex') !== r.digest ||
      !verify(null, bytes, key, Buffer.from(r.signature, 'base64url'))) throw new Error('receipt vector mismatch');
  console.log('receipt signature passed');
}
