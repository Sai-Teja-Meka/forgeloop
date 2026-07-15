import { dirname } from "path";
import { fileURLToPath } from "url";
import { FlatCompat } from "@eslint/eslintrc";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

const compat = new FlatCompat({
  baseDirectory: __dirname,
});

const eslintConfig = [
  ...compat.extends("next/core-web-vitals", "next/typescript"),
  {
    // .next-verify is `make verify`'s isolated build output (NEXT_DIST_DIR);
    // eslint-config-next only knows to ignore the default .next.
    ignores: [".next/**", ".next-verify/**", "node_modules/**", "next-env.d.ts"],
  },
];

export default eslintConfig;
