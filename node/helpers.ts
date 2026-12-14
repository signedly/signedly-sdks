/**
 * Hand-written helpers, kept when the SDK is regenerated (.openapi-generator-ignore).
 *
 *   import { DocumentsApi } from "@signedly/sdk";
 *   import { signedlyConfiguration, verifyWebhookSignature } from "@signedly/sdk/dist/helpers";
 *
 *   const config = signedlyConfiguration(CLIENT_ID, CLIENT_SECRET); // test keys work the same
 *   const documents = await new DocumentsApi(config).listDocuments();
 *
 * The access token is fetched on the first call and renewed (refresh token, then
 * the keys again) shortly before it expires.
 *
 * A call refused with 429 and a Retry-After header (too many calls this minute) is
 * sent again after that many seconds (at most 60), up to 3 times; then it rejects
 * with the last 429. A 429 without Retry-After (this month's test documents are
 * used up) rejects at once. A refused call did nothing, so sending it again is
 * safe, uploads and sends included. `{ retries: 0 }` turns this off.
 */
import { createHmac, timingSafeEqual } from "crypto";
import globalAxios, { AxiosAdapter, AxiosResponse } from "axios";
import { AuthenticationApi } from "./api";
import { Configuration } from "./configuration";

export const LIVE_HOST = "https://l0ads.signedly.com";

/** Thrown when Signedly refuses the client ID and secret (wrong, rotated or no
 * API access); `status` is the HTTP status. */
export class SignedlyAuthError extends Error {
    constructor(message: string, public status?: number, public cause?: unknown) {
        super(message);
        this.name = "SignedlyAuthError";
    }
}

type TokenAnswer = {
    access_token?: string;
    refresh_token?: string;
    expiry_date?: string;
    refresh_token_expiry_date?: string;
};
const RENEW_BEFORE_MS = 120_000;
const SIGNATURE_TOLERANCE_S = 300;

export type RetryOptions = {
    /** Times a 429 with Retry-After is sent again (default 3; 0 turns it off). */
    retries?: number;
    /** The longest wait before sending it again, in seconds (default 60). */
    maxWait?: number;
    /** How to wait (tests replace it). */
    sleep?: (ms: number) => Promise<void>;
};

/** The seconds a 429 says to wait (its Retry-After header), or undefined. */
export function retryAfterSeconds(response?: Pick<AxiosResponse, "status" | "headers">): number | undefined {
    if (!response || response.status !== 429) return undefined;
    const headers: any = response.headers ?? {};
    const value = typeof headers.get === "function" ? headers.get("retry-after") : headers["retry-after"];
    const text = String(value ?? "").trim();
    if (!/^\d+$/.test(text)) return undefined;
    return Number(text);
}

/** An axios adapter that sends a call refused with 429 and Retry-After again.
 * `authorization`, when given, is asked again before each new try, since the
 * waits can outlast the token. A body that can't be read twice (a stream) is
 * never sent again. */
export function retryingAdapter(
    options: RetryOptions = {},
    authorization?: () => Promise<string>,
): AxiosAdapter {
    const retries = options.retries ?? 3;
    const maxWait = options.maxWait ?? 60;
    const sleep = options.sleep ?? ((ms: number) => new Promise<void>((done) => setTimeout(done, ms)));
    return async (config) => {
        const send = globalAxios.getAdapter(globalAxios.defaults.adapter);
        const resendable = typeof (config.data as any)?.pipe !== "function";
        for (let attempt = 0; ; attempt++) {
            let response: AxiosResponse | undefined;
            let failure: any;
            try {
                response = await send(config);
            } catch (error: any) {
                failure = error;
                response = error?.response;
            }
            const wait = retryAfterSeconds(response);
            if (wait === undefined || attempt >= retries || !resendable) {
                if (failure) throw failure;
                return response as AxiosResponse;
            }
            await sleep(Math.min(wait, maxWait) * 1000);
            if (authorization && config.headers?.has?.("Authorization")) {
                config.headers.set("Authorization", await authorization());
            }
        }
    };
}

export function signedlyConfiguration(
    clientId: string,
    clientSecret: string,
    basePath: string = LIVE_HOST,
    retry: RetryOptions = {},
): Configuration {
    const auth = new AuthenticationApi(
        new Configuration({ basePath, baseOptions: { adapter: retryingAdapter(retry) } }),
    );
    let access = "";
    let refresh = "";
    let expires = 0;
    let refreshExpires = 0;
    let pending: Promise<void> | null = null;

    async function renew(): Promise<void> {
        const now = Date.now();
        let data: TokenAnswer | undefined;
        if (refresh && now < refreshExpires - RENEW_BEFORE_MS) {
            try {
                ({ data } = await auth.refreshAccessToken({ refresh_token: refresh }));
            } catch {
                // A refused refresh token (signed out, or replaced) isn't fatal:
                // log in again with the keys.
                refresh = "";
            }
        }
        if (!data) {
            try {
                ({ data } = await auth.getAccessToken({ client_id: clientId, client_secret: clientSecret }));
            } catch (error: any) {
                const answer = error?.response?.data;
                const why = answer?.status ?? answer?.detail ?? error?.message ?? "no answer";
                throw new SignedlyAuthError(`Signedly refused the API keys: ${why}`, error?.response?.status, error);
            }
        }
        access = data.access_token ?? "";
        refresh = data.refresh_token ?? refresh;
        expires = data.expiry_date ? Date.parse(data.expiry_date) : 0;
        if (data.refresh_token_expiry_date) refreshExpires = Date.parse(data.refresh_token_expiry_date);
    }

    const apiKey = async () => {
        if (Date.now() >= expires - RENEW_BEFORE_MS) {
            pending = pending ?? renew().finally(() => (pending = null));
            await pending;
        }
        return `Bearer ${access}`;
    };
    return new Configuration({
        basePath,
        apiKey,
        baseOptions: { adapter: retryingAdapter(retry, apiKey) },
    });
}

/** True if `Signedly-Signature` signs this raw body with the endpoint's secret,
 * made within 5 minutes. Pass the body exactly as received. With several `v1`
 * values (a secret rotation), any of them may match. */
export function verifyWebhookSignature(
    secret: string,
    signatureHeader: string,
    rawBody: string | Buffer,
    nowSeconds: number = Date.now() / 1000,
): boolean {
    // During a secret rotation the header carries one v1 per secret
    // (t=…,v1=<new>,v1=<old>): any of them may match.
    let t: string | undefined;
    const signatures: string[] = [];
    for (const item of (signatureHeader || "").split(",")) {
        const at = item.indexOf("=");
        if (at <= 0) continue;
        const key = item.slice(0, at);
        const value = item.slice(at + 1);
        if (key === "t") t = value;
        else if (key === "v1" && value) signatures.push(value);
    }
    const timestamp = Number(t);
    if (!signatures.length || t === undefined || !Number.isInteger(timestamp)) return false;
    if (Math.abs(nowSeconds - timestamp) > SIGNATURE_TOLERANCE_S) return false;
    const expected = Buffer.from(
        createHmac("sha256", secret).update(`${timestamp}.${rawBody.toString()}`).digest("hex"),
    );
    return signatures.some((signature) => {
        const given = Buffer.from(signature);
        return given.length === expected.length && timingSafeEqual(given, expected);
    });
}
