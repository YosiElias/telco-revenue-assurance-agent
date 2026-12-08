import { z } from 'zod';

import type { components } from '@/api/types';

/** The structured error envelope every failing endpoint returns. */
export const errorDetailSchema = z
  .object({
    field: z.string(),
    message: z.string(),
  })
  .strict() satisfies z.ZodType<components['schemas']['ErrorDetail']>;

export const errorCodeSchema = z.enum([
  'VALIDATION_ERROR',
  'NOT_FOUND',
  'UPSTREAM_UNAVAILABLE',
  'INTERNAL_ERROR',
]);

export const errorSchema = z
  .object({
    code: errorCodeSchema,
    message: z.string(),
    details: z.array(errorDetailSchema).nullable(),
  })
  .strict() satisfies z.ZodType<components['schemas']['Error']>;

export type ApiErrorBody = z.infer<typeof errorSchema>;
