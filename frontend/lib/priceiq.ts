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
  reconnect?: boolean; // a key was saved but this server can't open it: paste it again
}

/** What pricing one bid will cost in PriceIQ, asked right before the person confirms. */
export interface PriceIQQuote {
  free: boolean;
  can_price: boolean;
  has_payment_method: boolean;
  price_usd: number | null; // everything PriceIQ will charge: the proposal plus advanced analysis
  basic_usd?: number | null;
  advanced_usd?: number | null; // the advanced analysis that includes the Excel workbook
  files?: string[]; // the solicitation files PriceIQ will be sent
  files_chosen?: boolean; // true when the build picked them; false = everything that was read
  files_why?: string;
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

/** Put the price the line already has into the government's own file. No PriceIQ call, no charge. */
export const placePrice = async (oppId: string, itemId: string): Promise<ProposalRequirements> =>
  (await apiClient.post(`/api/opportunities/${oppId}/requirements/items/${itemId}/place-price`)).data;
