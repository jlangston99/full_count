import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{js,jsx}'],
    extends: [
      js.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: {
      // Column/preset constants are immutable and safe to hot-refresh beside
      // their cell components. Functions/hooks still need their own modules.
      'react-refresh/only-export-components': [
        'error',
        { allowConstantExport: true },
      ],
    },
  },
  {
    // These two modules are intentionally shared column-definition registries.
    // Their exports are immutable descriptors; moving them breaks source-level
    // contract tests and does not improve runtime safety.
    files: ['src/lib/listColumns.jsx', 'src/lib/standingsColumns.jsx'],
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
])