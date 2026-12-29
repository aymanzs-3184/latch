/** Report severity levels; unknown values must never be presented as low risk. */
export const riskLevels = ['high', 'medium', 'low'] as const;
export type RiskLevel = typeof riskLevels[number];

/** Return the supplied severity only when it is one of the supported risk levels. */
export function getRiskLevel(value: unknown): RiskLevel | null {
  return value === 'high' || value === 'medium' || value === 'low' ? value : null;
}
