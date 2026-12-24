import { queryOptions } from "@tanstack/react-query";
import apiClient from "@/lib/api/client";
import type { ProposalRequirements } from "@/lib/data";

/** This organisation's PriceIQ connection, as a screen may see it: never the key. */
export interface PriceIQConnection {
  connected: boolean;
  available: boolean; // false when this server has no PriceIQ address configured
  organization_name?: string | null;
  email?: string | null;
  hint?: string | null;
}

/** What pricing one bid will cost in PriceIQ, asked right before the person confirms. */
export interface PriceIQQuote {
  free: boolean;
  can_price: boolean;
  has_payment_method: boolean;
  price_usd: number | null;
}

export const priceiqQuery = () =>
  queryOptions({
    queryKey: ["priceiq-connection"] as const,
    queryFn: async () => (await apiClient.get("/api/organizations/me/priceiq")).data as PriceIQConnection,
    staleTime: 60_000,
  });

export const fetchPriceQuote = async (oppId: string): Promise<PriceIQQuote> =>
  (await apiClient.get(`/api/opportunities/${oppId}/pricing/quote`)).data;

export const priceWithPriceIQ = async (oppId: string, itemId: string): Promise<ProposalRequirements> =>
  (await apiClient.post(`/api/opportunities/${oppId}/requirements/items/${itemId}/price`)).data;
