import type { AssocChartEntry, DayState } from '../types';

export function requiresActualKm(day: DayState, entry: AssocChartEntry | undefined): boolean {
  return Boolean(day.diagNum) && (entry?.buildUpMins ?? 0) > 0
    && day.diag !== 'OFF' && day.diag !== 'ADO'
    && (!day.leaveCat || day.leaveCat === 'none' || day.leaveCat === 'PDWP');
}

export function hasActualKm(day: DayState): day is DayState & { actualKm: number } {
  return day.actualKm !== undefined && Number.isFinite(day.actualKm) && day.actualKm >= 0;
}
