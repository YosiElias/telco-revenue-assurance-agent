import base from '../configs/eslint.config.base.mjs';

export default [
  ...base,
  {
    // Generated files, committed for fresh-clone type-checks but never
    // hand-edited, are not linted. (Restated here because the shared base's
    // ignore patterns resolve relative to packages/configs, not to this
    // package.)
    ignores: ['src/routeTree.gen.ts', 'src/api/types.ts', 'coverage/**', 'dist/**'],
  },
  {
    // Package-specific addition, not a re-definition of a shared rule: the
    // vendored shadcn/ui primitives export their CVA variant helpers
    // alongside the components (the documented shadcn pattern), which the
    // react-refresh rule's allowExportNames escape hatch exists for.
    files: ['src/components/ui/**'],
    rules: {
      'react-refresh/only-export-components': [
        'error',
        { allowExportNames: ['buttonVariants', 'badgeVariants'] },
      ],
    },
  },
  {
    files: ['tests/**/*.{ts,tsx}'],
    languageOptions: {
      globals: {
        // Vitest globals (globals: true in vitest.config.ts) plus jsdom.
        fetch: 'readonly',
      },
    },
  },
];
