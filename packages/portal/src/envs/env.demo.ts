// Portal `demo` configuration — shows whichever tenant `scripts/demo.sh use <slug>` selected.
//
// `@onboarded/shared/tenants/demo` resolves (tsconfig.base.json paths, in order) to
//   1. packages/shared/src/lib/tenants/demo.ts  — gitignored, written by scripts/demo.sh
//   2. packages/shared/src/lib/tenants/generic.ts — fallback, so builds never break without it
import { TENANT_DOMAIN as GENERIC_DOMAIN } from '../types/lib/tenants/generic';

export const env = {
  production: false,
  tenant: GENERIC_DOMAIN.tenant.slug,
  tenantDomain: GENERIC_DOMAIN,
  apiBase: '',
};
