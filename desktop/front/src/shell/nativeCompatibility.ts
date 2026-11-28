import {UiSdkError} from '@serafima/ui-sdk';

export interface NativeRequirement {
  readonly package: string;
  readonly native_min_version: string;
  readonly remote_manifest_schema: 'serafima.remote-product/2';
}

export function parseNativeVersion(value: unknown): readonly number[] | null {
  return typeof value === 'string' && /^\d+\.\d+\.\d+$/.test(value) ? value.split('.').map(Number) : null;
}

export function checkNativeCompatibility(requirements: readonly NativeRequirement[], info: unknown): void {
  const actual = typeof info === 'object' && info !== null && 'product_version' in info ? parseNativeVersion(info.product_version) : null;
  for (const requirement of requirements) {
    const minimum = parseNativeVersion(requirement.native_min_version);
    if (!actual || !minimum || requirement.remote_manifest_schema !== 'serafima.remote-product/2') throw new UiSdkError('native_cohort_required', 'Обновите приложение целиком: интерфейсу нужен новый формат черновиков.');
    const difference = actual.map((value, index) => value - minimum[index]!).find(value => value !== 0) ?? 0;
    if (difference < 0) throw new UiSdkError('native_cohort_required', 'Обновите приложение целиком: интерфейсу нужен новый формат черновиков.');
  }
}
