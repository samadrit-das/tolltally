import type { TollTallyAPI } from './contract';
import { httpApi } from './http-api';
import { mockApi } from './mock-api';

export type { TollTallyAPI } from './contract';

/** Components import only this module; switching NEXT_PUBLIC_DATA_SOURCE swaps the data layer. */
export const isHttpMode = process.env.NEXT_PUBLIC_DATA_SOURCE !== 'mock';
export const api: TollTallyAPI = isHttpMode ? httpApi : mockApi;
