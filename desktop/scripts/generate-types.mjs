#!/usr/bin/env node
/**
 * Generate strict TypeScript types directly from ../contracts/server-schemas.json.
 *
 * Usage:
 *   node scripts/generate-types.mjs           # write renderer/src/transport/generated.ts
 *   node scripts/generate-types.mjs --check   # fail if generated.ts is missing or stale
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { compile } from 'json-schema-to-typescript';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopDir = path.resolve(__dirname, '..');
const schemaPath = path.resolve(desktopDir, '../contracts/server-schemas.json');
const outputPath = path.resolve(desktopDir, 'renderer/src/transport/generated.ts');

const BANNER = `/* eslint-disable */
/**
 * AUTO-GENERATED FILE — DO NOT EDIT MANUALLY.
 *
 * Source of truth: contracts/server-schemas.json
 * Regenerate via:  npm run generate:types
 */`;

function rewriteRefs(node, isDefinitionRoot = false, isPropertiesMap = false) {
  if (Array.isArray(node)) {
    return node.map((item) => rewriteRefs(item, false, false));
  }
  if (node !== null && typeof node === 'object') {
    const out = {};
    for (const [key, value] of Object.entries(node)) {
      if (key === 'title' && !isDefinitionRoot && !isPropertiesMap) {
        // Strip Pydantic's per-field schema annotation titles (never property names
        // inside a `properties` map!) so json-schema-to-typescript does not emit
        // redundant scalar aliases like ApprovalId1 / Type4.
        continue;
      }
      if (key === '$ref' && typeof value === 'string' && value.startsWith('#/$defs/')) {
        out[key] = `#/definitions/${value.slice('#/$defs/'.length)}`;
      } else if (key === '$defs' && value !== null && typeof value === 'object') {
        const defs = {};
        for (const [defName, defSchema] of Object.entries(value)) {
          defs[defName] = rewriteRefs(defSchema, true, false);
        }
        out.definitions = defs;
      } else if (key === 'properties' && value !== null && typeof value === 'object') {
        out[key] = rewriteRefs(value, false, true);
      } else {
        out[key] = rewriteRefs(value, false, false);
      }
    }
    return out;
  }
  return node;
}

async function generateSource() {
  const raw = await fs.readFile(schemaPath, 'utf-8');
  const parsed = JSON.parse(raw);
  const converted = rewriteRefs(parsed, true);

  // Compile the full root document so every definition is emitted once and shared
  // cleanly across all exported interfaces and discriminated unions.
  const compiled = await compile(converted, 'NeuroCodeDesktopServerContracts', {
    bannerComment: BANNER,
    declareExternallyReferenced: true,
    enableConstEnums: false,
    strictIndexSignatures: false,
    unreachableDefinitions: true,
    style: {
      singleQuote: true,
      semi: true,
      printWidth: 100,
    },
  });

  // Normalize line endings to LF for deterministic cross-platform --check comparisons.
  return compiled.replace(/\r\n/g, '\n');
}

async function main() {
  const checkMode = process.argv.includes('--check');
  const generated = await generateSource();

  if (checkMode) {
    let existing = null;
    try {
      existing = (await fs.readFile(outputPath, 'utf-8')).replace(/\r\n/g, '\n');
    } catch {
      console.error(`Missing generated types: ${outputPath}. Run 'npm run generate:types'.`);
      process.exit(1);
    }
    if (existing !== generated) {
      console.error(`Generated types are out of date: ${outputPath}. Run 'npm run generate:types'.`);
      process.exit(1);
    }
    console.log('generated types ok: renderer/src/transport/generated.ts is synchronized');
    return;
  }

  await fs.mkdir(path.dirname(outputPath), { recursive: true });
  await fs.writeFile(outputPath, generated, 'utf-8');
  console.log(`wrote ${outputPath}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
